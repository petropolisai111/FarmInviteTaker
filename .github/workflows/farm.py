#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""oxaam batch: open link, fill form, confirm, capture redirect page."""

import argparse
import asyncio
import csv
import json
import os
import random
import string
import sys
from datetime import datetime, timezone

try:
    from patchright.async_api import async_playwright
    ENGINE = "patchright"
except ImportError:
    from playwright.async_api import async_playwright
    ENGINE = "playwright"

BASE = "https://www.oxaam.com"
LINK = "https://www.oxaam.com/invite/r/AXP8C"
OUT = os.environ.get("OUT_DIR", "out")
PROXIES = [p.strip() for p in os.environ.get("PROXY_URLS", "").replace("\n", ",").split(",") if p.strip()]

VIEWPORTS = [(1920, 1080), (1536, 864), (1440, 900), (1366, 768)]
LOCALES = ["en-US", "en-US", "en-GB", "en-CA"]
TZS = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"]

FIRST = ["James", "Michael", "Robert", "David", "Chris", "Daniel", "Matthew", "Mark", "Mary", "Jennifer",
         "Linda", "Elizabeth", "Sarah", "Karen", "Lisa", "Ashley", "Emily", "Tyler", "Brandon", "Jacob"]
LAST = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis", "Wilson", "Anderson",
        "Taylor", "Moore", "Jackson", "Martin", "Lee", "Perez", "Thompson", "White", "Harris", "Clark"]
DOMAINS = ["gmail.com", "gmail.com", "outlook.com", "yahoo.com", "hotmail.com"]

STEALTH = """
(() => {
  const SEED = %SEED%;
  const noise = (i) => { const x = Math.sin(SEED * 1000 + i) * 10000; return (x - Math.floor(x)) < 0.5 ? 0 : 1; };
  const seen = new WeakSet();
  const orig = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function (...a) {
    try {
      if (!seen.has(this)) {
        seen.add(this);
        const c = this.getContext('2d');
        if (c) {
          const img = c.getImageData(0, 0, this.width || 1, this.height || 1);
          for (let i = 0; i < img.data.length; i += 4) {
            const n = noise(i);
            img.data[i] = Math.min(255, img.data[i] + n);
            img.data[i + 1] = Math.min(255, img.data[i + 1] + n);
          }
          c.putImageData(img, 0, 0);
        }
      }
    } catch (e) {}
    return orig.apply(this, a);
  };
  const gl = (p) => {
    if (!p) return;
    const g = p.getParameter;
    p.getParameter = function (x) {
      if (x === 37445) return 'Google Inc. (NVIDIA)';
      if (x === 37446) return 'ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 Direct3D11 vs_5_0 ps_5_0, D3D11)';
      return g.call(this, x);
    };
  };
  gl(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  gl(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
  Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => %CORES% });
  Object.defineProperty(navigator, 'deviceMemory', { get: () => %MEMORY% });
  Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
})();
"""

ARGS = ["--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ident():
    local = "".join(random.choices(string.ascii_lowercase, k=random.randint(6, 10)))
    return {
        "name": f"{random.choice(FIRST)} {random.choice(LAST)}",
        "email": f"{local}{random.randint(10, 999)}@{random.choice(DOMAINS)}",
        "phone": "".join(random.choices(string.digits, k=10)),
        "password": "123",
    }


async def diag(page, idx, try_no, tag):
    base = os.path.join(OUT, f"diag_{idx:03d}_{try_no}_{tag}")
    try:
        with open(base + ".txt", "w", encoding="utf-8") as fh:
            fh.write(f"url: {page.url}\ntitle: {await page.title()}\n")
        await page.screenshot(path=base + ".png", full_page=True)
        with open(base + ".html", "w", encoding="utf-8") as fh:
            fh.write(await page.content())
    except Exception:
        pass


async def wait_form(page, timeout=20000):
    end = asyncio.get_event_loop().time() + timeout / 1000
    while asyncio.get_event_loop().time() < end:
        try:
            if await page.locator("#name").count():
                return True
        except Exception:
            pass
        await page.wait_for_timeout(800)
    return False


async def ensure_form(page):
    """Try to get past a challenge: reload a couple of times before giving up."""
    for _ in range(3):
        if await wait_form(page, 20000):
            return True
        try:
            title = (await page.title()).lower()
        except Exception:
            title = ""
        if any(k in title for k in ("just a moment", "verifying", "attention", "moment")):
            try:
                await page.reload(wait_until="domcontentloaded", timeout=40000)
                await page.wait_for_timeout(2000)
            except Exception:
                pass
            continue
        break
    return False


async def register(page, acct):
    for pw in (acct["password"], "123456"):
        acct["password"] = pw
        try:
            await page.goto(f"{BASE}/register", wait_until="domcontentloaded", timeout=35000)
            if not await ensure_form(page):
                return "challenge"
            await page.wait_for_timeout(random.randint(500, 1000))
            await page.fill("#name", acct["name"])
            await page.fill("#email", acct["email"])
            await page.fill("#phone", acct["phone"])
            await page.fill("#password", pw)
            await page.click('button[type="submit"]')
            await page.wait_for_load_state("domcontentloaded", timeout=30000)
            await page.wait_for_timeout(1200)
            if "/register" not in page.url:
                return "ok"
            body = await page.content()
            if "error-chip" not in body:
                return "form-stuck"
            if "password" not in body.lower():
                return "rejected"
        except Exception as exc:
            return f"err:{str(exc)[:26]}"
    return "rejected"


async def attempt(browser, acct, idx, try_no):
    w, h = random.choice(VIEWPORTS)
    stealth = (STEALTH.replace("%SEED%", str(random.randint(1, 10_000_000)))
               .replace("%CORES%", str(random.choice([4, 8, 16])))
               .replace("%MEMORY%", str(random.choice([4, 8, 16]))))
    kwargs = dict(locale=random.choice(LOCALES), timezone_id=random.choice(TZS),
                  viewport={"width": w, "height": h}, ignore_https_errors=True)
    if PROXIES:
        kwargs["proxy"] = {"server": random.choice(PROXIES)}

    ctx = await browser.new_context(**kwargs)
    captured = {"status": 0, "body": ""}
    try:
        await ctx.add_init_script(stealth)
        page = await ctx.new_page()
        page.set_default_timeout(35000)

        async def on_api(route):
            if route.request.method != "POST":
                return await route.continue_()
            try:
                resp = await route.fetch()
                body = await resp.text()
                captured["status"], captured["body"] = resp.status, body
                await route.fulfill(response=resp, body=body)
            except Exception:
                await route.continue_()

        await page.route("**/invite/api.php", on_api)

        await page.goto(LINK, wait_until="domcontentloaded", timeout=40000)

        # fast fail: if the API itself is blocked, the IP is capped/challenged
        try:
            probe = await page.request.get(f"{BASE}/invite/api.php?a=challenge", timeout=20000)
            if probe.status == 403:
                await diag(page, idx, try_no, "api403")
                return "blocked", "api 403", "-", ""
        except Exception:
            pass

        if not await ensure_form(page):
            await diag(page, idx, try_no, "noform")
            return "blocked", "no form", "-", ""

        await page.wait_for_timeout(random.randint(400, 900))
        await page.fill("#name", acct["name"])
        await page.click("#joinBtn")

        for _ in range(60):
            if captured["body"] or "me.php" in page.url:
                break
            await page.wait_for_timeout(500)

        if not captured["body"]:
            await diag(page, idx, try_no, "noreply")
            return "error", "no api reply", "-", ""

        try:
            data = json.loads(captured["body"])
        except Exception:
            await diag(page, idx, try_no, "badjson")
            return "error", f"bad body {captured['status']}", "-", ""

        if captured["status"] == 429:
            return "cap", "429", "-", ""
        if captured["status"] == 403:
            return "blocked", "api 403", "-", ""
        if data.get("have") and not data.get("counted"):
            return "dup", "same-device", "-", ""
        if not (data.get("ok") or data.get("counted")):
            return "fail", (data.get("error") or "fail")[:40], "-", ""

        try:
            await page.wait_for_url("**/me.php**", timeout=20000)
        except Exception:
            pass
        await page.wait_for_timeout(1500)
        redirect = page.url
        await page.screenshot(path=os.path.join(OUT, f"redirect_{idx:03d}.png"))

        reg = await register(page, acct)
        return "counted", "joined", reg, redirect

    except Exception as exc:
        await diag(page, idx, try_no, "exc")
        return "error", str(exc)[:45], "-", ""
    finally:
        try:
            await ctx.close()
        except Exception:
            pass


async def one(ref, idx, writer, fh):
    acct = ident()
    status, note, reg, redirect = "error", "not-run", "-", ""

    for try_no in range(1, 4):
        if try_no > 1:
            try:
                await ref["b"].close()
            except Exception:
                pass
            ref["b"] = await ref["p"].chromium.launch(headless=False, args=ARGS)
        status, note, reg, redirect = await attempt(ref["b"], acct, idx, try_no)
        if status in ("counted", "cap"):
            break
        await asyncio.sleep(random.uniform(3, 6))

    counted = 1 if status == "counted" else 0
    print(f"[{idx}] {status} note={note} reg={reg} redirect={redirect} {acct['email']}", flush=True)
    writer.writerow([now(), idx, acct["name"], acct["email"], acct["password"],
                     acct["phone"], counted, note, reg, redirect])
    fh.flush()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--count", type=int, default=3)
    args = ap.parse_args()

    count = max(0, args.count)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"accounts_{args.offset:03d}_{args.offset + count:03d}.csv")

    print(f"engine={ENGINE} proxies={len(PROXIES)}", flush=True)

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time", "idx", "name", "email", "password", "phone",
                         "counted", "note", "register", "redirect"])

        async with async_playwright() as p:
            ref = {"b": await p.chromium.launch(headless=False, args=ARGS), "p": p}
            for i in range(args.offset + 1, args.offset + count + 1):
                await one(ref, i, writer, fh)
                await asyncio.sleep(random.uniform(3, 6))
            try:
                await ref["b"].close()
            except Exception:
                pass

    print(f"batch done -> {path}", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)

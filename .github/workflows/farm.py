#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""oxaam batch: join via invite link, then register name/email/password/phone."""

import argparse
import asyncio
import csv
import json
import os
import random
import string
import sys
from datetime import datetime, timezone

from playwright.async_api import async_playwright

BASE = "https://www.oxaam.com"
LINK = "https://www.oxaam.com/invite/r/AXP8C"
OUT = os.environ.get("OUT_DIR", "out")
PROXY = os.environ.get("PROXY_URL", "").strip()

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

ARGS = ["--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage",
        "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"]

JOIN_JS = """
async () => {
  const f = document.getElementById('joinForm');
  const X = window.IVX;
  const p = await X.solve();
  const fd = new FormData();
  fd.append('t', IV.csrf); fd.append('a', 'join');
  fd.append('name', f.elements.namedItem('name').value);
  fd.append('r', f.elements.namedItem('r').value);
  fd.append('website', ''); fd.append('fp', X.fingerprint());
  fd.append('c', p ? p.c : ''); fd.append('n', p ? p.n : ''); fd.append('ts', '');
  const r = await fetch(IV.api, { method: 'POST', body: fd, credentials: 'same-origin' });
  return { status: r.status, body: await r.text() };
}
"""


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


async def wait_form(page, timeout=45000):
    """Wait for the join form, sitting out a Cloudflare interstitial if one appears."""
    deadline = asyncio.get_event_loop().time() + timeout / 1000
    while asyncio.get_event_loop().time() < deadline:
        try:
            if await page.locator("#name").count():
                return True
        except Exception:
            pass
        title = ""
        try:
            title = (await page.title()).lower()
        except Exception:
            pass
        if "just a moment" in title or "attention required" in title or "verifying" in title:
            await page.wait_for_timeout(2500)
            continue
        await page.wait_for_timeout(800)
    return False


async def register(page, acct):
    for pw in (acct["password"], "123456"):
        acct["password"] = pw
        try:
            await page.goto(f"{BASE}/register", wait_until="domcontentloaded", timeout=30000)
            if not await wait_form(page, 30000):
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


async def attempt(browser, acct, idx):
    w, h = random.choice(VIEWPORTS)
    stealth = (STEALTH.replace("%SEED%", str(random.randint(1, 10_000_000)))
               .replace("%CORES%", str(random.choice([4, 8, 16])))
               .replace("%MEMORY%", str(random.choice([4, 8, 16]))))
    kwargs = dict(locale=random.choice(LOCALES), timezone_id=random.choice(TZS),
                  viewport={"width": w, "height": h}, ignore_https_errors=True)
    if PROXY:
        kwargs["proxy"] = {"server": PROXY}
    ctx = await browser.new_context(**kwargs)
    try:
        await ctx.add_init_script(stealth)
        page = await ctx.new_page()
        page.set_default_timeout(30000)

        await page.goto(LINK, wait_until="domcontentloaded", timeout=35000)
        if not await wait_form(page):
            title = ""
            try:
                title = (await page.title())[:40]
            except Exception:
                pass
            try:
                await page.screenshot(path=os.path.join(OUT, f"blocked_{idx}.png"))
            except Exception:
                pass
            return "blocked", f"no form ({title})", "-"

        await page.wait_for_timeout(random.randint(400, 900))
        await page.fill("#name", acct["name"])

        for _ in range(3):
            res = await page.evaluate(JOIN_JS)
            try:
                data = json.loads(res["body"])
            except Exception:
                return "fail", f"bad-body-{res['status']}", "-"
            if data.get("counted"):
                return "counted", "joined", await register(page, acct)
            if data.get("have"):
                return "dup", "same-device", "-"
            if res["status"] == 429:
                return "cap", "429", "-"
            if res["status"] == 403:
                return "blocked", "403", "-"
            return "fail", (data.get("error") or "fail")[:40], "-"
        return "fail", "no-verdict", "-"
    except Exception as exc:
        return "error", str(exc)[:45], "-"
    finally:
        try:
            await ctx.close()
        except Exception:
            pass


async def one(browser, idx, writer, fh):
    acct = ident()
    status, note, reg = "error", "not-run", "-"

    for try_no in range(1, 4):
        status, note, reg = await attempt(browser, acct, idx)
        if status in ("counted", "cap"):
            break
        await asyncio.sleep(random.uniform(2, 5))

    counted = 1 if status == "counted" else 0
    print(f"[{idx}] {status} note={note} reg={reg} {acct['email']}", flush=True)
    writer.writerow([now(), idx, acct["name"], acct["email"], acct["password"],
                     acct["phone"], counted, note, reg])
    fh.flush()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    count = max(0, args.count)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"accounts_{args.offset:03d}_{args.offset + count:03d}.csv")

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time", "idx", "name", "email", "password", "phone", "counted", "note", "register"])

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                channel="chromium",
                headless=args.headless,
                args=ARGS,
            )
            for i in range(args.offset + 1, args.offset + count + 1):
                await one(browser, i, writer, fh)
                await asyncio.sleep(random.uniform(3, 6))
            await browser.close()

    print(f"batch done -> {path}", flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)

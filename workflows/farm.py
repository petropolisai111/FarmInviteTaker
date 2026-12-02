#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One batch of oxaam accounts: join via invite link, then register name/email/pass/phone."""

import argparse
import asyncio
import csv
import json
import os
import random
import shutil
import string
import sys
import tempfile
import time
from datetime import datetime

from playwright.async_api import async_playwright

BASE = "https://www.oxaam.com"
LINK = "https://www.oxaam.com/invite/r/AXP8C"
OUT = "out"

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
        "--no-first-run", "--no-default-browser-check"]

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


def ident():
    first, last = random.choice(FIRST), random.choice(LAST)
    local = "".join(random.choices(string.ascii_lowercase, k=random.randint(6, 10)))
    local += str(random.randint(10, 999))
    return {
        "name": f"{first} {last}",
        "email": f"{local}@{random.choice(DOMAINS)}",
        "phone": "".join(random.choices(string.digits, k=10)),
        "password": "123",
    }


async def register(page, acct):
    """Best-effort account creation; join already succeeded by this point."""
    try:
        await page.goto(f"{BASE}/register", wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(random.randint(600, 1200))
        await page.fill("#name", acct["name"])
        await page.fill("#email", acct["email"])
        await page.fill("#phone", acct["phone"])
        await page.fill("#password", acct["password"])
        await page.click('button[type="submit"]')
        await page.wait_for_load_state("domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1200)

        body = await page.content()
        if "error-chip" in body:
            if "password" in body.lower() and len(acct["password"]) < 6:
                acct["password"] = "123456"
                return await register(page, acct)
            return "rejected"
        if "/register" in page.url:
            return "form-stuck"
        return "ok"
    except Exception as exc:
        return f"err:{str(exc)[:30]}"


async def one(browser, idx, writer, fh):
    acct = ident()
    profile = tempfile.mkdtemp(prefix=f"oxaam_{idx}_")
    w, h = random.choice(VIEWPORTS)
    stealth = (STEALTH.replace("%SEED%", str(random.randint(1, 10_000_000)))
               .replace("%CORES%", str(random.choice([4, 8, 16])))
               .replace("%MEMORY%", str(random.choice([4, 8, 16]))))
    ctx = None
    try:
        ctx = await browser.new_context(
            locale=random.choice(LOCALES), timezone_id=random.choice(TZS),
            viewport={"width": w, "height": h}, ignore_https_errors=True)
        await ctx.add_init_script(stealth)
        page = await ctx.new_page()
        page.set_default_timeout(30000)

        await page.goto(BASE + "/", wait_until="domcontentloaded")
        await page.wait_for_timeout(random.randint(900, 1600))
        await page.goto(LINK, wait_until="domcontentloaded")
        await page.wait_for_timeout(random.randint(500, 1100))
        await page.fill("#name", acct["name"])

        counted = 0
        note = ""
        for attempt in range(1, 4):
            res = await page.evaluate(JOIN_JS)
            try:
                data = json.loads(res["body"])
            except Exception:
                note = f"bad-body-{res['status']}"
                continue
            if res["status"] == 429:
                note = "429"
                await page.wait_for_timeout(8000)
                continue
            if data.get("counted"):
                counted = 1
                note = "joined"
                break
            if data.get("have"):
                note = "dup"
                break
            note = (data.get("error") or "fail")[:40]
            if res["status"] in (403, 500):
                await page.wait_for_timeout(4000)
                continue
            break

        reg = "-"
        if counted:
            reg = await register(page, acct)

        print(f"[{idx}] join={counted} note={note} reg={reg} {acct['email']}")
        writer.writerow([datetime.utcnow().isoformat(timespec="seconds"), idx, acct["name"],
                         acct["email"], acct["password"], acct["phone"], counted, note, reg])
        fh.flush()

    except Exception as exc:
        print(f"[{idx}] ERROR {str(exc)[:90]}")
        writer.writerow([datetime.utcnow().isoformat(timespec="seconds"), idx, acct["name"],
                         acct["email"], acct["password"], acct["phone"], 0, f"error:{str(exc)[:40]}", "-"])
        fh.flush()
    finally:
        if ctx:
            try:
                await ctx.close()
            except Exception:
                pass
        shutil.rmtree(profile, ignore_errors=True)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--count", type=int, default=5)
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"accounts_{args.offset:03d}_{args.offset + args.count:03d}.csv")

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["time", "idx", "name", "email", "password", "phone", "counted", "note", "register"])

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                channel="chromium",          # full build, new headless = far less detectable
                headless=True,
                args=ARGS,
            )
            for i in range(args.offset + 1, args.offset + args.count + 1):
                await one(browser, i, writer, fh)
                await asyncio.sleep(random.uniform(3, 6))
            await browser.close()

    print(f"batch done -> {path}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
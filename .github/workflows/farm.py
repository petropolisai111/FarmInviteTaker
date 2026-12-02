#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""oxaam: open link, dump page, join, register. Probe mode dumps without joining."""

import argparse
import asyncio
import json
import os
import random
import string
import sys
from datetime import datetime, timezone

from playwright.async_api import async_playwright

BASE = "https://www.oxaam.com"
LINK = "https://www.oxaam.com/invite/r/AXP8C"
OUT = "out"

FIRST = ["James", "Michael", "Robert", "David", "Chris", "Daniel", "Mark", "Mary", "Jennifer", "Sarah",
         "Karen", "Lisa", "Ashley", "Emily", "Tyler", "Brandon", "Jacob", "Megan", "Amanda", "Rachel"]
LAST = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis", "Wilson", "Taylor",
        "Moore", "Jackson", "Martin", "Lee", "Perez", "Thompson", "White", "Harris", "Clark", "Walker"]
DOMAINS = ["gmail.com", "outlook.com", "yahoo.com", "hotmail.com"]

ARGS = ["--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ident():
    local = "".join(random.choices(string.ascii_lowercase, k=8))
    return {
        "name": f"{random.choice(FIRST)} {random.choice(LAST)}",
        "email": f"{local}{random.randint(100, 999)}@{random.choice(DOMAINS)}",
        "phone": "".join(random.choices(string.digits, k=10)),
        "password": "123",
    }


async def overview(page, idx, tag):
    """Print and save everything about the current page."""
    info = {"url": page.url, "title": "", "inputs": [], "buttons": [], "forms": [], "frames": [],
            "IV": False, "IVX": False, "body_len": 0}

    try:
        info["title"] = await page.title()
    except Exception:
        pass
    for sel, key in (("input", "inputs"), ("button", "buttons"), ("form", "forms"), ("iframe", "frames")):
        try:
            info[key] = await page.eval_on_selector_all(
                sel,
                """els => els.map(e => ({
                    tag: e.tagName, id: e.id, name: e.name || '', type: e.type || '',
                    ph: e.placeholder || '', text: (e.innerText || '').slice(0, 40),
                    visible: !!(e.offsetWidth || e.offsetHeight)
                }))""")
        except Exception:
            pass
    try:
        info["IV"] = await page.evaluate("typeof window.IV !== 'undefined'")
        info["IVX"] = await page.evaluate("typeof window.IVX !== 'undefined'")
    except Exception:
        pass
    try:
        info["body_len"] = len(await page.content())
    except Exception:
        pass

    lines = [f"--- {tag} #{idx} ---", f"url   = {info['url']}", f"title = {info['title']}",
             f"IV    = {info['IV']}   IVX = {info['IVX']}   body = {info['body_len']} bytes"]
    for key in ("inputs", "buttons", "forms", "frames"):
        lines.append(f"{key} = {json.dumps(info[key], ensure_ascii=False)[:900]}")
    text = "\n".join(lines)
    print(text, flush=True)

    with open(os.path.join(OUT, f"report_{idx:03d}.txt"), "a", encoding="utf-8") as fh:
        fh.write(text + "\n\n")
    try:
        await page.screenshot(path=os.path.join(OUT, f"page_{idx:03d}_{tag}.png"), full_page=True)
        with open(os.path.join(OUT, f"page_{idx:03d}_{tag}.html"), "w", encoding="utf-8") as fh:
            fh.write(await page.content())
    except Exception:
        pass
    return info


async def find_name(page, seconds=20):
    """Poll for the name field, short timeout."""
    for _ in range(seconds):
        try:
            loc = page.locator("#name, input[name='name']").first
            if await loc.count():
                return loc
        except Exception:
            pass
        await page.wait_for_timeout(1000)
    return None


async def register(page, acct):
    try:
        await page.goto(f"{BASE}/register", wait_until="domcontentloaded", timeout=30000)
        if not await find_name(page, 20):
            return "no-form"
        await page.fill("#name", acct["name"])
        await page.fill("#email", acct["email"])
        await page.fill("#phone", acct["phone"])
        await page.fill("#password", acct["password"])
        await page.click("button[type=submit]")
        await page.wait_for_load_state("domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1000)
        if "/register" not in page.url:
            return "ok"
        body = await page.content()
        return "rejected" if "error-chip" in body else "stuck"
    except Exception as exc:
        return f"err:{str(exc)[:30]}"


async def one(browser, idx, writer, fh, probe=False):
    acct = ident()
    ctx = await browser.new_context(
        locale="en-US", timezone_id="America/New_York",
        viewport={"width": 1440, "height": 900}, ignore_https_errors=True)
    status, note, redirect = "error", "", ""

    try:
        page = await ctx.new_page()
        page.set_default_timeout(15000)

        resp = await page.goto(LINK, wait_until="domcontentloaded", timeout=35000)
        await page.wait_for_timeout(2500)
        await overview(page, idx, f"load{resp.status if resp else 0}")

        loc = await find_name(page)
        if loc is None:
            await overview(page, idx, "afterwait")
            status = "blocked"
            note = "no name field"
        elif probe:
            status = "probe"
            note = "form found"
        else:
            captured = {}

            async def on_api(route):
                if route.request.method != "POST":
                    return await route.continue_()
                try:
                    r = await route.fetch()
                    captured["status"] = r.status
                    captured["body"] = await r.text()
                    await route.fulfill(response=r, body=captured["body"])
                except Exception:
                    await route.continue_()

            await page.route("**/invite/api.php", on_api)
            await page.fill("#name", acct["name"])
            await page.click("#joinBtn")

            for _ in range(40):
                if captured.get("body") or "me.php" in page.url:
                    break
                await page.wait_for_timeout(500)

            data = {}
            try:
                data = json.loads(captured.get("body", "{}"))
            except Exception:
                pass
            print(f"[{idx}] api status={captured.get('status')} body={captured.get('body', '')[:160]}", flush=True)

            if data.get("counted"):
                try:
                    await page.wait_for_url("**/me.php**", timeout=15000)
                except Exception:
                    pass
                await page.wait_for_timeout(1000)
                redirect = page.url
                await page.screenshot(path=os.path.join(OUT, f"redirect_{idx:03d}.png"))
                status = "counted"
                note = "joined"
                reg = await register(page, acct)
                note = f"joined reg={reg}"
            elif data.get("have"):
                status, note = "dup", "same device"
            elif captured.get("status") == 429:
                status, note = "cap", "429"
            else:
                status = "fail"
                note = (data.get("error") or f"api {captured.get('status')}")[:40]

    except Exception as exc:
        status, note = "error", str(exc)[:50]
        try:
            await overview(page, idx, "exception")
        except Exception:
            pass
    finally:
        await ctx.close()

    print(f"[{idx}] {status} {note} {acct['email']}", flush=True)
    writer.writerow([now(), idx, acct["name"], acct["email"], acct["password"],
                     acct["phone"], 1 if status == "counted" else 0, note, redirect])
    fh.flush()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"accounts_{args.offset:03d}.csv")

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv_writer(fh)
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=False, args=ARGS)
            for i in range(args.offset + 1, args.offset + max(1, args.count) + 1):
                await one(browser, i, writer, fh, args.probe)
                await asyncio.sleep(2)
            await browser.close()

    print("done", flush=True)


def csv_writer(fh):
    import csv
    w = csv.writer(fh)
    w.writerow(["time", "idx", "name", "email", "password", "phone", "counted", "note", "redirect"])
    return w


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)

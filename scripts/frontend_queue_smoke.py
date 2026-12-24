#!/usr/bin/env python3
"""Live two-browser smoke test for the turn queue ("多人轮流用").

Requires a running cascade-stream profile gateway (no authentication) and
Playwright Chromium or CHROME_BIN.  Uses a fake microphone; no speech is
needed.  It checks:

- A starts and becomes active;
- B starts while A is active, sees ``queued`` with position 1 and can cancel;
- B queues again, A stops, B is promoted automatically and becomes active;
- both users can stop cleanly; no browser console/page errors.

Run:
  CHROME_BIN=/opt/google/chrome/chrome .venv/bin/python scripts/frontend_queue_smoke.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys

DEFAULT_URL = "http://127.0.0.1:8765/"


def _check(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def _open_queue_page(context, url: str, name: str, errors: list[str]):
    page = context.new_page()
    page.on("pageerror", lambda exc: errors.append(f"{name} pageerror: {exc}"))
    page.on(
        "console",
        lambda msg: errors.append(f"{name} console error: {msg.text}")
        if msg.type == "error"
        else None,
    )
    page.goto(url, wait_until="networkidle")
    page.wait_for_function(
        "() => !document.getElementById('startBtn').disabled", timeout=20_000
    )
    return page


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.environ.get("SIMUL_URL", DEFAULT_URL))
    parser.add_argument("--chrome", default=os.environ.get("CHROME_BIN", ""))
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"Playwright is required: {exc}", file=sys.stderr)
        return 2

    errors: list[str] = []
    result: dict[str, object] = {}
    launch_args = [
        "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream",
        "--autoplay-policy=no-user-gesture-required",
        "--disable-dev-shm-usage",
    ]
    with sync_playwright() as playwright:
        kwargs: dict[str, object] = {"headless": True, "args": launch_args}
        if args.chrome:
            kwargs["executable_path"] = args.chrome
        browser = playwright.chromium.launch(**kwargs)
        context = browser.new_context(viewport={"width": 1440, "height": 950})
        context.grant_permissions(["microphone"])
        a = _open_queue_page(context, args.url, "A", errors)
        b = _open_queue_page(context, args.url, "B", errors)

        a.click("#startBtn")
        a.wait_for_function("() => state.phase === 'active'", timeout=25_000)

        # B queues while A is active.
        b.click("#startBtn")
        b.wait_for_function(
            "() => state.phase === 'starting' && state.queuePosition !== null",
            timeout=10_000,
        )
        queued = b.evaluate(
            """() => ({
              phase: state.phase,
              queue: state.queuePosition,
              text: document.getElementById('startBtnText').textContent,
              disabled: document.getElementById('startBtn').disabled,
              stage: document.getElementById('stageStatus').textContent,
              mic: document.getElementById('micState').textContent,
            })"""
        )
        result["queued"] = queued
        _check(queued["phase"] == "starting", f"B phase={queued['phase']}", errors)
        _check(queued["queue"] == 1, f"B queue={queued['queue']}", errors)
        _check(queued["text"] == "取消排队", f"B button={queued['text']}", errors)
        _check(queued["disabled"] is False, "B cancel button disabled", errors)
        _check("排队" in queued["stage"], f"B stage={queued['stage']}", errors)
        _check(queued["mic"] == "排队中", f"B mic={queued['mic']}", errors)

        # B cancels while queued: returns to idle and leaves the queue.
        b.click("#startBtn")
        b.wait_for_function("() => state.phase === 'idle'", timeout=10_000)
        cancelled = b.evaluate(
            """() => ({phase: state.phase, queue: state.queuePosition,
                       text: document.getElementById('startBtnText').textContent})"""
        )
        result["cancelled"] = cancelled
        _check(cancelled["phase"] == "idle", f"cancel phase={cancelled['phase']}", errors)
        _check(cancelled["queue"] is None, f"cancel queue={cancelled['queue']}", errors)
        _check(cancelled["text"] == "开始同传", f"cancel button={cancelled['text']}", errors)

        # B queues again; A stops; B is promoted and becomes active.
        b.click("#startBtn")
        b.wait_for_function(
            "() => state.phase === 'starting' && state.queuePosition !== null",
            timeout=10_000,
        )
        a.click("#startBtn")
        a.wait_for_function("() => state.phase === 'idle'", timeout=20_000)
        b.wait_for_function("() => state.phase === 'active'", timeout=35_000)
        promoted = b.evaluate(
            """() => ({phase: state.phase, queue: state.queuePosition,
                       text: document.getElementById('startBtnText').textContent,
                       mic: document.getElementById('micState').textContent})"""
        )
        result["promoted"] = promoted
        _check(promoted["phase"] == "active", f"promoted phase={promoted['phase']}", errors)
        _check(promoted["queue"] is None, f"promoted queue={promoted['queue']}", errors)
        _check(promoted["text"] == "停止同传", f"promoted button={promoted['text']}", errors)
        _check(promoted["mic"] == "正在采集", f"promoted mic={promoted['mic']}", errors)

        b.click("#startBtn")
        b.wait_for_function("() => state.phase === 'idle'", timeout=20_000)
        browser.close()

    result["errors"] = errors
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        print("FRONTEND_QUEUE_SMOKE_FAILED: " + "; ".join(errors), file=sys.stderr)
        return 1
    print("FRONTEND_QUEUE_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

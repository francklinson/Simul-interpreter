#!/usr/bin/env python3
"""Live browser smoke test for the multi-GPU portal UI.

Requires a running multi-GPU portal (``scripts/use_multi_gpu_stack.sh``) and
Playwright Chromium or ``CHROME_BIN``.  No speech is needed.  It checks:

- all five modes are enabled in one page (no per-profile reload);
- selecting a cold mode prewarms it without reloading the page;
- starting a cold mode shows the loading state and "取消启动" (cancel) works;
- starting the stream mode reaches active and stops cleanly;
- the management panel shows 4 bundles/GPU budget/TTL/events and manual unload works;
- no browser console/page errors and no stuck queue.

Run:
  CHROME_BIN=/opt/google/chrome/chrome .venv/bin/python scripts/frontend_portal_smoke.py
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
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.on(
            "console",
            lambda msg: errors.append(f"console error: {msg.text}")
            if msg.type == "error"
            else None,
        )
        navigations = {"count": 0}
        page.on("framenavigated", lambda frame: navigations.__setitem__("count", navigations["count"] + 1))
        page.goto(args.url, wait_until="networkidle")
        page.wait_for_function(
            "() => !document.getElementById('startBtn').disabled", timeout=25_000
        )
        options = page.evaluate(
            "() => Array.from(document.getElementById('modeSelect').options).map(o => ({value:o.value, disabled:o.disabled}))"
        )
        result["modes"] = options
        _check(
            all(not item["disabled"] for item in options) and len(options) == 5,
            f"mode options not all enabled: {options}",
            errors,
        )
        start_nav = navigations["count"]

        # Mode guide explains each backend with a pipeline diagram.
        summary = page.evaluate("() => document.getElementById('modeSummary').textContent")
        _check(bool(summary and "级联" in summary), f"mode summary missing: {summary!r}", errors)
        page.click("#modeGuideBtn")
        page.wait_for_selector("#modeGuidePanel:not([hidden])", timeout=5_000)
        guide = page.evaluate(
            """() => ({
                cards: document.querySelectorAll('.mode-guide-card').length,
                flowSteps: document.querySelectorAll('.mode-step').length,
                current: document.querySelectorAll('.mode-guide-card.is-current').length,
                text: document.getElementById('modeGuideBody').innerText,
            })"""
        )
        result["modeGuide"] = {
            "cards": guide["cards"],
            "flowSteps": guide["flowSteps"],
            "current": guide["current"],
        }
        _check(guide["cards"] == 5, f"mode guide cards={guide['cards']}", errors)
        _check(guide["flowSteps"] >= 20, f"mode guide flow steps={guide['flowSteps']}", errors)
        _check(guide["current"] == 1, f"mode guide current={guide['current']}", errors)
        _check("Qwen3-ASR" in guide["text"], "mode guide lacks ASR backend", errors)
        _check("SeamlessStreaming" in guide["text"], "mode guide lacks Seamless backend", errors)
        _check("CosyVoice3" in guide["text"], "mode guide lacks CosyVoice backend", errors)
        page.click("#modeGuideClose")
        page.wait_for_function("() => document.getElementById('modeGuidePanel').hidden", timeout=5_000)

        # Select a cold mode: prewarm must not reload the page.
        page.select_option("#modeSelect", "simul")
        page.wait_for_function("() => state.mode === 'simul'", timeout=10_000)
        page.wait_for_timeout(500)
        _check(
            navigations["count"] == start_nav,
            f"mode switch reloaded page ({navigations['count']} vs {start_nav})",
            errors,
        )

        # Start while cold: loading state must be cancellable.
        page.click("#startBtn")
        try:
            page.wait_for_function(
                "() => state.phase === 'starting' && state.loading === true",
                timeout=8_000,
            )
            loading = page.evaluate(
                """() => ({
                    phase: state.phase, loading: state.loading,
                    text: document.getElementById('startBtnText').textContent,
                    disabled: document.getElementById('startBtn').disabled,
                    stage: document.getElementById('stageStatus').textContent,
                })"""
            )
            result["loading"] = loading
            _check(loading["text"] == "取消启动", f"loading button={loading['text']}", errors)
            _check(loading["disabled"] is False, "loading cancel disabled", errors)
            _check("加载" in loading["stage"], f"loading stage={loading['stage']}", errors)
            page.click("#startBtn")
            page.wait_for_function("() => state.phase === 'idle'", timeout=20_000)
            cancelled = page.evaluate(
                "() => ({phase: state.phase, loading: state.loading, queue: state.queuePosition})"
            )
            result["cancelled"] = cancelled
            _check(cancelled["phase"] == "idle", f"cancel phase={cancelled['phase']}", errors)
            _check(cancelled["queue"] is None, f"cancel queue={cancelled['queue']}", errors)
        except Exception as exc:  # noqa: BLE001
            # A warm bundle may become ready before we click; record and
            # continue so the stream path can still be verified.
            result["loading_note"] = f"cold-loading window missed: {exc}"
            page.wait_for_function(
                "() => state.phase === 'idle' || state.phase === 'active'", timeout=60_000
            )
            if page.evaluate("() => state.phase === 'active'"):
                page.click("#startBtn")
                page.wait_for_function("() => state.phase === 'idle'", timeout=60_000)

        # Switch to stream and start/stop a real session.
        page.select_option("#modeSelect", "cascade-stream")
        page.wait_for_function("() => state.mode === 'cascade-stream'", timeout=10_000)
        page.click("#startBtn")
        page.wait_for_function("() => state.phase === 'active'", timeout=90_000)
        active = page.evaluate(
            """() => ({phase: state.phase, text: document.getElementById('startBtnText').textContent,
                       mode: state.mode, loading: state.loading})"""
        )
        result["active"] = active
        _check(active["phase"] == "active", f"active phase={active['phase']}", errors)
        _check(active["text"] == "停止同传", f"active button={active['text']}", errors)
        page.click("#startBtn")
        page.wait_for_function("() => state.phase === 'idle'", timeout=30_000)

        # Management panel: bundles, TTL/queue metadata, events, manual unload.
        page.wait_for_function(
            "() => !document.getElementById('gpuPanelBtn').hidden", timeout=10_000
        )
        page.click("#gpuPanelBtn")
        page.wait_for_selector("#gpuPanel:not([hidden])", timeout=10_000)
        page.wait_for_function(
            "() => state.gpuStatus && Object.keys(state.gpuStatus.bundles || {}).length === 4",
            timeout=15_000,
        )
        panel = page.evaluate(
            """() => ({
                cards: document.querySelectorAll('.gpu-card').length,
                events: document.querySelectorAll('.gpu-event').length,
                user: state.gpuStatus.user,
                quota: state.gpuStatus.quota,
                gpus: state.gpuStatus.gpus,
                stream: state.gpuStatus.bundles.stream.state,
                text: document.getElementById('gpuBundles').innerText,
            })"""
        )
        result["gpuPanel"] = panel
        _check(panel["cards"] == 4, f"management cards={panel['cards']}", errors)
        _check("GPU" in panel["text"], "management panel lacks GPU info", errors)
        _check("TTL" in panel["text"], "management panel lacks TTL info", errors)
        _check(len(panel["gpus"]["allowed"]) >= 1, "management panel lacks allowed GPUs", errors)
        _check(panel["stream"] == "ready", f"stream state before manual unload={panel['stream']}", errors)
        page.click('button[data-action="unload"][data-bundle="stream"]')
        page.wait_for_function(
            "() => state.gpuStatus && state.gpuStatus.bundles.stream.state === 'stopped'",
            timeout=25_000,
        )
        unloaded = page.evaluate(
            """() => ({state: state.gpuStatus.bundles.stream.state,
                        reason: state.gpuStatus.bundles.stream.last_stop_reason,
                        stats: state.gpuStatus.stats})"""
        )
        result["unloaded"] = unloaded
        _check(unloaded["state"] == "stopped", f"manual unload state={unloaded['state']}", errors)
        _check(unloaded["reason"] == "manual", f"manual unload reason={unloaded['reason']}", errors)
        _check(
            (unloaded["stats"] or {}).get("manual_unloads", 0) >= 1,
            "manual unload not counted in stats",
            errors,
        )
        page.click("#gpuPanelClose")
        page.wait_for_function("() => document.getElementById('gpuPanel').hidden", timeout=5_000)

        result["navigations"] = navigations["count"]
        _check(
            navigations["count"] == start_nav,
            f"page navigated during modes: {navigations['count']} vs {start_nav}",
            errors,
        )
        browser.close()

    result["errors"] = errors
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        print("FRONTEND_PORTAL_SMOKE_FAILED: " + "; ".join(errors), file=sys.stderr)
        return 1
    print("FRONTEND_PORTAL_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

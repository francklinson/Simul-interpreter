#!/usr/bin/env python3
"""Headless browser smoke test for the native frontend.

Serves ``app/static`` plus a recorded ``/api/config`` fixture, so it does not
need models or the real gateway.  It exercises the UI boot path plus the
browser-side audio logic that is hard to cover with unit tests:

- stream mode selected and ready;
- ``prepareStreamPlayer`` / ``suspendStreamPlayer`` then PCM resumes the hidden
  ``<audio>`` element and AudioContext (P1-2 regression);
- one odd-length PCM chunk is carried into the next chunk (P1-8 regression).

Usage:
  .venv/bin/python scripts/frontend_smoke.py
  CHROME_BIN=/opt/google/chrome/chrome .venv/bin/python scripts/frontend_smoke.py

With Playwright's bundled Chromium (CI), run ``playwright install chromium``
first and omit ``CHROME_BIN``.
"""

from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import os
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "app" / "static"
DEFAULT_CONFIG = ROOT / "scripts" / "fixtures" / "frontend_config.json"


class _Handler(http.server.BaseHTTPRequestHandler):
    config_bytes = b"{}"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path in {"/", "/index.html"}:
            self._send(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/api/config":
            self._send(200, self.config_bytes, "application/json")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path.startswith("/static/"):
            relative = path[len("/static/") :]
            target = (STATIC_DIR / relative).resolve()
            try:
                target.relative_to(STATIC_DIR.resolve())
            except ValueError:
                self._send(403, b"forbidden", "text/plain")
                return
            if not target.is_file():
                self._send(404, b"not found", "text/plain")
                return
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self._send(200, target.read_bytes(), content_type)
            return
        self._send(404, b"not found", "text/plain")


def _start_stub_server(config_path: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    _Handler.config_bytes = config_path.read_bytes()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def _check(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--chrome", default=os.environ.get("CHROME_BIN", ""))
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"Playwright is required: {exc}", file=sys.stderr)
        return 2

    server, base_url = _start_stub_server(Path(args.config))
    console_errors: list[str] = []
    page_errors: list[str] = []
    errors: list[str] = []
    result: dict[str, object] = {}
    try:
        with sync_playwright() as playwright:
            launch_kwargs: dict[str, object] = {
                "headless": True,
                "args": [
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-dev-shm-usage",
                ],
            }
            if args.chrome:
                launch_kwargs["executable_path"] = args.chrome
            browser = playwright.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.goto(base_url, wait_until="networkidle")
            page.wait_for_function(
                "() => !document.getElementById('startBtn').disabled", timeout=15_000
            )

            ui = page.evaluate(
                """() => ({
                  mode: state.mode,
                  modeSelect: document.getElementById('modeSelect').value,
                  modeReady: modeReady(),
                  startDisabled: document.getElementById('startBtn').disabled,
                  ttsChecked: document.getElementById('ttsToggle').checked,
                  ttsDisabled: document.getElementById('ttsToggle').disabled,
                  previewDisplay: getComputedStyle(document.getElementById('previewBtn')).display,
                  voiceDisplay: getComputedStyle(document.getElementById('voiceSelect').closest('.field')).display,
                  note: document.getElementById('e2eNote').textContent.trim(),
                  mtNote: document.getElementById('mtNote').textContent.trim(),
                })"""
            )
            result["ui"] = ui
            _check(ui["mode"] == "cascade-stream", f"mode={ui['mode']}", errors)
            _check(ui["modeSelect"] == "cascade-stream", "mode selector mismatch", errors)
            _check(ui["modeReady"] is True, "modeReady is false", errors)
            _check(ui["startDisabled"] is False, "start button disabled", errors)
            _check(ui["ttsChecked"] is True and ui["ttsDisabled"] is True, "stream TTS toggle", errors)
            _check(ui["previewDisplay"] == "none", "preview should be hidden", errors)
            _check(ui["voiceDisplay"] == "flex", "voice selector should be visible", errors)
            _check("Confucius4-R2T2" in ui["note"], "stream note missing", errors)

            pcm = page.evaluate(
                """async () => {
                  const sp = await prepareStreamPlayer();
                  await suspendStreamPlayer();
                  const before = {paused: sp.el.paused, ctx: sp.ctx.state};
                  state.mode = 'cosyvoice';
                  state.ttsMode = 'cosyvoice';
                  state.pcmStream = true;
                  const pcm = new Int16Array(12000);
                  for (let i = 0; i < pcm.length; i += 1) {
                    pcm[i] = Math.round(Math.sin(i / 10) * 8000);
                  }
                  const b64 = btoa(String.fromCharCode(...new Uint8Array(pcm.buffer)));
                  scheduleStreamChunk({id: 901, data: b64, sample_rate: 24000});
                  const scheduledImmediately = sp.schedule.length;
                  await new Promise((resolve) => setTimeout(resolve, 400));
                  return {
                    before,
                    pcmMode: pcmStreamMode(),
                    scheduledImmediately,
                    after: {paused: sp.el.paused, ctx: sp.ctx.state, scheduled: sp.schedule.length},
                  };
                }"""
            )
            result["pcm"] = pcm
            _check(pcm["before"]["paused"] is True, "precondition: audio should start paused", errors)
            _check(pcm["pcmMode"] is True, "pcmStreamMode should be true for cosyvoice", errors)
            _check(pcm["after"]["paused"] is False, "audio element stayed paused after PCM", errors)
            _check(pcm["after"]["ctx"] == "running", f"AudioContext={pcm['after']['ctx']}", errors)
            _check(pcm["scheduledImmediately"] >= 1, "no PCM scheduled", errors)
            _check(pcm["after"]["scheduled"] >= 1, "PCM schedule expired unexpectedly", errors)

            carry = page.evaluate(
                """() => {
                  state.streamCarry.clear();
                  const sp = state.streamPlayer;
                  const before = sp.schedule.length;
                  scheduleStreamChunk({id: 902, data: btoa(String.fromCharCode(1, 2, 3)), sample_rate: 24000});
                  const firstCarry = state.streamCarry.get(902)?.length || 0;
                  scheduleStreamChunk({id: 902, data: btoa(String.fromCharCode(4)), sample_rate: 24000});
                  const secondCarry = state.streamCarry.get(902)?.length || 0;
                  return {firstCarry, secondCarry, added: sp.schedule.length - before};
                }"""
            )
            result["carry"] = carry
            _check(carry["firstCarry"] == 1, f"firstCarry={carry['firstCarry']}", errors)
            _check(carry["secondCarry"] == 0, f"secondCarry={carry['secondCarry']}", errors)
            _check(carry["added"] == 2, f"added={carry['added']}", errors)
            browser.close()
    except Exception as exc:  # noqa: BLE001
        print(f"frontend smoke failed to run: {exc}", file=sys.stderr)
        return 2
    finally:
        server.shutdown()
        server.server_close()

    result["console_errors"] = console_errors
    result["page_errors"] = page_errors
    _check(not page_errors, f"page errors: {page_errors}", errors)
    _check(not console_errors, f"console errors: {console_errors}", errors)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        print("FRONTEND_SMOKE_FAILED: " + "; ".join(errors), file=sys.stderr)
        return 1
    print("FRONTEND_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

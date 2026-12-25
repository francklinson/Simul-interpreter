#!/usr/bin/env bash
set -euo pipefail

systemctl --user disable --now simul-interpreter-portal.service || true

systemctl --user disable --now simul-interpreter.service || true
systemctl --user disable --now simul-interpreter-seamless.service || true
systemctl --user disable --now simul-interpreter-mt.service || true
systemctl --user disable --now simul-interpreter-audiocpp.service || true
systemctl --user disable --now simul-interpreter-simul-gateway.service || true
systemctl --user disable --now simul-interpreter-simul.service || true
systemctl --user disable --now simul-interpreter-cosyvoice-gateway.service || true
systemctl --user disable --now simul-interpreter-cosyvoice.service || true
systemctl --user disable --now simul-interpreter-stream-gateway.service || true
systemctl --user disable --now simul-interpreter-stream-asr.service || true

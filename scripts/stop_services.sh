#!/usr/bin/env bash
set -euo pipefail

systemctl --user disable --now simul-interpreter.service || true
systemctl --user disable --now simul-interpreter-mt.service || true
systemctl --user disable --now simul-interpreter-audiocpp.service || true

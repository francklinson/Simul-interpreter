# Shared helper for profile scripts: load the same env file as the gateway
# units and build a curl auth header when SIMUL_ACCESS_TOKEN is configured.
ENV_FILE="${SIMUL_ENV_FILE:-$HOME/.config/simul-interpreter.env}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi
CURL_AUTH=()
if [[ -n "${SIMUL_ACCESS_TOKEN:-}" ]]; then
  CURL_AUTH=(-H "Authorization: Bearer ${SIMUL_ACCESS_TOKEN}")
fi

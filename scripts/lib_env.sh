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
CURL_AUTH_CONFIG=""
if [[ -n "${SIMUL_ACCESS_TOKEN:-}" ]]; then
  # Pass the token via a temporary curl config (mode 600) instead of argv.
  umask 077
  CURL_AUTH_CONFIG="$(mktemp "${TMPDIR:-/tmp}/simul-curl-auth.XXXXXX")"
  chmod 600 "$CURL_AUTH_CONFIG"
  printf 'header = "Authorization: Bearer %s"\n' "$SIMUL_ACCESS_TOKEN" > "$CURL_AUTH_CONFIG"
  CURL_AUTH=(-K "$CURL_AUTH_CONFIG")
  trap 'rm -f "${CURL_AUTH_CONFIG:-}"' EXIT
fi

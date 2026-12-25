#!/usr/bin/env bash
# Publish this repository to GitHub over SSH.
#
# The repository already has a clean main branch; this script only creates the
# remote repository (optional; needs a PAT) and pushes.  It never prints or
# stores the token in git config/history.
#
# Usage:
#   scripts/publish_github.sh --repo francklinson/simul-interpreter
#   scripts/publish_github.sh --repo francklinson/simul-interpreter --private
#   scripts/publish_github.sh --dry-run
#
# Token (optional, only needed to CREATE a repository through the API):
#   GITHUB_TOKEN=...  or  file ~/.config/simul-github-token (chmod 600)
# Without a token, create an empty repo on GitHub first; the script will then
# add the SSH remote and push.
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT"

REPO="${GITHUB_REPO:-francklinson/simul-interpreter}"
PRIVATE=0
DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO="${2:?--repo needs owner/name}"; shift 2 ;;
    --private) PRIVATE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ ! "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  echo "invalid --repo (expected owner/name): $REPO" >&2
  exit 2
fi
OWNER="${REPO%%/*}"; NAME="${REPO##*/}"
TOKEN="${GITHUB_TOKEN:-}"
TOKEN_FILE="${GITHUB_TOKEN_FILE:-$HOME/.config/simul-github-token}"
if [[ -z "$TOKEN" && -f "$TOKEN_FILE" ]]; then
  TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
fi

run() {
  if [[ "$DRY_RUN" == "1" ]]; then
    printf '  [dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

echo "Repository: $REPO"
echo "Branch:     $(git branch --show-current)"
if [[ -n "$(git status --porcelain)" ]]; then
  echo "WARNING: working tree has uncommitted changes; commit them before publishing." >&2
fi

# 1) Check whether the GitHub repo already exists (public API; no auth needed).
exists=""
if command -v curl >/dev/null 2>&1; then
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 \
    -H 'Accept: application/vnd.github+json' \
    "https://api.github.com/repos/$REPO" || true)"
  [[ "$code" == "200" ]] && exists=1 || exists=0
fi

if [[ "$exists" != "1" ]]; then
  if [[ -z "$TOKEN" && "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run] repository $REPO does not exist; a token or an empty repo created on GitHub is required."
  elif [[ -z "$TOKEN" ]]; then
    cat >&2 <<MSG
ERROR: GitHub repository $REPO does not exist (or is not reachable) and no token is available.
Create an empty repository at https://github.com/new (do not initialise it), then re-run:
  scripts/publish_github.sh --repo $REPO
Or provide a PAT with 'repo' scope:
  mkdir -p ~/.config && printf '%s' '<PAT>' > ~/.config/simul-github-token && chmod 600 ~/.config/simul-github-token
MSG
    exit 1
  fi
  echo "Creating repository $REPO via GitHub API..."
  visibility="public"
  [[ "$PRIVATE" == "1" ]] && visibility="private"
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "  [dry-run] POST https://api.github.com/user/repos (name=$NAME visibility=$visibility)"
  else
    payload="$(printf '{"name":"%s","private":%s,"description":"Local simultaneous interpretation: five modes, latency engineering and multi-GPU elastic scheduling"}' \
      "$NAME" "$([[ "$PRIVATE" == "1" ]] && echo true || echo false)")"
    response="$(mktemp)"
    trap 'rm -f "$response"' EXIT
    http="$(curl -sS -o "$response" -w '%{http_code}' --max-time 30 \
      -X POST -H 'Accept: application/vnd.github+json' \
      -H "Authorization: Bearer $TOKEN" \
      -H 'Content-Type: application/json' \
      -d "$payload" "https://api.github.com/user/repos" || true)"
    if [[ "$http" != "201" ]]; then
      echo "ERROR: GitHub API returned HTTP $http; check token scope/repo name." >&2
      # Avoid dumping the token; the response body has no token.
      .venv/bin/python - "$response" <<'PY' 2>/dev/null || true
import json,sys
try:
    d=json.load(open(sys.argv[1]))
    print(d.get("message") or d.get("errors") or "")
except Exception:
    pass
PY
      exit 1
    fi
    rm -f "$response"
    trap - EXIT
  fi
fi

# 2) Add/refresh the SSH remote.
existing_remote="$(git remote get-url origin 2>/dev/null || true)"
wanted="git@github.com:$REPO.git"
if [[ -z "$existing_remote" ]]; then
  run git remote add origin "$wanted"
elif [[ "$existing_remote" != "$wanted" && "$existing_remote" != "https://github.com/$REPO.git" ]]; then
  echo "ERROR: existing origin is $existing_remote (expected $wanted); refusing to overwrite." >&2
  exit 1
fi

# 3) Push main (or current branch) and verify.
branch="$(git branch --show-current)"
if [[ -z "$branch" ]]; then
  echo "ERROR: detached HEAD; checkout main first." >&2
  exit 1
fi
run git push -u origin "$branch"
if [[ "$DRY_RUN" != "1" ]]; then
  echo "Verifying remote ref..."
  git ls-remote "git@github.com:$REPO.git" "refs/heads/$branch"
  echo "Pushed $branch to https://github.com/$REPO"
fi

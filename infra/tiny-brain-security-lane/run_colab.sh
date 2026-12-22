#!/usr/bin/env bash
# run_colab.sh — launch the security-officer LoRA Colab training on YOUR machine.
#
# What this does:
#   1. Verifies the repo + notebook exist locally (or uses the public URL only).
#   2. Opens the Colab notebook for the training branch in YOUR browser.
#   3. Prints the short checklist.
#
# What it does NOT do (by design, and not by accident):
#   - It does NOT log in to Google. Free Colab needs ONE interactive sign-in with
#     your own Google account. You keep that browser tab open until you see
#     `adapter saved -> ...`, or enable background execution and close it.
#   - It does NOT run the GPU — only you can that, browser-side.
#
# Honest constraints:
#   - First sign-in in a session opens a Google OAuth page in your browser.
#   - Free Colab caps a session ~12h and may idle-disconnect ~90 min.
#   - The adapter persists to your Google Drive (GDrive mount in the notebook),
#     so it survives an idle disconnect.
#
# Usage:
#   bash infra/tiny-brain-security-lane/run_colab.sh
#   GH_TOKEN=... bash .../run_colab.sh        # only needed if the repo were private
#   OPEN_BROWSER=0 bash .../run_colab.sh       # print the URL instead of opening

set -euo pipefail

# If already running inside Colab (no browser, no headless auth): the launcher's
# one job is to open the training notebook in YOUR laptop browser. Inside Colab the
# right thing is to open the training notebook itself, so say so and exit cleanly.
if [ -n "${COLAB_INSTANCE_ID:-}" ]; then
  cat <<'EOF'
------------------------------------------------------------
  run_colab.sh is a LAPTOP-side launcher. You are inside Colab,
  so it cannot open a browser here (and must not log in).
  What to do instead:
    1) Open this notebook directly in Colab:
       https://colab.research.google.com/github/Supremeai-bd/supremeai/blob/arena/de3954d4-supremeai/infra/tiny-brain-security-lane/colab_train_security_lane.ipynb
       (or the GitHub fallback below)
    2) In the TRAINING notebook, run the cells top to bottom:
         - Runtime → Change runtime type → GPU (T4)
         - it clones the repo, mounts Drive, installs deps,
           flips review_status locally, and trains to Drive.
    3) Keep the cell running until you see 'adapter saved -> ...'
  You do NOT need this launcher inside Colab — this print is
  informational and exits cleanly.
------------------------------------------------------------
EOF
  exit 0
fi

REPO_OWNER_REPO="Supremeai-bd/supremeai"
BRANCH="arena/de3954d4-supremeai"
NOTEBOOK_PATH="infra/tiny-brain-security-lane/colab_train_security_lane.ipynb"

# Public repo — Colab renders the notebook straight from GitHub, no token needed.
COLAB_URL="https://colab.research.google.com/github/${REPO_OWNER_REPO}/blob/${BRANCH}/${NOTEBOOK_PATH}"
GITHUB_URL="https://github.com/${REPO_OWNER_REPO}/blob/${BRANCH}/${NOTEBOOK_PATH}"

# ── 1) sanity: find the repo root ─────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

echo "────────────────────────────────────────────────────────────"
echo "  Security-Officer LoRA — Colab run"
echo "────────────────────────────────────────────────────────────"

if [ -d "${REPO_ROOT}/.git" ]; then
  echo "Repo root detected : ${REPO_ROOT}"
fi

NB_FILE="${REPO_ROOT}/${NOTEBOOK_PATH}"
if [ -f "${NB_FILE}" ]; then
  echo "Notebook (local)   : ${NOTEBOOK_PATH}  ($(wc -c <"${NB_FILE}") bytes)"
else
  echo "Notebook (local)   : NOT FOUND at ${NOTEBOOK_PATH} (will use the public URL only)"
fi

echo
echo "Opening the notebook in Colab:"
echo "  ${COLAB_URL}"
echo
echo "If Colab asks to sign in, sign in with YOUR OWN Google account."
echo "Then:  Runtime → Change runtime type → GPU (T4)  →  Run the cells."
echo "Keep the tab open until you see 'adapter saved -> ...'  (or use background execution)."

# ── 2) open in the browser (unless suppressed) ───────────────────────────────
if [ "${OPEN_BROWSER:-1}" = "0" ]; then
  echo
  echo "OPEN_BROWSER=0 — not opening a browser. Copy the URL above."
  echo "GitHub view: ${GITHUB_URL}"
  exit 0
fi

case "$(uname -s)" in
  Darwin)  open "${COLAB_URL}" ;;
  Linux)
    if command -v xdg-open >/dev/null 2>&1; then xdg-open "${COLAB_URL}" >/dev/null 2>&1 \
      && echo "(browser opened via xdg-open)" \
      || echo "(xdg-open failed — open the URL manually)"
    elif command -v open >/dev/null 2>&1; then open "${COLAB_URL}"
    else echo "(no browser opener found — open the URL manually)"
    fi ;;
  MINGW*|MSYS*|CYGWIN*)  start "${COLAB_URL}" ;;
  *) echo "(unsupported OS — open the URL manually)" ;;
esac

echo
echo "────────────────────────────────────────────────────────────"
echo "  Checklist (your own browser session)"
echo "────────────────────────────────────────────────────────────"
cat <<'CHECK'
  1. Sign in with your own Google account (one-time, interactive).
  2. Runtime → Change runtime type → GPU (T4).
  3. Run the cells top to bottom.
  4. Keep the tab open until the train cell prints:
       adapter saved -> /content/drive/MyDrive/supremeai_security_adapter
  5. (Optional) Use the optional Hugging Face push cell if you want the adapter
     off-Colab. Nothing from Colab changes your repo — review_status only flips in
     your local copy, and execution stays in the Gateway (ladder rule).
CHECK

echo
echo "GitHub fallback: ${GITHUB_URL}"

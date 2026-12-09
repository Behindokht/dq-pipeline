#!/bin/sh
# Installs dq-pipeline on a Mac (or Linux) with one line, no Python needed beforehand:
#   curl -LsSf https://raw.githubusercontent.com/Behindokht/dq-pipeline/main/install/mac.sh | sh
# What it does, and nothing else:
#   1. installs uv (https://docs.astral.sh/uv/), a small program that installs Python tools,
#      if it is not there yet; uv puts its own copy of Python in your user folder
#   2. installs dq-pipeline with the browser interface (from PyPI) into your user folder
#   3. puts "Data Quality Check" on your Desktop: double-click it to start
#   4. lets you also type dqp in a new Terminal window (uv adds its folder to your PATH)
#   5. starts it once, so you can try it now
# No administrator password, nothing outside your user folder. To remove everything:
#   uv tool uninstall dq-pipeline   and delete "Data Quality Check" from your Desktop
set -eu

SPEC="${DQP_INSTALL_SPEC:-dq-pipeline[gui]}"   # for testing a build before it is released
say() { printf '\n==> %s\n' "$1"; }

if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
    say "Installing uv (installs Python tools; about 30 seconds)"
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")"

say "Installing dq-pipeline (a minute or two the first time)"
"$UV" tool install --python 3.12 --force "$SPEC"
BIN="$("$UV" tool dir --bin)"
DQP="$BIN/dqp"
"$DQP" --version
"$UV" tool update-shell >/dev/null 2>&1 || true

DESKTOP="$HOME/Desktop"
if [ "$(uname)" = "Darwin" ] && [ -d "$DESKTOP" ]; then
    SHORTCUT="$DESKTOP/Data Quality Check.command"
    printf '#!/bin/sh\n# Starts dq-pipeline in your browser. Close this window to stop it.\nexec "%s" gui\n' "$DQP" > "$SHORTCUT"
    chmod +x "$SHORTCUT"
    say "Added \"Data Quality Check\" to your Desktop: double-click it to start next time."
else
    say "To start next time, type:  $DQP gui"
fi

if [ "${DQP_NO_START:-}" = "1" ]; then
    exit 0
fi
say "Starting: your browser opens in a few seconds. Close this window to stop."
exec "$DQP" gui

#!/bin/sh
# Installs `preview` for this account, without sudo. Safe to run again: that upgrades it.
# ./install.sh --uninstall removes it, and refuses while previews are running.
set -e
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "install: preview needs Python 3.11 or newer, as python3 on your PATH." >&2
  exit 1
fi
# -B: leave no bytecode in this checkout.
PYTHONPATH="$root/src" exec python3 -B "$root/scripts/install.py" "$@"

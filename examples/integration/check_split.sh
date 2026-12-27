#!/bin/sh
# Supplemental acceptance only. Run from a clean checkout root.
set -eu
umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never PIP_NO_INDEX=1
uv_local() {
    uv --offline --no-config --no-python-downloads "$@"
}
interpreter=$(uv_local python find --system 3.11)
export UV_CACHE_DIR="$(uv_local cache dir)"
mkdir "$work/home" "$work/tmp"
export HOME="$work/home" TMPDIR="$work/tmp"
uv_local --quiet venv --python "$interpreter" "$work/env"
python="$work/env/bin/python"
uv_local --quiet pip install --python "$python" --only-binary :all: --link-mode copy -r ci/requirements.txt
"$python" -IB examples/integration/check_split.py "$@"

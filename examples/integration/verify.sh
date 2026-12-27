#!/bin/sh
# Run from the checkout root. Only the installed interpreter and offline wheels are used.
set -eu
umask 077
export UV_OFFLINE=1 PIP_NO_INDEX=1 GIT_ALLOW_PROTOCOL=file GIT_NO_LAZY_FETCH=1
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
uv_local() {
    uv --quiet --offline --no-config --no-python-downloads "$@"
}
interpreter=$(uv --offline --no-config --no-python-downloads python find --system 3.11)
uv_local venv --python "$interpreter" "$work/env"
python="$work/env/bin/python"
uv_local pip install --python "$python" --only-binary :all: --link-mode copy -r ci/requirements.txt
for scenario in round3 run check_revocation check_trace check_edge check_recovery check_tickets
do
    "$python" -IB "examples/integration/$scenario.py"
done
"$python" -IB examples/session_binding/run.py --test --markers J6 D3
"$python" -IB examples/session_binding/regression.py
python3 -I ci/check.py full

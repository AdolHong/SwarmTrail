#!/bin/sh
# Run at the candidate root, with a private HOME and pre-existing offline cache.
set -eu
umask 077
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never PIP_NO_INDEX=1 GIT_NO_LAZY_FETCH=1
base=27d8491268850b58bdccb5b76a787efb0af8b666
uv_local() { uv --offline --no-config --no-python-downloads "$@"; }
interpreter=$(uv_local python find --system 3.11)
export UV_CACHE_DIR="$(uv_local cache dir)"
scratch=$(mktemp -d)
cleanup_loss_test() {
    "$interpreter" -ISB -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$scratch"
    test ! -e "$scratch"
}
trap cleanup_loss_test EXIT
trap 'exit 1' HUP INT TERM
mkdir "$scratch/home" "$scratch/tmp" "$scratch/prior"
export HOME="$scratch/home" TMPDIR="$scratch/tmp"
uv_local --quiet venv --python "$interpreter" "$scratch/env"
python="$scratch/env/bin/python"
uv_local --quiet pip install --python "$python" --only-binary :all: --link-mode copy -r ci/requirements.txt
# Only the code required for the original synthetic lab. Never switch the worktree.
git archive --format=tar -o "$scratch/source.tar" "$base" src/swarmtrail \
    tests/access/test_loopback.py examples/integration/check_split.py examples/integration/split_role.py
tar -xf "$scratch/source.tar" -C "$scratch/prior"
mkdir "$scratch/prior/tests/origin"
cp tests/origin/check_lost_submit.py "$scratch/prior/tests/origin/"
echo "original 27d8491"
(cd "$scratch/prior" && "$python" -IB tests/origin/check_lost_submit.py --before)
echo "candidate"
"$python" -IB tests/origin/check_lost_submit.py

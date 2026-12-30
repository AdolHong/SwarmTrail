# Continuous integration

The [CI workflow](../.github/workflows/ci.yml) checks that the installed CLI and Gateway agree with the protocol, enforce access rules, and preserve messages and audit decisions across a restart. It runs on pushes, pull requests, and manual dispatch. Select **Actions → CI → Run workflow** for a manual run.

## Run locally

Use macOS or Linux with Python 3.11 and uv 0.7.8. From the repository root, run the same offline check as CI once the dependencies are cached.

```sh
python3 -I ci/check.py full
```

If the cache is empty, run this once with network access on the same platform and Python version. Set `UV_CACHE_DIR` before both commands to use a dedicated cache.

```sh
(
  set -eu
  scratch=$(mktemp -d /tmp/st-deps.XXXXXXXX)
  trap 'rm -rf -- "$scratch"' EXIT
  uv --no-config --no-python-downloads pip install --only-binary :all: \
    --python 3.11 --target "$scratch/deps" -r ci/requirements.txt
)
```

The check builds a wheel, installs it in a fresh environment, and uses temporary homes, Unix sockets, and SQLite databases. No running service, credentials, or model access is needed.

## What a pass covers

- `python3 -I ci/check.py components` runs static checks, the build, protocol validation, component tests, and scripted replay. Replay tests the acceptance client against known responses.
- `full` also runs the [acceptance scenarios](../tests/acceptance/README.md) against the installed Gateway. It checks out-of-order replies, process restart, impersonation, unauthorized reads, and grant revocation. Coverage is limited to a single host and a graceful restart.

Missing required cases, skipped tests, and incomplete scenario results fail the run. When changing required coverage, review both [suite minimums](../ci/check.py) and [named cases](../ci/required.json). Assertion counts cover direct unittest calls on the test thread and cannot verify what each assertion means.

## Hosted runs

The read-only Ubuntu job starts with a private, empty uv cache. It verifies the PyPI wheels for uv and the [pinned dependencies](../ci/requirements.txt) before running `full` offline. Update the Linux x86-64 CPython 3.11 SHA-256 annotations with each dependency change. Local cache preparation uses the same versions and selects wheels for the local platform.

The job times out after ten minutes. Each check subprocess has two minutes. The runner suppresses raw test output to keep credentials and message bodies out of logs. For a failed test file it prints the case, the lines of this repository it passed through and the message. In the message, only words that already occur in this checkout and short numbers are kept. A check that times out prints its name alone. Reproduce failures locally before sharing diagnostics.

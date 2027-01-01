# Wheel candidates

## Versions and scope

[`ci/candidates.json`](../ci/candidates.json) lists each version with its
modules, the SHA-256 of its complete normalized wheel and whether a reviewer
approved it. The driver takes the version from `pyproject.toml` and the commit
from the checkout.

| Version | State | Contents |
| --- | --- | --- |
| `0.1.0.dev0` | Approved. Needs a checkout with that version | 13 modules |
| `0.2.1.dev1` | Listed, **not approved**. Rehearsal only | All 69 files the build puts under `swarmtrail/` |

On 2026-12-30 the owner decided not to approve `0.2.1.dev1`. Its 69 files include
nine experimental modules that the M1 build refuses: `desk_agent.py`,
`origin_agent.py`, `local_bridge.py`, `review_bridge.py`, `receiver.py`,
`receiver_endpoint.py`, `receiver_import.py`, `_receiver_lookup.py` and
`_review_lab.py`. Before any release a minimal list has to be reviewed separately.

An unlisted version cannot be built, rehearsed or verified here. A listed one
that is not approved can only be rehearsed. A wheel that differs from its
listed digest is refused in every mode.

The wheel holds `src/swarmtrail` only. It does **not** contain the M2
two-computer letters or the early desk experiment in
[`labs/workers-inbox`](../labs/workers-inbox/README.md). That directory has its own
`package.json`, does not import `swarmtrail` and runs from a source checkout.
Its device archives come from its own `trail` command. The M1 preview has a
separate build, see [mailbox](mailbox.md).

## Build and test locally

Start at a clean, trusted Git checkout on macOS or Linux. Use Python 3.11 or
later for the driver, a local Python 3.11 interpreter, Git and uv 0.7.8. The
[CI dependencies](../ci/requirements.txt) must already be in the platform's
uv cache. Set `UV_CACHE_DIR` if needed. From the repository root run

```sh
python3 -I ci/candidate.py
```

On an unapproved version this stops with `not approved for delivery`. To run the
same build, rejection, install and uninstall checks without keeping anything:

```sh
python3 -I ci/candidate.py --rehearse
```

A rehearsal is not a delivery and approves nothing.

The driver works with a single commit. It exports the committed inputs to
private temporary storage, runs `python3 -I ci/check.py full` there, then
builds **only a wheel** offline. Missing dependencies or any failed check stop
delivery. The command checks every listed package file and [LICENSE](../LICENSE)
against the export and allows only five additional metadata files. It rewrites
the ZIP with fixed timestamps, permissions and no compression or extra fields.
The listed SHA-256 in [the manifest](../ci/candidates.json) covers every resulting byte,
including the entry point, version and RECORD. A changed source module,
packaging tool or metadata may require reviewing a new digest and updating the
version and its manifest entry together. Never accept a new hash automatically.
Only a reviewer sets `approved`. The driver never writes the manifest.

The driver runs rejection tests against the actual bundle, installs the
verified wheel into a second empty environment with constrained runtime
dependencies, checks dependency consistency, installed version and CLI help,
and starts a real Gateway. Two temporary identities exchange a request and
reply through the installed CLI. After stopping the Gateway it uninstalls
the package, checks the command, import and distribution are gone and compares
all persisted file hashes, including SQLite and profiles. Only disposable
test state is cleaned up. No existing application home is used.

Success places four files under ignored `dist/<full-commit-sha>/` after all
checks pass. Existing output is reused only if it verifies exactly.

| File | Purpose |
| --- | --- |
| `swarmtrail-<version>-py3-none-any.whl` | Installable candidate |
| `SHA256SUMS` | SHA-256 of the wheel |
| `manifest.json` | Source commit, package, version, tested Python, wheel and digest |
| `NOTES.txt` | Highlights and limits |

## Verify, install and roll back

From the trusted source checkout matching the candidate, set `bundle` to the
directory containing those four files. The verifier compares the commit,
sidecars, exact file set, approved digest and source modules. The sidecars
alone cannot establish authenticity. For a separate local trial run

```sh
set -eu
bundle="dist/$(git rev-parse HEAD)"
python3 -I ci/candidate.py --verify "$bundle"
trial=$(mktemp -d /tmp/st-trial.XXXXXXXX)
printf 'Trial directory %s\n' "$trial"
uv --offline --no-config --no-python-downloads venv --python 3.11 "$trial/venv"
uv --offline --no-config --no-python-downloads pip install \
  --python "$trial/venv/bin/python" --only-binary :all: --link-mode copy \
  -c ci/requirements.txt "$bundle"/swarmtrail-*-py3-none-any.whl
"$trial/venv/bin/python" -I -c 'from importlib.metadata import version; print(version("swarmtrail"))'
"$trial/venv/bin/swarmtrail" --help
```

Keep application data outside the environment. Use a fresh private directory
for any [Gateway trial](gateway.md). Stop the foreground Gateway before
rollback. In the same shell remove just the package from the trial environment.

```sh
uv --offline --no-config --no-python-downloads pip uninstall \
  --python "$trial/venv/bin/python" swarmtrail
test ! -e "$trial/venv/bin/swarmtrail"
```

A first install has no previous version to restore. Leave the application
home, profiles and databases intact. For a separate earlier installation,
keep its environment and data separate and switch back to that pair.
Database downgrades and automatic updates are unsupported.

## Manual GitHub Actions delivery

Run **Verify wheel candidate** manually on the default branch with its full
40-character lowercase tip SHA. The [workflow](../.github/workflows/candidate.yml)
requires the matching successful completed push run of `ci.yml` in the same
repository. It checks out the dispatch SHA without persisted credentials,
verifies the same Linux wheel hashes as [CI](ci.md), repeats full CI through
the driver and verifies the bundle again. Its token can read contents and workflow runs. Only the four
listed files are retained as an Actions artifact for three days. There is
no pull request trigger, registry upload, release creation or deployment.
Review dispatch access, default branch protections and artifact visibility
before enabling the workflow. A manual run requires network access for
Actions, the run-status query and public dependency preparation.

The workflow has no rehearsal option, so on an unapproved version it fails.

Run `python3 -I ci/test_candidate_versions.py` for the version rules. The driver
runs it too. Run `python3 -I ci/test_candidate_workflow.py` locally with Ruby, Bash and jq
to check the workflow structure and simulate the gate offline. These tests
do not validate hosted runners, external action availability or service access.

Source distributions are excluded. Archive headers can expose local ownership
information and the source archive can omit the acceptance entry point.
This delivery process does not fix or validate source archives. Acceptance
checks run from the matching source checkout.

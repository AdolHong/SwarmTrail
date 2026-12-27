# M1 private-network preview

The public preview is `0.2.0.dev2`. Use a clean Git clone of the
`m1/verified` branch with its history and Python 3.11. See the
[build and verification instructions](../../docs/mailbox.md) for the
independently checked wheel digest and installation checks. The preview
commands require the public source snapshot `c28a330` in their history.
The release and historical review gates retain their original requirements.

## Historical first-stage internal pre-review

The rest of this file describes a previous private checkout and its own
review inputs. Those commit IDs and local archives are outside this branch.

Only ce18014327a5bd6693cd8a6415e577cb1aec0c53 with one CI-only child is eligible.
The package metadata remains 0.2.0.dev1 for compatibility with the isolated harness.
Keep the wheel in a new directory, pinned by both commits and the independent digest.
No approval is granted here. The upstream lock and finalized=false are unchanged.

Use the designated offline Mac CPython 3.11.11 in an empty environment with a private
HOME and TMPDIR. Follow the external handoff for exact pins. All input and output
locations must be isolated. Only the two packaging and component paths below are in scope.

    "$PY" -ISB ci/m1/check.py inventory
    "$PY" -IB ci/m1/offline.py
    "$PY" -ISB ci/m1/reviewkit.py build "$OUT" --commit "$BUILD"
    "$PY" -ISB ci/m1/reviewkit.py verify "$OUT" --commit "$BUILD"

The first path locks source and checks inventory. The second runs a restricted
component subset including sandboxed front checks. Neither command verifies a live
workflow. The preview and verification commands never install or launch a product.
The preview contains four product files. The three ZIP files outside it are separate
role checks, trusted frontend supplements and their checks. The sealed withdrawal
driver stays in the fixed source only. Do not execute the external role drivers.

The original gate inventory, extra method floors and independent 99-role tables
are retained. first/additions.json adds the serial and first-stage methods.
Every suite still requires live assertions, exact names, no skips and no expected
failures for later full review. Source and installed observations are distinct.
The first probe validates structure only. It does not accept a transcript as approval.
Live check paths are closed in this snapshot. See internal.md for the separate
dependency-only path. Previous observations apply only to their original artifacts.

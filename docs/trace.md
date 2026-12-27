# One level of delegation

## Upgrade and recovery plan

The compatibility decision supplied for ADO-20 requires stable IDs, original grants, audit
history and participant visibility. Regranting a direction never reopens its old requests.

* Stop writers and retain the complete private v1 home (including matching profiles).
  Use only a new offline copy of a cleanly stopped synthetic home for these checks.
  Keep it private (0700 home, 0600 database). Never copy a live database file.
* Under the existing Gateway lock, validate the v1 schema, integrity, foreign keys and
  message-to-decision bindings before upgrading. Add empty relationship and ticket tables
  and record the origin of each request in a single immediate transaction. Verify the
  schema and links before committing version 5. Existing v1 requests are standalone roots. Infer no edges from addresses, text,
  timestamps or a later grant. No identity, credential, message, grant, delivery or event
  rows are rewritten. New homes use the same schema. Opening a v5 home is idempotent.
* Reject unexpected versions, broken bindings, missing constraints and incomplete upgrades.
  A failed migration rolls back and prevents startup. Never reset the version, initialize
  over an existing file or silently ignore missing relationships. On an interrupted commit,
  let SQLite recover on the isolated copy, then verify the version and contents. For an
  ambiguous or damaged copy, quarantine it and retry from a fresh copy of the retained
  home. The original v1 Gateway can open the retained home. It must reject v5. Do not
  switch back to a snapshot once new writes have been accepted without reconciliation.
* First capture complete participant, outsider and owner reads, old and replacement grant
  IDs, pending messages, reverse replies and the audit snapshot on v1. Compare again
  after upgrade and restart. Inject failure after DDL and verify v1 can still open.
  Keep credentials and raw snapshots inside the disposable test environment.

## Candidate recovery and missing links

The v2 candidate and the intermediate v3 ticket build recorded only positive edges.
With an edge deleted, even a clean foreign-key check cannot distinguish a child from
a root. **Ordinary startup refuses these versions.** Keep the original untouched.
Only on a stopped, private disposable copy in DELETE journal mode, under the home
lock, call `storage.upgrade_verified_candidate(home, expected_sha256=retained)` with
the lowercase SHA-256 digest of the exact database file retained independently at
a known-good shutdown. Never generate the expected digest from a suspect restore.
If no such evidence exists, quarantine the copy. Use a known-good complete backup
or regenerate synthetic fixtures. Do not downgrade the version to bypass this check.

v5 upgrades a verified v4 store by adding an empty `mail` table and a nullable
`request_origins.mail_id` reference. Existing messages retain their visibility.
Each new [mailbox](mailbox.md) root needs a matching gate before the creation
transaction commits. A missing gate or mismatched release audit blocks use.

Since v4 the Gateway records each request's classification in `request_origins` in the same transaction
as the request. Every request needs its own row. A child must match the separate
delegation's parent and decision ID. Startup verifies the two representations and
rechecks after changes committed by other SQLite connections before serving reads
or writes. A missing or inconsistent row blocks use. This detects single-sided loss,
including deletion of a delegation that leaves all original foreign keys valid.
It cannot authenticate a coordinated rewrite of both records, a consistent rollback
of the whole database or corruption predating the trusted reference. Local processes
that can edit the database or trust evidence remain outside the Gateway boundary.

Run `PYTHONPATH=src .venv/bin/python tests/acceptance/upgrade_candidate.py` with
the original 83e6a89 object present locally. It uses only isolated synthetic homes,
reproduces the original lost-edge defect and checks the new refusals and intact copy.

## Scope

Preserve the M0 request, conversation and message views. Keep opaque per-request trace
handles so a participant on only one leg cannot correlate a hidden leg even with its ID.
Use the root trace as the shared trace for callers allowed to see both legs. Require an
explicit trusted delegation decision and both current directions for a new child.
The Gateway owns authentication and the home lock. This change supplies no host binding,
device registration, listener, wakeup mechanism or policy engine.

## Service boundary

The storage owner maintains all DDL and version checks in `storage.py`. Gateway integration
can pass `functools.partial(delivery.register, authorize_child=check)` in the existing route
list and use `history.register` unchanged. No listener, authentication or policy changes
are required to run the tests.

* `POST /v0/requests/{request_id}/children` accepts exactly `sender_id`, `recipient_id`,
  `conversation_id` (the parent's) and `text`. The authenticated actor must be the
  root recipient. Existing request and reply routes retain their M0 inputs. The Gateway
  alone allocates new IDs. Success returns the usual 201 message receipt.
* `check(ctx: managed.Context) -> storage.Delegation | None` runs synchronously in the
  same transaction. ADO-22/33 must supply a trusted current session binding and explicit
  decision independently of the JSON and path. Deny on missing, ambiguous or stale
  evidence. Do not mint a decision just because the sender has a directional grant.
  No network I/O or irreversible side effects in the callback. The stock registration
  supplies no provider, so child creation is closed. Tests inject synthetic decisions.
* Each decision binds a fresh opaque non-secret `delegation_id` (prefix `d_`, then
  1–64 lowercase letters or digits), `parent_id`, parent `conversation_id`,
  `parent_grant_id`, child `sender_id`, child `recipient_id` and child `grant_id`.
  No bearer, host session or device material belongs in the decision ID. A committed
  ID cannot be reused. The database rechecks the parent is open, is a root and
  matches the conversation, sender and grant. Both original grant IDs and all parties
  must still be active. Separate decisions may create multiple direct children.
  Creating a child, recording its edge and auditing it commit together.
* Replies keep the original grant of their own request. A child reply also requires
  the root direction to remain active. A root reply closes new delegation. It does
  not manufacture child replies or require child completion. The original single-reply
  constraint is per request. A new grant never replaces an old ID in the trace.
* Unknown or hidden entry points return the same 404 with no target or resource
  references in the denial audit. Invalid fields yield 400, missing authority 403,
  and duplicate replies or mismatched reply conversations 409 on otherwise open
  requests. A storage or audit exception withholds the result with 503. Reconcile
  a lost response before retrying.

## Read from a final message

`GET /v0/messages/{message_id}/trace` needs only the result's message ID. The whole read
and its single audit share one authenticated transaction. For A → B → C, B can see both
legs. A sees the A → B exchange. C sees the B → C exchange. A known hidden anchor always
fails, even if another request in the same delegation is visible.

| Field | Content |
| --- | --- |
| `trace_id` | Handle of the first visible request. The common root handle is returned only when the root is visible |
| `requests` | Root first when visible, then visible children in creation order. Each includes request, conversation, trace, root message, directional grant and sender/recipient IDs. Only visible edges add `parent_request_id` and `delegation_id` |
| `messages` | M0 messages grouped by request. Pending requests have no synthetic reply. Each reply retains its own `parent_message_id` |
| `authorizations` | Per-message `message_id`, `request_id`, `audit_id`, original `grant_id` and `basis` (`grant` or `reply_to`), joined directly using the immutable message decision reference |

`GET /v0/traces/{trace_id}` accepts either visible handle and returns the same expanded
result when multiple legs are visible. A single visible leg retains the exact M0
`{"messages": [...]}` response. No hidden parent marker, sibling listing, placeholder,
total count or shared identifier is exposed to a caller with only one leg. Request,
conversation, message and inbox responses remain local to their existing scope.

## Offline checks

Run from a short, writable checkout with the pinned M0 commit present locally and Python
3.11 with cached dependencies. The checks create and remove disposable private homes.
The v1 exercise runs the actual baseline sources in a separate process, compares complete
responses and old rows in memory, and emits counts only. Do not run with assertions disabled.

```sh
export PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=file
.venv/bin/python tests/acceptance/upgrade_trace.py
.venv/bin/python -m unittest discover -s tests/acceptance -p test_trace.py -v
.venv/bin/python -m unittest discover -s tests/storage -v
.venv/bin/python tests/acceptance/run.py gateway -- .venv/bin/python -m swarmtrail
```

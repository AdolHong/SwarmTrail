# SQLite storage contract

The [store](../src/swarmtrail/storage.py) owns a single connection and worker thread. The [Gateway](gateway.md) holds an exclusive home lock while the store is open. Run the standard-library checks from the repository root with Python 3.11 or later.

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests/storage -v
```

[Storage tests](../tests/storage/test_storage.py) apply predetermined decisions from the four fixtures, reopen the database twice, and verify references, order and audit records. They also exercise credential rotation, denial rollback, audit and deferred constraint failures, and concurrent calls. [Gateway scenarios](../tests/acceptance/README.md) exercise live policy and process restart.

## Lifetime and transactions

Open `with open_storage(home) as store:` under the lock and close after draining requests. The store requires a user-owned 0700 directory and a 0600 regular file named `m0.sqlite3`. New databases use `PRAGMA user_version = 5`. Opening a recognized v1 database adds the delegation, request origin, [bound delivery](bound-delivery.md) and [mailbox](mailbox.md) structures under the home lock. A v4 upgrade adds only the mail table and its origin reference. Versions 2 and 3 require independent recovery evidence. See the [upgrade and recovery plan](trace.md) before opening a copy. Existing databases with an unknown version or missing required structures fail to open. Only `store.created` permits first-use initialization. Profile management is outside the transaction.

`store.run(fn)` and `await store.arun(fn)` both execute a synchronous callback `fn(tx)` on the worker. Foreign keys are enabled. Each managed operation uses `BEGIN IMMEDIATE` with a business savepoint.

1. Authenticate, check visibility and authorization, and read or change state inside this transaction. Do not nest store calls, share `tx` across threads or wait for network I/O.
2. Finish with exactly one `tx.audit`, including on reads. A denial rolls back business mutations to the savepoint and writes the denial event. Return a denial normally so the audit can commit.
3. The caller receives the result after commit. Missing audit, SQL errors, callback exceptions and failed commits roll back the transaction. Let errors propagate. The Gateway reports 503 without database diagnostics. Cancellation or disconnect can leave the caller uncertain about commit. Reconcile before retrying.

`store.inspect(fn)` bypasses audit and is only for trusted local startup checks and offline verification. All client reads use managed transactions.

## Reader and transaction methods

Individual lookups return a detached dictionary or `None` unless stated otherwise. Collections return lists of dictionaries. See the [scenario schema](../protocol/m0.schema.json) for identifiers and record fields.

| Lookup | Result |
| --- | --- |
| `actor_for_digest`, `active` | Active actor ID or `None`, and a boolean for credential status |
| `agent`, `agent_by_address` | Agent ID, address and active state. Addresses compare without ASCII case distinctions |
| `grant`, `active_grant` | A historical grant by ID or an unrevoked grant by ordered pair. Check agent activity separately |
| `request`, `conversation`, `trace` | Request, conversation, trace, root, grant and both parties in request direction |
| `delegation`, `children`, `live_direction` | Incoming edge, outgoing edges in creation order, or whether the exact grant and both parties are active |
| `authorized_history` | Request messages with the original allow basis joined directly by audit ID. An incomplete binding fails closed |
| `message`, `history`, `inbox` | One message, request history or pending deliveries. Lists use ascending insertion sequence |
| `mail`, `released` | Sender-scoped submission lookup and the first-release gate. Raw row access is trusted. Every participant-facing read must enforce visibility |
| `event`, `events` | One decision or all events in reverse commit order (`seq DESC`). Take the snapshot before auditing the query |

## Writes

Only transactions can write. The caller chooses opaque IDs, UTC timestamps and fixed audit labels, and enforces access policy.

- `create_owner`, `create_agent` and `rotate_credential` accept unused 32-byte binary credential digests. `revoke_credential` disables access and preserves history and grants.
- `create_grant` allows one active grant per ordered pair. `revoke_grant` retains the first revocation time. Look up the grant to distinguish a repeat from a missing ID.
- `queue_mail` binds a new root to the original grant and both enrolled certificate fingerprints. `release_mail` counts visible, unacknowledged items against a 32-message page and records the recipient's allow audit before replying. Grant and credential revocation cancel unreleased mail. Previously released history follows the original participant policy.
- `create_request` derives participants from the authorized grant. `create_reply` reverses that direction and inherits the original request's grant, conversation, trace and root. Validate the original grant, both parties, conversation and reply count before writing.
- `create_child` requires a trusted `Delegation` and generates no implicit grants. Supply fresh server IDs as for `create_request`. It returns the child message or `None` on refusal. Seal the request and edge in one audited operation.
- `ack(message_id, recipient_id)` returns true for the recipient, including repeated acknowledgments. It changes only delivery. A missing message or wrong recipient yields false.
- `audit` links a new message to its decision using matching IDs, parties, time, action and basis. Authentication failures omit actor and references. Hidden resources omit target and references. Exclude credentials, message bodies, raw URLs and host sessions.

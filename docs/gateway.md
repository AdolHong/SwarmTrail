# Local Gateway

For development on macOS or Linux, run these commands from the repository root with Python 3.11 and uv. Installation requires access to dependencies or a populated cache.

```sh
uv venv --no-python-downloads --python 3.11 .venv
uv pip install --python .venv/bin/python -e .
```

Use the [CLI example](cli.md) to exercise the foreground process or run the [full offline checks](ci.md) against an installed wheel.

## Home and process lifecycle

`swarmtrail --home DIR gateway start` creates a missing directory, takes an exclusive lock and binds `m0.sock` before opening `m0.sqlite3`. Keep the absolute socket path below 104 bytes on macOS or 108 bytes on Linux. The home and `profiles` directories must belong to the current user with mode 0700. The socket, profiles and database use 0600. There is no TCP fallback.

On first start, use an empty home. [Bootstrap](../src/swarmtrail/identity.py) writes and syncs `profiles/owner.json` before committing the owner and initialization event. Credentials come from `secrets.token_urlsafe(32)`. SQLite stores credential digests and active state. Profile writes and database commits cannot be atomic together. On restart the owner profile must match the database. If initialization was interrupted or the pair no longer matches, stop and preserve the directory for recovery. The Gateway cannot automatically replace or rotate the owner credential.

`gateway status` checks `GET /v0/health` for `200 {"status":"ready"}`. SIGINT or SIGTERM initiates shutdown. Cleanup removes the socket only if the file still matches the original. Startup refuses an occupied path, including a stale socket. Verify ownership and process state before intervening. Exit codes include 2 for configuration errors, 6 for lock or bind conflicts and 7 for unavailable storage or service.

## Request handling

[The foreground service](../src/swarmtrail/gateway.py) registers identity, [grant and audit](../src/swarmtrail/grants.py), [delivery](../src/swarmtrail/delivery.py) and [history](../src/swarmtrail/history.py) routes before the fallback. Unknown routes return 401 without valid credentials and 404 with them. Health is public on the private socket.

[Managed routes](../src/swarmtrail/managed.py) read bounded input before starting a [storage transaction](storage.md). In that transaction they authenticate, validate fields and path parameters, check the role and sender, run a synchronous handler and record one audit event. The HTTP response follows commit. Parser and Expect failures can occur before routing. A low-level aiohttp response hook strips raw diagnostics from these errors, which bypass the business audit.

| Role | Operations | Wrong role or sender |
| --- | --- | --- |
| `owner` | Administration and audit list | 403 |
| `owner_record` | Individual grant or audit event | 404 |
| `agent` | Inbox | 403 |
| `agent_record` | Message and history reads, ACK | 404 |
| `sender` | Request and reply | 403 `sender_mismatch` |

Register handlers with `managed.add_route`. Use schema field names for path parameters and list every required POST field. Use `ctx.tx` for all lookups and mutations. Avoid nested transactions, network calls and direct audit writes. Return `managed.allow` or `managed.deny`. A 404 clears references and records `not_visible`. Exceptions roll back the transaction and produce 503.

## Authorization checks

- [Request policy](../src/swarmtrail/policy.py) requires an active grant to an enabled recipient. Unknown, inactive and unauthorized destinations all yield 403 `no_grant`.
- Reply policy checks the original recipient first (404), then the original grant and destination (403 `reply_closed`), conversation (409 `wrong_conversation`) and previous reply (409 `already_replied`).
- Use a `SendPermit` only in the transaction that issued it. Create the message with `ctx.audit_id` and `ctx.occurred_at`. Return 201 with grant, target, request and message references. ACK checks the individual message recipient.
- History handlers check participation before loading related messages. A single-message read references that message in the audit. Request, conversation and trace reads reference the root. Missing and hidden records produce the same denial.

## Verification

Run `python3 -I ci/check.py full`. The [policy tests](../tests/acceptance/test_policy.py) use a test route. The [delivery](../tests/acceptance/test_delivery.py), [history](../tests/acceptance/test_history.py) and [grant tests](../tests/acceptance/test_grants.py) exercise real processes, concurrency, restart and failure paths. Check [raw HTTP failures](../tests/acceptance/test_identity.py) and [disconnect handling](../tests/acceptance/test_runner.py) when changing aiohttp. See [acceptance coverage](../tests/acceptance/README.md) for the limits of process tests.

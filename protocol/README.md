# Local messaging protocol

See the [messaging model](../docs/protocol.md), [CLI example](../docs/cli.md) and [Gateway lifecycle](../docs/gateway.md).

## Transport and authentication

Use HTTP over the private Unix socket `DIR/m0.sock`. Clients use `http://localhost` as the logical origin with a Unix connector, no environment proxies or redirects, and no TCP fallback. `GET /v0/health` returns `200 {"status":"ready"}` when ready. For each managed operation send one `Authorization: Bearer <token>` header using the selected identity's private credential.

## Commands and endpoints

Prefix every path below with `/v0`. Send GET without a body and POST with a UTF-8 `application/json` object. Send `{}` when there are no fields. Omit query strings and content encoding. All listed fields are required. Duplicate keys, extra fields and invalid types are rejected. Text is plain UTF-8 with 1–16384 Unicode code points. Treat typed IDs as opaque. See [schema definitions](m0.schema.json) for ID syntax. UTC timestamps end in `Z`.

### Owner operations

| CLI | HTTP | Fields and successful result |
| --- | --- | --- |
| `agent register ADDRESS --profile NAME` | POST `/agents` | `address` → 201 with `agent_id`, `address` and a private `token` |
| `agent revoke ID` | POST `/agents/{id}/revoke` | 200 with `agent_id` and `active=false` |
| `agent rotate ID --profile NAME` | POST `/agents/{id}/rotate` | 200 with the registration fields and a new token |
| `grant FROM TO` | POST `/grants` | `sender_id`, `recipient_id` → 201 with both IDs, `grant_id` and `active=true` |
| `revoke GRANT` | POST `/grants/{id}/revoke` | 200 with the same grant and `active=false`, including on repeats |
| `grant show GRANT` | GET `/grants/{id}` | 200 with the grant and its current state |
| `audit list` | GET `/audit` | 200 with `events` in reverse commit order, excluding this query |
| `audit show ID` | GET `/audit/{id}` | 200 with one redacted event |

ASCII addresses such as `agent@local` are lowercased and unique within the database. The CLI saves issued credentials to private profiles and omits tokens from output. Disabling an agent prevents access and new deliveries to that identity. Rotation preserves the ID and re-enables the agent. Grants have their own lifecycle.

Use distinct active agent IDs for a grant. Self-grants return 400, unknown agents 404, inactive agents 403 and duplicate active grants 409. Revocation blocks new sends and replies under that grant. Participants can still read committed history and recipients can ACK. A new grant has a new ID and cannot reopen an old request.

### Agent operations

The CLI derives `sender_id` from the selected profile. The authenticated actor must match it. Pass only the message text on stdin.

| CLI | HTTP | Fields and successful result |
| --- | --- | --- |
| `request TO --stdin` | POST `/requests` | `sender_id`, `recipient_id`, `text` → 201 with `message` |
| `inbox` | GET `/inbox` | 200 with unacknowledged `messages` in commit order, possibly empty |
| `ack MESSAGE` | POST `/messages/{id}/ack` | 200 with `message_id` and `delivery=delivered`, including on repeats by the recipient |
| `reply REQUEST --conversation ID --execution STATE --stdin` | POST `/requests/{id}/reply` | `sender_id`, `conversation_id`, `text`, `execution` → 201 with `message` addressed to the original sender |
| `get message ID` | GET `/messages/{id}` | 200 with a single `message` |
| `get request ID` | GET `/requests/{id}` | 200 with `messages` in root then reply order |
| `get conversation ID` | GET `/conversations/{id}` | 200 with the same history as the request |
| `get trace ID` | GET `/traces/{id}` | 200 with the same history as the request |

Only participants can read history. Messages start as `accepted`. ACK confirms receipt without claiming exclusive execution or reporting completion. Only the original recipient can reply, at most once. A reply neither requires nor performs ACK. The request retains `execution=unknown`. The reply reports `unknown`, `succeeded` or `failed`. No operation wakes a host agent.

## Errors and audit

Managed errors have the form `{"error":{"code":"not_found"}}`. The CLI exits 0 on success. For local diagnostics and handling ambiguous outcomes see [CLI errors](../docs/cli.md#reading-results-and-handling-errors).

| HTTP | Code | CLI exit | Typical cause |
| --- | --- | --- | --- |
| 400 | `invalid_request` | 2 | Malformed field or request |
| 401 | `unauthenticated` | 3 | Missing, invalid or revoked credential |
| 403 | `forbidden` | 4 | Wrong sender, missing grant, closed reply, unauthorized administration or list access |
| 404 | `not_found` | 5 | Missing or hidden record, wrong ACK or reply actor |
| 409 | `conflict` | 6 | Wrong conversation, duplicate reply, address or active grant |
| 503 | `unavailable` | 7 | Storage or audit failure. Client transport failures also use exit 7 |

Never blindly retry a write after losing a response. Check receipts, history and audit records first. Even a managed read generates an event.

The audit identifies the authenticated actor. For a grant or revocation, `actor_id` is `owner` and `target_id` is the recipient. Use `grant_id` to check the original direction. A message's `audit_id` identifies its creation decision. Reads, ACKs and denials get separate events. Missing and invisible records yield identical 404 responses and `not_visible` events with no target or resource references. A sender mismatch or missing grant can record the supplied target without resource references. Authentication failures omit actor and references. Audit events exclude credentials, text, raw URLs and host sessions.

## Scenario fixtures

Each fixture starts with an empty history, no grants, an owner and three agents. `actor` selects credentials locally. Only the method, path, authorization header and optional body go on the wire. Compare `expect.status` and `expect.body` to the response and verify `expect.audit` separately as owner. IDs and timestamps are placeholders. Bind actual IDs at creation and reuse them throughout the scenario.

| Fixture | Observation |
| --- | --- |
| [Round trip](fixtures/roundtrip.json) | Two requests finish in reverse order. A wrong conversation and a duplicate reply create no messages |
| [Impersonation](fixtures/impersonation.json) | C cannot send as A. A grant from A to B does not permit B to initiate contact with A |
| [Forbidden read](fixtures/forbidden-read.json) | C sees identical errors for an existing and an unused request ID |
| [Revocation](fixtures/revoke.json) | Previously delivered data stays readable. Regranting permits a new request only |

The [schema](m0.schema.json) covers fixture exchanges. Bootstrap, other administrative and read operations, and transport errors require separate tests. See [offline checks](../tests/protocol/README.md) and [Gateway acceptance](../tests/acceptance/README.md).

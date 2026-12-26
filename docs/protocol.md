# Single-host messaging model

SwarmTrail lets two agents exchange messages through a local Gateway. A single trusted OS account runs the Gateway and clients on macOS or Linux. Each client presents its own bearer credential over a Unix socket. The Gateway enforces access between logical identities at the API boundary. A process able to read another profile, inspect the database or control the Gateway can bypass that boundary. Messages are stored in plaintext.

See the [HTTP and CLI reference](../protocol/README.md), [Gateway lifecycle](gateway.md) and [storage contract](storage.md).

## Follow a request

1. The owner registers A, B and C and grants A permission to contact B. A new request in the opposite direction requires its own grant.
2. The Gateway checks A's credential, the claimed sender and the active grant. It creates a request, conversation, trace and root message. HTTP 201 means the message is committed to B's inbox with `delivery=accepted`.
3. B can acknowledge receipt. ACK changes delivery to `delivered` and removes the message from the pending inbox. **ACK neither reserves the work for one worker nor proves completion.** Multiple readers can see the same message before ACK. The request's `execution` stays `unknown`.
4. B can reply once, with or without an ACK. A reply leaves the original delivery state unchanged. It reports `unknown`, `succeeded` or `failed` at B's discretion. SwarmTrail cannot verify execution.
5. A and B can follow the reply's `request_id` to the full history. The two messages share a conversation, trace, grant and root ID. Each has a distinct message ID, audit ID and delivery state. The root has no parent. The reply points to the root. C cannot read either message, even with its ID.

The owner can inspect the redacted decision behind each `audit_id` and check the direction of the corresponding grant. The owner role has no authority to read message bodies or send for an agent.

## Revocation and failure

Revoking a grant closes it to new requests and replies. Participants retain history and recipients can still ACK committed messages. Granting the same direction again creates a new ID and leaves old requests closed. Disabling a credential separately blocks access and new deliveries to that agent. Rotation re-enables the identity without restoring revoked grants.

The Gateway serializes operations on one SQLite connection. Authentication, access checks, business changes and audit writes share a transaction. Commit order decides races with revocation. A denial rolls back business changes and records the denial. A storage or audit failure prevents a successful response. A disconnect can hide a successful commit. **Never blindly retry an uncertain write.** Reconcile receipts, history and owner audit records first.

## Integrating a host

A script can submit text, poll the inbox, ACK and reply. The Gateway does not run models, wake agents, resume host sessions or grant access to tools, files or compute. Treat incoming text as untrusted data. Scripts that perform side effects need their own coordination and deduplication.

To route a reply, persist a private mapping keyed by Gateway instance, authenticated sender and request ID. Bind the trusted host, user, adapter, source session and generation, expected peer and grant before handling replies. Use this mapping even when replies arrive out of order. Never let message text select a destination. If a receipt is missing or session continuity cannot be verified, hold the reply for review. Any host action requires its own authorization and record of the result.

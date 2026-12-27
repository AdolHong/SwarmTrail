# Bound delivery in the Gateway process

These are internal async functions in `swarmtrail.delivery`. No HTTP paths or accepted
M0 fields change. Access must disable unbound request forwarding in cross-device and
ticket modes. Never forward a failed operation to the local M0 send endpoint. A caller
with direct access to the old local credential or database remains in the M0 trust domain.

1. The trusted host adapter durably records a unique, opaque event ID (1–128 ASCII
   alphanumeric, underscore or hyphen), authenticated principal and address, peer,
   original directional grant, Gateway, device, host and connection generations,
   user, adapter, session, history, model and event digest. It retains the evidence
   privately and must revalidate it before consumption. Never expose arbitrary issue
   requests to a client. With missing proof, fail closed.
2. Access validates the incoming generation against its current authenticated session
   and holds the takeover lock across **each** entire call, including cancellation.
   Supply the server-held M0 token and an immutable server-created `connection` with
   `agent_id`, `device_id`, positive integer `generation` (strictly increasing across
   reconnects), and synchronous thread-safe `is_current() -> bool`. Check exact session
   identity, device, expiry and liveness without blocking the SQLite worker. Neither
   sender identity nor guard may come from client JSON. The recipient must have a
   current credential but need not be online.
3. Call these functions with keyword arguments after the store. All scope values
   must come from the retained evidence. Returning a receipt requires a committed
   transaction. No client or host-side database can participate in that transaction.

```python
issued = await delivery.issue_bound_ticket(
    store, token=token, recipient_id=peer, text=text, expected_grant_id=original,
    event_id=event_id, connection=connection)
receipt = await delivery.commit_bound_request(
    store, token=token, recipient_id=peer, text=text, expected_grant_id=original,
    ticket_id=issued["ticket_id"], connection=connection)
message = receipt["message"]
mapping = await delivery.bound_mapping(
    store, token=token, event_id=event_id, connection=connection)
```

The ticket lasts 60 monotonic seconds within one Store instance. A restart invalidates
unused tickets. A single row per sender and event stores hashes of the ticket, event ID
and text, the grant ID (which identifies the recipient), sender, device, generation,
instance nonce, deadline and nullable request ID. No second plaintext body, bearer or
host session. Duplicate event issuance fails even after expiry. Never silently reissue
or resubmit an uncertain event.

Each call runs in one managed immediate transaction. Reauthenticate, check the current
connection and exact original direction, validate pending scope and deadline, insert
the request with that exact grant, bind the event, audit and check the guard before
commit. Failed linkage or audit rolls back the whole operation. Last-moment connection
loss after audit rolls back that tentative allow audit too. The takeover lock orders
replacement against commit. A physical disconnect after the last observed check can
lose the receipt. Only reconcile, never assume rollback from an interrupted transport.

`ClientError` reports 400 invalid fields, 401 inactive credentials, 403 rejected scope,
404 hidden or uncommitted mapping, or 503 unavailable. A current connection on the
same device and identity with the same or later generation can passively recover
`request_id`, `grant_id` and `recipient_id` for the original event even after revocation.
This conveys no permission to send or resume. The host must verify its original evidence
and message history before using the result. A changed host scope requires review.

Run the synthetic internal tests with
`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests/acceptance -p test_bound_delivery.py -v`.

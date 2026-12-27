# Resident local receiver

The entry point is `swarmtrail.receiver_agent.main()`. It uses the standard
loopback-only access Client, the Python standard library and one fixed lookup
subprocess. It never invokes a model host. The source baseline alone lacks the
new gateway operations. Run the resident service only against the integrated
gateway that supports claim, started and finish. There is no legacy fallback.

## Process contract

Start Python 3.11+ with `-BS -m swarmtrail.receiver_agent`, the trusted source
root on PYTHONPATH, an empty private HOME, a minimal environment, no inherited
business descriptors and an exclusive 0700 working directory. The integrator
supplies disposable local TLS files ca.pem, cert.pem and key.pem in that
directory. Never put credentials or payloads on the command line. Use a
separate directory per identity and keep it stable on restart.

The first stdin line is a JSON object containing only port (integer), agent_id
and device_id. The first stdout line reports state ready and generation after
whoami. Keep stdin open. Later input accepts op status with request_id, or op
stop alone. Stop by closing stdin or sending stop, wait for process exit and
dispose of the temporary test environment. Always consume stdout. Lines carry
status and correlation fields only. Paths, queries, results and errors are
excluded. A fatal transport or protocol failure exits nonzero with unknown.

## Local input

Provision a private 0600 regular single-link records.json in that directory.
Use a UTF-8 JSON array up to 1 MiB. Each object contains exactly the following
five fields. The fixture owner approves only the two releasable fields.

| Field | Contract |
| --- | --- |
| question, scope | Exact nonblank strings up to 2048 characters each |
| version | Positive integer, unique per question and scope |
| choice | Approved conclusion, printable nonblank string up to 80 characters |
| ref | Approved globally unique locator, same string limits as choice |

For updates atomically replace the file with a new private snapshot retaining
old versions and unique references. A fresh request uses the highest version
for its exact pair. A reviewer on this side can select the unique row by ref
and check the pair and version against the retained snapshot. The receiver
does not export that snapshot. Do not concurrently edit opened files. A scope
absent from the snapshot is denied. An unknown question inside a known scope
is unverified. Invalid or ambiguous input fails closed. No script, path,
selector language or executable is accepted from the request.

## Protocol and recovery

- Each accepted request is bound to the authenticated recipient and immutable
  inbox fields. The exclusive private reservation precedes claim. Authorization,
  delegation, delivery and generation fencing belong to the gateway. Only
  launch with the exact original payload starts a child. The gateway must
  lock each of claim and started separately, release the lock during peer I/O,
  recheck the original lease, deadline and grants at started, and validate finish.
- The fixed child accepts the selected question and scope over stdin. It
  generates its own random run ID after startup. The next gateway frame is
  started under the same attempt and connection, within the local three-second
  budget. Only after started and verified delivered request history does the
  process open the private data. It inherits no application descriptors.
- Finish submits read (exit 0, choice and ref or reason), denied (exit 3,
  reason) or failed (exit 2, reason). Missing process evidence, abnormal
  termination or unconfirmed submission stays unknown. The service never
  retries a claim, launch or finish. A reservation may survive an interruption
  before the gateway receives the claim. This is deliberately fail-closed.
- The .receiver directory holds request reservations, hashes of binding data,
  local generation, process and timing evidence, outcome and receipt metadata.
  Preserve it for restart. On reopen or status, confirm the original request,
  reply direction and parent, conversation, trace, grant, execution and narrow
  result digest against authenticated history. Returned records an observed
  reply only. Accepted and delivered describe relay receipt, never user
  confirmation or model completion. Replay cannot generate a second execution.
  No guarantee covers loss of the journal, hostile local writers or power loss.

## Dedicated offline tests

Run from this checkout with a trusted Python 3.11+ executable.

```sh
umask 077
python3 -ISB tests/receiver/test_agent.py
```

These tests use generated records, real short-lived Python lookup processes
and isolated unit-test frames for the Client contract. They bind no socket,
issue no credentials and provide no authenticated gateway evidence. The
integrator separately tests both independent environments through the gateway.

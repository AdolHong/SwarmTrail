# Offline receiver exercise

Use a private checkout with trusted binaries, macOS and Python 3.11+ (standard
library only). From the checkout root, select the local interpreter and run

```sh
py=$(command -v python3)
"$py" -I -S -B tests/receiver/test_receiver.py
"$py" -I -S -B tests/receiver/trace.py
```

These commands create fresh disposable records under the checkout, with no
network calls or dependencies. They never take an external input path. Trace
output is for local review only. Each run generates new IDs and times. Expect
seven fresh requests, seven replays, four Python attempts, one match, two
misses, one import error, one boundary refusal and two wake refusals. The
last three fresh requests switch wake permission off, on and off again. The
unit tests also count actual reads, including concurrent replay.

## Local contract

* Construct one `Receiver(parent_fd, scope)` per private fixture. The trusted
  caller owns an open directory descriptor to the isolated parent for the
  entire instance lifetime. Keep it stable and inaccessible to other writers.
  Supply the allowed single-component scope locally. Never derive this
  configuration from a message.
* Call `lookup(request_id, scope, key, permissions)` with a trusted fresh ID
  (`r_` plus 32 lowercase hex digits). Malformed IDs raise a constant ValueError.
  Local Permissions default to all off. Only explicit true for receive, wake,
  execute and read in order permits lookup. Message-only handling performs no
  import. These flags stand in for future independent, authenticated decisions.
* Scope and key must start with a lowercase ASCII letter and contain at most
  48 lowercase letters, digits or underscores. The query scope must equal the
  configured scope. After authorization the importer opens only that directory
  and its fixed `records.json` relative to the descriptor, read-only, without
  following symlinks. It rejects non-regular files and multiple hard links.
* This exercise uses a UTF-8 JSON array up to 64 KiB. Each object contains
  exactly a unique opaque id (`d_` plus 16 lowercase hex digits), a key and
  a boolean share flag. No precomputed answer, unrestricted text or paths.
  Validate the entire file before returning the first shareable exact match.
  The fixture owner controls which IDs are safe to disclose.
* A Match contains only the original request ID and one record ID. Its presence
  expresses the conclusion. Every miss, refusal, failure or duplicate returns
  None. Never forward the event log. The receiver performs no delivery.
* Local events distinguish matched, no_match, receive_denied, wake_denied,
  execute_denied, read_denied, scope_denied (including invalid query tokens),
  source_missing, unsafe_source, read_failed, invalid_source, execution_failed
  and unknown. An interrupted lookup keeps unknown and propagates the interrupt.
  No exception text or input records enter events.
* A lock reserves the first valid ID before execution. Replays, even with
  changed parameters or permissions, produce no second attempt or result.
  Use fresh IDs for changed permissions. An instance-specific HMAC tags the
  request ID, scope and key (a null placeholder for invalid input). The key
  never leaves memory. Timestamps are wall-clock nanoseconds. Only entry into
  local execution creates an attempt ID. Local events and replay protection
  expire with the instance. There is no durable store or host attestation.

## Separate macOS isolation probe

Use a trusted system command path plus the directory of the independently
checked CLI. The default preflight below runs two disposable IPv4 loopback
listeners, nc and cat, with a private file and a sibling canary. It requires
positive controls and OS permission errors for the other port and sibling.
No external address is probed. Core dumps should remain disabled.

```sh
ulimit -c 0
py=$(command -v python3)
"$py" -I -S -B tests/receiver/probe.py --check
```

Only for a separately authorized one-off launch, replace `--check` with
`--probe`. This repeats the preflight and stops on failure. The macOS sandbox
defaults to deny. It permits the chosen executable, restricted runtime reads,
a disposable writable subtree, self process operations, selected system
properties and outbound IPv4 localhost at the reserved port. No general
network, account services, user directories or helper binaries are granted.
The CLI receives fresh empty home, config, work and temporary directories,
a fixed environment allowlist with a random disposable identity, no tools,
and a single local endpoint that always refuses service. The listener counts
connections and message POST prefixes only. CLI output is discarded. There
is a 20-second deadline. A process ID and probe run ID appear only after
process creation. Negative return codes indicate termination by signal.
Even exit zero would establish no model answer or receiver acceptance.

Authentication, permissions integration, distributed samples, durable replay,
host execution and reply routing remain outside this exercise. Changes to
the existing fixed wheel module list and digest are deferred to integration.

For authorized process diagnostics, each of the following runs the preflight
and launches one independent process in a new sandbox. Keep core dumps off.

```sh
"$py" -I -S -B tests/receiver/probe.py --baseline
"$py" -I -S -B tests/receiver/probe.py --version
"$py" -I -S -B tests/receiver/probe.py --probe
```

The first two request the same version operation. The second grants only
one additional system property, hw.pagesize_compat. The full invocation also
routes CLI temporary files into the disposable directory. The stage classifier
discards stderr after testing for a Bun main-thread trap. In this environment
version exit changes from signal 5 to zero, but print mode still traps before
any loopback connection. The original signal alone cannot identify its exact
cause. No account/config service access should be added to fix this. These
commands exercise startup and a refusal endpoint only.

## Local endpoint with process restart protection

The original in-memory Receiver above remains an independent control. Run the
following additional control from the checkout root with no supplied materials.

```sh
"$py" -I -S -B tests/receiver/test_endpoint.py
```

The endpoint test starts real isolated-mode Python subprocesses to perform
local lookups and reopens the same journal from a different process. This
trusted standard-library reader uses no account, remote model or service.
It is independent of the sandboxed CLI diagnostic. It is not a model host.

For receiver-only provisioning use the following interfaces in process.
No command-line input paths, body logs or package artifacts are required.

1. Check the approved part manifest and all file digests within the receiving
   role before provisioning. Keep each target in a private, stable directory
   with a separate mode-0700 journal. Do not read an update at this stage.
   The trusted adapter supplies metadata and contract bytes to
   `receiver_import.rules_from_verified_bytes`. This version extracts the
   approved question grammar and eligibility label by parsing the distributed
   Python source as syntax only. Review contract changes before upgrading.
   Never execute source from the package. Create `Sources((dir_fd, leaf))`
   for the verified base part and keep the private directory FD alive.
2. Instantiate `receiver_endpoint.Endpoint(journal, rules, sources)` using
   a Path. The local `route(item)` projection checks exactly four nonempty
   strings. Keep id and target as local labels. Pass only question and scope
   as msg. Supply a separately authenticated `Context(request_id, target, True)`
   and independently decided Permissions to `handle(ctx, msg, rights)`.
   In tests these inputs are explicit local stand-ins. The caller must ensure
   uniqueness and authenticate the target before constructing this context.
   Default identity and default permissions both deny. Do not accept flags,
   target, filenames, context or run IDs from the received payload.
3. The per-request directory is created atomically before any trigger.
   For an accepted lookup, the source opens only pinned single-component
   regular files without links. The worker gets inherited read-only FDs,
   an empty environment and a bounded structured query via stdin. It validates
   each row, limits each file to 64 KiB, selects the highest eligible version
   of the exact topic and rejects ambiguous versions. Raw text never enters
   a reply. Failures discard child errors. A separate execution file records
   a fresh ID after launch, PID, instance, one-time input tag, times and exit.
   Its parent directory binds it to the trusted request. Keep this evidence
   local. The tag is for correlation only, not a signature.
4. After confirming the first successful local read, call
   `sources.extend(endpoint, first_context, provide)` on the intended
   receiver only. The zero-argument provider must verify the extra manifest
   and files at that time and return a second private directory FD and leaf.
   Query again with a new trusted request ID. Maintain the same journal across
   process restarts. Provisioning must restore an approved update explicitly.
5. A read returns choice and ref or just reason. A denied or failed receipt
   contains only reason. Message and unknown contain no body. Use the optional
   `submit(ctx, receipt)` callback to bind the reply to its original context.
   Without it results stay local. A timeout, exception or missing positive
   acknowledgement leaves unknown. For any duplicate, use only
   `status(ctx, check)`, where the trusted check queries the original request
   and returns its confirmed state. A check never triggers a lookup or resends.
   A new authorization requires a new request. A crash after reservation may
   leave an unresolved claim permanently. This favors at-most-once execution.
   No power-loss, journal deletion, malicious local writer, distributed replay,
   authenticated gateway, authorization service or model guarantee is implied.

# Pi receiver preflight for one isolated Mac

This directory is removable. The only project dependency at runtime is the
unchanged receiver search program from the pinned baseline. Its checksum is
checked before launching the host. No installation, gateway, other endpoint,
personal configuration, authentication service or real inference is involved.

## Reproduce

From the candidate root on the authorized Mac, select the installed Homebrew
Python 3.14 interpreter. The runner expects the existing Homebrew Node 26
runtime (libnode 147), the system Pi 1.10.0 CLI, macOS sandbox-exec, otool,
cat and nc. Stop if these or the isolation checks fail. Do not install
dependencies or relax the sandbox. Use a clean shell environment.

```sh
umask 077
ulimit -c 0
py=$(command -v python3)
env -i "$py" -ISB tests/receiver/pi/check.py
```

One run creates two fresh Pi tasks. Each invocation uses the installed
package's declared CLI entry with its installed Node interpreter, no discovery
of project files, personal extensions, skills or MCP, no default tools, no
session persistence and offline startup. Only the explicit lookup.mjs
extension is enabled. No source file or answer is given to the model fixture.
The prompt travels through stdin. An ephemeral credential is generated for
each of the two local interface roles, held in memory and never printed.
The model configuration refers to an environment variable.

## Isolation

The launcher and local test endpoint are trusted test code. Both the CLI
and lookup child are launched under deny-by-default OS policies. Each gets
only its own temporary files and required runtime reads. Pi has a fresh HOME,
an empty OpenSSL configuration, an isolated agent directory and restricted
system reads including the uname properties Node needs. The nodename is not
collected in evidence. The lookup reads a private snapshot and has no network
permission. Pi can connect only to the ephemeral IPv4 localhost port already
reserved by this run. Neither receives the parent's business descriptors.
The preflight requires successful reads of private canaries, denial across
both directories and positive and negative tests using only two local
listeners. No outside connection is attempted.

The test endpoint has two fixed POST routes. The completion fixture emits a
single function call using the received question and scope. Its second and
last response copies only the returned tool content. It cannot select a file
or compute the answer. Pi itself executes the registered JS extension. Its
callback supplies Pi's session ID and tool call ID. A separate one-use gate
requires the designated tool capability, matching call ID and exact synthetic
input before starting the pinned search program. The program creates the run
ID, then receives the local test release. It opens its own data file and
selects the newest matching version. The program and extension have no way
to request an arbitrary command or destination through this interface.

## What counts as evidence

A fresh in-memory fixture owner issues the test permission and generates the
input and records. The first snapshot includes a distractor. The second keeps
the old row, changes the selected conclusion and source, and adds another
distractor. Both use the same question and scope. No external dataset or
independent acceptance key is used. The harness checks Pi's actual JSON
session, user message, assistant tool request, tool start and end, result
message and settled answer against the receiver's independently observed
callback, process run ID, zero exit and expected synthetic source. Wrong
capability, altered scope, repeated invocation and mismatched source must
each fail in each round. The comparison is an in-memory test assertion.
The model and tool never receive the expected answer from the verifier.

Printed aliases are assigned by equality within this run only. The task,
tool, run, choice and reference aliases should all change between snapshots.
The question alias stays the same. Timing starts immediately before Pi
startup. start_ms ends when the reader produces its run ID. host_total_ms
includes shutdown of the local listener. Neither measures gateway latency.
Failures yield unconfirmed. Temporary records, configuration, identifiers and
raw events are discarded. Reproduction generates new values.

## Possible future connection

Keep the existing receiver responsible for authenticated inbox matching,
claim, attempt ownership, generation fencing and replay suppression. Only a
valid launch could invoke the Pi adapter with the matching two-field query.
At the run-ID boundary in Gate.invoke, a future adapter would have to hand
the run back to the owner of the original connection and wait for started
plus delivered-history confirmation before releasing the reader. The owner
must retain the existing deadline, submit the validated narrow reader result
only once and reconcile uncertain writes by history. Never substitute the
model's final text for the reader result. No such wiring is enabled here.
The local permission, release and completion service are test stand-ins.
This is single-host execution evidence only. There is no proof of real model
reasoning, live authorization, gateway timing, sender delivery or two devices.

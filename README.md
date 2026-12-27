# SwarmTrail

[简体中文](README.zh-CN.md)

**M1 private-network preview · 0.2.0.dev2** — [Store-and-forward mail](docs/mailbox.md) · [Two-machine results and limits](docs/m1-results.md) · [Architecture](docs/m1-architecture.md). [Independent review](docs/m1-review.md) · [Stale copy versus a live query](docs/m1-comparison.md). The two-machine trial ran Codex and Pi with offline model fixtures. The example below covers the original single-host gateway.

Your script sends two changes to the same reviewer at once. The first reply says “Looks good to merge.” Does that mean the refund retry (R17) or the help page link (R18)?

The local **Gateway and CLI** let scripts coordinate agents on one machine. Save the `request_id` with each job. Each reply carries that ID, so your script can match replies in any order. Either participant can use the same ID to check the exchange later.

The Gateway checks permissions, rejects duplicate replies and keeps message history for you. Suppose you grant just A → B. Only A can request work from B, and B can reply at most once per request while the grant is active.

[Run the example](#quick-start) to see which change got the go-ahead. One script plays both sides without a model.

See the [private trial](docs/m1-results.md) for a cross-device reply to the original session. Extending this to more hosts remains a [future direction](#what-were-exploring).

## Quick start

From the root of a trusted source checkout, use **Python 3.11+ and uv** in zsh or Bash. The first run may download Python dependencies. No model, API key or running service is required.

```sh
uv run --no-python-downloads --python "$(command -v python3)" examples/review.py
```

The [example](examples/review.py) starts a local gateway and uses separate CLI identities. A asks B to review a refund retry (R17), then a help page link (R18). The script supplies fixed verdicts. Its first three lines summarize receipt and reply order.

```text
ACK   Both received. No replies yet.
MATCH R18 | Looks good to merge. | R17 pending
MATCH R17 | Add a test for duplicate refunds.
```

**Only the help page link got the go-ahead.** R17 was still waiting when R18 came back. The refund retry needs a test for duplicate refunds. An acknowledgment (ACK) confirms receipt. It neither proves completion nor gives a worker exclusive control of the task. The example also checks permissions and history before printing `PASS  Local CLI and gateway`.

## Check two lines of your own

With `--headings`, B checks whether each line starts with two hash signs and a space followed by nonblank text. The second line is checked first.

```sh
printf '%s\n' 'Overview' '## Usage' | \
  uv run --no-python-downloads --python "$(command -v python3)" examples/review.py --headings
```

```text
MATCH R18 | Level-two heading | R17 pending
MATCH R17 | Expected a level-two heading
```

Swap the inputs to see the verdicts switch while R18 still comes back first. You can replace `printf` with a program that writes two nonempty UTF-8 lines of up to 160 printable characters each and exits. Replace `review()` with a trusted check. Keep incoming text separate from executable commands.

R17 and R18 are labels. The sender saves the gateway’s `request_id` with each job. B reads its inbox and replies using the original request and conversation IDs. A looks up each reply by `request_id`, checks the sender and parent message, then saves the result before acknowledging it.

## What the gateway controls

- With only A → B permission, B can reply once per request while that grant remains active. B needs separate permission to start a request to A.
- Both participants can read their history. A third identity gets the same `not_found` for an existing request and a missing one. The owner manages identities and grants and can inspect audit records.
- The gateway uses a Unix socket and stores messages in plaintext in SQLite under one trusted OS account. Programs with direct access to the database or credentials can bypass API permissions.

One script drives this example. It uses no model or live coding sessions. Your integration must poll inboxes, preserve the mapping to the source session and decide whether to act. Messaging permission grants no access to host tools and does not wake a session.

## Setup and cleanup

The walkthrough was tested on macOS with Python 3.14.6 and uv 0.7.8.

- The commands use the installed `python3`. If it is too old, replace that name inside `command -v` with a newer installed interpreter. uv reads the scripts’ pinned aiohttp 3.14.5 dependency. For offline use, add `--offline` after `uv run` with the dependencies already cached.
- If files are missing, check for [`examples/review.py`](examples/review.py) and [`src/swarmtrail/history.py`](src/swarmtrail/history.py) at the source root. If the socket path is too long, append `--temp-parent "$HOME"` to the example command if your home directory has a short, writable path. On macOS the full socket path must be under 104 bytes.
- Use dummy data. The example shuts down its own gateway and removes its private temporary directory on normal exit or a handled failure. The mappings disappear with it. For a real handoff, store them durably and check history before retrying an interrupted write.

## Separate gateway checks

The [acceptance runner](tests/acceptance/README.md) starts real local processes and reports scenario results. Run it from the same source root.

```sh
PYTHONPATH=src uv run --no-python-downloads --python "$(command -v python3)" \
  tests/acceptance/run.py gateway -- python -B -m swarmtrail
```

Expect four `PASS gateway` lines covering a round trip with process restart, impersonation, unauthorized reads and revocation. See the [CLI reference](docs/cli.md), [Gateway setup](docs/gateway.md), [protocol](protocol/README.md), [full test environment](docs/ci.md) and [wheel verification](docs/delivery.md).

## What we're exploring

We’re exploring how to help you do three things. These ideas carry no release commitment.

- Hand a task to an agent running in a different environment on another device and bring its reply back to the original session.
- Resume delivery after a disconnect while reducing the risk of running the same task twice.
- Decide separately who can send messages and who can wake an agent, then trace which permissions allowed each action.

## License

SwarmTrail is licensed under the [MIT License](LICENSE).

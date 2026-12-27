# SwarmTrail

[简体中文](README.zh-CN.md) · M1 private network preview · `0.2.0.dev2`

SwarmTrail lets your coding agent ask an agent on another machine to check the latest record and return the answer and its source to the same conversation.

> **You in Codex on Ubuntu** — “My notes say Amber. Which design won the retest, and why?”<br>
> **Pi on the Mac** — A tool checks the one test record Pi has permission to read.<br>
> **Back in your Codex thread** — “Blue. It finished the retest faster. See test record K-8.”

This fictional exchange illustrates a [two-machine trial](docs/m1-review.md). It used real Codex and Pi processes, scripted questions and approvals, and fixed offline model responses. [Cross-machine Q&A](#how-the-answer-got-back) requires custom integration. You can try the local demo or [private network mail](#send-mail-between-two-machines) without Codex or Pi.

## Quick start

On **one Mac or Linux machine**, use Bash or zsh with Git, Python 3.11+ as `python3`, and uv. From an existing `m1/verified` checkout, run just the last command at the repository root.

```sh
git clone --single-branch \
  --branch m1/verified \
  https://github.com/AdolHong/SwarmTrail.git
cd SwarmTrail
uv run --no-python-downloads \
  --python "$(command -v python3)" \
  examples/review.py
```

On first use, uv may download `aiohttp==3.14.5` and its dependencies. The [script](examples/review.py) starts a temporary local gateway on a Unix socket, plays sender and reviewer with fixed replies, then cleans up. No model, credentials or second machine required.

Look for these first three lines and a final `PASS  Local CLI and gateway`.

```text
ACK   Both received. No replies yet.
MATCH R18 | Looks good to merge. | R17 pending
MATCH R17 | Add a test for duplicate refunds.
```

Only the help link (R18) passed. The refund change (R17) still needs a test. The sender matches each reply by `request_id`, even when the second answer arrives first. **ACK means receipt only.**

**No PASS?** Check `python3 --version`, dependency downloads and the working directory. For `socket path too long`, append `--temp-parent "$HOME"` if your home directory has a short, writable path.

## Send mail between two machines

This example sends a message from Ubuntu to a Mac. The recipient can be offline when you send. **Mail never starts an agent**, even if you grant permission later.

**On both machines**, use the same branch and Python 3.11+ with TLS 1.3 support. From each checkout root, install the CLI in a fresh virtual environment. Activate it in each terminal you use.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**On the Mac,** have the administrator follow [first-time setup](docs/mailbox.md#首次接入) (Chinese) to register two test identities, grant A → B, enroll their certificates and start one private gateway with `--mailbox`. Allow only the two source addresses. Each device keeps its own private key. Use synthetic data. The gateway stores messages in plaintext in SQLite.

**1. Send from Ubuntu (A).** Set `A_DIR` to A’s provisioned device directory and `RECIPIENT` to B’s registered address. Save the `client_request_id` printed to standard error. On success, stdout shows `state` as `accepted` and a `message.message_id`.

```sh
printf %s 'Please check test record K-8.' | \
  swarmtrail-mail --device "$A_DIR" \
  send "$RECIPIENT" --ttl 300
```

**2. Fetch on the Mac (B).** Set `B_DIR` to B’s device directory. Fetch within five minutes of submission. Find the text in `messages`, save it and deduplicate by `message_id`. Set `MESSAGE_ID` to that item’s ID before acknowledging it.

```sh
swarmtrail-mail --device "$B_DIR" inbox
```

```sh
swarmtrail-mail --device "$B_DIR" \
  ack "$MESSAGE_ID"
```

**3. Check on Ubuntu (A).** Set `CLIENT_REQUEST_ID` to the original submission ID. If the response was lost, look for that ID in the filenames under `$A_DIR/outbox/`. Running `send` again creates a new submission.

```sh
swarmtrail-mail --device "$A_DIR" \
  status "$CLIENT_REQUEST_ID"
```

- **`acked`** confirms B acknowledged the message. This completes the mail example.
- **`accepted`** means the gateway still holds it. Check B’s identity, the A → B grant and the first-fetch deadline. B must run `inbox`.
- **`released`** means the gateway allowed retrieval. B can fetch again and check saved IDs before acknowledging.
- **`expired` or `cancelled`** means B can no longer fetch this message. If status is unknown, keep the ID and check with the administrator before sending anything else.

## How the answer got back

The trial used a **separate gateway configuration** for tasks. The [gateway](src/swarmtrail/access/server.py) cannot run mailbox mode and host callbacks together. [`swarmtrail-m1 once`](src/swarmtrail/m1.py) requires a trusted launcher that supplies a live connection and an exclusive terminal. This branch includes only part of the scripts and adapters needed to reproduce the trial.

### Connections

![Ubuntu’s Codex clients and assistant connect across the private LAN to a gateway on the Mac. Pi connects to the same gateway on the Mac. Clients fetch replies over authenticated connections.](docs/images/network.svg)

For task traffic, only the gateway listens. Each client’s transport process opens a TCP connection with mutual TLS 1.3 and retrieves responses over it. The trial restricted the listener to a private IPv4 address, a fixed port and two allowed sources. SSH handled setup separately. The gateway can read messages, so trust its operator. There is no end-to-end encryption.

### One question, four messages

![Codex asks the assistant, which delegates to Pi. Pi returns Blue and record K-8 to the assistant, which relays the answer to the original Codex thread. Each message goes through the gateway.](docs/images/question.svg)

The [assistant](src/swarmtrail/assistant.py) links the original request to a second request containing only the question and its allowed scope. Delegation, waking Pi and reading the record need separate permissions. Pi’s tool checks one snapshot on the Mac. The assistant relays the conclusion and record reference. The sender reads back the original Codex thread before confirming delivery.

**No answer in a configured task session?** Keep the local task ID. A receipt alone cannot confirm execution. Ask the operator to check delegation and wake permissions before retrying.

In the [comparison](docs/m1-comparison.md), a stale copy and a fresh lookup gave different answers. When two scripted questions from different identities overlapped, the replies came back in reverse order, each to the right thread. Revoking permission blocked a new delegation. The trial did not test stopping running work, recovering tasks after disconnects, long-running user chats or production reliability.

[Two-machine results](docs/m1-results.md) · [Local CLI](docs/cli.md) · [MIT license](LICENSE)

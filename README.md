# SwarmTrail

[简体中文](README.zh-CN.md) · Self-hosted AI messaging · M1 private network preview · M2 two-computer letters passed with conditions

**Let AI agents on different machines hand off work without making you copy and paste between chats.**

Imagine writing a weekly update on your laptop. The latest notes are on the office computer.

> **You** — “My draft says we ship Friday. Did that change?”<br>
> **Your assistant asks the office agent** — “Check this week’s launch notes. What’s the date, and why?”<br>
> **Back in your chat** — “Monday. We need the weekend to migrate the data. See ‘Launch schedule’ in Wednesday’s notes.”

**Both agents connect to a gateway you run.** You decide who can send messages, wake an agent and read a record. The assistant passes along your question and specifies which notes to check. Your draft stays on your laptop.

- **Offline mail is built in.** The gateway holds the message for later pickup. Mail never starts a job.
- **Online tasks need [extra setup](#what-can-start-a-task).** An approved request can trigger a lookup and a reply.
- **Group work is an early experiment.** The [local desk](labs/workers-inbox/STUDIO.md) assigned research, review and summary in one room, with fictional data. It is off by default, has no working first install and is not part of M2.
- **External events?** Having a failed build automatically call in an agent would take a custom adapter.

## Where things stand

**M2 is letters and replies between two computers. Its core nine items passed with conditions on 2027-01-01**, and that version (`404307c`) is on the main branch. Handing off tasks is not part of M2.

| Part | Status |
|---|---|
| **M1 private network preview**, the rest of this page | A preview with its own [trial results and limits](docs/m1-results.md). The M2 result does not cover it |
| **M2 [two-computer letters](labs/workers-inbox/LETTERS.md)** (in Chinese) | Passed with conditions, see the [acceptance record](labs/workers-inbox/M2-ACCEPTANCE.md) (in Chinese) |
| **Early experiments**, including the local desk | Not part of M2, off by default |

- **Conditions.** One owner. A Mac, a Linux machine and the gateway all on the same version. The original service and its one pairing. Fictional internal letters, confirmed one by one.
- **Seen on the two machines.** Five letters, each submitted, received and acknowledged once. Letter 3 answered letter 2, and letter 4 answered letter 1. Letter 5 arrived once after the recipient had stopped receiving for about 130 seconds. Eleven lookups by original ID added no submissions.
- **Checked in isolation only.** Permission refusals, 54 of 54. Resubmitting an ID stored one copy, and the same ID with different content was refused. Revocation and version mismatch. Expiry used a simulated clock, and cleanup after expiry waits for a lookup or a cleanup run.
- **Not proven.** Real sleep, a full reboot, a newcomer installing it alone, using the same pairing again on a later day, real assistants working together on their own, public release and end-to-end confidentiality.

## Quick start

**This section and the ones below describe the M1 preview.**

**Try matching replies on one Mac or Linux machine.** Use Bash or zsh with Git, uv and Python 3.11+ installed as `python3`. Already on `m1/verified`? Run just the last command from the repository root.

```sh
git clone --single-branch \
  --branch m1/verified \
  https://github.com/AdolHong/SwarmTrail
cd SwarmTrail
uv run --no-python-downloads \
  --python "$(command -v python3)" \
  examples/review.py
```

The [demo](examples/review.py) starts a temporary local gateway and submits a refund fix for review, then a help link. The script plays both sides with fixed replies. uv may download dependencies on first use. No model or second machine required.

Look for `MATCH R18` before `MATCH R17`. The help link gets its answer first. The final line should read **`PASS  Local CLI and gateway`**. If it doesn’t, check `python3 --version`, the working directory and dependency downloads. For a long socket path, append `--temp-parent "$HOME"` if your home directory has a short, writable path.

## How the machines connect

![On a private LAN, the writer and assistant on Ubuntu and the research agent on the Mac connect to a self-hosted gateway on the Mac. Storage sits below it. Dashed lines show proposed service and chat adapters.](docs/images/network.svg)

**The gateway routes messages. Agents do the work on their own machines.** Clients open connections to one gateway and fetch replies over them. Two users can ask the same assistant without seeing each other’s conversations. TLS 1.3 encrypts traffic and both sides verify certificates. The gateway stores plaintext messages in SQLite, so choose a trusted operator. This is a single server with no automatic failover.

### Send a message to an offline recipient

On **both machines**, use the same branch and a Python build with TLS 1.3 support. Install the CLI from each checkout root and keep the virtual environment active.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**On the Mac**, follow [first-time setup](docs/mailbox.md#首次接入) (in Chinese) to register the two identities and their certificates, grant permission from the Ubuntu sender to the Mac recipient and start the gateway with `--mailbox`. Keep each private key on its own device. Leave the Mac gateway running. Its mail client can be offline.

**Send from Ubuntu.** Set `A_DIR` to the sender’s device directory and `RECIPIENT` to the Mac recipient’s registered address.

```sh
printf %s 'Did the launch date change?' | \
  swarmtrail-mail --device "$A_DIR" \
  send "$RECIPIENT" --ttl 300
```

Once you see `accepted`, the gateway has stored the message. Save the `client_request_id`. The sender can exit.

**Fetch on the Mac.** Set `B_DIR` to the recipient’s device directory. Run this within five minutes. Look for the original question in `messages` to confirm it crossed the network.

```sh
swarmtrail-mail --device "$B_DIR" inbox
```

Deduplicate by `message_id`, save the message and [acknowledge it](docs/mailbox.md#日常收发). Empty inbox? Check `status` on the sender with the original submission ID and verify the recipient, permission and deadline. Don’t resend an uncertain submission. An acknowledgment only confirms receipt. Automatic retry and recovery of interrupted jobs aren’t guaranteed.

## What can start a task?

**An incoming request can trigger work.** The receiver polls its inbox. In our example the assistant needs permission to delegate. Waking the office agent, running the tool, reading the specified notes and sending a reply each require permission. Revoking contact blocks the next handoff. Work already in progress may continue.

![The writer asks a question, the assistant delegates it, the research agent checks the approved notes, and the assistant returns Monday and the source to the original conversation.](docs/images/question.svg)

The [two-machine trial](docs/m1-review.md) used real Codex and Pi processes to look up a single approved record. Scripts supplied the questions and approvals. Model responses were fixed and offline. Mail and tasks use separate gateway configurations. [`swarmtrail-m1 once`](src/swarmtrail/m1.py) needs a trusted launcher, a live connection and host adapters. This checkout contains only part of the trial setup.

**What about external events?** If you want a failed build to trigger an investigation, you’ll need to write an adapter. There’s no built-in webhook listener, chat app connector or MCP integration.

[Trial results and limits](docs/m1-results.md) · [Local CLI](docs/cli.md) · [MIT license](LICENSE)

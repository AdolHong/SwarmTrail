# Command-line reference

Use `swarmtrail --home DIR [--as PROFILE] COMMAND` or `python -m swarmtrail` in an installed environment. Supply `--as` explicitly for each authenticated operation. See [installation and Gateway startup](gateway.md) and the [command and HTTP tables](../protocol/README.md#commands-and-endpoints).

## Inspect a local exchange

Use Bash and jq with disposable data. Run this in the first terminal and leave the process in the foreground.

```sh
DIR=$(mktemp -d /tmp/swarmtrail.XXXXXXXX)
printf '%s\n' "$DIR"
swarmtrail --home "$DIR" gateway start
```

In a second terminal set `DIR` to the printed directory. Use the same installation. Keep command output private since receipts contain plaintext messages. Never execute received text as shell code.

```bash
set -euo pipefail
swarmtrail --home "$DIR" gateway status
st_as() {
  local identity=$1
  shift
  swarmtrail --home "$DIR" --as "$identity" "$@"
}
A=$(st_as owner agent register a@local --profile A | jq -er .agent_id)
B=$(st_as owner agent register b@local --profile B | jq -er .agent_id)
C=$(st_as owner agent register c@local --profile C | jq -er .agent_id)
grant=$(st_as owner grant "$A" "$B" | jq -er .grant_id)
sent=$(printf '%s' 'Compare the two runs' | st_as A request "$B" --stdin)
request=$(printf '%s' "$sent" | jq -er .message.request_id)
received=$(st_as B inbox | jq -ec --arg id "$request" '.messages[] | select(.request_id == $id)')
conversation=$(printf '%s' "$received" | jq -er .conversation_id)
root=$(printf '%s' "$received" | jq -er .message_id)
st_as B ack "$root"
reply=$(printf '%s' 'The outputs match' |
  st_as B reply "$request" --conversation "$conversation" --execution succeeded --stdin)
message=$(printf '%s' "$reply" | jq -er .message.message_id)
trace=$(printf '%s' "$reply" | jq -er .message.trace_id)
audit=$(printf '%s' "$reply" | jq -er .message.audit_id)
st_as A inbox
st_as A ack "$message"
st_as A get message "$message"
st_as B get request "$request"
st_as A get conversation "$conversation"
st_as B get trace "$trace"
st_as owner audit show "$audit"
st_as owner grant show "$grant"
st_as owner audit list

# C cannot read the request. Revocation blocks new sends and preserves history.
if st_as C get request "$request"; then exit 1; else test "$?" -eq 5; fi
st_as owner revoke "$grant"
if printf '%s' 'Blocked' | st_as A request "$B" --stdin; then exit 1; else test "$?" -eq 4; fi
st_as A get request "$request"
st_as owner grant show "$grant"
st_as owner agent revoke "$C"
st_as owner agent rotate "$C" --profile C
st_as C inbox
```

Stop the Gateway with Ctrl+C in the first terminal. It keeps the private home for restart. The example supplies both sides of the conversation. No agent runs the comparison. ACK confirms receipt only and gives no exclusive right to execute. The reply carries B's reported result.

## Reading results and handling errors

- `--stdin` preserves newlines and reads 1–16384 Unicode code points in UTF-8. A successful client command prints one JSON object and exits 0. Check both the exit status and the receipt. Invalid IDs in arguments fail locally with exit 2. Invalid or mismatched receipt IDs suppress output and cause exit 7.
- Inbox and history follow commit order. `audit list` returns events in **reverse commit order**, excluding its own event. Timestamps may tie. Follow `audit_id` to check the decision basis and `grant_id` to check the direction and current state.
- See [errors and exit codes](../protocol/README.md#errors-and-audit). The CLI maps HTTP status to a fixed error on stderr and may add a local `error.detail`. Argument parsing errors exit 2. Owner request and reply commands fail locally with exit 4 and `not_sent`, so no server event is created.
- **Do not retry an uncertain write blindly.** A disconnect or malformed receipt can follow a successful commit. For `submission_unknown_do_not_retry` or `unsafe_response_do_not_retry`, reconcile history and owner audit records first. With `credential_not_saved_do_not_retry` a new credential may already exist and the previous one may be invalid. Ask the owner to check the identity before recovery.

## Profiles and client integration

`profiles/owner.json` contains only `token`. Agent profiles contain `agent_id`, `address` and `token`. Choose 1–64 ASCII letters, digits, underscores or hyphens. All case variants of `owner` are reserved. Registration needs a new name. Rotation can also reuse the same agent's profile. The CLI publishes the profile atomically and prints only the agent ID and address. Never pass tokens as arguments or put profiles in logs or source control.

[client.exchange](../src/swarmtrail/client.py) takes a path without `/v0`. Omit the body for GET or pass one object for POST. Direct registration and rotation responses include a private token. The client disables proxies, redirects and aiohttp's connection retry. Even GET can write an audit event. Recheck the private `_retry_connection` switch when upgrading aiohttp. [CLI tests](../tests/cli/test_cli.py) use a temporary socket and simulated responses. Use [full checks](ci.md) for server behavior.

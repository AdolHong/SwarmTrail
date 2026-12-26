# Protocol checks

Run from the repository root with Python 3.11 and cached script dependencies. See [offline setup](../../docs/ci.md#run-locally).

```sh
python3 -B tests/protocol/test_contract.py -v
uv run --offline --no-project --no-python-downloads --python 3.11 tests/protocol/check_schema.py -v
uv run --offline --no-project --no-python-downloads --python 3.11 protocol/probe.py
```

- [Cross-step checks](test_contract.py) use the standard library to follow each [fixture](../../protocol/fixtures/) from an empty history. They check authenticated actors, grant direction, reply order, ACK and execution state, revocation, complete inbox and history results, and audit references. In-memory mutations exercise mismatched parents, grants, conversations, traces, recipients, results and decisions.
- [Schema tests](check_schema.py) validate [Draft 2020-12 scenario structure](../../protocol/m0.schema.json) with local references. Negative cases include invalid timestamps, IDs with newlines, unexpected fields, text in audit events, host session fields, and resource IDs in denials.
- The [probe](../../protocol/probe.py) checks socket mode 0600, refusal of a second bind, a local HTTP round trip and a committed SQLite row after reopen. It uses a temporary directory without a TCP listener.

When adding a fixture, document the behavior in the [interface reference](../../protocol/README.md) and keep operations replayable. Extend structural and cross-step checks together. Use [acceptance tests](../acceptance/README.md) for live authentication, access control and restart.

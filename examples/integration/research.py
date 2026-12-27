"""Fixed local ADO-35 worker, launched only from the trusted ADO-22 start hook."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from swarmtrail.receiver_endpoint import Context, Endpoint, Permissions, Rules
from swarmtrail.receiver_import import Sources


def main():
    data = json.load(sys.stdin)
    rules = Rules(**data["rules"])
    rights = data["rights"]
    allowed = Permissions(rights["communicate"], rights["wake"], rights["execute"],
                          rules.scope in rights["records"])
    endpoint = Endpoint(Path("claims"), rules, Sources((int(sys.argv[2]), "charts.json")))
    ctx = Context(sys.argv[1], rules.target, True)
    answer = endpoint.handle(ctx, data["payload"], allowed)
    execution = endpoint.inspect(ctx)["execution"]
    print(json.dumps(asdict(answer)))
    # A refused scope has no lookup. Keep a distinct nonzero endpoint exit.
    return 3 if answer.state == "denied" else execution.get("exit_code", 1)


if __name__ == "__main__":
    raise SystemExit(main())

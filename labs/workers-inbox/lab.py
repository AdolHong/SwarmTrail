"""Local, single-experiment setup. No provider token or live endpoint goes in Git."""
import argparse
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
WORK = ROOT / ".local"
STATE = Path.home() / ".local/share/swarmtrail/workers-lab"
VERSION = "2026-08-01"


def ensure_private(folder):
    folder.mkdir(0o700, exist_ok=True, parents=True)
    st = folder.lstat()
    if st.st_mode != stat.S_IFDIR | 0o700 or st.st_uid != os.getuid():
        raise SystemExit("Expected an owner-only directory")


def digest(value):
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).decode().rstrip("=")


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def setup(origin, pages):
    # Only newly allocated test project names on provider-owned hostnames.
    hit = re.fullmatch(r"https://(swarmtrail-lab-[a-f0-9]{10})\.[a-z0-9-]{1,63}\.workers\.dev", origin)
    if not hit:
        raise SystemExit("Expected the isolated Worker origin")
    name = hit[1]
    if pages and not re.fullmatch(r"https://" + name + r"(-[a-z0-9]+)?\.pages\.dev", pages):
        raise SystemExit("Pages must be the matching lab project")
    ensure_private(WORK)
    ensure_private(STATE)
    file = STATE / (name + ".json")
    if file.exists():
        raise SystemExit("Already initialized. Reuse the generated files or start a different lab.")
    end = (int(time.time()) + 7200) * 1000
    cfg = dict(name=name, origin=origin, pages=pages, end=end,
               operator=secrets.token_urlsafe(32), sender=secrets.token_urlsafe(32))
    write(file, cfg)
    write(WORK / "selected.json", dict(name=name))
    # Only send digests of high-entropy, short-lived capabilities to the provider.
    write(WORK / "bindings.json", dict(OPERATOR_HASH=digest(cfg["operator"]),
                                       SENDER_HASH=digest(cfg["sender"])))
    variables = {"ORIGIN":origin, "PAGES":pages, "END":str(end)}
    write(WORK / "worker.json", dict(
        name=name, main="../src/index.mjs", compatibility_date=VERSION, workers_dev=True,
        preview_urls=False, send_metrics=False, observability={"enabled":False}, vars=variables,
        durable_objects={"bindings":[{"name":"INBOX","class_name":"Inbox"}]},
        migrations=[{"tag":"v1", "new_sqlite_classes":["Inbox"]}]))
    if pages:
        path = WORK / "pages"
        assets = path / "upload"
        assets.mkdir(0o700, parents=True, exist_ok=True)
        (assets / "_worker.js").write_bytes((ROOT / "src/pages.mjs").read_bytes())
        write(path / "wrangler.json", dict(
            name=name, pages_build_output_dir="./upload", compatibility_date=VERSION,
            vars={"PAGES":pages, "END":str(end)},
            durable_objects={"bindings":[{"name":"INBOX","class_name":"Inbox","script_name":name}]}))
    print("Two-hour lab prepared. UTC end", time.strftime("%H:%M:%S",time.gmtime(end/1000)))


def current():
    ensure_private(WORK)
    ensure_private(STATE)
    name = json.loads((WORK / "selected.json").read_text())["name"]
    if not re.fullmatch("swarmtrail-lab-[a-f0-9]{10}", name):
        raise SystemExit("Expected a lab project")
    source = STATE / (name + ".json")
    if source.lstat().st_mode != stat.S_IFREG | 0o600 or source.stat().st_uid != os.getuid():
        raise SystemExit("Check the private credential file mode")
    return json.loads(source.read_text())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def control(cfg, op, pair=None):
    payload = {"op": op}
    if op == "approve":
        if not pair or not re.fullmatch("[a-f0-9]{16}", pair):
            raise SystemExit("Invalid pairing reference")
        payload["pair"] = pair
    req = urllib.request.Request(cfg["origin"] + "/control", data=json.dumps(payload).encode(),
        headers={"User-Agent":"SwarmTrail-Workers-Lab/0.1","Authorization":"Bearer " + cfg["operator"], "Content-Type":"application/json"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=15) as resp:
        return json.load(resp)


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cmds = cli.add_subparsers(dest="op", required=True)
    init = cmds.add_parser("setup")
    init.add_argument("origin")
    init.add_argument("--pages", default="")
    for action in ("approve","status","revoke"):
        cmds.add_parser(action)
    args = cli.parse_args()
    if args.op == "setup":
        setup(args.origin, args.pages)
    else:
        pair = getpass.getpass("Reference shown on your own consent page: ") if args.op == "approve" else None
        print(json.dumps(control(current(), args.op, pair), indent=2))

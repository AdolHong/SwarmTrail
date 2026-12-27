"""Pin one approved direct recipient in A's private home. No discovery or credentials."""

from contextlib import contextmanager
import hashlib
import json
import os
import re
import stat


_MESSAGES = {
    "confirmation_required": "尚未完成首次确认，请先核对收件地址。",
    "target_changed": "原收件人、设备或授权依据已变化，请停止并核对。",
    "not_authorized": "未获得该方向的有效授权，无法核对地址。",
    "unavailable": "无法安全核验收件信息，请停止操作。",
}


class AddressError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(_MESSAGES[code])


def _require(value, code="not_authorized"):
    if not value:
        raise AddressError(code)


def _address(value):
    _require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+", value))
    return value.lower()


def _id(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value)


def _live(data):
    return (data.get("online") is True and type(data.get("generation")) is int
            and data["generation"] > 0)


def _resolve(client, address):
    # Reject any address outside this authenticated approval without probing the server.
    try:
        me = client.identity.copy()
        _require(me.get("role") in ("a", "c") and _live(me) and me.get("target") == address)
        _require(_id(me.get("agent_id"), r"agt_[a-z0-9]{1,64}")
                 and _id(me.get("recipient_id"), r"agt_[a-z0-9]{1,64}")
                 and _id(me.get("grant_id"), r"g_[a-z0-9]{1,64}")
                 and me["agent_id"] != me["recipient_id"]
                 and type(me.get("scope")) is str and me["scope"].strip())
        _require(all(_id(me.get(key), r"[a-z0-9][a-z0-9_-]{0,63}")
                     for key in ("device_id", "recipient_device_id")))
        _require(_address(me["address"]) == me["address"] != address)
        peer = client.call("resolve", address=address)
        grant = peer["grant"]
        _require(grant["active"] is True and grant["sender_id"] == me["agent_id"]
                 and grant["recipient_id"] == peer["agent_id"]
                 and _id(grant["grant_id"], r"g_[a-z0-9]{1,64}")
                 and client.identity == me)
        _require(peer["address"] == address and peer["agent_id"] == me["recipient_id"]
                 and peer["device_id"] == me["recipient_device_id"]
                 and grant["grant_id"] == me["grant_id"], "target_changed")
        _require(_live(peer), "unavailable")
        stable = [me[key] for key in ("address", "agent_id", "device_id", "target",
                                      "recipient_id", "recipient_device_id", "grant_id", "scope")]
        if me["role"] == "c":
            stable.append("c")  # Keep existing A pins valid, never reuse one for C.
        pin = hashlib.sha256(json.dumps(stable).encode("ascii")).digest()
        return pin, peer, me
    except AddressError:
        raise
    except Exception:
        # Resolve is read-only. Discovery, hidden targets and missing proof look alike.
        raise AddressError("not_authorized") from None


@contextmanager
def _private(path, parent=None):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
    try:
        info = os.fstat(fd)
        _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
                 "unavailable")
        yield fd
    finally:
        os.close(fd)


def _read(directory):
    fd = os.open("pin", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        _require(info.st_mode == stat.S_IFREG | 0o600 and info.st_uid == os.getuid()
                 and info.st_nlink == 1 and info.st_size == 32, "unavailable")
        pin = os.read(fd, 33)
        _require(len(pin) == 32, "unavailable")
        return pin
    finally:
        os.close(fd)


def _checked(home, client, address, confirm=None):
    pin, peer, me = _resolve(client, address)
    try:
        with _private(home) as root:
            # An incomplete or damaged pin directory must not reopen enrollment.
            try:
                os.stat(".recipient", dir_fd=root, follow_symlinks=False)
            except FileNotFoundError:
                _require(callable(confirm) and confirm(address) is True, "confirmation_required")
                fresh, peer, me = _resolve(client, address)
                _require(fresh == pin, "target_changed")
                os.mkdir(".recipient", mode=0o700, dir_fd=root)
                with _private(".recipient", root) as directory:
                    fd = os.open("pin", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
                    try:
                        _require(os.write(fd, pin) == len(pin), "unavailable")
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    os.fsync(directory)
                os.fsync(root)
            with _private(".recipient", root) as directory:
                _require(_read(directory) == pin, "target_changed")
    except OSError:
        raise AddressError("unavailable") from None
    return pin, peer, me


def check(home, client, address, *, confirm=None):
    """Return the approved address. Only a first check may prompt with this address."""
    address = _address(address)
    _checked(home, client, address, confirm)
    return address


def guard(home, client, address):
    """Wrap the same authenticated stream for the original controlled ask path."""
    address = _address(address)
    pin, _, me = _checked(home, client, address)
    return _Guard(home, client, address, pin, me)


class _Guard:
    def __init__(self, home, client, address, pin, me):
        self._home, self._client, self._address = home, client, address
        self._pin, self._me = pin, me

    @property
    def identity(self):
        return self._me.copy()

    @property
    def generation(self):
        return self._me["generation"]

    def close(self):
        self._client.close()

    def call(self, op, **fields):
        if op == "resolve":
            _require(set(fields) == {"address"} and _address(fields["address"]) == self._address)
        elif op == "submit":
            _require(fields.get("recipient_id") == self._me["recipient_id"]
                     and fields.get("expected_grant_id") == self._me["grant_id"]
                     and type(fields.get("payload")) is dict
                     and fields["payload"].get("scope") == self._me["scope"], "target_changed")
        else:
            _require(op in ("result", "history", "confirm", "bound_mapping"))
            return self._client.call(op, **fields)
        pin, peer, me = _checked(self._home, self._client, self._address)
        _require(pin == self._pin and me == self._me, "target_changed")
        if op == "resolve":
            return peer
        # Preserve the gateway's exact receipt or uncertain-write exception. No retry.
        return self._client.call("submit", **fields)

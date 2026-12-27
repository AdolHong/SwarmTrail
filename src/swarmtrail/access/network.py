"""Pure listener policy. Only numeric, canonical IPv4 endpoints are accepted."""

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network

from .client import HOST, private_ip


@dataclass(frozen=True)
class Listener:
    port: int
    enable_private: bool = False
    bind_ip: str | None = None
    allow_peer: tuple[str, ...] = ()
    host: str = field(init=False)
    networks: tuple[IPv4Network, ...] = field(init=False)

    def __post_init__(self):
        if (type(self.enable_private) is not bool or type(self.port) is not int
                or not 0 <= self.port <= 65535 or type(self.allow_peer) is not tuple):
            raise ValueError("invalid listener configuration")
        if not self.enable_private:
            if self.bind_ip is not None or self.allow_peer:
                raise ValueError("private settings require explicit opt-in")
            host, nets = HOST, (IPv4Network(HOST),)
        else:
            host = private_ip(self.bind_ip)
            if not self.port or not self.allow_peer:
                raise ValueError("private listener requires a fixed port and peer list")
            nets = tuple(_peer_network(value) for value in self.allow_peer)
        object.__setattr__(self, "host", host)
        object.__setattr__(self, "networks", nets)

    def accepts(self, peer) -> bool:
        # Only the accepted socket's peername is authoritative.
        if not isinstance(peer, tuple) or len(peer) != 2 or type(peer[0]) is not str:
            return False
        try:
            address = IPv4Address(peer[0])
        except ValueError:
            return False
        return any(address in net for net in self.networks)


def _peer_network(value: str) -> IPv4Network:
    if type(value) is not str:
        raise ValueError("expected a private IPv4 CIDR")
    net = IPv4Network(value, strict=True)
    if str(net) != value or net.prefixlen < 24:
        raise ValueError("expected a canonical /24 through /32")
    private_ip(str(net.network_address))
    private_ip(str(net.broadcast_address))
    return net

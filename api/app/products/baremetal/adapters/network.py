"""NetworkAdapter (programme B.3): per-tenant overlays enforced at the host.

The mock is a fabric reachability model: a host's ports carry exactly one overlay (a VXLAN VNI on the DPU for Ethernet,
a partition key for InfiniBand) and two hosts can exchange traffic only when their overlays match. Hosts with no
tenant overlay sit in the provisioning network, which tenant hosts cannot reach. BlueField DPU (host-based
networking), Cisco Nexus Hyperfabric and InfiniBand UFM are partner systems and not built here.
"""
from typing import Protocol

from .... import config

PROVISIONING = "provisioning"


class NetworkAdapter(Protocol):
    def attach(self, host_id: str, vni: int, pkey: int) -> None: ...   # put the host's ports in the tenant overlay
    def detach(self, host_id: str) -> None: ...                         # back to the provisioning network
    def reachable(self, src_host_id: str, dst_host_id: str) -> bool: ...  # a probe from one host to another


class MockFabric:
    def __init__(self) -> None:
        self.ports: dict[str, tuple] = {}     # host id -> ("tenant", vni, pkey) or ("provisioning",)
        self.calls: list[tuple] = []

    def attach(self, host_id, vni, pkey):
        self.calls.append(("attach", host_id, vni, pkey))
        self.ports[host_id] = ("tenant", vni, pkey)

    def detach(self, host_id):
        self.calls.append(("detach", host_id))
        self.ports[host_id] = (PROVISIONING,)

    def reachable(self, src_host_id, dst_host_id):
        a, b = self.ports.get(src_host_id, (PROVISIONING,)), self.ports.get(dst_host_id, (PROVISIONING,))
        if a[0] != "tenant" or b[0] != "tenant":
            return False                       # provisioning hosts are reachable only from the platform, not tenants
        return a[1] == b[1] and a[2] == b[2]   # same VXLAN VNI and same InfiniBand partition key


class NotBuiltNetwork:
    def __init__(self, which: str) -> None:
        self.which = which

    def __getattr__(self, name):
        refs = {"bluefield": "NVIDIA BlueField DPU host-based networking (DOCA HBN) API and DPU hardware",
                "cisco": "Cisco Nexus Hyperfabric API reference and fabric access",
                "ufm": "NVIDIA UFM API access on an InfiniBand fabric"}
        raise NotImplementedError(f"{self.which} network adapter is blocked until {refs[self.which]} is available (B.3)")


_instance = None


def get_network() -> NetworkAdapter:
    global _instance
    if _instance is None:
        kind = config.BM_NETWORK_ADAPTER
        _instance = NotBuiltNetwork(kind) if kind in ("bluefield", "cisco", "ufm") else MockFabric()
    return _instance

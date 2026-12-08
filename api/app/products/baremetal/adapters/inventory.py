"""InventoryAdapter (programme B.1): the source of truth for racks, hosts, serials and addresses.

`netbox` reads NetBox's REST API (`/api/dcim/racks/`, `/api/dcim/devices/`) with a token header and writes the
lifecycle state back to a device custom field, so NetBox and the lifecycle manager stay in step. The mock holds a
fleet made from BAREMETAL_MOCK_FLEET.
"""
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from .... import config

SERVER_TYPES = {"H200": "HGX-H200-8GPU", "H100": "HGX-H100-8GPU", "B200": "HGX-B200-8GPU"}


@dataclass
class Device:
    inventory_id: str
    name: str
    serial: str
    site: str
    rack: str
    bmc_address: str
    gpu_type: str
    gpu_count: int
    server_type: str
    status: str = "active"


@dataclass
class Rack:
    inventory_id: str
    name: str
    site: str


class InventoryAdapter(Protocol):
    def racks(self) -> list[Rack]: ...
    def devices(self) -> list[Device]: ...
    def set_lifecycle_state(self, inventory_id: str, state: str) -> None: ...


class MockInventory:
    """A fleet of `count` servers per GPU type, two racks per type, BMCs on a management subnet."""

    def __init__(self, fleet: str | None = None) -> None:
        self.states: dict[str, str] = {}
        self.items: list[Device] = []
        n = 0
        for part in filter(None, (fleet if fleet is not None else config.BAREMETAL_MOCK_FLEET).split(",")):
            gpu, count = part.split(":")
            for i in range(int(count)):
                n += 1
                self.items.append(Device(inventory_id=str(n), name=f"{gpu.lower()}-{i + 1:02d}", serial=f"SN-{gpu}-{i + 1:04d}",
                                         site="syd1", rack=f"syd1-{gpu.lower()}-r{i // 4 + 1}", bmc_address=f"10.10.{n // 250}.{n % 250 + 1}",
                                         gpu_type=gpu, gpu_count=8, server_type=SERVER_TYPES.get(gpu, gpu)))

    def racks(self):
        seen = {}
        for d in self.items:
            seen.setdefault(d.rack, Rack(d.rack, d.rack, d.site))
        return list(seen.values())

    def devices(self):
        return list(self.items)

    def set_lifecycle_state(self, inventory_id, state):
        self.states[inventory_id] = state


def _name(obj) -> str:
    return (obj or {}).get("name") or (obj or {}).get("display") or ""


def _gpu_type(dev: dict) -> str:
    cf = dev.get("custom_fields") or {}
    if cf.get("gpu_type"):
        return cf["gpu_type"]
    m = re.search(r"(H200|H100|B200|GB200|B300)", ((dev.get("device_type") or {}).get("model") or ""))
    return m.group(1) if m else ""


class NetBoxInventory:
    """NetBox REST client. Devices are filtered by role (NETBOX_DEVICE_ROLE). The BMC address is the device's
    out-of-band IP (`oob_ip`, NetBox 4) or the `bmc_address` custom field; the GPU type and count come from custom
    fields `gpu_type` and `gpu_count`, else from the device type's model name."""

    def __init__(self, url: str | None = None, token: str | None = None, role: str | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.role = role or config.NETBOX_DEVICE_ROLE
        self.http = httpx.Client(base_url=(url or config.NETBOX_URL).rstrip("/"), transport=transport, timeout=30,
                                 headers={"Authorization": f"Token {token if token is not None else config.NETBOX_TOKEN}",
                                          "Accept": "application/json"})

    def _all(self, path: str, params: dict) -> list[dict]:
        """Follow NetBox's `next` links until the list ends."""
        out, r = [], self.http.get(path, params={**params, "limit": 100})
        while True:
            r.raise_for_status()
            body = r.json()
            out.extend(body["results"])
            if not body.get("next"):
                return out
            r = self.http.get(body["next"])

    def racks(self):
        return [Rack(str(r["id"]), r["name"], _name(r.get("site"))) for r in self._all("/api/dcim/racks/", {})]

    def devices(self):
        out = []
        for d in self._all("/api/dcim/devices/", {"role": self.role}):
            cf = d.get("custom_fields") or {}
            oob = (d.get("oob_ip") or {}).get("address") or cf.get("bmc_address") or ""
            out.append(Device(inventory_id=str(d["id"]), name=d.get("name") or "", serial=d.get("serial") or "",
                              site=_name(d.get("site")), rack=_name(d.get("rack")), bmc_address=oob.split("/")[0],
                              gpu_type=_gpu_type(d), gpu_count=int(cf.get("gpu_count") or 8),
                              server_type=(d.get("device_type") or {}).get("model") or "",
                              status=((d.get("status") or {}).get("value") or "active")))
        return out

    def set_lifecycle_state(self, inventory_id, state):
        r = self.http.patch(f"/api/dcim/devices/{inventory_id}/", json={"custom_fields": {"lifecycle_state": state}})
        r.raise_for_status()


_instance = None


def get_inventory() -> InventoryAdapter:
    global _instance
    if _instance is None:
        _instance = NetBoxInventory() if config.BM_INVENTORY_ADAPTER == "netbox" else MockInventory()
    return _instance

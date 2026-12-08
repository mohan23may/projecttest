"""DcimAdapter (programme B.1: NetBox is the source of truth for sites, racks, devices and power) and live power and
thermal readings.

`netbox` reads NetBox's DCIM REST API with the same client and paging as the bare-metal inventory adapter:
`/api/dcim/sites/`, `/api/dcim/racks/` (`location` as the room, `u_height`, `status`, custom fields
`cooling`, `cooling_kw`, `row`), `/api/dcim/device-types/` (`u_height`), `/api/dcim/devices/?rack_id=` (`position`,
`face`), `/api/dcim/power-panels/`, `/api/dcim/power-feeds/` (`voltage`, `amperage`, `phase`, `max_utilization`) and
`/api/dcim/power-ports/` (`allocated_draw`, `maximum_draw`). A feed's available power is computed the way NetBox
does: volts x amps x max_utilization / 100, times 1.732 for three-phase.

`mock` builds a plausible data centre: one site per catalogue region, halls, rows, racks of 48U, A and B three-phase
feeds per rack, every bare-metal host from the inventory and the nodes behind the platform's GPU pools placed at U
positions. Readings (`MockReadings`) are mock; `RedfishReadings` reads a host's `Chassis/{id}/Power`
(`PowerControl[].PowerConsumedWatts`) and `Chassis/{id}/Thermal` (`Temperatures[]` with `PhysicalContext` `Intake`),
or the newer `Chassis/{id}/EnvironmentMetrics` (`PowerWatts.Reading`) when Power is absent.
"""
import hashlib
import math
from contextlib import closing
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from .. import config

SQRT3 = 1.732          # NetBox's constant for three-phase available power

# Maximum system power of one 8-GPU server, used to plan rack power and cooling. Sources: NVIDIA DGX H100 and DGX
# H200 user guides and data sheets ("~10.2 kW max"), DGX B200 data sheet ("~14.3 kW max"); L40S is an estimate for an
# 8-GPU 4U OEM server (8 x 350 W GPUs plus two CPUs; vendor data sheets list about 3 to 4 kW). Non-GPU power (CPUs,
# NICs, NVSwitch, fans) is the envelope minus 8 x the GPU board limit; idle non-GPU draw is about a third of that.
SERVER_ENVELOPES = {
    "H100": {"max_w": 10200, "u_height": 8, "nongpu_idle_w": 1600, "model": "HGX H100 8-GPU (8U)"},
    "H200": {"max_w": 10200, "u_height": 8, "nongpu_idle_w": 1600, "model": "HGX H200 8-GPU (8U)"},
    "B200": {"max_w": 14300, "u_height": 10, "nongpu_idle_w": 2200, "model": "HGX B200 8-GPU (10U)"},
    "L40S": {"max_w": 3800, "u_height": 4, "nongpu_idle_w": 450, "model": "8x L40S PCIe server (4U, estimate)"},
}
SWITCHES = [("mgmt", 47, 150), ("leaf", 48, 750)]   # (role, U, max W): 1U management and leaf switches at the top
SERVER_TOP_U = 46

# Rack types. Capacity is one feed's available power (A and B feeds each carry the whole rack: 2N); cooling is what
# the rack's heat removal is rated for. rdhx: air-cooled servers behind a rear-door heat exchanger; liquid:
# direct-to-chip cooling with an in-row coolant distribution unit.
RACK_TYPES = {
    "air": {"u_height": 42, "voltage": 415, "amperage": 63, "max_utilization": 80, "cooling_kw": 30.0},
    "rdhx": {"u_height": 48, "voltage": 415, "amperage": 100, "max_utilization": 80, "cooling_kw": 50.0},
    "liquid": {"u_height": 48, "voltage": 415, "amperage": 250, "max_utilization": 80, "cooling_kw": 130.0},
}
# ASHRAE TC 9.9 thermal guidelines: recommended inlet 18 to 27 C; allowable for class A1 15 to 32 C.
ASHRAE_RECOMMENDED = (18.0, 27.0)
ASHRAE_ALLOWABLE_A1 = (15.0, 32.0)


def available_w(voltage: float, amperage: float, max_utilization: float, phase: str) -> float:
    kva = abs(voltage) * amperage * (max_utilization / 100)
    return round(kva * SQRT3) if phase == "three-phase" else round(kva)


@dataclass
class Site:
    id: str
    name: str
    slug: str
    region: str            # catalogue region id
    status: str = "active"


@dataclass
class Rack:
    id: str
    name: str
    site_id: str
    room: str
    row: str
    u_height: int
    status: str
    cooling: str
    cooling_kw: float


@dataclass
class Device:
    id: str
    name: str
    rack_id: str
    position: int | None       # lowest U it occupies
    face: str
    u_height: int
    role: str                  # gpu-server | pool-node | switch
    serial: str = ""
    gpu_type: str = ""
    gpu_count: int = 0
    max_draw_w: float = 0


@dataclass
class PowerFeed:
    id: str
    name: str
    rack_id: str
    panel: str
    leg: str                   # A | B
    voltage: float
    amperage: float
    phase: str
    max_utilization: float

    @property
    def available_w(self) -> float:
        return available_w(self.voltage, self.amperage, self.max_utilization, self.phase)


@dataclass
class Snapshot:
    sites: list[Site] = field(default_factory=list)
    racks: list[Rack] = field(default_factory=list)
    devices: list[Device] = field(default_factory=list)
    feeds: list[PowerFeed] = field(default_factory=list)


@dataclass
class Node:
    """A GPU server the mock places: a bare-metal host or a node behind a platform GPU pool."""
    name: str
    serial: str
    region: str
    site: str                  # inventory site slug, when known
    rack: str                  # inventory rack name, when known
    gpu_type: str
    gpu_count: int
    role: str                  # gpu-server | pool-node


@dataclass
class RegionIn:
    id: str
    name: str


class DcimAdapter(Protocol):
    def snapshot(self, regions: list[RegionIn], nodes: list[Node]) -> Snapshot: ...


def _h(*parts) -> float:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def site_slug(region_id: str) -> str:
    """au-syd-1 -> syd1: the slug the inventory uses for the site."""
    parts = region_id.split("-")
    return f"{parts[1]}{parts[2]}" if len(parts) == 3 else region_id


def rack_type_for(gpu_type: str) -> str:
    return "liquid" if gpu_type == "B200" else "rdhx"


def fits(rt: dict, used_u: int, server_u: int, power_w: float, server_w: float, heat_w: float) -> bool:
    cap = available_w(rt["voltage"], rt["amperage"], rt["max_utilization"], "three-phase")
    return (used_u + server_u <= SERVER_TOP_U and power_w + server_w <= cap and heat_w + server_w <= rt["cooling_kw"] * 1000)


class MockDcim:
    """Lays out the fleet the way a facilities team would: servers bottom-up in 48U racks, as many per rack as space,
    feed power and cooling allow (with the maximum system power of each server), a hall for rear-door cooled racks
    and one for liquid-cooled racks, and two empty racks per site for growth. Inventory racks (`Node.rack`) are kept."""

    def snapshot(self, regions, nodes):
        snap = Snapshot()
        for r in regions:
            slug = site_slug(r.id)
            snap.sites.append(Site(f"site-{slug}", f"{r.name} DC1", slug, r.id))
        by_site = {s.slug: s for s in snap.sites}
        region_site = {s.region: s for s in snap.sites}
        racks: dict[str, dict] = {}        # rack name -> layout state

        def new_rack(site: Site, name: str, kind: str, row: str) -> dict:
            rt = RACK_TYPES[kind]
            rack = Rack(f"rack-{name}", name, site.id, "Hall 2" if kind == "liquid" else "Hall 1", row, rt["u_height"],
                        "active", kind, rt["cooling_kw"])
            snap.racks.append(rack)
            for leg in ("A", "B"):
                snap.feeds.append(PowerFeed(f"feed-{name}-{leg}", f"{name}-{leg}", rack.id, f"{site.slug}-pp-{leg}", leg,
                                            rt["voltage"], rt["amperage"], "three-phase", rt["max_utilization"]))
            racks[name] = {"rack": rack, "rt": rt, "u": 0, "w": sum(w for _, _, w in SWITCHES), "heat": sum(w for _, _, w in SWITCHES),
                           "site": site, "kind": kind, "servers": 0}
            for role, u, w in SWITCHES:
                snap.devices.append(Device(f"dev-{role}-{name}", f"{role}-{name}", rack.id, u, "front", 1, "switch",
                                           max_draw_w=w))
            return racks[name]

        def place(state: dict, n: Node) -> None:
            env = SERVER_ENVELOPES.get(n.gpu_type, SERVER_ENVELOPES["H100"])
            state["u"] += env["u_height"]
            state["w"] += env["max_w"]
            state["heat"] += env["max_w"]
            state["servers"] += 1
            snap.devices.append(Device(f"dev-{n.name}", n.name, state["rack"].id, state["u"] - env["u_height"] + 1, "front",
                                       env["u_height"], n.role, n.serial, n.gpu_type, n.gpu_count, env["max_w"]))

        counters: dict[tuple, int] = {}
        for n in sorted(nodes, key=lambda n: (n.role != "gpu-server", n.region, n.gpu_type, n.rack, n.name)):
            site = by_site.get(n.site) or region_site.get(n.region) or snap.sites[0]
            env = SERVER_ENVELOPES.get(n.gpu_type, SERVER_ENVELOPES["H100"])
            kind = rack_type_for(n.gpu_type)
            state = racks.get(n.rack) if n.rack else None
            if n.rack and state is None:
                state = new_rack(site, n.rack, kind, "A")
            if state is None or not fits(state["rt"], state["u"], env["u_height"], state["w"], env["max_w"], state["heat"]):
                if n.rack and state is not None:
                    pass                    # an inventory rack is kept even when it is over its planned load
                else:
                    key = (site.slug, n.gpu_type, n.role)
                    candidates = [s for s in racks.values() if s.get("key") == key]
                    state = next((s for s in candidates if fits(s["rt"], s["u"], env["u_height"], s["w"], env["max_w"], s["heat"])), None)
                    if state is None:
                        counters[key] = counters.get(key, 0) + 1
                        prefix = "gs" if n.role == "gpu-server" else "pn"
                        state = new_rack(site, f"{site.slug}-{prefix}-{n.gpu_type.lower()}-{counters[key]:02d}", kind, "B")
                        state["key"] = key
            place(state, n)
        for site in snap.sites:
            for kind in ("rdhx", "liquid"):
                rt = RACK_TYPES[kind]
                name = f"{site.slug}-spare-{kind}-01"
                rack = Rack(f"rack-{name}", name, site.id, "Hall 2" if kind == "liquid" else "Hall 1", "C", rt["u_height"],
                            "reserved", kind, rt["cooling_kw"])
                snap.racks.append(rack)
                for leg in ("A", "B"):
                    snap.feeds.append(PowerFeed(f"feed-{name}-{leg}", f"{name}-{leg}", rack.id, f"{site.slug}-pp-{leg}", leg,
                                                rt["voltage"], rt["amperage"], "three-phase", rt["max_utilization"]))
        return snap


# ------------------------------------------------------------------------------------------ NetBox (real adapter)

def _id(obj) -> str:
    return str((obj or {}).get("id") or "")


def _value(obj, default="") -> str:
    if isinstance(obj, dict):
        return obj.get("value") or default
    return obj or default


class NetBoxDcim:
    """NetBox 4 DCIM client. Reuses the inventory adapter's HTTP client and `next`-link paging. Devices of every role
    are read rack by rack (`/api/dcim/devices/?rack_id=`) so switches and PDUs show in the elevation; a device's
    power is the sum of its power ports' `allocated_draw` (the budget), else `maximum_draw`, else the envelope for its
    GPU type. Racks carry custom fields `cooling` (air | rdhx | liquid), `cooling_kw` and `row`; sites carry
    `catalogue_region` (else the site's region slug)."""

    def __init__(self, url: str | None = None, token: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        from ..products.baremetal.adapters.inventory import NetBoxInventory
        self.client = NetBoxInventory(url=url, token=token, transport=transport)

    def _all(self, path: str, params: dict | None = None) -> list[dict]:
        return self.client._all(path, params or {})

    def snapshot(self, regions, nodes):
        snap = Snapshot()
        for s in self._all("/api/dcim/sites/"):
            cf = s.get("custom_fields") or {}
            region = cf.get("catalogue_region") or (s.get("region") or {}).get("slug") or s.get("slug", "")
            snap.sites.append(Site(_id(s), s["name"], s.get("slug", ""), region, _value(s.get("status"), "active")))
        heights = {_id(t): int(float(t.get("u_height") or 1)) for t in self._all("/api/dcim/device-types/")}
        draws: dict[str, list[float]] = {}
        for p in self._all("/api/dcim/power-ports/"):
            w = p.get("allocated_draw") or p.get("maximum_draw")
            if w:
                draws.setdefault(_id(p.get("device")), []).append(float(w))
        for r in self._all("/api/dcim/racks/"):
            cf = r.get("custom_fields") or {}
            cooling = cf.get("cooling") or "air"
            rack = Rack(_id(r), r["name"], _id(r.get("site")), (r.get("location") or {}).get("name") or "", cf.get("row") or "",
                        int(r.get("u_height") or 42), _value(r.get("status"), "active"), cooling,
                        float(cf.get("cooling_kw") or RACK_TYPES.get(cooling, RACK_TYPES["air"])["cooling_kw"]))
            snap.racks.append(rack)
            for d in self._all("/api/dcim/devices/", {"rack_id": rack.id}):
                dcf = d.get("custom_fields") or {}
                role = (d.get("role") or d.get("device_role") or {}).get("slug") or ""
                gpu_type = dcf.get("gpu_type") or ""
                env = SERVER_ENVELOPES.get(gpu_type)
                w = sum(draws.get(_id(d), [])) or (env["max_w"] if env else 0)
                pos = d.get("position")
                snap.devices.append(Device(_id(d), d.get("name") or "", rack.id, int(float(pos)) if pos is not None else None,
                                           _value(d.get("face"), "front"), heights.get(_id(d.get("device_type")), 1),
                                           "gpu-server" if gpu_type or role == config.NETBOX_DEVICE_ROLE else (role or "other"),
                                           d.get("serial") or "", gpu_type, int(dcf.get("gpu_count") or (8 if gpu_type else 0)), w))
        panels = {_id(p): p.get("name") or "" for p in self._all("/api/dcim/power-panels/")}
        for f in self._all("/api/dcim/power-feeds/"):
            if not f.get("rack"):
                continue
            leg = "B" if _value(f.get("type")) == "redundant" else "A"
            snap.feeds.append(PowerFeed(_id(f), f.get("name") or "", _id(f.get("rack")),
                                        panels.get(_id(f.get("power_panel")), (f.get("power_panel") or {}).get("name", "")),
                                        leg, float(f.get("voltage") or 0), float(f.get("amperage") or 0),
                                        _value(f.get("phase"), "single-phase"), float(f.get("max_utilization") or 80)))
        return snap


_instance = None


def get_dcim() -> DcimAdapter:
    global _instance
    if _instance is None:
        _instance = NetBoxDcim() if config.DCIM_ADAPTER == "netbox" else MockDcim()
    return _instance


# ------------------------------------------------------------------------------------------- live readings

class MockReadings:
    """Rack environment and PDU phase split. Inlet temperature is fixed per rack (20.5 to 24 C); the outlet rises
    with load. `set_rack` pins values for a rack (tests, demos): inlet_c, phase_skew (share moved onto L1)."""

    def __init__(self) -> None:
        self.overrides: dict[str, dict] = {}

    def set_rack(self, rack_id: str, **values) -> None:
        self.overrides.setdefault(rack_id, {}).update(values)

    def host(self, bmc_address: str) -> dict | None:
        return None                       # host power comes from the GPU telemetry model

    def rack(self, rack: Rack, it_w: float) -> dict:
        o = self.overrides.get(rack.id, {})
        inlet = o.get("inlet_c", round(20.5 + 3.5 * _h(rack.id, "inlet"), 1))
        frac = it_w / (rack.cooling_kw * 1000) if rack.cooling_kw else 0
        rise = {"liquid": 4 + 4 * frac, "rdhx": 8 + 8 * frac}.get(rack.cooling, 10 + 10 * frac)
        skew = o.get("phase_skew", 0.0)
        phases = {}
        for leg in ("A", "B"):
            raw = [1 + 0.05 * (_h(rack.id, leg, p) - 0.5) for p in (1, 2, 3)]
            raw[0] += skew * 3
            total = sum(raw)
            phases[leg] = [x / total for x in raw]
        return {"inlet_c": inlet, "outlet_c": round(inlet + rise, 1), "phase_shares": phases}


class RedfishReadings(MockReadings):
    """Host power and inlet temperature from the host's BMC (DMTF Redfish). Rack environment beyond the hosts (phase
    split) stays mock until the PDUs' own metrics are scraped."""

    def __init__(self, transport: httpx.BaseTransport | None = None, username: str | None = None,
                 password: str | None = None) -> None:
        super().__init__()
        self.transport = transport
        self.username = config.REDFISH_USERNAME if username is None else username
        self.password = config.REDFISH_PASSWORD if password is None else password

    def host(self, bmc_address):
        addr = bmc_address if "://" in bmc_address else f"https://{bmc_address}"
        base = addr.split("/redfish/v1", 1)[0]
        auth = (self.username, self.password) if self.username else None
        c = httpx.Client(base_url=base.rstrip("/"), auth=auth, verify=config.REDFISH_VERIFY_TLS, timeout=15,
                         transport=self.transport, trust_env=False, headers={"Accept": "application/json"})
        with closing(c):
            r = c.get("/redfish/v1/Chassis")
            r.raise_for_status()
            chassis = r.json()["Members"][0]["@odata.id"]
            body = c.get(chassis).json()
            power_w = inlet = None
            p = c.get((body.get("Power") or {}).get("@odata.id") or f"{chassis}/Power")
            if p.status_code == 200:
                ctl = p.json().get("PowerControl") or []
                vals = [x.get("PowerConsumedWatts") for x in ctl if x.get("PowerConsumedWatts") is not None]
                power_w = float(sum(vals)) if vals else None
            if power_w is None:
                e = c.get((body.get("EnvironmentMetrics") or {}).get("@odata.id") or f"{chassis}/EnvironmentMetrics")
                if e.status_code == 200:
                    power_w = ((e.json().get("PowerWatts") or {}).get("Reading"))
            t = c.get((body.get("Thermal") or {}).get("@odata.id") or f"{chassis}/Thermal")
            if t.status_code == 200:
                temps = t.json().get("Temperatures") or []
                intake = [x.get("ReadingCelsius") for x in temps if x.get("PhysicalContext") == "Intake"
                          or "inlet" in (x.get("Name") or "").lower()]
                intake = [x for x in intake if x is not None]
                inlet = min(intake) if intake else None
            return {"power_w": power_w, "inlet_c": inlet}


_readings = None


def get_readings() -> MockReadings:
    global _readings
    if _readings is None:
        _readings = RedfishReadings() if config.DCIM_READINGS_ADAPTER == "redfish" else MockReadings()
    return _readings


def reset() -> None:
    global _instance, _readings
    _instance = _readings = None


def phase_currents(power_w: float, shares: list[float], voltage: float = 415) -> list[float]:
    """Line currents (A) of a balanced-wye three-phase feed carrying `power_w` split by `shares` (unity power factor)."""
    v_phase = voltage / math.sqrt(3)
    return [round(power_w * s / v_phase, 1) for s in shares]


def imbalance_pct(values: list[float]) -> float:
    """Largest deviation from the mean, as a percentage of the mean (NEMA MG-1 definition)."""
    mean = sum(values) / len(values) if values else 0
    return round(max(abs(v - mean) for v in values) / mean * 100, 1) if mean else 0.0

"""DCIM: sites, racks, elevation, power, cooling, capacity and alerts (programme B.1 with NetBox as the source of truth).

The layout (sites, racks, devices at U positions, power feeds) is pulled from the DcimAdapter into `dcim_*` tables by
`sync`; with the mock adapter a sync also runs whenever a bare-metal host is not yet placed. Live readings are
computed on read and never stored: a server's power is its non-GPU draw plus its GPUs' telemetry
(`physical.Fleet.node_power`), a rack's IT load is the sum of its devices, and each of its A and B feeds carries
half in normal operation (each is sized for the whole rack: 2N).

Thresholds (docs/FLEET.md): rack power above 80% of capacity (critical above 95%); inlet outside the ASHRAE
recommended 18 to 27 C (critical outside the A1 allowable 15 to 32 C); PDU phase imbalance above 15%; GPU above 85 C
(critical from 90 C); any Xid error; a host in the `failed` lifecycle state.
PUE = facility power / IT power, with cooling and distribution overheads per rack cooling type.
"""
import math
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ... import config, models as core
from ...adapters import dcim as dc
from . import physical, resources as res
from .tables import DcimDevice, DcimPowerFeed, DcimRack, DcimSite, DcimSyncRun

RACK_POWER_WARN = 0.80
RACK_POWER_CRIT = 0.95
PHASE_IMBALANCE_PCT = 15.0
GPU_TEMP_WARN_C = 85.0
GPU_TEMP_CRIT_C = 90.0
COOLING_OVERHEAD = {"liquid": 0.12, "rdhx": 0.30, "air": 0.40}   # cooling power per watt of IT load
DISTRIBUTION_LOSS = 0.06                                          # UPS and distribution losses per watt of IT load
SITE_FIXED_W = 20000                                              # lighting, offices, security per site
SWITCH_LOAD = 0.7                                                 # switches draw about 70% of their maximum


def _iso(t):
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


# ------------------------------------------------------------------------------------------- sync

def nodes_for_dcim(db: Session) -> list[dc.Node]:
    from ..baremetal.models import Host
    out = [dc.Node(h.name, h.serial, res.region_of_site(h.site), h.site, h.rack, h.gpu_type, h.gpu_count, "gpu-server")
           for h in db.scalars(select(Host).where(Host.in_inventory.is_(True)).order_by(Host.name))]
    out += [dc.Node(n.name, f"PN-{n.name.upper()}", n.region, "", "", n.gpu_type, n.gpu_count, "pool-node")
            for n in physical.pool_nodes()]
    return out


def _regions() -> list[dc.RegionIn]:
    from ..platform.catalogue import get_catalogue
    return [dc.RegionIn(r.id, r.name) for r in get_catalogue().regions]


ROWS = {"site": (DcimSite, dc.Site), "rack": (DcimRack, dc.Rack), "device": (DcimDevice, dc.Device),
        "power_feed": (DcimPowerFeed, dc.PowerFeed)}


def sync(db: Session) -> DcimSyncRun:
    """Pull the layout from the DCIM system, replace the tables, and record what changed."""
    from ..baremetal.models import Host
    snap = dc.get_dcim().snapshot(_regions(), nodes_for_dcim(db))
    hosts = list(db.scalars(select(Host).where(Host.in_inventory.is_(True))))
    by_serial = {h.serial: h for h in hosts if h.serial}
    by_name = {h.name: h for h in hosts}
    summary, changes = {}, []
    new_rows = {"site": snap.sites, "rack": snap.racks, "device": snap.devices, "power_feed": snap.feeds}
    for kind, (table, _) in ROWS.items():
        old = {r.id: r for r in db.scalars(select(table))}
        new = {}
        for item in new_rows[kind]:
            fields = {k: v for k, v in asdict(item).items() if hasattr(table, k)}
            if kind == "device":
                h = by_serial.get(item.serial) or (by_name.get(item.name) if item.role == "gpu-server" else None)
                fields["host_id"] = h.id if h else None
            new[item.id] = fields
        s = {"added": 0, "removed": 0, "changed": 0, "total": len(new)}
        for i, f in new.items():
            o = old.get(i)
            if o is None:
                s["added"] += 1
                changes.append({"kind": kind, "id": i, "name": f.get("name"), "change": "added"})
            else:
                diff = {k: {"from": getattr(o, k), "to": v} for k, v in f.items() if getattr(o, k) != v}
                if diff:
                    s["changed"] += 1
                    changes.append({"kind": kind, "id": i, "name": f.get("name"), "change": "changed", "fields": diff})
        for i, o in old.items():
            if i not in new:
                s["removed"] += 1
                changes.append({"kind": kind, "id": i, "name": getattr(o, "name", None), "change": "removed"})
        summary[kind] = s
        db.execute(delete(table))
        db.flush()
        for f in new.values():
            db.add(table(**f))
    db.flush()
    placed = set(db.scalars(select(DcimDevice.host_id).where(DcimDevice.host_id.is_not(None))))
    unplaced = [{"host_id": h.id, "name": h.name, "serial": h.serial} for h in hosts if h.id not in placed]
    run = DcimSyncRun(adapter=config.DCIM_ADAPTER, summary=summary, changes=changes[:500], unplaced_hosts=unplaced)
    db.add(run)
    db.commit()
    return run


def sync_out(run: DcimSyncRun) -> dict:
    return {"id": run.id, "adapter": run.adapter, "at": _iso(run.at), "summary": run.summary,
            "changes": run.changes, "unplaced_hosts": run.unplaced_hosts}


def ensure(db: Session) -> None:
    """First read pulls the layout; with the mock adapter, new inventory hosts are placed on the next read."""
    from ..baremetal.models import Host
    if db.scalar(select(DcimSite.id).limit(1)) is None:
        sync(db)
        return
    if config.DCIM_ADAPTER == "mock":
        placed = set(db.scalars(select(DcimDevice.host_id).where(DcimDevice.host_id.is_not(None))))
        hosts = set(db.scalars(select(Host.id).where(Host.in_inventory.is_(True))))
        if hosts - placed:
            sync(db)


# ------------------------------------------------------------------------------------------- live state

class Live:
    """One read of the facility: layout from the tables, power and temperatures from the fleet's telemetry."""

    def __init__(self, db: Session) -> None:
        from ..baremetal.models import Host
        ensure(db)
        self.db = db
        self.sites = {s.id: s for s in db.scalars(select(DcimSite).order_by(DcimSite.name))}
        self.racks = {r.id: r for r in db.scalars(select(DcimRack).order_by(DcimRack.name))}
        self.devices: dict[str, list[DcimDevice]] = defaultdict(list)
        for d in db.scalars(select(DcimDevice).order_by(DcimDevice.position)):
            self.devices[d.rack_id].append(d)
        self.feeds: dict[str, list[DcimPowerFeed]] = defaultdict(list)
        for f in db.scalars(select(DcimPowerFeed).order_by(DcimPowerFeed.leg)):
            self.feeds[f.rack_id].append(f)
        self.fleet = physical.build(db)
        self.nodes = {n.name: n for n in self.fleet.nodes}
        self.hosts = {h.id: h for h in db.scalars(select(Host))}
        self.orgs = {o.id: o.name for o in db.scalars(select(core.Organisation))}
        self.readings = dc.get_readings()
        self._dev: dict[str, dict] = {}
        self._rack: dict[str, dict] = {}

    def node_for(self, d: DcimDevice):
        if d.host_id and d.host_id in self.hosts:
            return self.nodes.get(self.hosts[d.host_id].name)
        return self.nodes.get(d.name)

    def device(self, d: DcimDevice) -> dict:
        if d.id in self._dev:
            return self._dev[d.id]
        out = {"power_w": round(d.max_draw_w * (SWITCH_LOAD if d.role == "switch" else 0.5), 1), "gpu_temp_max_c": None,
               "sm_active_pct": None, "tenants": [], "xid_errors": 0}
        node = self.node_for(d) if d.role in ("gpu-server", "pool-node") else None
        if node is not None:
            out.update(self.fleet.node_power(node, self.readings if config.DCIM_READINGS_ADAPTER == "redfish" else None))
            keys = {k for slot in node.slots for k, _ in slot}
            orgs = sorted({self.fleet.resources[k].organisation_id for k in keys if k in self.fleet.resources} - {None})
            out["tenants"] = [{"organisation_id": o, "organisation": self.orgs.get(o, o)} for o in orgs]
            if any(self.fleet.resources[k].kind == "serverless" for k in keys if k in self.fleet.resources):
                out["tenants"].append({"organisation_id": None, "organisation": "Platform: shared serverless pools"})
            out["xid_errors"] = sum(self.fleet.points[k].xid for k in keys if k in self.fleet.points)
            out["gpus_allocated"] = round(sum(s for slot in node.slots for _, s in slot), 3)
        if d.host_id:
            # the telemetry already counts the events break-fix recorded for the host's resource; take the larger
            out["xid_errors"] = max(out["xid_errors"], res.xid_events(self.db, [d.host_id], res.now() - 7 * 86400))
        self._dev[d.id] = out
        return out

    def rack(self, r: DcimRack) -> dict:
        if r.id in self._rack:
            return self._rack[r.id]
        it_w = sum(self.device(d)["power_w"] for d in self.devices[r.id])
        feeds = self.feeds[r.id]
        cap_w = min((dc.available_w(f.voltage, f.amperage, f.max_utilization, f.phase) for f in feeds), default=0)
        env = self.readings.rack(dc.Rack(r.id, r.name, r.site_id, r.room, r.row, r.u_height, r.status, r.cooling, r.cooling_kw), it_w)
        live_feeds = []
        for f in feeds:
            share = it_w / max(1, len(feeds))
            avail = dc.available_w(f.voltage, f.amperage, f.max_utilization, f.phase)
            shares = env["phase_shares"].get(f.leg, [1 / 3, 1 / 3, 1 / 3])
            currents = dc.phase_currents(share, shares, f.voltage) if f.phase == "three-phase" else [round(share / max(f.voltage, 1), 1)]
            live_feeds.append({"id": f.id, "name": f.name, "leg": f.leg, "panel": f.panel, "voltage": f.voltage,
                               "amperage": f.amperage, "phase": f.phase, "max_utilization": f.max_utilization,
                               "available_kw": round(avail / 1000, 2), "load_kw": round(share / 1000, 2),
                               "utilisation_pct": round(100 * share / avail, 1) if avail else None,
                               "phase_currents_a": currents,
                               "phase_imbalance_pct": dc.imbalance_pct(currents) if len(currents) == 3 else 0.0})
        used = sum(d.u_height for d in self.devices[r.id] if d.position is not None)
        out = {"power_capacity_kw": round(cap_w / 1000, 2), "power_draw_kw": round(it_w / 1000, 2),
               "power_utilisation_pct": round(100 * it_w / cap_w, 1) if cap_w else None,
               "committed_kw": round(sum(d.max_draw_w for d in self.devices[r.id]) / 1000, 2),
               "cooling_kw": r.cooling_kw, "inlet_c": env["inlet_c"], "outlet_c": env["outlet_c"],
               "u_used": used, "u_free": r.u_height - used, "feeds": live_feeds,
               "gpus": sum(d.gpu_count for d in self.devices[r.id]),
               "gpu_temp_max_c": max((self.device(d)["gpu_temp_max_c"] or 0 for d in self.devices[r.id]), default=None) or None}
        self._rack[r.id] = out
        return out

    def site_pue(self, site_id: str) -> tuple[float, float, float | None]:
        it = facility = 0.0
        for r in self.racks.values():
            if r.site_id != site_id:
                continue
            w = self.rack(r)["power_draw_kw"] * 1000
            it += w
            facility += w * (1 + COOLING_OVERHEAD.get(r.cooling, 0.4) + DISTRIBUTION_LOSS)
        if it:
            facility += SITE_FIXED_W
        return it, facility, round(facility / it, 3) if it else None


# ------------------------------------------------------------------------------------------- views

def _site_meta(site: DcimSite) -> dict:
    from ..platform.catalogue import get_catalogue
    reg = get_catalogue().region(site.region)
    return {"region": site.region, "region_name": reg.name if reg else None, "country": reg.country if reg else None,
            "sovereign": bool(reg.sovereign_eligible) if reg else False, "region_status": reg.status if reg else None}


def sites(db: Session) -> dict:
    live = Live(db)
    out = []
    alerts = alerts_for(live)
    for s in live.sites.values():
        racks = [r for r in live.racks.values() if r.site_id == s.id]
        it, fac, pue = live.site_pue(s.id)
        rooms = sorted({r.room for r in racks})
        devices = [d for r in racks for d in live.devices[r.id]]
        out.append({"id": s.id, "name": s.name, "slug": s.slug, "status": s.status, **_site_meta(s),
                    "rooms": [{"name": room, "racks": sum(1 for r in racks if r.room == room)} for room in rooms],
                    "racks": len(racks), "servers": sum(1 for d in devices if d.role in ("gpu-server", "pool-node")),
                    "gpus": sum(d.gpu_count for d in devices),
                    "power_capacity_kw": round(sum(live.rack(r)["power_capacity_kw"] for r in racks), 1),
                    "it_power_kw": round(it / 1000, 2), "facility_power_kw": round(fac / 1000, 2), "pue": pue,
                    "alerts": {sev: sum(1 for a in alerts if a["site_id"] == s.id and a["severity"] == sev)
                               for sev in ("critical", "warning")}})
    last = db.scalar(select(DcimSyncRun).order_by(DcimSyncRun.at.desc()))
    return {"items": out, "adapter": config.DCIM_ADAPTER, "last_sync": sync_out(last) | {"changes": None} if last else None}


def rack_summary(live: Live, r: DcimRack) -> dict:
    x = live.rack(r)
    site = live.sites.get(r.site_id)
    return {"id": r.id, "name": r.name, "site_id": r.site_id, "site": site.name if site else None, "room": r.room, "row": r.row,
            "u_height": r.u_height, "status": r.status, "cooling": r.cooling,
            **{k: v for k, v in x.items() if k != "feeds"},
            "servers": sum(1 for d in live.devices[r.id] if d.role in ("gpu-server", "pool-node"))}


def racks(db: Session, site_id: str | None) -> dict:
    live = Live(db)
    return {"items": [rack_summary(live, r) for r in live.racks.values() if site_id is None or r.site_id == site_id]}


def device_out(live: Live, d: DcimDevice) -> dict:
    x = live.device(d)
    h = live.hosts.get(d.host_id) if d.host_id else None
    health, reasons = "ok", []
    if h is not None and h.state == "failed":
        health, reasons = "critical", ["host in failed state"]
    if x["xid_errors"]:
        health = "critical"
        reasons.append(f"{x['xid_errors']} Xid error(s)")
    t = x.get("gpu_temp_max_c")
    if t is not None and t > GPU_TEMP_WARN_C:
        health = "critical" if t >= GPU_TEMP_CRIT_C or health == "critical" else "warning"
        reasons.append(f"GPU at {t} C")
    tenant = None
    if h is not None and h.organisation_id:
        tenant = {"organisation_id": h.organisation_id, "organisation": live.orgs.get(h.organisation_id)}
    return {"id": d.id, "name": d.name, "role": d.role, "position": d.position, "top_u": (d.position + d.u_height - 1)
            if d.position is not None else None, "u_height": d.u_height, "face": d.face, "serial": d.serial,
            "gpu_type": d.gpu_type or None, "gpu_count": d.gpu_count, "max_draw_w": d.max_draw_w,
            "host_id": d.host_id, "lifecycle_state": h.state if h else None, "power_state": h.power_state if h else None,
            "allocation_id": h.allocation_id if h else None, "tenant": tenant, "tenants": x["tenants"] if not tenant else [tenant],
            "gpus_allocated": x.get("gpus_allocated"), "power_w": x["power_w"], "gpu_temp_max_c": x.get("gpu_temp_max_c"),
            "sm_active_pct": x.get("sm_active_pct"), "xid_errors": x["xid_errors"], "health": health,
            "health_reasons": reasons}


def rack_detail(db: Session, rack_id: str) -> dict | None:
    live = Live(db)
    r = live.racks.get(rack_id)
    if r is None:
        return None
    devices = [device_out(live, d) for d in sorted(live.devices[r.id], key=lambda d: -(d.position or 0))]
    occupied = {}
    for d in devices:
        if d["position"] is not None:
            for u in range(d["position"], d["top_u"] + 1):
                occupied[u] = d["id"]
    units = [{"u": u, "device_id": occupied.get(u)} for u in range(r.u_height, 0, -1)]
    return {"rack": rack_summary(live, r), "feeds": live.rack(r)["feeds"], "devices": devices, "units": units,
            "alerts": [a for a in alerts_for(live) if a["rack_id"] == r.id]}


def _free_runs(r: DcimRack, devices: list[DcimDevice]) -> list[int]:
    occupied = set()
    for d in devices:
        if d.position is not None:
            occupied.update(range(d.position, d.position + d.u_height))
    top = r.u_height - (0 if any(d.role == "switch" for d in devices) else 2)    # keep 2U for the rack's switches
    runs, run = [], 0
    for u in range(1, top + 1):
        if u in occupied:
            if run:
                runs.append(run)
            run = 0
        else:
            run += 1
    if run:
        runs.append(run)
    return runs


def capacity(db: Session, gpu_type: str) -> dict:
    """How many more 8-GPU servers of a type fit, per rack and site, by feed power, cooling and space (planned on the
    servers' maximum system power), and what the platform has committed in that region."""
    from ..baremetal.models import Host
    from ..platform import placement
    from ..platform.catalogue import get_catalogue
    env = dc.SERVER_ENVELOPES[gpu_type]
    live = Live(db)
    cat = get_catalogue()
    sites_out = []
    for s in live.sites.values():
        rows = []
        for r in (r for r in live.racks.values() if r.site_id == s.id and r.status in ("active", "reserved", "planned")):
            devs = live.devices[r.id]
            cap_w = min((dc.available_w(f.voltage, f.amperage, f.max_utilization, f.phase) for f in live.feeds[r.id]), default=0)
            committed = sum(d.max_draw_w for d in devs)
            power_free, cooling_free = cap_w - committed, r.cooling_kw * 1000 - committed
            by = {"power": max(0, math.floor(power_free / env["max_w"])),
                  "cooling": max(0, math.floor(cooling_free / env["max_w"])),
                  "space": sum(run // env["u_height"] for run in _free_runs(r, devs))}
            fit = min(by.values())
            binding = min(("power", "cooling", "space"), key=lambda k: (by[k], ("power", "cooling", "space").index(k)))
            rows.append({"rack_id": r.id, "rack": r.name, "room": r.room, "row": r.row, "cooling": r.cooling,
                         "status": r.status, "power_capacity_kw": round(cap_w / 1000, 2),
                         "committed_kw": round(committed / 1000, 2), "power_free_kw": round(power_free / 1000, 2),
                         "cooling_free_kw": round(cooling_free / 1000, 2), "u_free_runs": _free_runs(r, devs),
                         "fits_by_power": by["power"], "fits_by_cooling": by["cooling"], "fits_by_space": by["space"],
                         "fits": fit, "binding_constraint": binding})
        reg = cat.region(s.region)
        held = placement.holdings(db, s.region, gpu_type) if reg else {}
        reserved = sum(h.reserved for h in held.values())
        in_use = sum(h.in_use for h in held.values())
        pool = reg.pools.get(gpu_type, 0) if reg else 0
        bm = [h for h in live.hosts.values() if h.gpu_type == gpu_type and res.region_of_site(h.site) == s.region and h.in_inventory]
        fits_total = sum(r["fits"] for r in rows)
        binding_counts = defaultdict(int)
        for r in rows:
            binding_counts[r["binding_constraint"]] += 1
        sites_out.append({"site_id": s.id, "site": s.name, "region": s.region, "servers_fit": fits_total,
                          "gpus_fit": fits_total * 8, "binding_constraints": dict(binding_counts),
                          "committed": {"pool_gpus": pool, "reserved_gpus": reserved, "in_use_gpus": in_use,
                                        "held_gpus": sum(h.held for h in held.values()),
                                        "headroom_gpus": pool - sum(h.held for h in held.values()),
                                        "servers_needed_for_reservations": math.ceil(max(0, reserved - pool) / 8)},
                          "bare_metal": {"hosts": len(bm), "allocated": sum(1 for h in bm if h.state == "allocated"),
                                         "tenant_ready": sum(1 for h in bm if h.state == "tenant_ready"),
                                         "failed": sum(1 for h in bm if h.state == "failed")},
                          "racks": rows})
    return {"gpu_type": gpu_type, "server": {"model": env["model"], "max_power_kw": env["max_w"] / 1000, "u_height": env["u_height"],
                                             "gpus": 8},
            "sites": sites_out, "servers_fit": sum(s["servers_fit"] for s in sites_out)}


def alerts_for(live: Live) -> list[dict]:
    out = []

    def add(code, severity, message, r, value=None, threshold=None, device=None):
        site = live.sites.get(r.site_id)
        out.append({"id": f"{code}:{device['id'] if device else r.id}", "code": code, "severity": severity, "message": message,
                    "site_id": r.site_id, "site": site.name if site else None, "rack_id": r.id, "rack": r.name,
                    "device_id": device["id"] if device else None, "device": device["name"] if device else None,
                    "host_id": device.get("host_id") if device else None, "value": value, "threshold": threshold})

    lo, hi = dc.ASHRAE_RECOMMENDED
    alo, ahi = dc.ASHRAE_ALLOWABLE_A1
    for r in live.racks.values():
        x = live.rack(r)
        u = (x["power_utilisation_pct"] or 0) / 100
        if u > RACK_POWER_WARN:
            add("rack_power_high", "critical" if u > RACK_POWER_CRIT else "warning",
                f"{r.name} draws {x['power_draw_kw']} kW, {u:.0%} of its {x['power_capacity_kw']} kW feed capacity", r,
                round(u * 100, 1), RACK_POWER_WARN * 100)
        if x["power_draw_kw"] and not lo <= x["inlet_c"] <= hi:
            add("inlet_temperature", "critical" if not alo <= x["inlet_c"] <= ahi else "warning",
                f"{r.name} inlet at {x['inlet_c']} C, outside the ASHRAE recommended {lo:.0f} to {hi:.0f} C", r,
                x["inlet_c"], [lo, hi])
        for f in x["feeds"]:
            if f["load_kw"] and f["phase_imbalance_pct"] > PHASE_IMBALANCE_PCT:
                add("pdu_phase_imbalance", "warning", f"Feed {f['name']} phases are {f['phase_imbalance_pct']}% out of balance "
                    f"(currents {f['phase_currents_a']} A)", r, f["phase_imbalance_pct"], PHASE_IMBALANCE_PCT)
        for d in live.devices[r.id]:
            if d.role not in ("gpu-server", "pool-node"):
                continue
            dv = device_out(live, d)
            t = dv["gpu_temp_max_c"]
            if t is not None and t > GPU_TEMP_WARN_C:
                add("gpu_temperature", "critical" if t >= GPU_TEMP_CRIT_C else "warning",
                    f"{d.name}: hottest GPU at {t} C (threshold {GPU_TEMP_WARN_C:.0f} C)", r, t, GPU_TEMP_WARN_C, dv)
            if dv["xid_errors"]:
                add("xid_errors", "critical", f"{d.name}: {dv['xid_errors']} Xid error(s); see break-fix tickets", r,
                    dv["xid_errors"], 0, dv)
            if dv["lifecycle_state"] == "failed":
                add("host_failed", "critical", f"{d.name} is in the failed lifecycle state", r, None, None, dv)
    order = {"critical": 0, "warning": 1}
    return sorted(out, key=lambda a: (order[a["severity"]], a["code"], a["rack"] or "", a["device"] or ""))


def alerts(db: Session) -> dict:
    live = Live(db)
    items = alerts_for(live)
    return {"items": items, "counts": {sev: sum(1 for a in items if a["severity"] == sev) for sev in ("critical", "warning")},
            "thresholds": {"rack_power_pct": RACK_POWER_WARN * 100, "rack_power_critical_pct": RACK_POWER_CRIT * 100,
                           "inlet_c": list(dc.ASHRAE_RECOMMENDED), "inlet_allowable_c": list(dc.ASHRAE_ALLOWABLE_A1),
                           "phase_imbalance_pct": PHASE_IMBALANCE_PCT, "gpu_temp_c": GPU_TEMP_WARN_C,
                           "gpu_temp_critical_c": GPU_TEMP_CRIT_C},
            "at": datetime.fromtimestamp(res.now(), timezone.utc).isoformat()}


def host_location(db: Session, host_id: str) -> dict | None:
    """Where a bare-metal host sits, for its operator view."""
    d = db.scalar(select(DcimDevice).where(DcimDevice.host_id == host_id))
    if d is None:
        return None
    r = db.get(DcimRack, d.rack_id)
    s = db.get(DcimSite, r.site_id) if r else None
    return {"site_id": s.id if s else None, "site": s.name if s else None, "room": r.room if r else None,
            "row": r.row if r else None, "rack_id": r.id if r else None, "rack": r.name if r else None,
            "position": d.position, "u_height": d.u_height, "face": d.face}

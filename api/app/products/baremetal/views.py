"""JSON shapes for bare-metal resources. Customer views never show BMC addresses, racks or other tenants' data."""
from datetime import timezone

from ... import models as core
from .models import Acceptance, Host, OsImage, SanitisationReport, TenantNetwork, Ticket


def _iso(t):
    """ISO time in UTC; SQLite gives naive datetimes back."""
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def allocation_out(a: core.BareMetalAllocation) -> dict:
    return {"id": a.id, "name": a.name, "gpu_type": a.gpu_type, "nodes": a.nodes, "gpus": a.nodes * a.gpus_per_node,
            "sku": f"node.{a.gpu_type}.bare_metal", "status": a.status, "image_id": a.image_id, "term": a.term,
            "term_months": a.term_months, "provisioning": a.provisioning,
            "acceptance": "accepted" if a.accepted_at else ("pending" if a.provisioning == "automated" else "not_applicable"),
            "accepted_at": _iso(a.accepted_at), "created_at": _iso(a.created_at), "created_by": a.created_by,
            "released_at": _iso(a.released_at)}


def tenant_host_out(h: Host) -> dict:
    return {"id": h.id, "name": h.name, "serial": h.serial, "gpu_type": h.gpu_type, "gpu_count": h.gpu_count,
            "server_type": h.server_type, "power_state": h.power_state, "image_id": h.image_id}


def host_out(h: Host) -> dict:
    """Operator view (B.1, B.2)."""
    return {**tenant_host_out(h), "site": h.site, "rack": h.rack, "bmc_address": h.bmc_address, "state": h.state,
            "state_changed_at": _iso(h.state_changed_at), "inventory_id": h.inventory_id, "in_inventory": h.in_inventory,
            "source": h.source, "managed": h.managed, "needs_sanitisation": h.needs_sanitisation, "firmware": h.firmware,
            "organisation_id": h.organisation_id, "allocation_id": h.allocation_id}


def image_out(i: OsImage) -> dict:
    return {"id": i.id, "name": i.name, "os": i.os, "kind": i.kind, "hardened": i.hardened, "scan_status": i.scan_status,
            "scan_findings": i.scan_findings, "supported_server_types": i.supported_server_types, "url": i.url,
            "checksum_sha256": i.checksum_sha256, "created_at": _iso(i.created_at)}


def acceptance_out(r: Acceptance) -> dict:
    return {"id": r.id, "cluster_id": r.cluster_id, "allocation_id": r.cluster_id, "project_id": r.project_id,
            "status": r.status, "validation": r.validation, "generated_at": _iso(r.generated_at),
            "accepted_at": _iso(r.accepted_at), "accepted_by": r.accepted_by, "document_uri": r.document_uri,
            "payload": r.payload, "signature": r.signature, "key_id": r.key_id}


def sanitisation_out(r: SanitisationReport) -> dict:
    return {"id": r.id, "host_id": r.host_id, "allocation_id": r.allocation_id, "passed": r.passed, "steps": r.steps,
            "measured_boot": r.measured_boot, "created_at": _iso(r.created_at), "payload": r.payload,
            "signature": r.signature, "key_id": r.key_id}


def network_out(n: TenantNetwork) -> dict:
    return {"vni": n.vni, "vlan": n.vlan, "ib_partition_key": hex(n.pkey), "created_at": _iso(n.created_at)}


def ticket_out(t: Ticket) -> dict:
    return {"id": t.id, "allocation_id": t.allocation_id, "host_id": t.host_id, "replacement_host_id": t.replacement_host_id,
            "reason": t.reason, "status": t.status, "created_at": _iso(t.created_at)}

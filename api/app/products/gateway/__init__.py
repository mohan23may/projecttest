"""AI gateway guardrails (docs/REDESIGN.md section 5).

Per project: input rails (jailbreak detection, content safety, topic control, PII masking) and output rails (content
safety, PII masking), in the shape of NVIDIA NeMo Guardrails. The console stores the switches, pushes them to the
gateway through the GatewayAdapter (`set_guardrails`), and renders the NeMo Guardrails `config.yml` for a real
deployment. Rails run in the gateway on every chat request; `adapters.guardrails` holds the deterministic mock checks
that stand in for the safety NIMs. No prompt, output or test text is stored.
"""
from . import tables  # noqa: F401  (registers the table)
from .routes import router  # noqa: F401


def reconcile(db) -> None:
    """Pushes every project's rails to the gateway, so a restarted gateway enforces them again."""
    from sqlalchemy import select

    from ...adapters.gateway import get_gateway
    g = get_gateway()
    if not hasattr(g, "guardrails"):
        return
    for row in db.scalars(select(tables.GuardrailConfig)):
        if g.guardrails.get(row.project_id) != row.config:
            g.set_guardrails(row.project_id, row.config)

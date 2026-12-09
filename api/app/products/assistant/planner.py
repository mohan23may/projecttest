"""The deterministic planner (docs/ASSISTANT.md). Given a workflow and the caller's ToolBox, it works out each step's
status from the project's real state, the options at each open decision from platform data, the insights and the
citations. The same code backs both adapters: the gateway adapter only chooses the workflow and words the summary.

Nothing here writes. Numbers come from the tools (routes and adapters); when a tool has no data the option says so
instead of guessing.
"""
import base64
import json
import math
import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from ..capacity import rule as reservation_rule
from .tools import ToolBox, money

CAT = json.loads((Path(__file__).parent / "catalogue.json").read_text())
WORKFLOWS = {w["id"]: w for w in CAT["workflows"]}
HOURS_PER_MONTH = reservation_rule.HOURS_PER_MONTH
SENSITIVE = ("confidential", "restricted")
SERVICE_NAMES = {"k8s": "Managed Kubernetes", "slurm": "Managed Slurm", "models": "Models", "jobs": "Jobs and queues",
                 "inference": "Inference endpoints", "serverless": "Serverless tokens"}
RECOMMENDATION_CODES = ("release", "rightsize", "scale_to_zero", "move_to_serverless")


# ------------------------------------------------------------------ intent: workflow and parameters

def _words(text: str) -> list[str]:
    t = text.lower().replace("fine tune", "fine-tune").replace("fine tuned", "fine-tuned")
    return re.findall(r"[a-z0-9][a-z0-9-]*", t)


def classify(text: str, page: str) -> tuple[str, str]:
    """(workflow id, how it was matched: keywords | page | default)."""
    words = _words(text)
    scores = []
    for i, w in enumerate(CAT["workflows"]):
        scores.append((sum(w["keywords"].get(x, 0) for x in words), -i, w["id"]))
    best = max(scores)
    if best[0] > 0:
        return best[2], "keywords"
    path = page.split("?")[0]
    for w in CAT["workflows"]:
        if path and any(CAT["steps"][s]["page"].split("?")[0] == path for s, _ in w["steps"]):
            return w["id"], "page"
    return CAT["workflows"][0]["id"], "default"


def parameters(text: str) -> dict:
    """Structured parameters read from the intent. Only these (never the text) are returned or carried in drafts."""
    t = text.lower()
    out = {"months": None, "gpus": None, "gpu_type": None, "prefer_cost": False, "sovereign": False, "scheduler": None}
    m = re.search(r"\b(\d{1,2})\s*(?:-\s*)?(?:months?|mo)\b", t)
    if m:
        out["months"] = max(1, min(12, int(m.group(1))))
    elif re.search(r"\b(a|one)\s+year\b|\b12\s*months\b", t):
        out["months"] = 12
    m = re.search(r"\b(\d{1,3})\s*(?:x\s*)?(?:gpus?|h100s?|h200s?|b200s?)\b", t)
    if m:
        out["gpus"] = max(1, min(512, int(m.group(1))))
    m = re.search(r"\b(h100|h200|b200)s?\b", t)
    if m:
        out["gpu_type"] = m.group(1).upper()
    out["prefer_cost"] = bool(re.search(r"cheap|low[- ]cost|budget|save|saving|cost[- ]effective|inexpensive|frugal", t))
    out["sovereign"] = bool(re.search(r"sovereign|australia|onshore|residency|in-country|data must stay", t))
    if re.search(r"\bslurm\b", t):
        out["scheduler"] = "slurm"
    elif re.search(r"\bkubernetes\b|\bk8s\b", t):
        out["scheduler"] = "kubernetes"
    return out


def clean_parameters(p: dict | None) -> dict:
    base = {"months": None, "gpus": None, "gpu_type": None, "prefer_cost": False, "sovereign": False, "scheduler": None}
    for k in base:
        if p and k in p and p[k] is not None:
            base[k] = p[k]
    return base


def merge_parameters(read: dict, given: dict | None) -> dict:
    """Parameters read from the intent, overridden by those the console sends: a value it leaves unset (None or
    False) keeps what the intent said."""
    return clean_parameters({**read, **{k: v for k, v in (given or {}).items() if v is not None and v is not False}})


def draft_token(workflow_id: str, step_id: str, form: str, fields: dict) -> str:
    """URL-safe draft: the form and its field values, never the intent. Not stored anywhere."""
    raw = json.dumps({"v": 1, "w": workflow_id, "s": step_id, "f": form, "d": fields}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _href(page: str, token: str | None) -> str:
    if not token:
        return page
    return page + ("&" if "?" in page else "?") + "draft=" + token


def _plural(n, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def lc(text: str) -> str:
    """A title inside a sentence: the first letter lowercased, unless the first word is an acronym (GPU, VAST)."""
    first = text.split(" ", 1)[0]
    return text if len(first) > 1 and first.isupper() else text[:1].lower() + text[1:]


def _num(x) -> str:
    """One decimal at most, thousands separated, no trailing .0: 792, 1,234.5."""
    t = f"{float(x):,.1f}"
    return t[:-2] if t.endswith(".0") else t


def _pct(x) -> str:
    return f"{float(x):.0f}%"


def _amount(x) -> str:
    """An amount as the option cards show it: thousands separated, two places (49,056.00)."""
    return f"{Decimal(str(x)):,.2f}"


def _is(n, one: str = "is", many: str = "are") -> str:
    return one if n == 1 else many


def _and(items: list[str]) -> str:
    """a, b and c."""
    items = [i for i in items if i]
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _ceil_to(x: float, step: int) -> int:
    return int(math.ceil(x / step) * step)


# ------------------------------------------------------------------ the context every rule reads

class Ctx:
    def __init__(self, tb: ToolBox, workflow_id: str, params: dict):
        self.tb, self.workflow_id, self.p = tb, workflow_id, params
        self.prefix = re.split(r"[-_]", tb.project.name)[0] or tb.project.name

    @property
    def f(self):
        return self.tb.facts()

    def own_deployed(self) -> bool:
        f = self.f
        return f.own_routes > 0 or any(f.tiers.get(t) for t in ("dedicated", "shared", "bare_metal"))

    def sensitive_datasets(self) -> list[dict]:
        return [d for d in (self.tb.datasets() or []) if d.get("classification") in SENSITIVE]

    def gpu(self) -> str:
        return self.p.get("gpu_type") or "H200"

    def placement_region(self) -> str | None:
        s = self.tb.sovereignty()
        applies = (s or {}).get("applies")
        if applies and applies["sovereign"]:
            return applies["control_plane_region"]
        regs = self.tb.regions()
        return regs["default_region"] if regs else None

    def sku_of(self, *, pricing: str, gpu: str, products: tuple[str, ...]) -> dict | None:
        cat = self.tb.catalogue()
        if not cat:
            return None
        return next((s for s in cat["skus"] if s["pricing"] == pricing and s.get("gpu_type") == gpu and s["product"] in products
                     and s["status"] == "active"), None)

    def gpu_hour(self, billing_sku: str | None) -> dict | None:
        if not billing_sku:
            return None
        return self.tb.price(billing_sku)

    def quota_room(self, gpu: str) -> tuple[int | None, int, int | None]:
        """(quota for the GPU type, GPUs held of it, room left) from GET /v1/platform/capacity; None when not visible."""
        cap = self.tb.capacity()
        if cap is None:
            return None, 0, None
        quota = cap["quotas_by_gpu_type"].get(gpu, cap["gpu_quota_total"])
        held = sum(p["held"] for p in cap["pools"] if p["gpu_type"] == gpu)
        return quota, held, quota - held

    def flagged(self) -> list[dict]:
        u = self.tb.utilisation()
        return [r for r in (u or {}).get("resources", []) if r.get("recommendation") and r["recommendation"]["code"] in RECOMMENDATION_CODES]


def _cost(amount, currency, unit, basis, sku=None, missing=None) -> dict:
    return {"amount": None if amount is None else money(amount), "currency": currency, "unit": unit, "basis": basis,
            "sku": sku, "missing": missing}


def _no_cost(basis: str, missing: str | None = None) -> dict:
    return {"amount": None, "currency": None, "unit": None, "basis": basis, "sku": None, "missing": missing}


def _option(oid, title, recommended, why, tradeoffs, cost, risk_level, risk_text, cites, form=None, fields=None,
            in_place=None) -> dict:
    """`in_place` marks what a step that is already done uses ("already in place: risk-batch"), so the choice can be
    reviewed without reopening the step."""
    return {"id": oid, "title": title, "recommended": recommended, "why": why, "tradeoffs": tradeoffs, "cost": cost,
            "risk": {"level": risk_level, "text": risk_text}, "citations": list(cites), "in_place": in_place,
            "draft": {"form": form, "fields": fields} if form else None}


def _assumed(ctx: Ctx) -> list[str]:
    return [w for w, k in (("GPU count", "gpus"), ("term", "months")) if ctx.p.get(k) is None]


def _term_cost(ctx: Ctx, price: dict | None, gpus: int, months: int, label: str):
    """GPUs x 730 h x months at a GPU-hour price from the BillingAdapter."""
    if ctx.tb.contract_billing:
        return _no_cost("Billed on contract: amounts come from the contract schedule, not the rate card")
    if price is None:
        return _no_cost(f"No {label} price in the rate card", missing="price")
    amount = Decimal(price["unit_price"]) * gpus * HOURS_PER_MONTH * months
    assumed = _assumed(ctx)
    note = f" ({' and '.join(assumed)} assumed: say them in your request to change)" if assumed else ""
    return _cost(amount, price["currency"], f"for {_plural(months, 'month')}",
                 f"{price['unit_price']} {price['currency']} per GPU-hour ({price['sku']}) x {_plural(gpus, 'GPU')} x {HOURS_PER_MONTH} h x {months}{note}",
                 price["sku"])


def _use_cost(ctx: Ctx, price: dict | None, expected: Decimal, gh: float, gpus: int, months: int, label: str):
    """On demand you pay for the hours you use: the last 30 days' GPU-hours projected over the term, at the rate card's
    GPU-hour price. The basis also gives the cost of every GPU for the whole term."""
    if ctx.tb.contract_billing or price is None:
        return _term_cost(ctx, price, gpus, months, label)
    unit = Decimal(price["unit_price"])
    full = unit * gpus * HOURS_PER_MONTH * months
    return _cost(unit * expected, price["currency"], f"for {_plural(months, 'month')} at your use",
                 f"{price['unit_price']} {price['currency']} per GPU-hour ({price['sku']}) x {_num(expected)} GPU-hours: "
                 f"the last 30 days' {_num(gh)} GPU-hours projected over {_plural(months, 'month')}. "
                 f"{_plural(gpus, 'GPU')} for the whole term would be {_amount(full)} {price['currency']}", price["sku"])


# ------------------------------------------------------------------ decisions: options from platform data

def opts_residency(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    regs = tb.regions()
    if regs is None:
        return []
    cites = [tb.cite("regions"), tb.cite("sovereignty")]
    gpu = ctx.gpu()
    eligible = [r for r in regs["regions"] if r["sovereign_eligible"] and r["status"] == "active"]
    elsewhere = [r for r in regs["regions"] if not r["sovereign_eligible"] or r["country"] != "AU"]
    sens = ctx.sensitive_datasets()
    if tb.datasets() is not None:
        cites.append(tb.cite("datasets"))
    first = next((r for r in eligible if gpu in r["gpu_types"]), eligible[0] if eligible else None)
    why_data = (f"{sens[0]['name']} is classified {sens[0]['classification']}. " if sens else "")
    sovereign_rec = bool(sens) or ctx.p["sovereign"] or ctx.workflow_id == "sovereign-cluster"
    from ... import permissions as perm
    enclaves = "confidential_ai" in perm.entitled_keys(tb.db, tb.user.organisation_id)
    names = ", ".join(f"{r['name']} ({r['id']})" for r in eligible)
    out = []
    if first:
        trade = [f"Resources can be placed only in {names}", "Assurance evidence records where each resource ran"]
        if enclaves:
            trade.append("Encryption in use is available through Confidential AI enclaves in Settings")
        out.append(_option("sovereign", f"Sovereign Australian region ({first['name']})", sovereign_rec,
                           why_data + f"A sovereign project keeps its data and control plane in {names}; {first['id']} offers {', '.join(first['gpu_types'])}.",
                           trade, _no_cost("The rate card prices GPU-hours by SKU, not by region: no uplift for sovereignty"),
                           "low", f"{_plural(len(eligible), 'region')} to fail over between.", cites,
                           "sovereignty", {"sovereign": True, "control_plane_region": first["id"]}))
    other = ", ".join(f"{r['id']} ({r['country']}, {r['status']})" for r in elsewhere) or "none"
    out.append(_option("shared", f"Shared default region ({regs['default_region']})", not sovereign_rec,
                       f"Placement starts in {regs['default_region']} and may use every active region, including {other}.",
                       ["Every region and GPU pool is available", "No residency evidence is kept"],
                       _no_cost("Same GPU-hour prices as the sovereign option"),
                       "high" if sens else "low",
                       (f"Data classified {sens[0]['classification']} could be placed outside Australia." if sens
                        else "Fine for data classified public or internal."), cites, "sovereignty", {"sovereign": False}))
    return out


def opts_capacity(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    gpu, gpus, months = ctx.gpu(), ctx.p.get("gpus") or 8, ctx.p.get("months") or 3
    alt = "H100" if gpu != "H100" else "H200"
    cites = [tb.cite("catalogue"), tb.cite("prices")]
    reserved_sku = reservation_rule.reserved_sku(tb.catalogue(), gpu)
    ondemand_sku = reservation_rule.on_demand_sku(tb.catalogue(), gpu)
    alt_sku = reservation_rule.on_demand_sku(tb.catalogue(), alt)
    p_res = ctx.gpu_hour(reserved_sku and reserved_sku["billing_sku"])
    p_on = ctx.gpu_hour(ondemand_sku and ondemand_sku["billing_sku"])
    p_alt = ctx.gpu_hour(alt_sku and alt_sku["billing_sku"])
    quota, held, room = ctx.quota_room(gpu)
    if quota is not None:
        cites.append(tb.cite("capacity"))
    use = tb.usage()
    gh = float((use or {}).get("totals", {}).get("gpu_hours") or 0)
    if use is not None:
        cites.append(tb.cite("usage"))
    region = ctx.placement_region()
    fits = room is None or room >= gpus
    contract = tb.contract_billing
    held_hours = gpus * HOURS_PER_MONTH * months                 # GPU-hours a reservation holds and bills for the term
    # The use to expect: the last 30 days (720 h) of metered GPU-hours, projected over the term.
    expected = None if use is None else int((Decimal(str(gh)) * HOURS_PER_MONTH * months / 720).quantize(Decimal(1), ROUND_HALF_UP))
    assumed = ([f"GPU count ({gpus})"] if ctx.p.get("gpus") is None else []) + \
        ([f"term ({_plural(months, 'month')})"] if ctx.p.get("months") is None else [])
    assumed_text = (f"The {_and(assumed)} {_is(len(assumed))} assumed: say {'it' if len(assumed) == 1 else 'them'} "
                    "in your request to change.") if assumed else ""
    # The rule (shared with the capacity forecast, capacity/rule.py): reserve when the use you expect would cost more
    # on demand than the reservation commits you to.
    rule = reservation_rule.RULE
    if p_res and p_on and expected is not None:
        d = reservation_rule.decide(gpus, months, expected, p_res["unit_price"], p_on["unit_price"])
        committed, on_demand, reserve_cheaper, breakeven = d["committed"], d["on_demand"], d["reserve_cheaper"], d["breakeven_hours"]
        share = _pct(d["rate_share"] * 100)
        numbers = (f"This project used {_num(gh)} GPU-hours in the last 30 days, about {_num(expected)} over {_plural(months, 'month')}"
                   + (f": {_amount(on_demand)} {p_on['currency']} on demand against {_amount(committed)} {p_res['currency']} committed "
                      f"for the reservation." if not contract else ".")
                   + f" A reservation of {gpus} x {gpu} holds {_num(held_hours)} GPU-hours and pays off from {_num(breakeven)} of them "
                     f"({share} of the term, its rate against the on-demand rate).")
        verdict = ("So staying on demand costs less." if not reserve_cheaper else "So reserving costs less." if fits
                   else "Reserving would cost less, but it does not fit the quota: stay on demand until GPUs are released.")
    else:
        reserve_cheaper = False
        missing = ("Usage is not visible to you" if expected is None else "The rate card has no reserved or on-demand price for " + gpu)
        numbers = f"{missing}, so the expected use cannot be priced."
        verdict = "Without that, nothing is committed: stay on demand."
    decide = " ".join(x for x in (rule, numbers, verdict, assumed_text) if x)
    reserve_rec = fits and reserve_cheaper
    # On demand, the GPU asked for meets the need; another GPU type does only when none was named and cost comes first.
    alt_rec = (not reserve_rec and ctx.p["prefer_cost"] and ctx.p.get("gpu_type") is None and p_alt is not None and p_on is not None
               and Decimal(p_alt["unit_price"]) < Decimal(p_on["unit_price"]))
    facts = []
    if quota is not None:
        facts.append(f"Your {gpu} quota is {quota:g}; {held:g} {_is(held)} held, so {room:g} more {'fits' if room == 1 else 'fit'}.")
    else:
        facts.append("Quota and holdings are visible to organisation admins only.")
    if p_res and p_on and not contract:
        saving = (1 - Decimal(p_res["unit_price"]) / Decimal(p_on["unit_price"])) * 100
        facts.append(f"The reserved rate is {p_res['unit_price']} against {p_on['unit_price']} {p_on['currency']} on demand per GPU-hour ({saving:.0f}% less).")
    if not fits:
        facts.append(f"Only {room:g} more {gpu} {'fits' if room == 1 else 'fit'} the quota, so the reservation would be refused.")
    exp = Decimal(expected) if expected is not None else None
    out = [_option("reserve", f"Reserve {gpus} x {gpu} for {_plural(months, 'month')}", reserve_rec,
                   " ".join([decide] + facts) if reserve_rec else " ".join(facts + [numbers] + ([assumed_text] if assumed_text else [])),
                   ["Capacity is held for the term whether it is used or not", "Preemptible instances are moved off to make room",
                    f"Placed in {region or 'the default region'}"],
                   _term_cost(ctx, p_res, gpus, months, f"reserved {gpu}"),
                   "low" if fits else "high",
                   "Fits the quota." if fits and room is not None else
                   ("Quota not visible: the reservation is checked against it when you submit." if room is None
                    else f"Needs {_plural(gpus, 'GPU')} but only {room:g} {'fits' if room == 1 else 'fit'} the {gpu} quota: the platform would refuse it (quota_exceeded)."),
                   cites, "reservation", {"region": region, "gpu_type": gpu, "gpus": gpus, "months": months})]
    alt_why = (f"No commitment: launch and release {alt} GPUs at any time"
               + (f", at {p_alt['unit_price']} {p_alt['currency']} per GPU-hour." if p_alt and not contract else "."))
    if alt_rec:
        alt_why += f" You asked for low cost and named no GPU type, and {alt} is the cheaper GPU on demand. " + decide
    out.append(_option("on-demand-alt", f"On-demand {alt} ({_plural(gpus, 'GPU')})", alt_rec, alt_why,
                       ["Nothing is held: a launch can be refused when the pool is full (capacity_unavailable)",
                        f"{alt} has less memory per GPU than {gpu}" if alt == "H100" else f"{alt} costs more per GPU-hour"],
                       _use_cost(ctx, p_alt, exp, gh, gpus, months, f"on-demand {alt}") if exp is not None
                       else _term_cost(ctx, p_alt, gpus, months, f"on-demand {alt}"), "medium",
                       "Capacity is not guaranteed for the term.", cites))
    on_rec = not reserve_rec and not alt_rec
    on_why = (f"Same GPU as the reservation without the commitment"
              + (f", at {p_on['unit_price']} {p_on['currency']} per GPU-hour." if p_on and not contract else "."))
    if on_rec:
        on_why += " " + decide
    out.append(_option("on-demand", f"On-demand {gpu} ({_plural(gpus, 'GPU')})", on_rec, on_why,
                       ["Release at any time", "You pay only for the hours you use, at the highest hourly rate"],
                       _use_cost(ctx, p_on, exp, gh, gpus, months, f"on-demand {gpu}") if exp is not None
                       else _term_cost(ctx, p_on, gpus, months, f"on-demand {gpu}"), "medium",
                       "Capacity is not guaranteed for the term.", cites))
    return out


def opts_scheduler(ctx: Ctx, review: bool = False) -> list[dict]:
    """`review`: the step is already done with a ready cluster. Reusing it comes first, marked "already in place", and
    the new-cluster options follow (not recommended), so the choice can be reviewed while the step stays done."""
    tb = ctx.tb
    cat = tb.catalogue()
    if cat is None:
        return []
    cites = [tb.cite("catalogue"), tb.cite("prices")]
    shapes = {s["id"]: s for s in cat["cluster_shapes"]}
    clusters = tb.clusters() or []
    util = {r["id"]: r for r in (tb.utilisation() or {}).get("resources", []) if r["kind"] == "cluster"}
    region = ctx.placement_region()
    from ... import permissions as perm
    services = perm.project_service_keys(tb.db, tb.project.id)
    out = []
    reuse = None
    for c in clusters:
        u = util.get(c["id"])
        if c["status"] == "ready" and u and u.get("recommendation") and u["recommendation"]["code"] in ("rightsize", "release"):
            reuse = (c, u)
            break
    if review:
        c = next((x for x in clusters if x["status"] == "ready"), None)
        if c is None:
            return []
        reuse = (c, util.get(c["id"]))
    if reuse:
        c, u = reuse
        cites += [tb.cite("clusters")] + ([tb.cite("utilisation")] if u else [])
        busy = (f"{c['name']} was busy {_pct(u['utilisation_pct'])} of the time over 7 days; its idle time cost {_amount(u['idle_cost'])} USD. "
                if u else "")
        out.append(_option("reuse", f"Reuse {c['name']} ({c['type']}, {c['gpus']} x {c['gpu_type']})", True,
                           (f"{c['name']} is ready in {c['region']}. " if review else "")
                           + busy + "Running the new jobs there uses GPUs you already pay for.",
                           ["No new cluster to run", f"Stays in {c['region']}", "Shares the cluster with the work already on it"],
                           _cost(0, "USD", "extra", "No new GPUs: the jobs use the cluster's existing GPU-hours") if not tb.contract_billing
                           else _no_cost("Billed on contract"),
                           "low", "Jobs share the cluster's queue with the existing work.", cites,
                           in_place=f"already in place: {c['name']}" if review else None))
    pref = ctx.p.get("scheduler")
    for sid, kind, label, why, trade in (
            ("slurm-h100-small", "slurm", "Slurm", "Batch training and scoring with sbatch, fair share and per-job accounting.",
             ["Familiar to HPC and quant teams", "No serving or notebooks on the same cluster"]),
            ("k8s-h200-small", "kubernetes", "Kubernetes", "Containers, Kueue queues, serving and notebooks on one cluster.",
             ["One cluster for training and serving", "Jobs are containers: images must be built first"])):
        s = shapes.get(sid)
        if s is None:
            continue
        sku = next((x for x in cat["skus"] if x["id"] == s["sku"]), None)
        price = ctx.gpu_hour(sku and sku["billing_sku"])
        gpus = s["gpus_per_node"] * s["nodes"]
        enabled = ("slurm" if kind == "slurm" else "k8s") in services
        rec = not reuse and ((pref == kind) or (pref is None and kind == ("slurm" if ctx.workflow_id in ("onboard-data", "sovereign-cluster") else "kubernetes")))
        tr = list(trade)
        if not enabled:
            tr.append(f"{SERVICE_NAMES['slurm' if kind == 'slurm' else 'k8s']} is not enabled in this project: a project admin enables it in Settings")
        out.append(_option(kind, f"New {label} cluster ({s['id']}: {gpus} x {s['gpu_type']})", rec and enabled, why, tr,
                           _term_cost(ctx, price, gpus, 1, f"{label} {s['gpu_type']}") if not tb.contract_billing else _no_cost("Billed on contract"),
                           "low" if enabled else "medium",
                           f"Billed per GPU-hour from creation, {_plural(s['min_nodes'], 'node')} to {s['max_nodes']} nodes."
                           if enabled else "Needs the service enabled first.",
                           cites, "cluster", {"name": f"{ctx.prefix}-{'slurm' if kind == 'slurm' else 'k8s'}", "shape": s["id"],
                                              "region": region or ""}))
    if out and not any(o["recommended"] for o in out):
        out[0]["recommended"] = True
    return out


def opts_data_source(ctx: Ctx) -> list[dict]:
    from ...routers.datasets import project_prefix
    tb = ctx.tb
    ds = tb.datasets()
    if ds is None:
        return []
    cites = [tb.cite("datasets")]
    sens = ctx.sensitive_datasets()
    classification = sens[0]["classification"] if sens else (ds[0]["classification"] if ds else "internal")
    prefix = project_prefix(tb.project)
    name = f"{ctx.prefix}-features" if ctx.workflow_id == "onboard-data" else f"{ctx.prefix}-train"
    if any(d["name"] == name for d in ds):
        name = f"{name}-{len(ds) + 1}"
    waiting = [d for d in ds if d["status"] == "awaiting_upload"]
    rec_vast = not waiting and (bool(sens) or ctx.workflow_id == "onboard-data")
    out = []
    if waiting:
        # A dataset already registered and waiting for its file: finishing it beats registering a second one.
        w = waiting[0]
        out.append(_option("complete", f"Finish the upload of {w['name']}", True,
                           f"{w['name']} is registered ({w['classification']}) but nothing has been uploaded to it yet. Put the JSONL file at "
                           f"{w['uri']}, under the project's VAST S3 prefix, and check it: the name and classification already "
                           "recorded are kept and no second dataset is made.",
                           ["Keeps the dataset, its name and its classification", "The file must be at exactly that location",
                            "Validated in place, so large files are fine"],
                           _no_cost("Storage is not priced in the rate card, so no amount is shown"), "low",
                           "The check refuses an empty location (upload_missing), so nothing half-done is used.", cites,
                           "dataset", {"mode": "complete", "dataset_id": w["id"], "name": w["name"], "uri": w["uri"]}))
    return out + [
        _option("vast", "Register a new dataset from the project's VAST S3 prefix", rec_vast,
                f"The data stays in object storage: the dataset points at {prefix} and is validated in place."
                + (f" It is classified {classification}, so it should not pass through a laptop." if sens else ""),
                ["Files must already be under the project prefix; other locations are refused (uri_outside_project)",
                 "No browser upload, so large files are fine"],
                _no_cost("Storage is not priced in the rate card, so no amount is shown"), "low",
                "The project prefix is the only location the platform reads from.", cites,
                "dataset", {"mode": "import", "name": name, "format": "jsonl", "uri": f"{prefix}{name}.jsonl", "classification": classification}),
        _option("upload", "Upload a new file through the console", not rec_vast and not waiting,
                "A pre-signed upload URL takes one JSONL file or documents (PDF, Word, text, a zip of a folder).",
                ["The file is copied from your computer", "Counts and line numbers are kept, never the content"],
                _no_cost("Storage is not priced in the rate card, so no amount is shown"),
                "medium" if sens else "low",
                f"A {classification} file leaves the controlled store for a laptop first." if sens else "Fine for small files.",
                cites, "dataset", {"mode": "upload", "name": name, "format": "jsonl", "classification": classification}),
    ]


def opts_method(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    ds = [d for d in (tb.datasets() or []) if d["status"] == "ready" and d.get("kind", "chat") == "chat"]
    base_name = "qwen2.5-7b-instruct"
    base = tb.catalogue_version(base_name)
    gpu = ctx.gpu()
    runs = tb.measures() or []
    cites = [tb.cite("datasets")]
    if runs:
        cites.append(tb.cite("measures"))
    texts = {"lora": ("LoRA", "Trains a small adapter on a frozen base; many adapters share one base deployment.",
                      ["Cheapest and fastest", "Served as an adapter on the base model"]),
             "qlora": ("QLoRA", "LoRA on a 4-bit base: fits larger bases on fewer GPUs, a little slower per step.",
                       ["Fewest GPUs", "Dequantising the base lowers MFU"]),
             "full": ("Full fine-tuning", "Updates every weight: the highest quality ceiling, the most GPUs.",
                      ["Most GPUs and the highest cost", "Needs its own dedicated deployment"])}
    est = {}
    for method in ("lora", "qlora", "full"):
        if ds and base:
            e = tb.estimate(method, gpu, ds[0]["id"], base)
            if e is not None:
                est[method] = e
    if est:
        cites.append(tb.cite("estimate"))
    cheapest = min(est, key=lambda m: Decimal(est[m]["total"])) if est else "lora"
    rec = cheapest if ctx.p["prefer_cost"] else ("lora" if "lora" in est or not est else cheapest)
    past = {}
    for r in runs:
        past.setdefault(r["method"], r)
    out = []
    for method, (label, why, trade) in texts.items():
        e = est.get(method)
        w = why
        if method in past and past[method]["mfu"] is not None:
            w += f" Your run {past[method]['name']} reached MFU {past[method]['mfu'] * 100:.0f}%."
        if e is None:
            cost = _no_cost("The estimate needs a ready chat dataset" if not ds else (tb.gaps.get("estimate") or "No estimate"),
                            missing="estimate")
        elif tb.contract_billing:
            cost = _no_cost("Billed on contract")
        else:
            cost = _cost(Decimal(e["total"]), e["currency"], "for the run",
                         f"Estimate for {base_name} on {ds[0]['name']}: {e['gpus']} x {gpu} for {e['hours']} h ({e['sku']})", e["sku"])
        out.append(_option(method, f"{label} on {base_name}", method == rec, w, trade, cost,
                           "low" if method != "full" else "medium",
                           "Quality depends on the data more than the method." if method != "full" else "Most GPUs held for the longest time.",
                           cites, "finetune", {"objective": "sft", "method": method, "base": base_name,
                                               "dataset_id": ds[0]["id"] if ds else "", "gpu_type": gpu,
                                               "output_model_name": f"{ctx.prefix}-{method}"}))
    return out


def _deploy_source(ctx: Ctx) -> tuple[dict | None, str]:
    tb = ctx.tb
    if ctx.workflow_id == "fine-tune-deploy":
        v = tb.own_versions(("approved", "canary", "live"))
        if v:
            return {"kind": "model_version", "id": v[0]["id"]}, f"{v[0]['model']} v{v[0]['version']}"
        return None, ""
    vid = tb.catalogue_version("llama-3.1-8b-instruct")
    return ({"kind": "model_version", "id": vid}, "llama-3.1-8b-instruct") if vid else (None, "")


def opts_tier(ctx: Ctx) -> list[dict]:
    from ..deploy.routes import PlanIn, plan_deployment
    tb = ctx.tb
    source, label = _deploy_source(ctx)
    if source is None:
        return []
    an = tb.gateway()
    load = {}
    if an and an["totals"]["requests"]:
        t = an["totals"]
        load = {"requests_per_minute": max(1, math.ceil(t["requests"] / (7 * 1440))),
                "prompt_tokens": max(1, (t["input_tokens"] + t["cached_tokens"]) // t["requests"]),
                "output_tokens": max(1, t["output_tokens"] // t["requests"])}
    cites = [tb.cite("gateway")] if an else []
    out = []
    choices = [("serverless", None, "Serverless (pay per token)"), ("dedicated", "H100", "Dedicated H100"),
               ("dedicated", "H200", "Dedicated H200")]
    plans = {}
    for tier, gpu, title in choices:
        key = f"plan:{tier}:{gpu}"

        def run(tier=tier, gpu=gpu):
            body = PlanIn(source=source, tier=tier, load=load or {}, gpu_type=gpu)
            return plan_deployment(body=body, project_id=tb.project.id, user=tb.user, db=tb.db)
        p = tb._get(key, run)
        tb.gaps.pop(key, None)
        if p is not None:
            plans[(tier, gpu)] = p
    if not plans:
        return []
    cites.append(tb.cite("plan"))
    cheapest = min(plans, key=lambda k: Decimal(plans[k]["monthly_cost"]))
    rec = cheapest if (ctx.p["prefer_cost"] or not load) else min(
        [k for k in plans if k[0] == "dedicated"] or list(plans), key=lambda k: Decimal(plans[k]["monthly_cost"]))
    traffic = (f"At your traffic over 7 days ({load['requests_per_minute']} requests a minute, {load['prompt_tokens']} prompt and "
               f"{load['output_tokens']} output tokens each). ") if load else "At the planner's default load (no traffic yet). "
    for (tier, gpu), p in plans.items():
        title = next(t for ti, g, t in choices if ti == tier and g == gpu)
        if tier == "serverless":
            why = traffic + f"Billed per token ({p['price_basis']}); nothing to size or keep running."
            trade = ["Scales to zero by design", "Published rate limits apply", "Shared pool: latency varies with load"]
            risk = ("medium", "Latency is not reserved for you.")
        else:
            why = traffic + f"{p['gpu_count']} x {p['gpu_type']} at {p['precision']}, {_plural(p['replicas'], 'replica')}; {p['price_basis']}."
            trade = ["GPUs reserved for this project", "Set minimum replicas to 0 to scale to zero when idle",
                     "LoRA adapters share the base deployment"]
            risk = ("low", "Predictable latency; you pay for idle time unless it scales to zero.")
        cost = _no_cost("Billed on contract") if tb.contract_billing else _cost(
            Decimal(p["monthly_cost"]), p["currency"], "a month", f"Deployment planner: {p['price_basis']}", None)
        out.append(_option(f"{tier}-{gpu or 'pool'}".lower(), f"{title}: {label}", (tier, gpu) == rec, why, trade, cost,
                           risk[0], risk[1], cites, "deployment",
                           {"kind": source["kind"], "id": source["id"], "tier": tier, "gpu_type": gpu or "",
                            "name": f"{ctx.prefix}-{tier}" + (f"-{gpu.lower()}" if gpu else "")}))
    return out


def opts_slo(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    an = tb.gateway()
    if an is None:
        return []
    cites = [tb.cite("gateway")]
    t, slo = an["totals"], an["slo"]
    default = slo["default"]
    traffic = bool(t["requests"]) and t["p95_ttft_ms"] is not None
    out = []
    if traffic:
        ttft = _ceil_to(t["p95_ttft_ms"] * 1.25, 50)
        itl = max(1, math.ceil((t["p95_itl_ms"] or default["itl_ms"]) * 1.25))
        g = f"{t['goodput'] * 100:.1f}%" if t["goodput"] is not None else "not measured"
        out.append(_option("observed", f"Match today's service: TTFT {ttft} ms, ITL {itl} ms", True,
                           f"Over 7 days p95 time to first token was {t['p95_ttft_ms']} ms and p95 inter-token latency {t['p95_itl_ms']} ms "
                           f"across {t['requests']} requests; goodput against the objective in force is {g}. This sets the objective 25% above p95.",
                           ["Goodput then tracks real regressions", "Tighter than the platform default"],
                           _no_cost("An objective changes no price"), "low", "Few requests should miss it on a normal day.",
                           cites, "slo", {"scope": "project", "ttft_ms": ttft, "itl_ms": itl}))
    out.append(_option("default", f"Platform default: TTFT {default['ttft_ms']} ms, ITL {default['itl_ms']} ms", not traffic,
                       f"The default objective ({default['source']})." + ("" if traffic else " There is no traffic in the last 7 days to measure against yet."),
                       ["Loose enough for batch and background work", "May hide a slow interactive model"],
                       _no_cost("An objective changes no price"), "low" if not traffic else "medium",
                       "Interactive users may notice slowness before goodput drops.", cites,
                       "slo", {"scope": "project", "ttft_ms": default["ttft_ms"], "itl_ms": default["itl_ms"]}))
    out.append(_option("interactive", "Interactive reference: TTFT 450 ms, ITL 40 ms", False,
                       "The MLPerf Inference v5.0 interactive limits (TTFT p99 450 ms, TPOT 40 ms; docs/MEASUREMENTS.md).",
                       ["Strict: suits chat and agents", "Usually needs dedicated GPUs"],
                       _no_cost("An objective changes no price"), "high" if traffic and (t["p95_ttft_ms"] or 0) > 450 else "medium",
                       "Requests above it count against goodput." + (f" Today's p95 TTFT is {t['p95_ttft_ms']} ms." if traffic else ""),
                       cites, "slo", {"scope": "project", "ttft_ms": 450, "itl_ms": 40}))
    return out


def opts_budget(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    an = tb.gateway()
    if an is None:
        return []
    cites = [tb.cite("gateway")]
    pol = tb.project_policy()
    if pol is not None:
        cites.append(tb.cite("policies"))
    t = an["totals"]
    tokens = t["input_tokens"] + t["cached_tokens"] + t["output_tokens"]
    if not tokens:
        return [_option("wait", "Set per-minute limits now, a budget after a week of traffic", True,
                        "There is no gateway traffic in the last 7 days, so any monthly budget would be a guess.",
                        ["Limits stop bursts now", "Revisit once usage appears"], _no_cost("No traffic to price"), "medium",
                        "Spend is uncapped until a budget is set.", cites)]
    month = tokens * 30 // 7
    cost_by_model = {m["model"]: m for m in an["by_model"]}
    per_m = [Decimal(m["cost_per_million_tokens"]) for m in cost_by_model.values() if m.get("cost_per_million_tokens")]
    unit = max(per_m) if per_m else None
    out = []
    for oid, factor, rec in (("headroom", Decimal("1.5"), True), ("loose", Decimal("3"), False)):
        budget = int(_ceil_to(int(Decimal(month) * factor), 1_000_000))
        cost = (_cost(Decimal(budget) / 1_000_000 * unit, "USD", "a month at most",
                      f"{budget} tokens at the highest cost per 1M tokens of your models ({unit} USD)")
                if unit is not None and not tb.contract_billing else _no_cost("Dedicated models are billed on GPU time, not tokens"))
        out.append(_option(oid, f"Monthly budget of {budget:,} tokens", rec,
                           f"{tokens:,} tokens went through the gateway in 7 days, about {month:,} a month; this allows {factor}x that.",
                           ["Requests over it are refused with token_budget_exceeded", "Resets on the 1st of each month (UTC)"],
                           cost, "low" if rec else "medium",
                           "A traffic spike above it is refused." if rec else "A runaway client can spend up to this before it stops.",
                           cites, "policy", {"token_budget": budget}))
    out.append(_option("none", "No budget", False, "Keep only the published per-minute limits.",
                       ["Nothing refused for spend", "Spend is uncapped"], _no_cost("Uncapped"), "high",
                       "A leaked key or a loop can spend without limit until someone notices.", cites))
    return out


def opts_idle(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    flagged = ctx.flagged()
    if not flagged:
        return []
    cites = [tb.cite("utilisation")]
    idle = sum(Decimal(r["idle_cost"]) for r in flagged)
    items = "; ".join(f"{r['name']}: {_pct(r['utilisation_pct'])} busy, idle cost {r['idle_cost']} USD ({r['recommendation']['code'].replace('_', ' ')})"
                      for r in flagged)
    return [
        _option("act", "Act on the recommendations", True, f"Over 7 days: {items}.",
                ["Release stops the billing at once", "Rightsize keeps the resource with fewer GPUs"],
                _no_cost("Billed on contract") if tb.contract_billing else _cost(idle, "USD", "idle cost in 7 days",
                                                                               "Sum of the idle cost of the flagged resources (GPU utilisation)"),
                "low", "Check nobody still needs a resource before releasing it.", cites),
        _option("keep", "Keep them as they are", False, "Keep the capacity for work that is coming.",
                ["No change to running work", "The idle cost continues"],
                _no_cost("Billed on contract") if tb.contract_billing else _cost(idle, "USD", "every 7 days",
                                                                               "The same idle cost again next week, if usage stays the same"),
                "medium", "Idle GPUs keep billing.", cites),
    ]


RISK = {"reserve": ("low", "Capacity is held for the term whether it is used or not."),
        "raise_quota": ("medium", "The platform operator raises the quota; until then launches above it are refused (quota_exceeded)."),
        "move": ("medium", "The workload must run on the other GPU type or in the other region."),
        "release": ("low", "Check nobody still needs the capacity before releasing it.")}


def opts_forecast(ctx: Ctx) -> list[dict]:
    """The forecast's recommendations as options (docs/FORECAST.md): reserve on the shared rule, raise the quota, move
    an item, release idle GPUs. A GPU type named in the intent comes first; one option is recommended."""
    f = ctx.tb.forecast()
    if not f or not f["recommendations"]:
        return []
    cites = [ctx.tb.cite("forecast")]
    g = ctx.p.get("gpu_type")
    recs = sorted(f["recommendations"], key=lambda r: (g is not None and r["gpu_type"] != g,))
    first = next((r["id"] for r in recs if r["recommended"]), None)
    out = []
    for r in recs[:4]:
        level, text = RISK[r["kind"]]
        out.append(_option(r["id"], r["title"], r["id"] == first, r["why"], r["assumptions"], r["cost"], level, text,
                           cites + ([ctx.tb.cite("prices")] if r["kind"] == "reserve" else []),
                           r["draft"]["form"] if r["draft"] else None, r["draft"]["fields"] if r["draft"] else None))
    return out


def _shortfall_text(sf: dict) -> str:
    return (f"From {sf['first_label']} the P50 demand for {sf['gpu_type']} ({_num(sf['demand_p50'])}) is above supply "
            f"({_num(sf['supply'])}): {_plural(sf['gpus_needed'], 'more GPU')} needed at the peak in {sf['peak_label']}.")


DECISIONS = {"forecast_action": opts_forecast, "residency": opts_residency, "capacity_term": opts_capacity, "scheduler": opts_scheduler,
             "data_source": opts_data_source, "method": opts_method, "tier": opts_tier, "slo": opts_slo,
             "budget": opts_budget, "idle": opts_idle}


# ------------------------------------------------------------------ step states

def _job_count(ctx: Ctx) -> int:
    from sqlalchemy import func, select
    from ..workloads.tables import SlurmJob, WorkloadJob
    tb = ctx.tb
    n = 0
    for table, services in ((WorkloadJob, ["jobs"]), (SlurmJob, ["slurm"])):
        if tb.can("read", services):
            n += tb.db.scalar(select(func.count()).select_from(table).where(
                table.organisation_id == tb.user.organisation_id, table.project_id == tb.project.id)) or 0
    return n + ctx.f.jobs


def state_of(sid: str, ctx: Ctx) -> tuple[bool, str, str]:
    """(done, why it is done, what is missing)."""
    tb, f = ctx.tb, ctx.f
    if sid == "region":
        s = tb.sovereignty()
        tb.cite("sovereignty")
        a = (s or {}).get("applies")
        if a:
            return True, (f"Sovereign ({a['scope']}): control plane in {a['control_plane_region']}." if a["sovereign"]
                          else "Recorded as not sovereign."), ""
        return False, "", "No residency decision is recorded for this project."
    if sid == "capacity":
        res = tb.reservations()
        if res is None:
            return False, "", "Reservations are visible to organisation admins only."
        tb.cite("reservations")
        active = [r for r in res if r["status"] == "active"]
        if active:
            r = active[0]
            return True, f"{_plural(len(active), 'active reservation')}: {r['gpus']} x {r['gpu_type']} in {r['region']} for {_plural(r['months'], 'month')}.", ""
        return False, "", "No reservation: the organisation runs on demand."
    if sid == "compute":
        cl = tb.clusters() or []
        ready = [c for c in cl if c["status"] == "ready"]
        if cl:
            tb.cite("clusters")
        if ready:
            c = ready[0]
            return True, f"{c['name']} ({c['type']}, {c['gpus']} x {c['gpu_type']}, {c['region']}) is ready.", ""
        if f.clusters:
            return True, f"The project runs on {_plural(f.clusters, 'shared cluster')}.", ""
        busy = [c for c in cl if c["status"] in ("provisioning", "updating", "scaling", "repairing")]
        if busy:
            return False, "", f"{busy[0]['name']} is {busy[0]['status']}; this step is done when it is ready."
        return False, "", "The project has no cluster yet."
    if sid == "data":
        ds = tb.datasets()
        if ds is None:
            return False, "", "Datasets are not visible to you."
        tb.cite("datasets")
        ready = [d for d in ds if d["status"] == "ready"]
        if ready:
            return True, f"{_plural(len(ready), 'dataset')} ready: {', '.join(d['name'] for d in ready[:3])}.", ""
        waiting = [d for d in ds if d["status"] == "awaiting_upload"]
        if waiting:
            return False, "", f"{waiting[0]['name']} ({waiting[0]['classification']}) is registered but nothing is uploaded yet."
        return False, "", "No datasets yet."
    if sid == "first-job":
        n = _job_count(ctx)
        return (n > 0), f"{_plural(n, 'job')} submitted.", "No job has run on the project's queue yet."
    if sid == "evidence":
        from ..platform.routes import list_evidence
        ev = tb._get("evidence", lambda: list_evidence(user=tb.user, db=tb.db))
        if ev is None:
            return False, "", "Evidence is recorded by organisation admins."
        tb.cite("evidence")
        if ev["items"]:
            e = ev["items"][-1]
            return True, f"Evidence recorded ({e['status']}).", ""
        return False, "", "No evidence recorded yet."
    if sid == "launch":
        return f.jobs > 0, f"{_plural(f.jobs, 'training job')}" + (f", {f.jobs_running} running." if f.jobs_running else "."), "No fine-tune yet."
    if sid == "evaluate":
        return f.evaluations > 0, f"{_plural(f.evaluations, 'evaluation')} finished.", "No evaluation has finished."
    if sid == "approve":
        return f.approved > 0, f"{_plural(f.approved, 'version')} approved.", "No version is approved yet."
    if sid == "deploy":
        return ctx.own_deployed(), "Your fine-tuned model is serving.", "Your model is not deployed yet."
    if sid == "pick":
        any_tier = sum(f.tiers.values())
        return any_tier > 0 or f.routes > 0, "A model is deployed or reachable.", "No model is deployed in this project."
    if sid == "serve":
        any_tier = sum(f.tiers.values())
        return any_tier > 0 or f.endpoints > 0, f"{_plural(f.endpoints, 'endpoint')} in this project.", "Nothing is deployed yet."
    if sid == "slo":
        an = tb.gateway()
        if an is None:
            return False, "", "Gateway data is not visible to you."
        tb.cite("gateway")
        p = an["slo"]["project"]
        if p:
            return True, f"Objective set: TTFT {p['ttft_ms']} ms, ITL {p['itl_ms']} ms.", ""
        return False, "", f"The platform default applies (TTFT {an['slo']['default']['ttft_ms']} ms, ITL {an['slo']['default']['itl_ms']} ms)."
    if sid == "guardrails":
        return f.guardrails, "Guardrails are set for this project.", "No guardrails are set."
    if sid == "key":
        return f.keys > 0, f"{_plural(f.keys, 'active key')}.", "No API key yet."
    if sid == "test":
        return f.usage_events > 0 and f.routes > 0, "Requests have reached the gateway.", "No requests yet."
    if sid == "budget":
        pol = tb.project_policy()
        if pol is None:
            return False, "", "Gateway policies are not visible to you."
        tb.cite("policies")
        p = pol["project"]
        if p and p["token_budget"] is not None:
            return True, f"Monthly budget: {p['token_budget']:,} tokens.", ""
        return False, "", "No token budget on the project policy."
    if sid == "routes":
        return f.routing_rules > 0, f"{_plural(f.routing_rules, 'routing rule')}.", "No routing rule yet."
    if sid == "review":
        u = tb.utilisation()
        held = [r for r in (u or {}).get("resources", []) if r["gpu_hours_allocated"] >= 24]
        if u is not None:
            tb.cite("utilisation")
        if held:
            return True, f"Utilisation over 7 days: {_pct(u['totals']['utilisation_pct'])} busy.", ""
        return False, "", "Less than a day of GPU time to judge yet."
    if sid == "usage":
        use = tb.usage()
        if use is None:
            return False, "", "Usage is not visible to you."
        tb.cite("usage")
        t = use["totals"]
        if t["gpu_hours"] or t["tokens"]:
            amount = f", {money(t['amount'])} {use['currency']}" if t.get("amount") is not None and use["currency"] else ""
            return True, f"Last 30 days: {t['gpu_hours']:.1f} GPU-hours and {t['tokens']:,} tokens{amount}.", ""
        return False, "", "No usage in the last 30 days."
    if sid == "idle":
        flagged = ctx.flagged()
        if tb.utilisation() is not None:
            tb.cite("utilisation")
        if not flagged:
            return True, "No resource is flagged as idle.", ""
        return False, "", f"{_plural(len(flagged), 'resource')} flagged: " + ", ".join(
            f"{r['name']} ({r['recommendation']['code'].replace('_', ' ')})" for r in flagged) + "."
    if sid == "training-efficiency":
        runs = tb.measures()
        if runs is None:
            return False, "", "Fine-tune measures are not visible to you."
        tb.cite("measures")
        warn = [r for r in runs if any(i["severity"] in ("warning", "critical") for i in r["insights"])]
        if not warn:
            return True, (f"{_plural(len(runs), 'run')}, no warnings." if runs else "No fine-tunes to review."), ""
        return False, "", f"{_plural(len(warn), 'run')} with findings: " + ", ".join(
            f"{r['name']} ({', '.join(i['code'] for i in r['insights'] if i['severity'] in ('warning', 'critical'))})" for r in warn[:3]) + "."
    if sid == "goodput":
        an = tb.gateway()
        if an is None:
            return False, "", "Gateway data is not visible to you."
        tb.cite("gateway")
        t = an["totals"]
        if not t["requests"]:
            return True, "No traffic in the last 7 days.", ""
        if t["goodput"] is not None and t["goodput"] >= 0.99:
            return True, f"Goodput {t['goodput'] * 100:.1f}% over 7 days.", ""
        return False, "", f"Goodput {t['goodput'] * 100:.1f}% over 7 days, under the 99% target." if t["goodput"] is not None else "Goodput is not measured."
    if sid == "pipeline":
        items = tb.demand()
        if items is None:
            return False, "", "The pipeline is not visible to you."
        tb.cite("pipeline")
        # The forecast this workflow runs covers every project for an organisation admin: say so, with this project's share.
        f = tb.forecast() if tb.is_admin else None
        scope = f["items"] if f is not None and f["scope"] == "organisation" else None
        every = scope if scope is not None else items
        if every:
            stages = ", ".join(f"{sum(i['stage'] == st for i in every)} {st}" for st in ("idea", "proposed", "approved", "committed")
                               if any(i["stage"] == st for i in every))
            if scope is None:
                return True, f"{_plural(len(items), 'demand item')} in this project ({stages}).", ""
            projects = len({i["project_id"] for i in scope})
            return True, (f"{_plural(len(scope), 'demand item')} across {_plural(projects, 'project')} ({len(items)} in this "
                          f"project; {stages}). The forecast covers all of them."), ""
        return False, "", "This project has no demand items yet."
    if sid == "pipeline-confirm":
        items = tb.demand()
        if items is None:
            return False, "", "The pipeline is not visible to you."
        tb.cite("pipeline")
        firm = [i for i in items if i["stage"] in ("approved", "committed")]
        if firm:
            return True, "Agreed: " + ", ".join(f"{i['name']} ({i['gpu_count']} x {i['gpu_type']}, {i['stage']})" for i in firm[:3]) + ".", ""
        if items:
            return False, "", f"{_plural(len(items), 'item')} {_is(len(items))} still an idea or proposed: an organisation admin approves or commits what is agreed."
        return False, "", "Add what this project plans to run first."
    if sid in ("forecast", "forecast-action", "forecast-review"):
        f = tb.forecast()
        if f is None or f["scope"] != "organisation":
            return False, "", "The organisation-wide forecast is visible to organisation admins only."
        tb.cite("forecast")
        sf = f["shortfalls"]
        if sid == "forecast":
            if sf:
                return True, f"Forecast for {_plural(f['horizon'], 'month')}: " + " ".join(_shortfall_text(x) for x in sf), ""
            return True, f"Forecast for {_plural(f['horizon'], 'month')}: no shortfall at P50.", ""
        if sid == "forecast-action":
            todo = [r for r in f["recommendations"] if r["recommended"] and r["kind"] == "reserve"]
            if not sf and not todo:
                return True, "Supply covers the P50 demand in every month.", ""
            if not todo:
                return True, "The reservations the rule supports are in place. " + " ".join(
                    f"{x['gpu_type']} is still short in {x['first_label']}: the quota needs raising." for x in sf), ""
            return False, "", (" ".join(_shortfall_text(x) for x in sf) + " " if sf else "") + \
                "The forecast recommends: " + "; ".join(r["title"] for r in f["recommendations"] if r["recommended"]) + "."
        res = tb.reservations() or []
        old = [r for r in res if r["status"] == "active" and r["starts_at"] and
               (datetime.now(timezone.utc) - datetime.fromisoformat(r["starts_at"])).days >= 30]
        if old:
            return True, f"A reservation has run for a month since {old[0]['starts_at'][:10]}: compare it with the forecast.", ""
        due = (datetime.now(timezone.utc) + timedelta(days=30)).date().isoformat()
        return False, "", f"Come back on {due}: compare the forecast with the metered use and update the pipeline."
    if sid == "forecast-commit":
        items = tb.demand()
        if items is None:
            return False, "", "The pipeline is not visible to you."
        tb.cite("pipeline")
        approved = [i for i in items if i["stage"] == "approved"]
        if approved:
            return False, "", f"{_and([i['name'] for i in approved])} {_is(len(approved))} approved, not committed yet."
        return True, "Nothing approved is waiting to be committed.", ""
    raise KeyError(sid)


def blocked_reason(spec: dict, ctx: Ctx) -> str | None:
    from ... import permissions as perm
    tb = ctx.tb
    if spec["admin"] and not tb.is_admin:
        return "Needs an organisation admin. Ask one to do this step."
    services = spec["services"]
    if services:
        enabled = perm.project_service_keys(tb.db, tb.project.id)
        if not any(s in enabled for s in services):
            names = " or ".join(SERVICE_NAMES.get(s, s) for s in services)
            return f"{names} is not enabled in this project. A project admin can enable it in Settings."
        action = "create" if spec["form"] or spec["decision"] else "read"
        if not tb.can(action, services):
            return "Your role cannot do this step in this project."
    return None


# ------------------------------------------------------------------ the plan

def insights(ctx: Ctx) -> list[dict]:
    tb = ctx.tb
    out = []
    for r in ctx.flagged()[:3]:
        out.append({"id": f"util-{r['id'][:8]}", "severity": r["recommendation"]["severity"],
                    "text": f"{r['name']}: {r['recommendation']['message']}", "citations": [tb.cite("utilisation")]})
    u = tb.utilisation() or {}
    for r in u.get("resources", []):
        rec = r.get("recommendation")
        if rec and rec["code"] == "health_check":
            out.append({"id": f"health-{r['id'][:8]}", "severity": "critical", "text": f"{r['name']}: {rec['message']}",
                        "citations": [tb.cite("utilisation")]})
    for d in ctx.sensitive_datasets()[:2]:
        out.append({"id": f"class-{d['id'][:8]}", "severity": "info",
                    "text": f"{d['name']} is classified {d['classification']}: keep it in a sovereign region and out of laptops.",
                    "citations": [tb.cite("datasets")]})
    if ctx.workflow_id in ("fine-tune-deploy", "cost-review"):
        for r in (tb.measures() or [])[:5]:
            for i in r["insights"]:
                if i["severity"] in ("warning", "critical"):
                    out.append({"id": f"ft-{r['id'][:8]}-{i['code']}", "severity": i["severity"],
                                "text": f"{r['name']}: {i['message']}", "citations": [tb.cite("measures")]})
                    break
    if ctx.workflow_id in ("deploy-endpoint", "gateway-setup", "cost-review", "fine-tune-deploy"):
        an = tb.gateway()
        if an and an["totals"]["requests"] and an["totals"]["goodput"] is not None and an["totals"]["goodput"] < 0.99:
            out.append({"id": "goodput", "severity": "warning",
                        "text": f"Goodput is {an['totals']['goodput'] * 100:.1f}% over 7 days: some requests miss the latency objective.",
                        "citations": [tb.cite("gateway")]})
    if ctx.workflow_id in ("onboard-data", "sovereign-cluster", "cost-review"):
        quota, held, room = ctx.quota_room(ctx.gpu())
        if room is not None and room <= 0:
            out.append({"id": "quota", "severity": "warning",
                        "text": f"The {ctx.gpu()} quota ({quota}) is fully held: new {ctx.gpu()} capacity will be refused until something is released.",
                        "citations": [tb.cite("capacity")]})
    if ctx.workflow_id in ("capacity-forecast", "cost-review") and tb.is_admin:
        f = tb.forecast()
        for sf in (f or {}).get("shortfalls", [])[:2]:
            out.append({"id": f"forecast-{sf['gpu_type'].lower()}", "severity": "warning",
                        "text": "Capacity forecast: " + _shortfall_text(sf) + " See Capacity › Forecast.",
                        "citations": [tb.cite("forecast")]})
    if tb.contract_billing:
        out.append({"id": "contract", "severity": "info", "text": "Your organisation is billed on contract, so no amounts are shown.",
                    "citations": [tb.cite("usage")]})
    return out[:6]


def build(tb: ToolBox, workflow_id: str, params: dict, page: str) -> dict:
    wf = WORKFLOWS[workflow_id]
    ctx = Ctx(tb, workflow_id, params)
    tb.cite("journeys")
    rows = []
    for n, (sid, prereq) in enumerate(wf["steps"], start=1):
        spec = CAT["steps"][sid]
        tb.recording = []
        done, why_done, why_todo = state_of(sid, ctx)
        # The sources the step's status was read from; the project state (journeys) when no other tool was needed.
        cites, tb.recording = tb.recording or ["journeys"], None
        rows.append({"id": sid, "n": n, "spec": spec, "done": done, "why_done": why_done, "why_todo": why_todo, "prereq": prereq,
                     "blocked": None if done else blocked_reason(spec, ctx), "citations": cites})
    by_id = {r["id"]: r for r in rows}
    steps, next_seen = [], False
    for r in rows:
        spec = r["spec"]
        waiting = [p for p in r["prereq"] if not by_id[p]["done"]]
        if r["done"]:
            status, reason = "done", r["why_done"]
        elif r["blocked"]:
            status, reason = "blocked", r["blocked"]
        elif waiting:
            status, reason = "todo", f"After step {by_id[waiting[0]]['n']}: {lc(by_id[waiting[0]]['spec']['title'])}. {r['why_todo']}".strip()
        elif not next_seen:
            status, reason, next_seen = "next", r["why_todo"], True
        else:
            status, reason = "todo", r["why_todo"]
        if status != "done":
            options = DECISIONS[spec["decision"]](ctx) if spec["decision"] else []
        elif spec["decision"] == "scheduler":
            # Done with a ready cluster: the options stay visible for review, reusing it first; the step stays done.
            options = opts_scheduler(ctx, review=True)
        else:
            options = []
        rec = next((o for o in options if o["recommended"]), None)
        draft = (rec or {}).get("draft") if rec and status != "done" else None
        if draft is None and spec["form"] and status != "done":
            draft = {"form": spec["form"], "fields": default_fields(spec["form"], ctx)}
        token = draft_token(workflow_id, r["id"], draft["form"], draft["fields"]) if draft else None
        steps.append({"id": r["id"], "n": r["n"], "title": spec["title"], "page": spec["page"],
                      "page_label": page_label(spec["page"]), "section": spec["section"], "action": spec["action"],
                      "prerequisites": r["prereq"], "status": status, "reason": reason, "citations": r["citations"],
                      "decision": CAT["decisions"].get(spec["decision"]) if spec["decision"] else None,
                      "options": options, "draft": draft, "href": _href(spec["page"], token)})
    nxt = next((s for s in steps if s["status"] == "next"), None)
    here = page_step(steps, page, open_only=True)
    # The plan's open decision: never a step that is already done (its options are there for review only).
    decision = (next((s for s in (here, nxt) if s and s["options"]), None)
                or next((s for s in steps if s["options"] and s["status"] != "done"), None))
    done = sum(s["status"] == "done" for s in steps)
    total = len(steps)
    position = (f"You are on step {nxt['n']} of {total}: {lc(nxt['title'])}." if nxt else
                f"All {total} steps are done." if done == total else
                f"{done} of {total} steps {_is(done)} done; the rest are blocked or waiting.")
    return {"workflow_id": workflow_id, "title": wf["title"], "description": wf["description"],
            "project": {"id": tb.project.id, "name": tb.project.name}, "parameters": params,
            "steps": steps, "current_step": nxt["id"] if nxt else None,
            "position": {"n": nxt["n"] if nxt else None, "of": total, "done": done, "text": position},
            "on_page_step": here["id"] if here else None,
            "decision": {"step_id": decision["id"], "question": decision["decision"]} if decision else None,
            "options": decision["options"] if decision else [],
            "insights": insights(ctx), "citations": [], "data_gaps": []}


def finish(tb: ToolBox, plan: dict) -> dict:
    """Citations and data gaps last, once every tool has run."""
    plan["citations"] = tb.citations()
    plan["data_gaps"] = [{"source": k, "reason": v} for k, v in sorted(tb.gaps.items()) if not k.startswith("plan:")]
    return plan


def default_fields(form: str, ctx: Ctx) -> dict:
    if form == "api-key":
        return {"name": f"{ctx.prefix}-app"}
    if form == "policy":
        return {}
    if form == "slo":
        return {"scope": "project"}
    if form == "demand":
        p = ctx.p
        return {k: v for k, v in (("gpu_type", p.get("gpu_type")), ("gpu_count", p.get("gpus")), ("duration_months", p.get("months"))) if v}
    return {}


def page_label(page: str) -> str:
    path = page.split("?")[0]
    p = CAT["pages"].get(path)
    tab = re.search(r"tab=([a-z-]+)", page)
    return (p["title"] if p else path) + (f" · {tab.group(1).replace('-', ' ')}" if tab else "")


def page_help(page: str) -> tuple[str, dict]:
    path = page.split("?")[0]
    keys = sorted((k for k in CAT["pages"] if k and (path == k or path.startswith(k + "/"))), key=len, reverse=True)
    key = keys[0] if keys else ""
    return key, CAT["pages"][key]


# ------------------------------------------------------------------ follow-up questions

def question_kind(text: str) -> str:
    t = text.lower()
    if re.search(r"this page|what does|explain|what can i do here|what is this|how does this", t):
        return "page"
    if re.search(r"which|pick|choose|recommend|should i|best option|better", t):
        return "choose"
    if re.search(r"cost|price|how much|cheap|expensive|spend", t):
        return "cost"
    return "progress"


STATUS_WORDS = {"done": "done", "next": "next", "todo": "still to do", "blocked": "blocked"}


def _cost_text(o: dict) -> str | None:
    """The amount as the option card shows it (49,056.00 USD for 3 months), or None when the option has none."""
    c = o["cost"]
    if c["amount"] is not None:
        return f"{_amount(c['amount'])} {c['currency']} {c['unit']}"
    return None


def _or(items: list[str]) -> str:
    """a or b; a; b; or c. Items that hold commas themselves are always parted with semicolons."""
    if len(items) < 2:
        return "".join(items)
    if len(items) == 2 and not any("," in i for i in items):
        return f"{items[0]} or {items[1]}"
    return "; ".join(items[:-1]) + "; or " + items[-1]


def page_step(steps: list, page: str, open_only: bool = False) -> dict | None:
    """The step whose page is the one shown: the same tab first, then the same path."""
    if not page:
        return None
    pool = [s for s in steps if s["status"] != "done"] if open_only else steps
    return (next((s for s in pool if s["page"] == page), None)
            or next((s for s in pool if s["page"].split("?")[0] == page.split("?")[0]), None))


def _cites(*groups) -> list[str]:
    out = []
    for g in groups:
        for c in g:
            if c not in out:
                out.append(c)
    return out


def answer(plan: dict, kind: str, page: str, step_id: str | None) -> dict:
    """The answer in plain sentences, and only the citations it uses: the sources of the options it names, or of the
    steps whose status it reports."""
    steps = {s["id"]: s for s in plan["steps"]}
    target = steps.get(step_id) if step_id else None
    if target is None and plan["on_page_step"]:
        target = steps[plan["on_page_step"]]
    if target is None and plan["decision"]:
        target = steps[plan["decision"]["step_id"]]
    if target is None and plan["current_step"]:
        target = steps[plan["current_step"]]
    options = target["options"] if target else []
    where = f"step {target['n']}, {lc(target['title'])}," if target else ""
    cites: list[str] = []
    if kind == "page":
        _, h = page_help(page)
        on = page_step(plan["steps"], page)
        text = f"This is {h['title']}. {h['does']} Here you can {_or([lc(a) for a in h['actions']])}."
        if on:
            text += f" In your plan it is step {on['n']} of {len(plan['steps'])}, {lc(on['title'])}, which is {STATUS_WORDS[on['status']]}."
            if on["status"] != "done":
                text += f" {on['action']}"
            target, options, cites = on, on["options"], on["citations"]
    elif kind == "choose":
        rec = next((o for o in options if o["recommended"]), None)
        if rec is None:
            text = (f"{where[:1].upper()}{where[1:]} has no choice to make. {target['action']}" if target else plan["position"]["text"])
            cites = target["citations"] if target else ["journeys"]
        else:
            price = _cost_text(rec)
            at = f", at {price}" if price else ""
            if target["status"] == "done" and rec.get("in_place"):
                text = f"{where[:1].upper()}{where[1:]} is already done ({rec['in_place']}). I suggest keeping it: {rec['title']}{at}. {rec['why']}"
            else:
                text = f"For {where} I suggest {rec['title']}{at}. {rec['why']}"
            others = [o for o in options if o is not rec]
            if others:
                text += " You could also choose " + _or([f"{o['title']}: {_cost_text(o) or 'no amount'}, {o['risk']['level']} risk" for o in others]) + "."
            cites = _cites(*[o["citations"] for o in options])
    elif kind == "cost":
        if options:
            rec = next((o for o in options if o["recommended"]), None)
            bases = {o["cost"]["basis"] for o in options}
            if all(_cost_text(o) is None for o in options) and len(bases) == 1:
                text = f"No option for {where} has a price: {lc(bases.pop())}."
            else:
                parts = []
                for o in options:
                    price = _cost_text(o)
                    parts.append(f"{o['title']}: {price}." if price else f"{o['title']}: {lc(o['cost']['basis'])}.")
                text = f"Here is what each option for {where} costs. " + " ".join(parts)
            if rec:
                text += f" I suggest {rec['title']}."
            cites = _cites(*[o["citations"] for o in options])
        else:
            text = (f"{where[:1].upper()}{where[1:]} has no options to price. " if target else "This step has no options to price. ") + plan["position"]["text"]
            cites = _cites(target["citations"] if target else [], ["journeys"])
    else:
        nxt = steps.get(plan["current_step"]) if plan["current_step"] else None
        blocked = [s for s in plan["steps"] if s["status"] == "blocked"]
        text = plan["position"]["text"]
        if nxt:
            text += f" Go to {nxt['page_label']} to do it: {lc(nxt['action'])}"
        for s in blocked:
            text += f" Step {s['n']}, {lc(s['title'])}, is blocked: {lc(s['reason'])}"
        cites = _cites(["journeys"], *[s["citations"] for s in ([nxt] if nxt else []) + blocked])
    return {"kind": kind, "answer": text, "step_id": target["id"] if target else None, "options": options, "citations": cites}

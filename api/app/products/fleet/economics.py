"""Section 14.6 and P2 arithmetic, the same formulas as `perf/economics/gpu_hour_report.py` and
`perf/economics/cost_per_mtok.py` (a test checks the API's numbers equal the scripts' for the same inputs).

    tokens per GPU-hour      = tokens per second at full load x throughput multiplier x 3600 x utilisation
    revenue per GPU-hour     = tokens per GPU-hour / 1,000,000 x price per million tokens
    cost per million tokens  = GPU cost per hour / (tokens per second per GPU x 3600 x utilisation / 1,000,000)

Utilisation is the share of the hour a GPU serves at the measured rate. Measured from telemetry it is busy GPU-hours
(SM active) over GPU-hours held, so the measured rate while serving is output tokens / (busy GPU-hours x 3600).
"""

SECTION_14_6_CASES = [
    ("Baseline: self-managed, untuned", 0.35, 1.0),
    ("Utilisation raised by shared pools, tiers and batch", 0.70, 1.0),
    ("Plus engine tuning at the low end of the claim", 0.70, 1.2),
    ("Plus engine tuning at the high end of the claim", 0.70, 1.5),
]
SECTION_14_6_TPS = 2500.0      # tokens per second per GPU at full load (section 14.6 planning figure)
SECTION_14_6_PRICE = 0.60      # US$ per million tokens, blended
P2_UTILISATION = (0.35, 0.50, 0.70)


def tokens_per_gpu_hour(tokens_per_second: float, utilisation: float, multiplier: float = 1.0) -> float:
    if tokens_per_second < 0 or multiplier < 0:
        raise ValueError("throughput and multiplier cannot be negative")
    if not 0 <= utilisation <= 1:
        raise ValueError("utilisation must be between 0 and 1")
    return tokens_per_second * multiplier * 3600 * utilisation


def revenue_per_gpu_hour(tokens_per_hour: float, price_per_mtok: float) -> float:
    if price_per_mtok < 0:
        raise ValueError("price cannot be negative")
    return tokens_per_hour / 1_000_000 * price_per_mtok


def cost_per_million_tokens(gpu_cost_per_hour: float, tokens_per_second: float, utilisation: float) -> float:
    if gpu_cost_per_hour < 0:
        raise ValueError("GPU cost cannot be negative")
    if tokens_per_second < 0:
        raise ValueError("throughput cannot be negative")
    if not 0 < utilisation <= 1:
        raise ValueError("utilisation must be in (0, 1]")
    tokens = tokens_per_second * 3600 * utilisation
    if tokens == 0:
        raise ValueError("zero throughput has no cost per token")
    return gpu_cost_per_hour / (tokens / 1_000_000)


def scenarios(tps: float = SECTION_14_6_TPS, price: float = SECTION_14_6_PRICE, cases=SECTION_14_6_CASES) -> list[dict]:
    out = []
    for name, util, mult in cases:
        tokens = tokens_per_gpu_hour(tps, util, mult)
        out.append({"case": name, "utilisation": util, "throughput": mult, "tokens_per_gpu_hour": tokens,
                    "revenue_per_gpu_hour": revenue_per_gpu_hour(tokens, price)})
    return out


def p2_costs(gpu_cost_per_hour: float, tokens_per_second: float, utilisations=P2_UTILISATION) -> dict[str, float] | None:
    """Cost per million output tokens at each utilisation (P2), keyed "35%", "50%", "70%"."""
    if tokens_per_second <= 0:
        return None
    return {f"{u:.0%}": round(cost_per_million_tokens(gpu_cost_per_hour, tokens_per_second, u), 4) for u in utilisations}


def better_use(revenue_per_gpu_hour_: float, rental_price_per_gpu_hour: float) -> str:
    """Section 14.6, second bullet: a pool moves to whichever earns more per GPU-hour."""
    return "serve_tokens" if revenue_per_gpu_hour_ >= rental_price_per_gpu_hour else "rent_gpus"


def gpu_costs() -> dict[str, float]:
    from ... import config
    out = {}
    for part in filter(None, config.FLEET_GPU_COST_PER_HOUR.split(",")):
        k, _, v = part.partition("=")
        out[k.strip()] = float(v)
    return out

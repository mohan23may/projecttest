"""P1 / P4 helpers: GuideLLM result summary against the target sheet, multi-turn trace generator, cache hit rate."""
import json
from pathlib import Path

import gen_multiturn
import summarise

TARGETS = Path(__file__).resolve().parents[1] / "guidellm" / "targets.yaml"


def _bench(tps, ttft, itl=20, rate=1.0):
    return {"args": {"strategy": {"rate": rate}},
            "metrics": {"output_tokens_per_second": {"successful": {"mean": tps}},
                        "time_to_first_token_ms": {"successful": {"percentiles": {"p95": ttft}}},
                        "inter_token_latency_ms": {"successful": {"percentiles": {"p95": itl}}}}}


def test_p1_best_level_respects_latency_limits(tmp_path):
    f = tmp_path / "p1-chat.json"
    f.write_text(json.dumps({"benchmarks": [_bench(1000, 300), _bench(2600, 1500), _bench(4000, 9000)]}))
    assert summarise.main(["--targets", str(TARGETS), "--test", "p1", str(f)]) == 0
    rows, ok = summarise.check([f], {"defaults": {"ttft_p95_ms": 1000, "itl_p95_ms": 100},
                                     "targets": {"p1-chat": {"min_output_tps": 2500}}})
    assert not ok and rows[0]["best"]["output_tps"] == 1000


def test_p4_and_p14_are_reported_not_gated(tmp_path):
    f = tmp_path / "p14-chat-external.json"
    f.write_text(json.dumps({"benchmarks": [_bench(10, 99999)]}))
    rows, ok = summarise.check([f], summarise.yaml.safe_load(TARGETS.read_text()))
    assert ok and rows[0]["pass"] is None


def test_p4_traces_share_prefix_only_when_asked():
    shared = gen_multiturn.conversations(3, 4, 50, 10, seed=1, shared=True)
    for conv in shared:
        for a, b in zip(conv, conv[1:]):
            assert b.startswith(a)
    unique = gen_multiturn.conversations(3, 4, 50, 10, seed=1, shared=False)
    assert [len(p.split()) for p in unique[0]] == [len(p.split()) + 1 for p in shared[0]]
    assert not unique[0][1].startswith(unique[0][0])
    order = gen_multiturn.interleave(shared)
    assert order[:3] == [c[0] for c in shared]


def test_p4_cache_hit_rate_from_vllm_counters():
    before = summarise.parse_counters('vllm:prefix_cache_queries_total{model_name="m"} 100\n'
                                      'vllm:prefix_cache_hits_total{model_name="m"} 10\n# HELP x\n')
    after = summarise.parse_counters('vllm:prefix_cache_queries_total{model_name="m"} 1100\n'
                                     'vllm:prefix_cache_hits_total{model_name="m"} 760\n')
    assert summarise.hit_rate(before, after) == {"queried_tokens": 1000, "hit_tokens": 750, "hit_rate": 0.75}

"""Training measures (docs/MEASUREMENTS.md): throughput, MFU against the GPU catalogue's dense BF16 peak, goodput with
its breakdown, DCGM telemetry, ETA, cost through the BillingAdapter, rule-based insights, the run comparison, and
tenant isolation for the new routes."""
import pytest

from app.adapters import evaluation as ev_adapter, telemetry as tel, training as tr
from app.adapters.telemetry import GPU_SPECS
from app.finetuning import measures as msr, sizing

from .conftest import DEV
from .test_finetuning_api import ROWS, dataset, get, launch
from .workloads_support import RIVAL, Clock, lab, q, rival  # noqa: F401


@pytest.fixture()
def clock(client):
    c = Clock()
    tr._instance = tr.MockTraining(queued_seconds=60, running_seconds=3600, clock=c)
    ev_adapter._instance = ev_adapter.MockEval(queued_seconds=1, running_seconds=3, clock=c)
    tel._instance = tel.MockTelemetry()
    return c


def test_one_gpu_catalogue_with_sources():
    for g in ("H100", "H200", "B200"):
        assert GPU_SPECS[g]["bf16_dense_tflops"] == sizing.GPU_BF16_TFLOPS[g] and GPU_SPECS[g]["peak_source"]
    assert GPU_SPECS["H100"]["peak_verified"] and GPU_SPECS["H200"]["peak_verified"] and not GPU_SPECS["B200"]["peak_verified"]


def test_flops_factor_and_formulas():
    assert msr.flops_factor("sft", "full") == 6 and msr.flops_factor("sft", "lora") == 4
    assert msr.flops_factor("dpo", "qlora") == 6
    pts = [{"step": 10, "step_time_s": 2.0, "tokens_per_second": 1000.0, "startup_s": 30.0},
           {"step": 20, "step_time_s": 4.0, "tokens_per_second": 500.0, "checkpoint_save_s": 12.0}]
    p = msr.from_points(pts, 0)
    assert p["productive_s"] == 60.0 and p["tokens"] == 40_000.0 and p["tokens_per_second"] == pytest.approx(666.667, 1e-3)
    assert p["checkpoint_s"] == 12.0 and p["saves"] == 1 and p["startup_s"] == 30.0
    m = msr.compute(objective="sft", method="lora", params_b=8.0, gpu_type="H100", gpus=1, state="running", points=pts,
                    first_step=0, total_steps=40, checkpoint_every=20, submitted=0.0, started=100.0, finished=None, now=300.0,
                    telemetry={"available": False}, cost_now={"amount": 4.0, "currency": "USD", "gpu_hours": 0.06}, estimate=None)
    tps = 40_000 / 60
    assert m["mfu"]["value"] == round(4 * 8e9 * tps / 989e12, 4)
    g = m["goodput"]
    assert g["wall_s"] == 300.0 and g["queued_s"] == 100.0 and g["productive_s"] == 60.0 and g["value"] == 0.2
    assert g["other_s"] == 200 - 60 - 30 - 12
    assert m["eta"]["seconds"] == round(20 * 3.0 + 1 * 12.0)         # recent step time over both points is 3 s
    assert m["cost"]["per_million_training_tokens"] == 100.0           # 4.00 / 0.04 M tokens
    assert {i["code"] for i in m["insights"]} >= {"low_mfu", "checkpoint_overhead"}
    ck = next(i for i in m["insights"] if i["code"] == "checkpoint_overhead")
    assert ck["measure"]["value"] == round(12 / 200, 4) and ck["threshold"] == {"op": ">", "value": msr.CHECKPOINT_SHARE}


def test_mock_runs_at_the_sizing_throughput_when_it_has_the_time():
    spec = tr.TrainingJobSpec(organisation_id="o", project_id="p", job_id="j1", base_model="b", dataset_uri="d", method="lora",
                              hyperparams={"checkpoint_every_steps": 50}, gpu_type="H200", gpu_count=1, output_uri="s3://x/y",
                              total_steps=100, params_b=8.0, training_tokens=1_000_000, training_seconds=200.0)
    t = tr.mock_timeline(spec, 100, 900.0)                 # an estimate-long run: 200 s of steps, the rest is start-up
    assert t["step_time_s"] == pytest.approx(2.0, rel=0.06)
    assert t["startup_s"] == pytest.approx(900 - 100 * t["step_time_s"] - 2 * t["save_s"])
    short = tr.mock_timeline(spec, 100, 6.0)               # the tests' six-second runs: everything scales into the time
    assert short["step_time_s"] < 0.06 and short["startup_s"] <= 0.3


def test_measures_of_a_run(client, lab, clock):
    ds = dataset(client, lab, "jsonl", name="big", rows=ROWS["jsonl"] * 20)["id"]
    ft = launch(client, lab, ds=ds, validation_split=0.1, hyperparams={"checkpoint_every_steps": 50})
    m = get(client, lab, ft["id"], "/measures")
    assert m["state"] == "queued" and m["eta"]["seconds"] is None and m["throughput"]["tokens_per_second"] is None
    clock.t += 60 + 1800                                                 # half way through the hour
    m = get(client, lab, ft["id"], "/measures")
    assert m["state"] == "running" and 0 < m["throughput"]["steps"] < m["throughput"]["total_steps"]
    t = m["throughput"]
    assert t["tokens_per_second"] > 0 and t["tokens_per_second_per_gpu"] == round(t["tokens_per_second"] / m["gpu"]["count"], 1)
    assert m["gpu"]["peak_bf16_dense_tflops"] == 989 and m["gpu"]["peak_verified"]
    assert 0 < m["mfu"]["value"] < 1 and m["mfu"]["k"] == 4 and m["mfu"]["params_b"] == 8.03
    g = m["goodput"]
    assert g["queued_s"] == 60 and 0 < g["value"] < 1 and g["startup_s"] > 0 and g["saves"] >= 1
    assert m["telemetry"]["available"] and 0 < m["telemetry"]["sm_active"] <= 1 and m["telemetry"]["gpus"]
    assert m["eta"]["seconds"] > 0
    assert m["cost"]["so_far"] > 0 and m["cost"]["per_million_training_tokens"] > 0 and m["cost"]["source"] == "billing rate card"
    for i in m["insights"]:
        assert i["measure"]["value"] is not None and i["threshold"]["op"] in "<>"
    clock.t += 3600
    done = get(client, lab, ft["id"], "/measures")
    assert done["state"] == "succeeded" and done["eta"]["seconds"] == 0
    assert done["throughput"]["steps"] == done["throughput"]["total_steps"]
    assert done["goodput"]["wall_s"] == 3660


def test_low_mfu_and_memory_insights_name_their_trigger(client, lab, clock):
    ft = launch(client, lab, method="qlora", validation_split=0.1)
    clock.t += 60 + 2400
    job = get(client, lab, ft["id"])["training_job"]["id"]
    tel.get_telemetry().set_profile(job, mem=0.4, sm=0.5)
    m = get(client, lab, ft["id"], "/measures")
    codes = {i["code"]: i for i in m["insights"]}
    assert codes["memory_headroom"]["measure"]["value"] == 0.4
    assert codes["input_bound"]["measure"]["value"] == 0.5
    if m["mfu"]["value"] < msr.LOW_MFU["qlora"]:
        assert "QLoRA" in codes["low_mfu"]["detail"] and "memory has room" in codes["low_mfu"]["detail"]


def test_compare_runs(client, lab, clock):
    a = launch(client, lab, name="run-a", validation_split=0.1)
    b = launch(client, lab, name="run-b", method="qlora")
    clock.t += 60 + 3700
    get(client, lab, a["id"])
    r = client.get("/v1/workloads/fine-tuning/compare", params=q(lab), headers=DEV)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["output_model_name"] for i in items] == ["run-b", "run-a"]
    for i in items:
        assert None not in (i["mfu"], i["goodput"], i["tokens_per_second_per_gpu"], i["cost_per_million_training_tokens"])
    assert items[0]["method"] == "qlora" and items[1]["held_out_loss"] is not None
    assert b["id"] in {i["id"] for i in items}


def test_tenant_isolation_of_measures_and_compare(client, lab, rival, clock):
    ft = launch(client, lab)
    assert client.get(f"/v1/workloads/fine-tunes/{ft['id']}/measures", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/fine-tunes/{ft['id']}/measures", params=q(lab), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/fine-tuning/compare", params=q(rival), headers=RIVAL).json()["items"] == []
    assert client.get("/v1/workloads/fine-tuning/compare", params=q(lab), headers=RIVAL).status_code == 404



_SAME_RUN: dict[str, tuple] = {}


@pytest.mark.parametrize("attempt", [1, 2])
def test_measures_are_the_same_for_the_same_run(client, lab, clock, attempt):
    """Seeded from the run (project, output model, attempt), not the job's random id: the same run on a fresh database
    (new ids, as the in-browser demo reseeds on every load) gives the same throughput, MFU, goodput and telemetry. A
    different run gives different numbers."""
    a = launch(client, lab, name="run-a", validation_split=0.1)
    b = launch(client, lab, name="run-b", validation_split=0.1)
    clock.t += 60 + 1800
    pick = lambda m: (m["throughput"]["steps"], m["throughput"]["tokens_per_second"], m["mfu"]["value"],
                      m["goodput"]["value"], m["telemetry"]["sm_active"])
    ma, mb = pick(get(client, lab, a["id"], "/measures")), pick(get(client, lab, b["id"], "/measures"))
    assert ma != mb
    clock.t += 600                                                       # read again later: the run's level holds
    assert pick(get(client, lab, a["id"], "/measures"))[4] == ma[4]
    if attempt == 1:
        _SAME_RUN["a"] = (a["id"], ma)
    elif "a" in _SAME_RUN:
        assert _SAME_RUN["a"][0] != a["id"] and _SAME_RUN["a"][1] == ma

"""P2 (cost per million tokens) and A1.23 (section 14.6 tokens and revenue per GPU-hour) arithmetic."""
import json

import pytest

import cost_per_mtok as p2
import gpu_hour_report as gh


def test_p2_cost_per_million_tokens_known_values():
    # 2,500 tok/s at 100% = 9.0M tokens/h; a US$2.25 GPU-hour -> US$0.25 per million.
    assert p2.cost_per_million_tokens(2.25, 2500, 1.0) == pytest.approx(0.25)
    # Half the utilisation doubles the cost.
    assert p2.cost_per_million_tokens(2.25, 2500, 0.5) == pytest.approx(0.50)
    assert p2.cost_per_million_tokens(2.10, 2500, 0.35) == pytest.approx(2.10 / 3.15)


@pytest.mark.parametrize("args", [(-1, 2500, 0.5), (2.0, -1, 0.5), (2.0, 2500, 0), (2.0, 2500, 1.2), (2.0, 0, 0.5)])
def test_p2_rejects_invalid_input(args):
    with pytest.raises(ValueError):
        p2.cost_per_million_tokens(*args)


def test_p2_report_floor_pass_and_fail(tmp_path, capsys):
    data = [
        {"model": "cheap", "gpu": "H100", "output_tokens_per_second_per_gpu": 2500, "gpu_cost_per_hour": 2.25,
         "price_floor_per_mtok": 0.60},
        {"model": "dear", "gpu": "L40S", "output_tokens_per_second_per_gpu": 500, "gpu_cost_per_hour": 1.00,
         "price_floor_per_mtok": 0.60},
        {"model": "nofloor", "gpu": "H200", "output_tokens_per_second_per_gpu": 3000, "gpu_cost_per_hour": 3.0},
    ]
    rep = p2.report(p2.load(_write(tmp_path / "r.json", json.dumps(data))))
    assert [r["pass"] for r in rep] == [True, False, None]
    assert rep[0]["cost_per_mtok"] == {"35%": pytest.approx(0.7143, abs=1e-4), "50%": 0.5, "70%": pytest.approx(0.3571, abs=1e-4)}
    assert rep[1]["cost_per_mtok_at_plan"] == pytest.approx(1.1111, abs=1e-4)
    assert p2.main([str(tmp_path / "r.json")]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_p2_csv_input(tmp_path):
    path = _write(tmp_path / "r.csv", "model,gpu,output_tokens_per_second_per_gpu,gpu_cost_per_hour,price_floor_per_mtok\n"
                                      "m,H100,2500,2.25,\n")
    rows = p2.load(path)
    assert rows[0].price_floor_per_mtok is None
    assert p2.main([str(path), "--json"]) == 0


def test_a1_23_section_14_6_table():
    rows = gh.scenarios()
    assert [r["tokens_per_gpu_hour"] for r in rows] == pytest.approx([3.15e6, 6.30e6, 7.56e6, 9.45e6])
    assert [r["revenue_per_gpu_hour"] for r in rows] == pytest.approx([1.89, 3.78, 4.536, 5.67])


def test_a1_23_weekly_better_use(tmp_path, capsys):
    path = _write(tmp_path / "w.csv",
                  "week,pool,gpu_hours_available,gpu_hours_serving,tokens,token_revenue,rental_price_per_gpu_hour\n"
                  "2026-W49,h100-a,1000,700,7.56e9,4536,2.50\n"
                  "2026-W49,l40s-a,1000,200,1.0e9,600,0.90\n")
    rows = gh.weekly(gh.load_weekly(path))
    assert rows[0]["utilisation"] == 0.7 and rows[0]["better_use"] == "tokens"
    assert rows[0]["tokens_per_gpu_hour"] == 7_560_000 and rows[0]["revenue_per_gpu_hour"] == 4.536
    assert rows[1]["better_use"] == "rent" and rows[1]["utilisation_vs_target"] == -0.5
    assert gh.main(["weekly", str(path)]) == 0
    assert "rent" in capsys.readouterr().out


def test_a1_23_rejects_bad_input():
    with pytest.raises(ValueError):
        gh.tokens_per_gpu_hour(2500, 1.5)
    with pytest.raises(ValueError):
        gh.weekly([gh.WeekRow("w", "p", 0, 0, 0, 0, 1)])


def _write(path, text):
    path.write_text(text)
    return path

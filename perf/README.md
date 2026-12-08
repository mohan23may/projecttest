# Performance and benchmark harness (section 14.5, tests P1 to P14)

The tests run in staging on the same GPU types sold to customers. Their results feed the price floor per model
(P2) and the monthly steering report (P14). Every tool is pinned. The traffic is synthetic or the tool's own
published test set. No customer prompt or model output is used or kept. Results are aggregate metrics only.

| Test | What it proves | Here | Run against an endpoint | Pass rule enforced by |
|---|---|---|---|---|
| P1 Throughput and latency | Output tok/s per GPU, TTFT and p95 latency as load rises | [guidellm/run.sh](guidellm/run.sh) `p1`<br>[inference_perf/p1-throughput.yaml](inference_perf/p1-throughput.yaml) | `TARGET=… MODEL=… PROCESSOR=… guidellm/run.sh p1 out/` | [guidellm/summarise.py](guidellm/summarise.py) against [targets.yaml](guidellm/targets.yaml) |
| P2 Cost per million tokens | Cost at 35%, 50% and 70% utilisation | [economics/cost_per_mtok.py](economics/cost_per_mtok.py) | `economics/cost_per_mtok.py p1-results.json` | Exit 1 if over the price floor at the planning utilisation |
| P3 Quality after optimisation | Score change and output divergence against the unoptimised model | [lm_eval/tasks.yaml](lm_eval/tasks.yaml)<br>[lm_eval/run.sh](lm_eval/run.sh)<br>[lm_eval/compare.py](lm_eval/compare.py) | `run.sh` on the baseline, then on the candidate<br>`compare.py base/ cand/` | Per-task tolerance and `max_divergence` |
| P4 Cache effectiveness | Prefix-cache hit rate and TTFT gain on replayed multi-turn traces | [guidellm/gen_multiturn.py](guidellm/gen_multiturn.py)<br>[guidellm/run.sh](guidellm/run.sh) `p4` | `METRICS_URL=… guidellm/run.sh p4 out/` | Reported per workload (`p4-*.cache.json`) |
| P5 Routing gain | Cache-aware routing (llm-d EPP / InferencePool) against round-robin | [inference_perf/p5-routing-gain.yaml](inference_perf/p5-routing-gain.yaml) | `ROUTE=pool …`, then `ROUTE=round-robin …`, with `inference_perf/run.sh p5` | Measured improvement (reported) |
| P6 Autoscaling and cold start | Time from zero to first token; scale-out time | [k6/p6-step-load-cold-start.js](k6/p6-step-load-cold-start.js) | `k6 run -e BASE_URL=… -e COLD_START_LIMIT_S=90 …` | k6 thresholds |
| P7 Overload and tiers | Which tier is shed first; clear error codes | [k6/p7-overload-tiers.js](k6/p7-overload-tiers.js) | `k6 run -e BASE_URL=… -e OVERLOAD_RPS=…` | Priority shed under its limit; order background ≥ standard ≥ priority; 429/503 with JSON error body |
| P8 Tenant fairness | One tenant's burst against another's reservation | [k6/p8-two-tenant-fairness.js](k6/p8-two-tenant-fairness.js) | `k6 run -e API_KEY_A=… -e API_KEY_B=…` | Tenant B's success rate and p95 |
| P9 API conformance | OpenAI and Anthropic client formats; structured output; tool calls | [promptfoo/promptfooconfig.yaml](promptfoo/promptfooconfig.yaml)<br>[promptfoo/promptfooconfig.anthropic.yaml](promptfoo/promptfooconfig.anthropic.yaml) | `npx promptfoo@0.127.0 eval -c …` | Suite passes per model |
| P10 Metering accuracy | Ledger against endpoint token counts | API tests (`api/tests`, project A1 workstream) | — | Counts match |
| P11 Resilience | Replica and GPU node loss under load | [chaos/p11-resilience.yaml](chaos/p11-resilience.yaml) (Chaos Mesh Schedule and Workflow) | `kubectl apply -f`, with k6 P13 running | Service level held; automatic recovery |
| P12 Security | garak scan; no retention of prompts | [garak/p12.yaml](garak/p12.yaml)<br>[garak/limits.yaml](garak/limits.yaml)<br>[garak/summarise.py](garak/summarise.py)<br>[garak/no_retention.py](garak/no_retention.py) | `garak/run.sh` | No high-severity family over its limit; canary found in no store |
| P13 Soak | 24 to 72 hours: stability, memory growth, error rate | [k6/p13-soak.js](k6/p13-soak.js) | `k6 run -e DURATION=72h …` | k6 thresholds; memory-growth alert on the tenant dashboard |
| P14 External comparison | Speed and price against an external provider for the same model | [guidellm/run.sh](guidellm/run.sh) `p14` (`TARGET` = external API)<br>[economics/cost_per_mtok.py](economics/cost_per_mtok.py) | Same profile against both providers | Gap reported monthly |

Two further tools support these tests:

- [economics/gpu_hour_report.py](economics/gpu_hour_report.py) (A1.23). It reproduces the section 14.6 tokens-and-revenue-per-GPU-hour table (`scenarios`). It also builds the weekly utilisation report from ledger totals (`weekly`), which says whether a pool earns more serving tokens or rented.
- [mock_openai_server.py](mock_openai_server.py) is a mock OpenAI-compatible server for smoke-running k6 and promptfoo without a GPU. It sheds by tier, returns a fixed reply and keeps nothing. Results against it test the scripts, not a model.

## What ran in this repository

- `python -m pytest -q perf/tests` covers P2, the section 14.6 arithmetic, the P3 compare logic, the P1 target check, the P4 trace generator and hit rate, the P12 garak summary and the no-retention check. It runs in CI.
- The k6 scripts P6, P7, P8 and P13 were smoke-run with `grafana/k6:1.0.0` against the mock server, with short durations. `scripts/validate-deploy.sh` runs `k6 inspect` on every script.
- The promptfoo P9 suite (promptfoo 0.127.0) passed 3 of 3 against the mock server.
- The Chaos Mesh manifests pass kubeconform and a server-side dry-run with the Chaos Mesh v2.7.2 CRDs (`scripts/validate-deploy.sh`).
- GuideLLM, inference-perf, lm-eval and garak need a real endpoint and were not run here. Only their configs and the result-processing code are tested.

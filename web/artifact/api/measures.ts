// app/finetuning/measures.py: training measures for one fine-tune and the rule-based insights drawn from them
// (docs/MEASUREMENTS.md). Tokens per second (in all and per GPU), step time, MFU against the GPU catalogue's dense BF16
// peak, goodput with the time lost to queueing, start-up, checkpoint saves and restarts, DCGM telemetry, ETA, and cost
// through the billing rate card. Numbers only.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";
import { gpuSpec } from "./gpus";

export const LOW_MFU: Record<string, number> = { full: 0.35, lora: 0.30, qlora: 0.25 };
export const CHECKPOINT_SHARE = 0.05, CHECKPOINT_TARGET = 0.02, MEMORY_HEADROOM = 0.60, MEMORY_PRESSURE = 0.92, SM_ACTIVE_LOW = 0.60,
  QUEUE_SHARE = 0.20, STARTUP_SHARE = 0.10, RECENT_POINTS = 5;

export const flopsFactor = (objective: string, method: string) => (method === "full" ? 6 : 4) + (objective === "dpo" ? 2 : 0);

// Python's round(x, d) for the measures' outputs (half to even on the decimal value is rare enough to ignore here).
const r = (x: number | null | undefined, d: number): number | null => (x === null || x === undefined ? null : Math.round(x * 10 ** d) / 10 ** d);

export function fromPoints(points: Row[], firstStep: number): Row {
  let prev = firstStep, productive = 0, tokens = 0, startup = 0, ckpt = 0, restart = 0, saves = 0, restarts = 0;
  const spans: [number, number, number][] = [];
  for (const p of points) {
    const d = Math.max(p.step - prev, 0);
    prev = p.step;
    if (p.step_time_s !== undefined && p.step_time_s !== null) {
      const secs = p.step_time_s * d, tok = (p.tokens_per_second || 0) * secs;
      productive += secs; tokens += tok; spans.push([secs, tok, d]);
    }
    startup += p.startup_s || 0;
    if (p.checkpoint_save_s !== undefined && p.checkpoint_save_s !== null) { ckpt += p.checkpoint_save_s; saves++; }
    if (p.restart_s !== undefined && p.restart_s !== null) { restart += p.restart_s; restarts++; }
  }
  const recent = spans.slice(-RECENT_POINTS);
  const [rSecs, rTok, rSteps] = [0, 1, 2].map((i) => recent.reduce((a, x) => a + x[i], 0));
  return { productive_s: productive, tokens, startup_s: startup, checkpoint_s: ckpt, saves, restart_s: restart, restarts, last_step: prev,
    tokens_per_second: productive ? tokens / productive : null, recent_tokens_per_second: rSecs ? rTok / rSecs : null,
    step_time_s: rSteps ? rSecs / rSteps : null };
}

// telemetry_for: mean DCGM readings over the run and per-GPU memory now (or at the end).
export function telemetryFor(read: (start: number, end: number, at: number) => { series: Row[]; gpus: Row[] }, gpuType: string,
                             start: number | null, end: number, running: boolean): Row {
  if (start === null) return { available: false, reason: "The job has not started" };
  const { series, gpus } = read(start, end, running ? end : end - 1);
  if (!series.length) return { available: false, reason: "No DCGM samples for this job's pods in its window" };
  const n = series.length;
  const mean = (k: string) => series.reduce((a, p) => a + p[k], 0) / n;
  const used = gpus.length ? gpus.reduce((a, s) => a + s.mem_used_gb, 0) / gpus.length : null;
  return { available: true, source: "dcgm", hours: n, sm_active: r(mean("sm"), 4), gpu_util: r(mean("util"), 4), tensor_active: r(mean("tensor"), 4),
    memory_used: r(mean("mem"), 4), memory_used_gb: r(used, 1), memory_total_gb: gpuSpec(gpuType).memory_gb,
    gpus: gpus.map((s) => ({ index: s.index, host: s.host, sm_active_pct: s.sm_active_pct, mem_used_gb: s.mem_used_gb, mem_total_gb: s.mem_total_gb,
      power_w: s.power_w, temp_c: s.temp_c })) };
}

function nice(n: number): number {
  if (n <= 10) return Math.max(10, Math.ceil(n));
  const p = 10 ** Math.floor(Math.log10(n));
  for (const m of [1, 2, 2.5, 5, 10]) if (n <= m * p) return Math.trunc(m * p);
  return Math.trunc(10 * p);
}
const pctText = (x: number) => `${Math.round(x * 100)}%`;

export function insights(m: Row, objective: string, method: string, every: number | null, state: string): Row[] {
  const out: Row[] = [];
  const add = (code: string, severity: string, title: string, detail: string, key: string, label: string, value: number, unit: string, op: string, threshold: number) =>
    out.push({ code, severity, title, detail, measure: { key, label, value, unit }, threshold: { op, value: threshold } });
  const g = m.goodput, t = m.telemetry, mfu = m.mfu.value;
  const runningS = g.running_s || 0;
  if (mfu !== null) {
    const low = LOW_MFU[method] ?? 0.3;
    if (objective === "rft" && mfu < low) {
      add("rollout_bound", "info", "Rollouts dominate this run",
        "GRPO spends most of each step generating completions, so MFU of the policy update is low by design. Fewer "
        + "num_generations or a shorter max_completion_length cut rollout time; compare runs on reward per GPU-hour.",
        "mfu", "MFU", mfu, "ratio", "<", low);
    } else if (mfu < low) {
      const headroom = t.available && t.memory_used !== null && t.memory_used < MEMORY_HEADROOM;
      add("low_mfu", "warn", "Model FLOPs utilisation is low",
        "Raise the micro-batch (per-device batch) so each kernel does more work" + (headroom ? ", and memory has room for it" : "")
        + "; turn on sequence packing (LLaMA-Factory `packing` / `neat_packing`) so short rows do not waste padded tokens; "
        + "and keep gradient checkpointing only if memory needs it, since recomputing activations costs about a third more "
        + "compute per step." + (method === "qlora" ? " QLoRA's 4-bit dequantisation also lowers MFU; LoRA on bf16 weights is faster if the base fits." : ""),
        "mfu", "MFU", mfu, "ratio", "<", low);
    }
  }
  if (runningS && g.checkpoint_s / runningS > CHECKPOINT_SHARE && every) {
    const share = g.checkpoint_s / runningS;
    const better = nice((every * share) / CHECKPOINT_TARGET);
    const total = m.throughput.total_steps;
    const advice = !total || better < total
      ? `Saving every ${better} steps instead of every ${every} brings saves to about ${pctText(CHECKPOINT_TARGET)} of the run`
      : `This run has only ${total} steps: saving once at the end instead of every ${every} steps removes most of it`;
    add("checkpoint_overhead", "warn", "Checkpoint saves take a large share of the run",
      `Each save took about ${(g.checkpoint_s / Math.max(g.saves, 1)).toFixed(0)} s. ${advice}; a crash then repeats more steps.`,
      "checkpoint_share", "Checkpoint share of running time", r(share, 4)!, "ratio", ">", CHECKPOINT_SHARE);
  }
  if (t.available && t.memory_used !== null) {
    if (t.memory_used < MEMORY_HEADROOM)
      add("memory_headroom", "info", "GPU memory has headroom",
        "Use it for a larger micro-batch (fewer gradient-accumulation steps, higher MFU), a longer max_seq_length, or "
        + "turn gradient checkpointing off for about a quarter more speed.",
        "memory_used", "GPU memory used (DCGM)", t.memory_used, "ratio", "<", MEMORY_HEADROOM);
    else if (t.memory_used > MEMORY_PRESSURE)
      add("memory_pressure", "warn", "GPU memory is nearly full",
        "The run is close to out-of-memory: lower the micro-batch, turn on gradient checkpointing, or use more GPUs.",
        "memory_used", "GPU memory used (DCGM)", t.memory_used, "ratio", ">", MEMORY_PRESSURE);
  }
  if (t.available && t.sm_active !== null && t.sm_active < SM_ACTIVE_LOW && state === "running")
    add("input_bound", "warn", "GPUs are often idle while training",
      "SM active is low: the GPUs wait on data loading or on communication between nodes. Raise dataloader workers, "
      + "pre-tokenise the dataset, or keep the job on one node.",
      "sm_active", "SM active (DCGM)", t.sm_active, "ratio", "<", SM_ACTIVE_LOW);
  const wall = g.wall_s || 0;
  if (wall && g.queued_s > 600 && g.queued_s / wall > QUEUE_SHARE)
    add("queue_wait", "info", "Much of the wall time was spent queueing",
      "The project's queue had no free GPUs. A reservation, a higher-priority queue or a smaller GPU count starts sooner.",
      "queue_share", "Queueing share of wall time", r(g.queued_s / wall, 4)!, "ratio", ">", QUEUE_SHARE);
  if (g.restarts)
    add("restarts", "warn", "The run restarted",
      `${g.restarts} restart(s) cost ${(g.restart_s / 60).toFixed(0)} min, including steps repeated since the last checkpoint. `
      + "Check the nodes' health (Xid errors) in Fleet; on unreliable nodes, checkpoint more often.",
      "restart_s", "Time lost to restarts", r(g.restart_s, 1)!, "s", ">", 0);
  if (runningS && g.startup_s / runningS > STARTUP_SHARE)
    add("startup", "info", "Start-up takes a large share of the run",
      "Image pull and weights download dominate; a pre-pulled image and weights cached on the node shorten it.",
      "startup_share", "Start-up share of running time", r(g.startup_s / runningS, 4)!, "ratio", ">", STARTUP_SHARE);
  return out;
}

export function compute(a: { objective: string; method: string; params_b: number; gpu_type: string; gpus: number; state: string; points: Row[];
  first_step: number; total_steps: number; checkpoint_every: number | null; submitted: number | null; started: number | null; finished: number | null;
  now: number; telemetry: Row; cost_now: Row; estimate: Row | null }): Row {
  const p = fromPoints(a.points, a.first_step);
  const s = gpuSpec(a.gpu_type);
  const peak = s.bf16_dense_tflops;
  const k = flopsFactor(a.objective, a.method);
  const tps = p.tokens_per_second;
  const achieved = tps !== null && a.params_b ? k * a.params_b * 1e9 * tps : null;
  const mfu = achieved !== null && peak && a.gpus ? achieved / (a.gpus * peak * 1e12) : null;
  const end = a.finished !== null ? a.finished : a.now;
  const wall = a.submitted !== null ? end - a.submitted : null;
  const queued = a.submitted !== null ? (a.started !== null ? a.started : end) - a.submitted : 0.0;
  const runningS = a.started !== null ? end - a.started : 0.0;
  const other = Math.max(0.0, runningS - p.productive_s - p.startup_s - p.checkpoint_s - p.restart_s);
  const goodput = wall ? Math.min(1.0, p.productive_s / wall) : null;
  let eta: number | null = null;
  if (a.state === "running" && p.step_time_s !== null) {
    const remaining = Math.max(a.total_steps - p.last_step, 0);
    const savesLeft = a.checkpoint_every ? Math.floor(a.total_steps / a.checkpoint_every) - Math.floor(p.last_step / a.checkpoint_every) : 0;
    const meanSave = p.saves ? p.checkpoint_s / p.saves : 0.0;
    eta = remaining * p.step_time_s + Math.max(savesLeft, 0) * meanSave;
  } else if (["succeeded", "failed", "cancelled"].includes(a.state)) eta = 0.0;
  const amount = a.cost_now.amount || 0.0;
  const perM = p.tokens ? amount / (p.tokens / 1e6) : null;
  const m: Row = {
    state: a.state,
    gpu: { type: a.gpu_type, count: a.gpus, peak_bf16_dense_tflops: peak, peak_source: s.peak_source, peak_verified: s.peak_verified },
    throughput: { tokens_per_second: r(tps, 1), tokens_per_second_per_gpu: tps && a.gpus ? r(tps / a.gpus, 1) : null,
      recent_tokens_per_second: r(p.recent_tokens_per_second, 1), step_time_s: r(p.step_time_s, 3), trained_tokens: Math.round(p.tokens),
      steps: p.last_step, total_steps: a.total_steps },
    mfu: { value: r(mfu, 4), achieved_tflops_per_gpu: achieved && a.gpus ? r(achieved / a.gpus / 1e12, 1) : null, flops_per_token: `${k}N`, k,
      params_b: a.params_b, formula: `${k} x N x tokens/s / (GPUs x peak dense BF16)` },
    goodput: { value: r(goodput, 4), wall_s: r(wall, 1), running_s: r(runningS, 1), productive_s: r(p.productive_s, 1), queued_s: r(queued, 1),
      startup_s: r(p.startup_s, 1), checkpoint_s: r(p.checkpoint_s, 1), saves: p.saves, restart_s: r(p.restart_s, 1), restarts: p.restarts,
      other_s: r(other, 1) },
    telemetry: a.telemetry,
    eta: { seconds: r(eta, 0) },
    cost: { currency: a.cost_now.currency ?? null, so_far: amount, gpu_hours: a.cost_now.gpu_hours ?? null, per_million_training_tokens: r(perM, 4),
      estimate_total: (a.estimate ?? {}).total ?? null, estimate_per_million: (a.estimate ?? {}).per_million_training_tokens ?? null,
      source: "billing rate card" },
  };
  m.insights = insights(m, a.objective, a.method, a.checkpoint_every, a.state);
  return m;
}

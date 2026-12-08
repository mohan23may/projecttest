// P6 (A1.16): autoscaling and cold start. Start with the endpoint scaled to zero (KEDA ScaledObject with
// minReplicaCount 0, deploy/charts/vllm-endpoint values *-serverless-*), send one request and time it to first token
// (max_tokens 1, so the response time is the time to first token), then step the load up and watch replicas follow.
//   k6 run -e BASE_URL=... -e API_KEY=... -e STEP_SECONDS=120 -e COLD_START_LIMIT_S=90 perf/k6/p6-step-load-cold-start.js
// Pass: cold start inside the published figure (COLD_START_LIMIT_S), and p95 per step inside the latency limit once
// scale-out has caught up (the first STEP_SECONDS/2 of each step are the scale-out window and not judged).
import { sleep } from 'k6';
import { Trend } from 'k6/metrics';
import { chat, checkResponse } from './lib/openai.js';

const STEP = Number(__ENV.STEP_SECONDS || 120);
const COLD_LIMIT_MS = Number(__ENV.COLD_START_LIMIT_S || 90) * 1000;
const coldStart = new Trend('cold_start_ttft', true);

export const options = {
  scenarios: {
    cold_start: { executor: 'shared-iterations', vus: 1, iterations: 1, exec: 'cold', maxDuration: '15m' },
    steps: {
      executor: 'ramping-arrival-rate', exec: 'load', startTime: '0s', startRate: 0, timeUnit: '1s',
      preAllocatedVUs: 50, maxVUs: 400,
      // Wait for the cold-start request, then step 1 -> 5 -> 15 -> 30 requests per second, then back to zero.
      stages: [
        { target: 0, duration: `${Math.max(COLD_LIMIT_MS / 1000, 30)}s` },
        { target: 1, duration: '1s' }, { target: 1, duration: `${STEP}s` },
        { target: 5, duration: '1s' }, { target: 5, duration: `${STEP}s` },
        { target: 15, duration: '1s' }, { target: 15, duration: `${STEP}s` },
        { target: 30, duration: '1s' }, { target: 30, duration: `${STEP}s` },
        { target: 0, duration: '1s' },
      ],
    },
  },
  thresholds: {
    cold_start_ttft: [`max<${COLD_LIMIT_MS}`],
    'http_req_duration{phase:steady}': [`p(95)<${Number(__ENV.STEADY_P95_MS || 4000)}`],
    'checks{phase:steady}': ['rate>0.99'],
  },
};

const started = Date.now();

export function cold() {
  const res = chat({ maxTokens: 1, timeout: '15m', tags: { phase: 'cold' } });
  coldStart.add(res.timings.duration);
  checkResponse(res, { phase: 'cold' });
}

export function load() {
  // Seconds into the current step; the first half of each step is the scale-out window.
  const offset = (Date.now() - started) / 1000 - Math.max(COLD_LIMIT_MS / 1000, 30);
  const phase = offset % (STEP + 1) < STEP / 2 ? 'scaling' : 'steady';
  checkResponse(chat({ maxTokens: 64, tags: { phase } }), { phase });
  sleep(0);
}

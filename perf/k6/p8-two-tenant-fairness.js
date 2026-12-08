// P8 (A1.18): tenant fairness. Tenant B holds a reservation and sends steady traffic at its reserved rate; tenant A
// bursts far past its own share on the same shared pool. Pass: tenant B's success rate and p95 latency during A's
// burst stay within the reservation (thresholds below), whatever happens to A.
//   k6 run -e BASE_URL=... -e API_KEY_A=... -e API_KEY_B=... -e RESERVED_RPS=5 perf/k6/p8-two-tenant-fairness.js
import { chat, checkResponse } from './lib/openai.js';

const RESERVED = Number(__ENV.RESERVED_RPS || 5);
const BURST = Number(__ENV.BURST_RPS || 80);
// Seconds per scheduled minute; set MINUTE_SECONDS=2 for a short smoke run.
const d = (minutes) => `${minutes * Number(__ENV.MINUTE_SECONDS || 60)}s`;

export const options = {
  scenarios: {
    tenant_b_reserved: {
      executor: 'constant-arrival-rate', exec: 'tenantB', rate: RESERVED, timeUnit: '1s', duration: d(10),
      preAllocatedVUs: 20, maxVUs: 200, tags: { tenant: 'b' },
    },
    tenant_a_burst: {
      // Quiet for 3 minutes (B's baseline), then a 4-minute burst, then quiet again.
      executor: 'ramping-arrival-rate', exec: 'tenantA', startRate: 1, timeUnit: '1s',
      preAllocatedVUs: 50, maxVUs: 800, tags: { tenant: 'a' },
      stages: [
        { target: 1, duration: d(3) }, { target: BURST, duration: d(0.5) }, { target: BURST, duration: d(4) },
        { target: 1, duration: d(0.5) }, { target: 1, duration: d(2) },
      ],
    },
  },
  thresholds: {
    'checks{tenant:b}': [`rate>${Number(__ENV.B_MIN_SUCCESS || 0.99)}`],
    'http_req_duration{tenant:b}': [`p(95)<${Number(__ENV.B_P95_MS || 4000)}`],
  },
};

export function tenantA() {
  checkResponse(chat({ apiKey: __ENV.API_KEY_A, promptWords: 512, maxTokens: 256, tags: { tenant: 'a' } }));
}

export function tenantB() {
  checkResponse(chat({ apiKey: __ENV.API_KEY_B, promptWords: 128, maxTokens: 128, tags: { tenant: 'b' } }));
}

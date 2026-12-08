// P13: soak. Constant moderate load for 24 to 72 hours (DURATION, default 24h). Pass: error rate and latency in the
// last hour no worse than the first (thresholds on the whole run, plus the memory-growth alert on the tenant
// dashboard: deploy/components/platform-dashboards). Results are aggregate only.
//   k6 run -e BASE_URL=... -e API_KEY=... -e DURATION=72h -e RPS=8 perf/k6/p13-soak.js
import { chat, checkResponse } from './lib/openai.js';

export const options = {
  scenarios: {
    soak: {
      executor: 'constant-arrival-rate', rate: Number(__ENV.RPS || 8), timeUnit: '1s',
      duration: __ENV.DURATION || '24h', preAllocatedVUs: 40, maxVUs: 400,
    },
  },
  thresholds: {
    http_req_failed: [`rate<${Number(__ENV.MAX_ERROR_RATE || 0.001)}`],
    http_req_duration: [`p(95)<${Number(__ENV.P95_MS || 4000)}`, `p(99)<${Number(__ENV.P99_MS || 8000)}`],
    checks: ['rate>0.999'],
  },
};

export default function () {
  // Mix of short chat and longer generation, as the chat profile in section 14.5.
  const long = Math.random() < 0.2;
  checkResponse(chat({ promptWords: long ? 200 : 400, maxTokens: long ? 768 : 128 }));
}

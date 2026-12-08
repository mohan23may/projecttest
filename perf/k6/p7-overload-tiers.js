// P7 (A1.17): overload and tiers. Drive the endpoint past capacity with all three service classes at once
// (header x-service-tier: priority | standard | background) and record which are shed. Pass: Priority is shed last
// (its rejection rate is the lowest and under PRIORITY_MAX_SHED), Background first, and every rejection is a 429 or 503
// with a JSON error body.
//   k6 run -e BASE_URL=... -e API_KEY=... -e OVERLOAD_RPS=60 perf/k6/p7-overload-tiers.js
import { Rate } from 'k6/metrics';
import { chat, checkResponse } from './lib/openai.js';

const RPS = Number(__ENV.OVERLOAD_RPS || 60);
const DURATION = __ENV.DURATION || '5m';
const shed = {
  priority: new Rate('shed_priority'),
  standard: new Rate('shed_standard'),
  background: new Rate('shed_background'),
};

function scenario(tier, share) {
  return {
    executor: 'constant-arrival-rate', exec: 'send', env: { TIER: tier }, tags: { tier },
    rate: Math.max(1, Math.round(RPS * share)), timeUnit: '1s', duration: DURATION,
    preAllocatedVUs: 50, maxVUs: 600,
  };
}

export const options = {
  scenarios: {
    priority: scenario('priority', 0.2),
    standard: scenario('standard', 0.4),
    background: scenario('background', 0.4),
  },
  thresholds: {
    shed_priority: [`rate<${Number(__ENV.PRIORITY_MAX_SHED || 0.01)}`],
    'checks{check:rejection is 429 or 503}': ['rate==1'],
    'checks{check:rejection has error body}': ['rate==1'],
  },
};

export function send() {
  const tier = __ENV.TIER;
  const res = chat({ promptWords: 256, maxTokens: 256, headers: { 'x-service-tier': tier }, tags: { tier } });
  shed[tier].add(res.status !== 200);
  checkResponse(res);
}

// The shedding order: background >= standard >= priority.
export function handleSummary(data) {
  const r = (t) => (data.metrics[`shed_${t}`] ? data.metrics[`shed_${t}`].values.rate : 0);
  const order = r('background') >= r('standard') && r('standard') >= r('priority');
  const line = `P7 shed rates: priority ${r('priority').toFixed(4)} standard ${r('standard').toFixed(4)} ` +
    `background ${r('background').toFixed(4)}; order ${order ? 'PASS' : 'FAIL'}\n`;
  return { stdout: line, 'p7-summary.json': JSON.stringify({ order_ok: order, metrics: data.metrics }) };
}

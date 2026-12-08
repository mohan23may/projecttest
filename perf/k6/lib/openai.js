// Shared helpers for the k6 tests (P6, P7, P8, P13). Requests are OpenAI-compatible chat completions with synthetic
// filler text; responses are checked for shape and token usage only and never kept.
//   BASE_URL  e.g. https://inference.staging.platform.example/v1   (required)
//   API_KEY   endpoint key (optional; P8 uses API_KEY_A and API_KEY_B)
//   MODEL     model name served by the endpoint
import http from 'k6/http';
import { check } from 'k6';

export const BASE_URL = (__ENV.BASE_URL || '').replace(/\/$/, '');
export const MODEL = __ENV.MODEL || 'llama-3.1-8b-instruct';

if (!BASE_URL) {
  throw new Error('BASE_URL is required');
}

const WORDS = 'alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa'.split(' ');

export function filler(words) {
  const out = [];
  for (let i = 0; i < words; i++) out.push(WORDS[Math.floor(Math.random() * WORDS.length)]);
  return out.join(' ');
}

// One chat completion. `tags` label the request in the metrics (tier, tenant, phase).
export function chat({ apiKey = __ENV.API_KEY, promptWords = 64, maxTokens = 64, headers = {}, tags = {}, timeout = '120s' } = {}) {
  const body = JSON.stringify({
    model: MODEL,
    messages: [{ role: 'user', content: filler(promptWords) }],
    max_tokens: maxTokens,
    temperature: 0,
  });
  const h = { 'Content-Type': 'application/json', ...headers };
  if (apiKey) h.Authorization = `Bearer ${apiKey}`;
  return http.post(`${BASE_URL}/chat/completions`, body, { headers: h, tags, timeout });
}

// A success has choices and usage; an overload answer must be 429 or 503 with a JSON error body (P7 "clear error codes").
export function checkResponse(res, tags = {}) {
  if (res.status === 200) {
    return check(res, {
      'has choices': (r) => (r.json('choices') || []).length > 0,
      'has usage': (r) => r.json('usage.completion_tokens') !== undefined,
    }, tags);
  }
  check(res, {
    'rejection is 429 or 503': (r) => r.status === 429 || r.status === 503,
    'rejection has error body': (r) => {
      try { return Boolean(r.json('error')); } catch (e) { return false; }
    },
  }, tags);
  return false;
}

// k6 load test for the card-market-explainer API (closed loop: each VU sends its
// next request as soon as the previous one finishes, no think time).
//
// Env vars:
//   BASE_URL   e.g. http://127.0.0.1:8002 (the mock app, never the production api)
//   API_KEY    the service's X-API-Key
//   ENDPOINT   explain | unknown_card | health
//   VUS        concurrent users for this stage
//   RAMP       ramp-up time, e.g. 30s
//   HOLD       time held at VUS, e.g. 3m
import http from 'k6/http';
import { check } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8002';
const API_KEY = __ENV.API_KEY;
const ENDPOINT = __ENV.ENDPOINT || 'explain';
const VUS = parseInt(__ENV.VUS || '10', 10);
const RAMP = __ENV.RAMP || '30s';
const HOLD = __ENV.HOLD || '3m';

const requests = JSON.parse(open('./requests.json'));

function seconds(text) {  // '30s' or '3m' -> seconds
  const n = parseFloat(text);
  return text.endsWith('m') ? n * 60 : n;
}
// Only requests started in the steady part of the stage are tagged phase:hold:
// from 15 s after the ramp ends until the hold ends. Stats are reported for those.
const HOLD_START_S = seconds(RAMP) + 15;
const HOLD_END_S = seconds(RAMP) + seconds(HOLD);

export const options = {
  scenarios: {
    stage: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: RAMP, target: VUS },
        { duration: HOLD, target: VUS },
      ],
      gracefulRampDown: '60s',
      gracefulStop: '60s',
    },
  },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  discardResponseBodies: true,
  // These always pass; they exist so the end-of-test summary includes
  // the phase:hold sub-metrics (a k6 convention for per-tag stats).
  thresholds: {
    'http_req_duration{phase:hold}': ['max>=0'],
    'http_req_failed{phase:hold}': ['rate>=0'],
    'http_reqs{phase:hold}': ['count>=0'],
  },
};

export function setup() {
  return { start: Date.now() };
}

function phase(data) {
  const elapsed = (Date.now() - data.start) / 1000;
  return elapsed >= HOLD_START_S && elapsed < HOLD_END_S ? 'hold' : 'ramp';
}

const headers = { 'Content-Type': 'application/json', 'X-API-Key': API_KEY };

export default function (data) {
  const tags = { phase: phase(data) };
  let res;
  if (ENDPOINT === 'health') {
    res = http.get(`${BASE_URL}/health`, { tags, timeout: '60s' });
    check(res, { 'status 200': (r) => r.status === 200 });
    return;
  }
  const body = Object.assign({}, requests[Math.floor(Math.random() * requests.length)]);
  if (ENDPOINT === 'unknown_card') {
    body.card_id = 'no-such-card-000';
    res = http.post(`${BASE_URL}/explain`, JSON.stringify(body), { headers, tags, timeout: '60s',
      responseCallback: http.expectedStatuses(404) });
    check(res, { 'status 404': (r) => r.status === 404 });
    return;
  }
  res = http.post(`${BASE_URL}/explain`, JSON.stringify(body), { headers, tags, timeout: '60s' });
  check(res, { 'status 200': (r) => r.status === 200 });
}

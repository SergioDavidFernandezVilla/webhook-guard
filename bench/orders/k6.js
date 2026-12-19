import http from 'k6/http';
import { check } from 'k6';
import exec from 'k6/execution';

const base = __ENV.BASE_URL || 'http://orders:8080';
const size = Number(__ENV.ITERATIONS || '2000');
const duplicate = __ENV.DUPLICATE === '1';
const prefix = __ENV.PREFIX;
if (!prefix || !/^lab[a-f0-9]{32}[a-z]+$/.test(prefix)) {
  throw new Error('Supply a synthetic lab run prefix');
}

export const options = {
  scenarios: { orders: { executor: 'shared-iterations', vus: 20, iterations: size, maxDuration: '2m' } },
  thresholds: { checks: ['rate==1'], http_req_failed: ['rate==0'], iterations: [`count==${size}`] },
  summaryTrendStats: ['med', 'p(95)', 'p(99)'],
  systemTags: ['method', 'status', 'name', 'scenario'],
};

export default function () {
  const id = prefix + (duplicate ? '0' : exec.scenario.iterationInTest);
  const res = http.post(`${base}/orders`, JSON.stringify({ id, amountMinor: 1200, currency: 'USD' }),
    { headers: {'Content-Type': 'application/json'}, tags: {name: 'POST /orders'}, timeout: '10s' });
  check(res, {'expected order status': r => r.status === 201 || (duplicate && r.status === 200)});
}

export function handleSummary(data) {
  return {stdout: JSON.stringify(data)};
}

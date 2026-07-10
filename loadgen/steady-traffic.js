// Steady traffic generator for the Golden Signals dashboard (research.md R9, FR-011).
//
//   k6 run -e APP_URL=http://<alb-dns> loadgen/steady-traffic.js
//
// Constant-arrival-rate executor: ~10 req/s to GET / regardless of response
// latency, so injecting chaos-latency does not collapse the traffic signal.
// Runs for a long fixed duration; Ctrl-C to stop early.
import http from "k6/http";
import { check } from "k6";

const APP_URL = __ENV.APP_URL;
if (!APP_URL) {
  throw new Error("APP_URL env var is required: k6 run -e APP_URL=http://<alb-dns> ...");
}

export const options = {
  scenarios: {
    steady: {
      executor: "constant-arrival-rate",
      rate: 10, // iterations per timeUnit
      timeUnit: "1s", // => ~10 req/s
      duration: "24h", // effectively "until stopped"
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
  },
  // Sanity threshold only — not a gate; chaos will intentionally breach it.
  thresholds: {
    http_req_duration: ["p(95)<3000"],
  },
};

export default function () {
  const res = http.get(`${APP_URL}/`);
  // 500s are expected while error-chaos is active; just assert we got a response.
  check(res, { "status is 200 or 500": (r) => r.status === 200 || r.status === 500 });
}

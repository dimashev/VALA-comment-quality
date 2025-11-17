import http from "k6/http";
import { check, sleep } from "k6";

// Configure the target API endpoint via environment variable when running k6:
// K6 environment variable: K6_API_BASE_URL
// Example:
//   export K6_API_BASE_URL="https://abcd1234.execute-api.us-east-1.amazonaws.com/prod"
//   k6 run k6-loadtest.js

const API_BASE_URL = __ENV.K6_API_BASE_URL || "http://localhost:3000";

export let options = {
  vus: 20, // number of concurrent virtual users
  duration: "60s", // total test duration

  thresholds: {
    http_req_duration: ["p(95)<250"], // p95 latency under 250ms
    http_req_failed: ["rate<0.05"], // <5% failures
  },
};

export default function () {
  const url = `${API_BASE_URL}/score_comment`;

  // Mix of easy and grey-zone comments
  const payload = JSON.stringify({
    comment_id: `c-${__ITER}-${__VU}`,
    user_id: `user-${__VU}`,
    text: chooseComment(),
    user_past_comments: ["nice", "ok", "great video", "check this out http://spam.com"],
  });

  const params = {
    headers: {
      "Content-Type": "application/json",
    },
  };

  const res = http.post(url, payload, params);

  check(res, {
    "status is 200": (r) => r.status === 200,
  });

  // Small think time between requests
  sleep(0.1);
}

function chooseComment() {
  const samples = [
    "Nice!", // likely low heuristic score
    "Ok", // generic short
    "This is really insightful, thanks for sharing!", // clean
    "Check this out http://spam.example.com", // URL-only / suspicious
    "loooooool!!!!", // repeated chars
    "🔥🔥🔥", // emoji only
  ];
  const idx = Math.floor(Math.random() * samples.length);
  return samples[idx];
}



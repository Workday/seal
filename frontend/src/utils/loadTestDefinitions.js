/**
 * Short hover copy for Load Test form fields and result labels.
 * Keep these factual: what the term is, and what it does in a load test.
 */
export const LOAD_TEST_DEFINITIONS = {
  host:
    "The app URL you are putting load on, e.g. https://your-app.databricksapps.com. SEAL sends the selected questions to this host.",
  questionSet:
    "The set of questions SEAL sends to the host. Each simulated user draws from this set.",
  users:
    "How many simulated users hit the host at the same time. More users means higher concurrent load.",
  requestsPerUser:
    "How many questions each simulated user sends. Total requests = users × requests per user.",
  rampUp:
    "Seconds over which the simulated users start. A 10s ramp-up with 5 users starts one user every 2s, instead of all at once.",
  created: "When this load test run was started.",
  totalRequests:
    "How many requests this run sent in total (users × requests per user).",
  successful: "How many requests got a complete response with no error.",
  avgTtft:
    "Average Time To First Token. How long users waited before the first piece of the answer appeared. Lower is better.",
  avgTotalTime:
    "Average time from sending the question until the full answer finished. Lower is better.",
  ttft:
    "Time To First Token (seconds). Time from sending the question until the first real token arrives. Measures how quickly the host starts answering.",
  totalResponse:
    "Total response time (seconds). Time from sending the question until the last token. End-to-end latency for a full answer.",
  interToken:
    "Average gap between consecutive streamed tokens, in milliseconds. Higher means the answer streamed more slowly.",
  tokensPerSec:
    "How many tokens the host produced per second while answering. Higher means faster streaming.",
  min: "The fastest (lowest) value among successful requests.",
  avg: "The mean value across successful requests.",
  p50: "Median. 50% of successful requests were this fast or faster.",
  p95: "95% of successful requests were this fast or faster. Typical worst case, ignoring the slowest 5%.",
  p99: "99% of successful requests were this fast or faster. Tail latency — the slowest 1% were worse than this.",
  max: "The slowest (highest) value among successful requests.",
  count: "How many successful requests this row is calculated from.",
};

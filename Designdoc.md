## VALA Comment Quality Service – Design Document

### 1. Purpose & Context

This document describes the design for the **VALA Comment Quality Service**:

- **Goal**: Evaluate user comments for quality and spam-likeness and output a final decision:  
  - `final_decision`: `accept | soft_block | reject`  
  - `final_label`: `clean | low_quality | probably_spam`
- **Style**: Low-latency, scalable, production-ready on AWS using:
  - API Gateway, Lambda, SQS, SSM Parameter Store, CloudWatch, IAM.
- **Analogy in Azure**: `API Management` + `Azure Functions` + `Service Bus/Storage Queues` + `App Configuration/Key Vault` + `Monitor`.

### 2. Requirements

#### 2.1 Functional

- **Stage 1 — Fast Heuristic Scoring (Primary Gate)**
  - **Deterministic, low-latency rules**:
    - Comment length
    - Emoji-only
    - Repeated characters
    - Generic low-effort phrases (e.g., “ok”, “nice”, “lol”)
    - URL-only
    - High similarity to user’s previous comments
  - **Produces**:
    - `heuristic_score` (0–1, higher = more likely low quality / spam)
    - `preliminary_decision`: `accept | soft_block | reject`
  - **Target**: < 80ms p95 (in practice, a few ms).

- **Stage 2 — LLM Re-Scoring (Intelligent Layer)**
  - **Triggered when**:
    - `heuristic_score` falls into a configurable grey zone, or
    - The comment appears suspicious according to extra heuristics.
  - **LLM provider must be swappable**: OpenAI, Anthropic, Grok, etc.
  - **LLM output**:
    - `label`: `clean | low_quality | spam`
    - `probability` (confidence)
    - `reasoning` (short string)
  - **System must support**:
    - Timeouts
    - Retries with backoff
    - Fallback if LLM is down
    - Kill switch to disable LLM instantly
  - **Latency target** for full sync path: p95 < 250ms.

- **Stage 3 — Final Decision**
  - Combine heuristics + (optional) LLM output into:
    - `final_decision`: `accept | soft_block | reject`
    - `final_label`: `clean | low_quality | probably_spam` (mapping LLM `spam` → `probably_spam`).

#### 2.2 Non-functional

- **Scalable**: Handle high QPS with unpredictable spikes.
- **Modular**: Clean separation of concerns (heuristics, LLM integration, infra).
- **Resilient**: Degrade gracefully when LLM or other dependencies fail.
- **Cost-efficient**: Minimize LLM usage and Lambda runtime.
- **Operable**: Easy to debug, change thresholds, disable LLM.

### 3. High-Level Architecture

#### 3.1 Components

- **API Gateway**
  - Public HTTPS endpoint `POST /score_comment`.
  - Routes requests to the main Comment Scoring Lambda.
  - Optionally handles auth and basic validation.

- **Comment Scoring Lambda (Python)**
  - Implements:
    - Stage 1: heuristics.
    - Stage 2: optional LLM re-scoring.
    - Stage 3: final decision logic.
  - Reads configuration from SSM Parameter Store (cached in memory).
  - Publishes events to SQS for:
    - Decision events (optional).
    - Error events (LLM failures, etc.).

- **SSM Parameter Store**
  - Stores configuration and feature flags, e.g.:
    - `heuristic.grey_zone_low`
    - `heuristic.grey_zone_high`
    - `llm.enabled` (kill switch)
    - `llm.provider`
    - `llm.timeout_ms`
    - `llm.max_retries`
  - Read by Lambda at cold start and periodically refreshed.

- **SQS Queues**
  - **Decision Queue** (e.g., `comment-decisions`):
    - Receives events containing final decisions for downstream consumers (analytics, storage, training).
  - **Error Queue** (e.g., `comment-errors`):
    - Receives error events when LLM calls fail or other recoverable issues occur.
  - Both are asynchronous and not on the latency-critical path.

- **LLM Provider (OpenAI initially)**
  - Accessed via HTTPS from the Lambda.
  - Wrapped by a provider-agnostic Python interface so we can swap OpenAI/Claude/Grok.

- **CloudWatch**
  - **Logs**:
    - Lambda execution logs, structured logs for decisions, LLM errors, timeouts.
  - **Metrics**:
    - p50/p95 latency (overall & LLM portion).
    - Error rates.
    - LLM call count and failure rate.
    - SQS queue depth and age.
  - **Alerts/Dashboards**:
    - Alarms on high error rate, high latency, LLM failure rate, large queue depth.

- **IAM**
  - **Lambda execution role** with least privilege:
    - `logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:PutLogEvents`
    - `ssm:GetParameter` for relevant prefixes
    - `sqs:SendMessage` for specific queues
  - No broad `*` permissions.

#### 3.2 Architecture Shape

- **Sync path (user-facing)**:
  - Client → API Gateway → Comment Scoring Lambda → (optional LLM) → response.
- **Async paths (internal)**:
  - Lambda → SQS (decisions) → worker Lambdas / downstream services.
  - Lambda → SQS (errors) → error processing / alerting.

This keeps the critical path minimal for latency while still supporting rich downstream processing.

### 4. Data Flow

#### 4.1 Request/Response (Sync Path)

1. **Client → API Gateway**
   - Client sends comment payload (comment id, user id, text, optional past comments) via `POST /score_comment`.
2. **API Gateway → Lambda**
   - Forwards request body and metadata to the Comment Scoring Lambda.
3. **Lambda Initialization (only on cold start)**
   - Create SSM client.
   - Fetch config parameters:
     - `heuristic.grey_zone_low`, `heuristic.grey_zone_high`
     - `llm.enabled`, `llm.provider`
     - `llm.timeout_ms`, `llm.max_retries`
   - Initialize LLM client (OpenAI) with API key and timeout settings.
   - Cache config in global variables for reuse on warm invocations.
4. **Stage 1 – Heuristic Scoring**
   - Extract `text`, `user_past_comments`, metadata.
   - Apply rules:
     - Length: penalize too short/too long.
     - Emoji-only: flag as low_effort.
     - Repeated characters: detect sequences like `!!!!`, `looooool`.
     - Generic phrases: `ok`, `nice`, `lol` → low_quality unless context indicates otherwise.
     - URL-only: suspicious, possible spam.
     - Similarity to user’s previous comments: repeated identical comments → spam-like.
   - Aggregate into:
     - `heuristic_score` (0–1)
     - `preliminary_decision`: `accept | soft_block | reject`.
5. **Decision to Call LLM**
   - Check `llm.enabled` (kill switch):
     - If `false` → skip LLM, go to final decision.
   - Check grey zone:
     - If `heuristic_score < grey_zone_low` → accept (skip LLM).
     - If `heuristic_score > grey_zone_high` → reject or soft_block (skip LLM).
     - Else (grey zone) → candidate for LLM.
   - Optionally check extra suspicion rules (e.g., URL plus certain patterns).
6. **Stage 2 – LLM Re-Scoring (when used)**
   - Build concise prompt using comment text and minimal context.
   - LLM client calls OpenAI API with:
     - Request payload (prompt, temperature, etc.).
     - Enforced timeout (`llm.timeout_ms`).
     - Retry policy (up to `llm.max_retries` with exponential backoff).
   - On success:
     - Receive `label`, `probability`, `reasoning`.
   - On failure (timeout, 5xx, rate limit, network):
     - Log error to CloudWatch.
     - Send structured error message to `comment-errors` SQS.
     - Fall back to heuristic-only decision (configurable default).
7. **Stage 3 – Final Decision**
   - Combine:
     - `heuristic_score` and `preliminary_decision`.
     - LLM result (if present), mapping LLM `label` to internal `final_label`:
       - `clean` → `clean`
       - `low_quality` → `low_quality`
       - `spam` → `probably_spam`
   - Use simple decision rules, for example:
     - If heuristics are strong and LLM confidence low → favor heuristics.
     - If heuristics are unsure and LLM confidence high → favor LLM.
   - Produce final response object:
     - `final_decision`
     - `final_label`
     - `heuristic_score`
     - `preliminary_decision`
     - Optional LLM metadata (`llm_label`, `llm_probability`, `llm_reasoning`).
8. **Async Emission to SQS (Optional)**
   - After computing decision (before returning), publish to `comment-decisions` SQS:
     - Payload: comment id, user id, final_decision, final_label, heuristic_score, LLM usage.
   - This is fire-and-forget; failures here can be retried / logged but do not block the main response.
9. **Response to Client**
   - Lambda returns JSON to API Gateway.
   - API Gateway returns HTTP response to the client.

### 5. Scaling Logic

- **Lambda auto-scaling**
  - Scales concurrency based on incoming request rate.
  - Each instance handles one request at a time; AWS creates more instances as needed.
  - Cold starts are mitigated by:
    - Lightweight imports.
    - Caching SSM config and LLM client.
  - For stricter latency guarantees, Provisioned Concurrency can be enabled.
- **SQS for background scalability**
  - Decouples downstream consumers from the API.
  - Queues can absorb spikes; worker Lambdas scale independently.
  - Backlog depth metrics signal downstream issues without impacting the API directly.
- **LLM throughput**
  - LLM is the main external bottleneck.
  - We reduce load by:
    - Using Stage 1 heuristics as the primary gate.
    - Sending only grey-zone/suspicious comments to LLM.
    - Potentially enforcing a max QPS / rate limiting at application level.

### 6. Error & Fallback Logic

- **LLM timeout**
  - Calls exceeding `llm.timeout_ms` are aborted.
  - Retries up to `llm.max_retries` on transient errors.
  - On final failure:
    - Error logged.
    - Error event sent to `comment-errors` queue.
    - Heuristic-only decision used.
- **LLM kill switch**
  - `llm.enabled` parameter in SSM.
  - When set to `false`, code path bypasses LLM entirely.
  - Allows instant shutdown of LLM usage due to cost, incident, or provider issues.
- **SSM unavailability**
  - If initial config load fails:
    - Lambda returns 5xx and logs error (fail fast).
  - For subsequent calls:
    - Use cached config; schedule periodic refresh with fallback to last known good values.
- **SQS unavailability**
  - If publishing to SQS fails:
    - Log error (CloudWatch).
    - Do not fail the main request (best-effort async logging).
- **API Gateway / Lambda failures**
  - API Gateway returns 5xx for unhandled exceptions.
  - CloudWatch Alarms on error rate and latency.

### 7. Configuration & Feature Flags

All configurable values are stored in SSM Parameter Store:

- **Heuristics**:
  - `heuristic.grey_zone_low`
  - `heuristic.grey_zone_high`
- **LLM**:
  - `llm.enabled`
  - `llm.provider` (e.g., `openai`)
  - `llm.timeout_ms`
  - `llm.max_retries`
- **Operational**:
  - Logging verbosity flags (if desired).

These can be changed without redeploying code, supporting the runbook tasks (threshold changes, kill switch).

### 8. Observability (CloudWatch)

- **Metrics**:
  - Latency:
    - Total request latency (API Gateway + Lambda).
    - Time spent in Stage 1 vs Stage 2 (custom metrics).
  - ErrorRate:
    - HTTP 5xx count.
    - LLM failure count.
  - LLMUsage:
    - Number of LLM calls.
    - Percentage of requests using LLM.
  - SQS:
    - Queue depth and age for `comment-decisions` and `comment-errors`.
- **Dashboards**:
  - Single pane of glass showing:
    - p50/p95 latency.
    - Error rate.
    - LLM call count and failure rate.
    - SQS queue health.
- **Alarms**:
  - High error rate (Lambda or API).
  - High p95 latency.
  - High LLM failure rate.
  - Large or growing SQS backlog.

### 9. Cost & Latency Considerations

- **Cost drivers**:
  - LLM calls (likely dominant).
  - Lambda execution time and memory.
  - API Gateway request volume.
  - SQS operations (cheap).
- **Cost control strategies**:
  - Strong heuristic gate: majority of comments are decided in Stage 1.
  - Configurable grey zone width to tune LLM usage.
  - Observable LLM call counts with alarms if usage spikes.
  - Option to adopt smaller/cheaper LLM models if needed.
- **Latency**:
  - Stage 1 is purely in-memory string processing → few ms.
  - Stage 2 is bounded by `llm.timeout_ms` (e.g., ~150–200ms).
  - With low LLM usage and occasional cold starts, overall path stays within p95 < 250ms.
  - Provisioned Concurrency can be used for very strict latency requirements.

### 10. Multi-Region Strategy (Future)

Initial implementation is single-region (for example, `eu-west-1`). The design is intentionally stateless and easy to extend:

- **Active–active**:
  - Duplicate the stack in a second region (API Gateway, Lambda, SQS, SSM).
  - Use Route 53 latency-based routing to direct clients to the nearest region.
- **State & config**:
  - SSM parameters managed via Terraform and replicated per region.
  - If persistent data is added later (e.g., comment history in a database), use multi-region stores (for example, DynamoDB global tables).
- **Failover**:
  - Health checks on regional endpoints; Route 53 shifts traffic if a region becomes unhealthy.

This is enough to show how the system can evolve from single-region to multi-region without redesigning core components.



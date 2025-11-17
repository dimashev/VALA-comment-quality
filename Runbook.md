## Runbook – VALA Comment Quality Service

### 1. Overview

This runbook explains how to:

- Change heuristic thresholds and LLM behavior.
- Disable the LLM (kill switch).
- Debug issues using logs, metrics, and queues.

The service consists of:

- `comment_service` Lambda behind API Gateway (`POST /score_comment`).
- SSM Parameter Store configuration.
- SQS queues: `*-comment-decisions`, `*-comment-errors`.

---

### 2. Changing thresholds and LLM config

Configuration is stored in **SSM Parameter Store** under:

- `/<project_name>/<environment>/heuristic/grey_zone_low`
- `/<project_name>/<environment>/heuristic/grey_zone_high`
- `/<project_name>/<environment>/llm/enabled`
- `/<project_name>/<environment>/llm/provider`
- `/<project_name>/<environment>/llm/timeout_ms`
- `/<project_name>/<environment>/llm/max_retries`

Defaults are created by Terraform; you can change values in two ways.

#### 2.1 Change via SSM console/CLI (fast, ad‑hoc)

1. Go to **AWS Console → Systems Manager → Parameter Store**.
2. Filter by path: `/<project_name>/<environment>/`.
3. Edit the parameter value you want to change, for example:
   - Increase `heuristic/grey_zone_low` or `heuristic/grey_zone_high` to send more comments to the LLM.
4. Save the change.

The Lambda reads these parameters and caches them. New Lambda cold starts will see the new values. For urgent changes (e.g., incidents), this is the fastest path.

#### 2.2 Change via Terraform (controlled, GitOps)

1. Edit `terraform/main.tf` and update the `aws_ssm_parameter` value, for example:
   - `heuristic_grey_zone_low` → `"0.3"`
   - `heuristic_grey_zone_high` → `"0.6"`
2. Run:

```bash
cd terraform
terraform plan
terraform apply
```

This keeps configuration changes versioned in Git and consistent across environments.

---

### 3. Disabling the LLM (kill switch)

To stop using the LLM and rely on heuristics only:

#### Option A – Via SSM console

1. Open **Parameter Store**.
2. Find parameter:  
   - `/<project_name>/<environment>/llm/enabled`
3. Set value to `false`.
4. Save.

New Lambda instances will skip LLM calls and use heuristic-only decisions. Existing warm instances will adopt the change after a new cold start or config refresh.

#### Option B – Via Terraform

1. In `terraform/main.tf`, change:

```hcl
resource "aws_ssm_parameter" "llm_enabled" {
  # ...
  value = "false"
}
```

2. Apply:

```bash
cd terraform
terraform apply
```

Use this when you want the kill switch state tracked in code.

---

### 4. Debugging issues

#### 4.1 API errors or unexpected decisions

1. Go to **CloudWatch → Logs → Log groups**.
2. Open the log group for the Lambda function:
   - Name contains `comment-service`.
3. Search by `comment_id` or request details.
4. Look for:
   - Heuristic results logged (`heuristic_score`, `preliminary_decision`).
   - LLM errors or warnings.
   - Any stack traces from unhandled exceptions.

If the API returns 5xx:

- Confirm Lambda is not throwing unhandled exceptions in logs.
- Confirm that SSM parameters exist and are readable.

#### 4.2 LLM failures

Symptoms:

- Logs show repeated `LLMError` or “OpenAI call failed after retries”.
- LLM provider is slow or down.

Steps:

1. Check **CloudWatch Logs** for LLM error messages.
2. Inspect **CloudWatch metrics**:
   - LLM failure metric (if configured as custom metric).
3. Inspect `comment-errors` SQS queue:
   - Go to **SQS console** and view:
     - Approximate number of messages.
     - Message details (contains error context).
4. Consider:
   - Enabling the **LLM kill switch** to protect latency and cost.
   - Reducing `llm_timeout_ms` or `llm_max_retries` if latency is too high.

#### 4.3 High latency

1. In **CloudWatch → Metrics → Lambda**:
   - Check `Duration` (p95) for the `comment_service` Lambda.
2. If `Duration` is high:
   - Check what percentage of requests use LLM (via custom metric or logs).
   - Verify `llm_timeout_ms` is reasonable (e.g., 150–200ms).
   - Consider:
     - Narrowing the grey zone so fewer comments call LLM.
     - Temporarily disabling LLM if the provider is slow.
3. If cold starts are an issue at low traffic:
   - Consider enabling **Provisioned Concurrency** on the Lambda.

#### 4.4 SQS backlog

1. In **SQS console**, check:
   - Approximate number of messages in:
     - `comment-decisions`
     - `comment-errors`
2. If queues grow large:
   - Confirm that consumer Lambdas (if any) are healthy and scaling.
   - For `comment-decisions`, growth affects downstream processing but not API latency.
   - For `comment-errors`, growth indicates sustained LLM problems.

---

### 5. Operational playbooks

#### 5.1 Suspected LLM outage or severe degradation

1. Confirm LLM errors in Lambda logs and `comment-errors` queue.
2. Set `llm.enabled = false` in SSM Parameter Store to immediately stop LLM calls.
3. Monitor:
   - Lambda latency (should drop).
   - Error rates (should stabilize).
4. Once provider is healthy, re-enable LLM by setting `llm.enabled = true`.

#### 5.2 Tuning aggressiveness of blocking

1. Observe:
   - Distribution of `heuristic_score` in logs.
   - Ratio of `accept` vs `soft_block` vs `reject`.
2. Adjust:
   - `heuristic.grey_zone_low` and `heuristic.grey_zone_high` to control how many comments reach the LLM.
   - The heuristics’ internal scoring (in `heuristics.py`) via a code change + redeploy if needed.
3. After changes, run a short load test (see `loadtest/k6-loadtest.js`) to confirm latency is still acceptable.



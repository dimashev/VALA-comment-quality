import json
import logging
from typing import Any, Dict

from config import get_runtime_config
from heuristics import HeuristicResult, run_heuristics
from llm_client import LLMClient, LLMResult, LLMError


logger = logging.getLogger()
logger.setLevel(logging.INFO)

_llm_client: LLMClient | None = None


def _get_llm_client() -> LLMClient:
    global _llm_client
    if _llm_client is None:
        cfg = get_runtime_config()
        _llm_client = LLMClient(provider=cfg.llm_provider, timeout_ms=cfg.llm_timeout_ms, max_retries=cfg.llm_max_retries)
    return _llm_client


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Main Lambda handler for the VALA Comment Quality Service.

    - Parses input from API Gateway HTTP API (v2) event
    - Loads configuration from SSM Parameter Store (cached)
    - Runs Stage 1 heuristics
    - Optionally calls the LLM (Stage 2) when in grey zone and LLM enabled
    - Combines results into a final decision and label
    """
    try:
        logger.info("Received event: %s", json.dumps(event))

        body_raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            body_raw = base64.b64decode(body_raw).decode("utf-8")

        body = json.loads(body_raw)
        comment_text = body.get("text", "")
        user_id = body.get("user_id")
        comment_id = body.get("comment_id")
        user_past_comments = body.get("user_past_comments") or []

        cfg = get_runtime_config()

        # Stage 1: heuristics
        heuristic_result: HeuristicResult = run_heuristics(
            text=comment_text,
            user_id=user_id,
            user_past_comments=user_past_comments,
        )

        logger.info(
            "Heuristic result for comment_id=%s: %s",
            comment_id,
            heuristic_result,
        )

        # Decide whether to call LLM
        llm_result: LLMResult | None = None
        used_llm = False

        if cfg.llm_enabled and heuristic_result.is_in_grey_zone(
            cfg.heuristic_grey_zone_low, cfg.heuristic_grey_zone_high
        ):
            used_llm = True
            llm_client = _get_llm_client()
            try:
                llm_result = llm_client.score_comment(
                    comment_text,
                    user_id=user_id,
                    user_past_comments=user_past_comments,
                )
            except LLMError as exc:
                logger.error("LLM error for comment_id=%s: %s", comment_id, exc)
                # Fallback: rely on heuristics only
                llm_result = None

        # Final decision
        final_decision, final_label = heuristic_result.to_final_decision(llm_result)

        response_body = {
            "comment_id": comment_id,
            "user_id": user_id,
            "final_decision": final_decision,
            "final_label": final_label,
            "heuristic_score": heuristic_result.score,
            "preliminary_decision": heuristic_result.preliminary_decision,
            "used_llm": used_llm,
        }

        if llm_result is not None:
            response_body.update(
                {
                    "llm_label": llm_result.label,
                    "llm_probability": llm_result.probability,
                    "llm_reasoning": llm_result.reasoning,
                }
            )

        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(response_body),
        }

    except Exception as exc:  # pragma: no cover - last resort
        logger.exception("Unhandled error in lambda_handler: %s", exc)
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": "Internal server error"}),
        }




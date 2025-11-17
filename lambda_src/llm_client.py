from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import List, Optional
from urllib import request, error

from config import get_runtime_config


logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when the LLM call fails after retries."""


@dataclass
class LLMResult:
    label: str  # "clean" | "low_quality" | "spam"
    probability: float
    reasoning: str


class LLMClient:
    """
    Very small LLM client abstraction.

    For this prototype we implement OpenAI via HTTPS directly, but the class is
    provider-agnostic so it can be extended to Anthropic, Grok, etc.
    """

    def __init__(self, provider: str, timeout_ms: int, max_retries: int) -> None:
        self.provider = provider
        self.timeout_ms = timeout_ms
        self.max_retries = max_retries
        self._cfg = get_runtime_config()

    def score_comment(
        self,
        text: str,
        user_id: Optional[str] = None,
        user_past_comments: Optional[List[str]] = None,
    ) -> LLMResult:
        if self.provider != "openai":
            raise LLMError(f"Unsupported LLM provider: {self.provider}")

        return self._call_openai(text, user_id, user_past_comments or [])

    # --- OpenAI implementation -------------------------------------------------

    def _call_openai(
        self, text: str, user_id: Optional[str], user_past_comments: List[str]
    ) -> LLMResult:
        """
        Call OpenAI's chat completions API with a small prompt asking for:
        - label: clean | low_quality | spam
        - probability (0-1)
        - reasoning (short)
        """
        api_key = self._cfg.openai_api_key

        prompt = self._build_prompt(text, user_id, user_past_comments)

        payload = {
            "model": "gpt-4o-mini",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a moderation assistant. For each user comment you must "
                        "classify it as clean, low_quality, or spam. "
                        "Respond ONLY with a compact JSON object with keys: "
                        "label (clean|low_quality|spam), probability (0-1 float), "
                        "reasoning (short string)."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
        }

        timeout_sec = self.timeout_ms / 1000.0
        backoff = 0.1

        for attempt in range(self.max_retries + 1):
            try:
                req = request.Request(
                    "https://api.openai.com/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    method="POST",
                )
                with request.urlopen(req, timeout=timeout_sec) as resp:
                    raw = resp.read().decode("utf-8")
                    data = json.loads(raw)
                    content = data["choices"][0]["message"]["content"]
                    parsed = json.loads(content)

                    return LLMResult(
                        label=str(parsed.get("label", "low_quality")),
                        probability=float(parsed.get("probability", 0.5)),
                        reasoning=str(parsed.get("reasoning", "")),
                    )

            except (error.HTTPError, error.URLError, TimeoutError, ValueError) as exc:
                logger.warning(
                    "OpenAI call failed (attempt %s/%s): %s",
                    attempt + 1,
                    self.max_retries + 1,
                    exc,
                )
                if attempt == self.max_retries:
                    raise LLMError(f"OpenAI call failed after retries: {exc}") from exc
                time.sleep(backoff)
                backoff *= 2

        # Should never reach here
        raise LLMError("OpenAI call failed unexpectedly")

    @staticmethod
    def _build_prompt(
        text: str,
        user_id: Optional[str],
        user_past_comments: List[str],
    ) -> str:
        history_preview = "; ".join(user_past_comments[-5:])
        return (
            f"User ID: {user_id}\n"
            f"Comment: {text}\n"
            f"User recent comments: {history_preview}\n\n"
            "Return a JSON object: "
            '{"label": "...", "probability": 0.xx, "reasoning": "..."}'
        )



from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional


GENERIC_LOW_EFFORT = {"ok", "nice", "lol", "k", "thx"}


EMOJI_PATTERN = re.compile(
    r"^[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U00002600-\U000026FF\s]+$"
)
URL_PATTERN = re.compile(r"^https?://\S+$", re.IGNORECASE)
REPEATED_CHAR_PATTERN = re.compile(r"(.)\1{3,}")  # 4+ of same char in a row


@dataclass
class HeuristicResult:
    score: float
    preliminary_decision: str  # "accept" | "soft_block" | "reject"

    def is_in_grey_zone(self, low: float, high: float) -> bool:
        return low <= self.score <= high

    def to_final_decision(self, llm_result: Optional["LLMResult"]) -> tuple[str, str]:
        """
        Combine heuristic result with optional LLM result to produce:
        - final_decision: accept | soft_block | reject
        - final_label: clean | low_quality | probably_spam
        """
        # Import here to avoid circular import at module load
        from llm_client import LLMResult

        if llm_result is None:
            # Map heuristic-only score bands to labels
            if self.score < 0.3:
                return "accept", "clean"
            if self.score < 0.7:
                return "soft_block", "low_quality"
            return "reject", "probably_spam"

        # When LLM is available, use its label as primary signal
        label = llm_result.label
        prob = llm_result.probability

        if label == "clean":
            if prob > 0.8:
                return "accept", "clean"
            # LLM not very sure, fall back to heuristic decision
            if self.score < 0.5:
                return "accept", "clean"
            return "soft_block", "low_quality"

        if label == "low_quality":
            if prob > 0.7 or self.score >= 0.5:
                return "soft_block", "low_quality"
            return "accept", "clean"

        # label == "spam"
        if prob > 0.7 or self.score >= 0.7:
            return "reject", "probably_spam"
        return "soft_block", "probably_spam"


def run_heuristics(
    text: str,
    user_id: str | None,
    user_past_comments: List[str],
) -> HeuristicResult:
    """
    Simple heuristic scoring:
    - Base score 0, add penalties for suspicious patterns, then clamp to [0,1].
    """
    t = (text or "").strip()
    lower = t.lower()
    score = 0.0

    # Length-based
    if len(t) < 3:
        score += 0.4
    elif len(t) < 10:
        score += 0.2
    elif len(t) > 500:
        score += 0.2

    # Emoji-only
    if t and EMOJI_PATTERN.match(t):
        score += 0.4

    # URL-only
    if URL_PATTERN.match(t):
        score += 0.6

    # Generic low-effort phrases (exact match)
    if lower in GENERIC_LOW_EFFORT:
        score += 0.3

    # Repeated characters
    if REPEATED_CHAR_PATTERN.search(t):
        score += 0.3

    # Similar to previous comments (exact or nearly exact duplicates)
    normalized_past = {c.strip().lower() for c in user_past_comments or [] if c}
    if lower in normalized_past:
        score += 0.5

    # Clamp
    score = max(0.0, min(1.0, score))

    # Preliminary decision bands (can be tuned independently of grey zone)
    if score < 0.3:
        decision = "accept"
    elif score < 0.7:
        decision = "soft_block"
    else:
        decision = "reject"

    return HeuristicResult(score=score, preliminary_decision=decision)



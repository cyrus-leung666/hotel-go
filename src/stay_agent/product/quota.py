from __future__ import annotations

from enum import Enum

from ..sources.base import SourceError


class QuotaDecision(str, Enum):
    ALLOW = "allow"
    DEGRADE = "degrade"


class QuotaExhausted(SourceError):
    def __init__(self, provider: str, *, next_action: str) -> None:
        super().__init__(f"quota exhausted for {provider}")
        self.provider = provider
        self.next_action = next_action
        self.retryable = False

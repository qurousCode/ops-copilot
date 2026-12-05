"""Trusted backend candidate generation and untrusted provider selection."""
from __future__ import annotations

import json
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import get_settings


class ReassignmentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    from_rider_id: str
    to_rider_id: str


class ReassignmentProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposed_changes: list[ReassignmentChange]
    reasoning: str = Field(min_length=8, max_length=1000)
    warnings: list[str] = Field(default_factory=list, max_length=30)
    confidence: float = Field(ge=0, le=1)


class ReassignmentProvider(Protocol):
    def propose(self, context: dict) -> ReassignmentProposal: ...


class ProviderError(RuntimeError):
    pass


def _demo_failure_if_requested() -> None:
    """Consume the existing one-shot demo LLM failure switch."""
    from app.api.demo import MOCK_FAILURE_STATE
    settings = get_settings()
    if settings.DEMO_FORCE_LLM_FAILURE or MOCK_FAILURE_STATE["llm_failure"]:
        MOCK_FAILURE_STATE["llm_failure"] = False
        settings.DEMO_FORCE_LLM_FAILURE = False
        raise ProviderError("Injected demo reassignment provider failure.")


class MockReassignmentProvider:
    """Stable demo choice: backend's first feasible scored candidate per order."""
    def propose(self, context: dict) -> ReassignmentProposal:
        _demo_failure_if_requested()
        changes = []
        for order in context["orders"]:
            if order["candidates"]:
                changes.append(ReassignmentChange(
                    order_id=order["id"], from_rider_id=context["source_rider_id"],
                    to_rider_id=order["candidates"][0]["rider_id"],
                ))
        return ReassignmentProposal(
            proposed_changes=changes,
            reasoning="Deterministic demo recommendation using feasible riders ranked by backend routing score.",
            warnings=[f"No feasible operational candidate for {o['id']}." for o in context["orders"] if not o["candidates"]],
            confidence=0.9 if changes else 0.5,
        )


class GeminiReassignmentProvider:
    def propose(self, context: dict) -> ReassignmentProposal:
        _demo_failure_if_requested()
        settings = get_settings()
        if not settings.GEMINI_API_KEY:
            raise ProviderError("Gemini provider is selected but GEMINI_API_KEY is not configured.")
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
        prompt = ("Select only from the supplied feasible candidates. Return JSON with keys "
                  "proposed_changes [{order_id,from_rider_id,to_rider_id}], reasoning, warnings, confidence. "
                  "Do not invent IDs. Context: " + json.dumps(context))
        try:
            response = httpx.post(url, params={"key": settings.GEMINI_API_KEY}, json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            }, timeout=12.0)
            response.raise_for_status()
            raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            return ReassignmentProposal.model_validate_json(raw)
        except (httpx.HTTPError, KeyError, IndexError, ValueError, ValidationError) as exc:
            raise ProviderError(f"Gemini reassignment request failed: {exc}") from exc


def get_reassignment_provider() -> ReassignmentProvider:
    settings = get_settings()
    if settings.DEMO_MODE or settings.LLM_PROVIDER == "mock":
        return MockReassignmentProvider()
    if settings.LLM_PROVIDER == "gemini":
        return GeminiReassignmentProvider()
    raise ProviderError("Unsupported reassignment provider configuration.")

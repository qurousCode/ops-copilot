"""
Address LLM structuring providers for Ops Copilot: Gemini provider and Deterministic Mock provider.
Strictly returns StructuredAddress. Never invents coordinates.
"""
from __future__ import annotations

import json
import logging
import re

import httpx

from app.api.demo import MOCK_FAILURE_STATE
from app.schemas.order import StructuredAddress
from app.services.ai.protocols import AddressLLMProvider

logger = logging.getLogger(__name__)

ADDRESS_SYSTEM_PROMPT = """You are an address structuring engine for a delivery operations copilot.
Extract and normalize delivery address components from the provided raw text.
You MUST output ONLY a valid JSON object matching this exact schema:
{
  "house_number": string or null,
  "street": string or null,
  "locality": string or null,
  "city": string or null,
  "state": string or null,
  "postal_code": string or null
}

Rules:
- Output valid JSON only, without markdown fences or additional explanation.
- All fields must be strings or null.
- Do NOT output latitude, longitude, coordinates, or executable code.
- If a component is missing or cannot be determined, use null.
"""


class MockAddressLLMProvider(AddressLLMProvider):
    """
    Deterministic mock provider for address structuring.
    Does not call external LLM APIs.
    Controlled by configuration and demo failure toggle.
    """

    def structure_address(self, raw_text: str) -> StructuredAddress:
        # Check and consume demo failure toggle (one-shot)
        if MOCK_FAILURE_STATE.get("llm_failure", False):
            MOCK_FAILURE_STATE["llm_failure"] = False
            logger.info("Demo LLM failure injected and consumed.")
            raise RuntimeError("Injected demo failure: Address LLM structuring failed")

        raw_lower = raw_text.lower() if raw_text else ""

        if "malformed" in raw_lower:
            # Deterministic test trigger for malformed JSON / validation error
            raise ValueError("Malformed LLM response: Invalid JSON structure returned by provider")

        if "unknown" in raw_lower or "nonexistent" in raw_lower:
            return StructuredAddress(
                house_number=None,
                street="Unknown Forest Route",
                locality="Sector 99",
                city="Nonexistent City",
                state=None,
                postal_code=None,
            )

        if "ramakrishna" in raw_lower and "dhanbad" in raw_lower:
            return StructuredAddress(
                house_number="12",
                street="Ramakrishna Road",
                locality=None,
                city="Dhanbad",
                state="Jharkhand",
                postal_code=None,
            )

        # Unknown input must stay unresolved. Returning the standard demo fixture
        # here can attach unrelated coordinates to arbitrary OCR text.
        return StructuredAddress()


class GeminiAddressLLMProvider(AddressLLMProvider):
    """
    Real Google Gemini provider for address structuring using REST API / HTTPX.
    Uses strict schema output to avoid extraneous fields.
    """

    def __init__(self, api_key: str, model: str = "gemini-1.5-flash", timeout_seconds: float = 30.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    def structure_address(self, raw_text: str) -> StructuredAddress:
        if MOCK_FAILURE_STATE.get("llm_failure", False):
            MOCK_FAILURE_STATE["llm_failure"] = False
            logger.info("Demo LLM failure injected and consumed.")
            raise RuntimeError("Injected demo failure: Address LLM structuring failed")

        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": f"{ADDRESS_SYSTEM_PROMPT}\n\nRaw Address Text:\n{raw_text}"}
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except Exception as e:
            logger.error("Gemini API call failed: %s", e)
            raise RuntimeError(f"Gemini API request failed: {e}") from e

        try:
            candidates = data.get("candidates", [])
            if not candidates:
                raise ValueError("No response candidates returned by Gemini.")
            text_part = candidates[0]["content"]["parts"][0]["text"]
            # Clean markdown code block if present
            cleaned_text = re.sub(r"^```(?:json)?\s*", "", text_part.strip())
            cleaned_text = re.sub(r"\s*```$", "", cleaned_text)
            parsed_json = json.loads(cleaned_text)

            # Strict Pydantic validation (reject extra fields like lat/long)
            # StructuredAddress schema enforces house_number, street, locality, city, state, postal_code
            if not isinstance(parsed_json, dict) or set(parsed_json) != set(StructuredAddress.model_fields):
                raise ValueError("Gemini response did not contain the exact structured-address field set.")
            return StructuredAddress.model_validate(parsed_json)
        except Exception as e:
            logger.error("Failed to parse/validate Gemini response: %s", e)
            raise ValueError(f"AI validation error: {e}") from e

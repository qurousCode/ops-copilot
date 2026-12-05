"""
Provider protocols and dataclasses for OCR, Address LLM, and Geocoding.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.schemas.order import StructuredAddress


@dataclass(frozen=True)
class OCRResult:
    raw_text: str
    confidence: float
    provider: str
    metadata: dict | None = None


@dataclass(frozen=True)
class GeocodeResult:
    latitude: float
    longitude: float
    formatted_address: str | None = None
    provider: str = "mock"


@runtime_checkable
class OCRProvider(Protocol):
    """Protocol for OCR extraction."""

    def extract(self, image_path: str) -> OCRResult:
        """
        Extract text and confidence score from an image file.

        Raises:
            Exception on extraction failure.
        """
        ...


@runtime_checkable
class AddressLLMProvider(Protocol):
    """Protocol for address structuring using an LLM."""

    def structure_address(self, raw_text: str) -> StructuredAddress:
        """
        Parse raw text into a strictly validated StructuredAddress.

        Raises:
            Exception on LLM failure or validation failure.
        """
        ...


@runtime_checkable
class GeocoderProvider(Protocol):
    """Protocol for address geocoding."""

    def resolve(self, address: StructuredAddress) -> GeocodeResult | None:
        """
        Resolve a structured address into coordinates.
        Returns None if the address cannot be resolved.

        Raises:
            Exception on geocoder communication failure.
        """
        ...

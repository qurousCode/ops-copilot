"""
Geocoder providers for Ops Copilot: Real Nominatim provider and Deterministic Mock provider.
Strictly converts StructuredAddress to coordinates. Never guesses.
"""
from __future__ import annotations

import logging
import re

import httpx

from app.schemas.order import StructuredAddress
from app.services.ai.protocols import GeocodeResult, GeocoderProvider

logger = logging.getLogger(__name__)


class MockGeocoderProvider(GeocoderProvider):
    """
    Deterministic mock geocoder provider.
    Resolves addresses based on deterministic matching with seed/demo fixtures.
    Returns None if an address is unresolvable.
    """

    # Deterministic lookup table matching demo test fixtures
    FIXTURE_COORDINATES: dict[str, tuple[float, float]] = {
        "ramakrishna": (23.8000, 86.4400),
        "dhanbad": (23.8000, 86.4400),
        "first lane": (12.9650, 77.5800),
        "second street": (12.9700, 77.5900),
        "third avenue": (12.9850, 77.6300),
        "fourth boulevard": (12.9820, 77.6380),
        "fifth road": (12.9400, 77.6200),
        "market st": (12.9800, 77.6000),
    }

    def resolve(self, address: StructuredAddress) -> GeocodeResult | None:
        street = (address.street or "").lower()
        city = (address.city or "").lower()
        locality = (address.locality or "").lower()

        # Check explicit unresolvable/unknown keywords
        if "unknown" in street or "nonexistent" in city or "unresolved" in street:
            return None

        # Look for matches in deterministic table
        address_text = f"{street} {city} {locality}"
        for key, (lat, lng) in self.FIXTURE_COORDINATES.items():
            if re.search(rf"\b{re.escape(key)}\b", address_text):
                formatted = f"{address.house_number or ''} {address.street or ''}, {address.city or ''}".strip()
                return GeocodeResult(
                    latitude=lat,
                    longitude=lng,
                    formatted_address=formatted,
                    provider="mock_geocoder",
                )

        # Unknown demo addresses stay unresolved; never invent a plausible point.
        return None


class NominatimGeocoderProvider(GeocoderProvider):
    """
    Real geocoder provider using OpenStreetMap Nominatim API via HTTPX.
    Includes user-agent and timeout handling.
    """

    def __init__(
        self,
        user_agent: str = "OpsCopilot/0.1.0",
        timeout_seconds: float = 10.0,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.base_url = "https://nominatim.openstreetmap.org/search"

    def resolve(self, address: StructuredAddress) -> GeocodeResult | None:
        # Build query string from structured components
        components = [
            address.house_number,
            address.street,
            address.locality,
            address.city,
            address.state,
            address.postal_code,
        ]
        query = ", ".join([c for c in components if c])
        if not query:
            return None

        params = {
            "q": query,
            "format": "json",
            "limit": "1",
            "addressdetails": "1",
        }
        headers = {"User-Agent": self.user_agent}

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.get(self.base_url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()
        except Exception as e:
            logger.error("Nominatim geocoding error: %s", e)
            raise RuntimeError(f"Nominatim geocoding request failed: {e}") from e

        if not data:
            return None

        item = data[0]
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
            display_name = item.get("display_name")
            return GeocodeResult(
                latitude=lat,
                longitude=lon,
                formatted_address=display_name,
                provider="nominatim",
            )
        except (KeyError, ValueError) as e:
            logger.warning("Invalid coordinate values in Nominatim response: %s", e)
            return None

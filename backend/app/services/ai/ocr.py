"""
OCR providers for Ops Copilot: Real TrOCR provider and Deterministic Mock provider.
"""
from __future__ import annotations

import logging
import os
import math
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError

from PIL import Image, ImageOps

from app.api.demo import MOCK_FAILURE_STATE
from app.core.config import get_settings
from app.services.ai.protocols import OCRProvider, OCRResult

logger = logging.getLogger(__name__)


def _consume_failure_injection() -> bool:
    settings = get_settings()
    if settings.DEMO_MODE and settings.DEMO_FORCE_OCR_FAILURE:
        settings.DEMO_FORCE_OCR_FAILURE = False
        return True
    if MOCK_FAILURE_STATE.get("ocr_failure", False):
        MOCK_FAILURE_STATE["ocr_failure"] = False
        return True
    return False


class MockOCRProvider(OCRProvider):
    """
    Explicit deterministic mock OCR provider.
    Controlled by configuration and demo failure toggles.
    Never pretends to be real model inference.
    """

    def __init__(self, default_confidence: float = 0.94) -> None:
        self.default_confidence = default_confidence

    def extract(self, image_path: str) -> OCRResult:
        # Check and consume demo failure toggle (one-shot)
        if _consume_failure_injection():
            logger.info("Demo OCR failure injected and consumed.")
            raise RuntimeError("Injected demo failure: OCR extraction failed")

        filename = os.path.basename(image_path).lower()

        # Deterministic outcomes based on filename hints for rich testing
        if "low_conf" in filename or "lowconf" in filename or "blurry" in filename:
            return OCRResult(
                raw_text="12 Ram... Road, Dh...bad [unclear]",
                confidence=0.42,
                provider="mock_ocr",
                metadata={"mode": "demo_low_confidence", "image": filename},
            )
        elif "empty" in filename or "blank" in filename:
            return OCRResult(
                raw_text="",
                confidence=0.10,
                provider="mock_ocr",
                metadata={"mode": "demo_blank", "image": filename},
            )
        elif "unresolved" in filename or "unknown" in filename:
            return OCRResult(
                raw_text="Unknown Forest Route, Sector 99, Nonexistent City",
                confidence=0.88,
                provider="mock_ocr",
                metadata={"mode": "demo_unresolved_address", "image": filename},
            )
        else:
            return OCRResult(
                raw_text="12 Ramakrishna Road, Dhanbad, Jharkhand",
                confidence=self.default_confidence,
                provider="mock_ocr",
                metadata={"mode": "demo_deterministic", "image": filename},
            )


class TrOCROCRProvider(OCRProvider):
    """
    Real Hugging Face Transformers TrOCR provider (printed or handwritten model).
    Features:
    - Lazy loading of model and processor upon first call.
    - No model downloads during Docker build.
    - Heuristic confidence derived from average token probabilities.
    """

    def __init__(self, model_name: str = "microsoft/trocr-base-printed", timeout_seconds: float = 30.0) -> None:
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self._processor = None
        self._model = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trocr")
        self.model_load_seconds: float | None = None

    def _ensure_loaded(self) -> None:
        if self._model is not None and self._processor is not None:
            return

        try:
            import torch
            from transformers import TrOCRProcessor, VisionEncoderDecoderModel
        except ImportError as e:
            raise RuntimeError(
                f"TrOCRProvider requires 'torch' and 'transformers' libraries: {e}"
            ) from e

        logger.debug("TrOCR runtime is using torch %s.", torch.__version__)
        logger.info("Lazy-loading TrOCR model %s...", self.model_name)
        load_started = time.perf_counter()
        self._processor = TrOCRProcessor.from_pretrained(self.model_name)
        self._model = VisionEncoderDecoderModel.from_pretrained(self.model_name)
        self._model.eval()
        self.model_load_seconds = time.perf_counter() - load_started
        logger.info(
            "Loaded TrOCR model %s in %.2f seconds.",
            self.model_name,
            self.model_load_seconds,
        )

    def extract(self, image_path: str) -> OCRResult:
        if _consume_failure_injection():
            logger.info("Demo OCR failure injected and consumed.")
            raise RuntimeError("Injected demo failure: OCR extraction failed")

        future = self._executor.submit(self._extract_with_model, image_path)
        try:
            return future.result(timeout=self.timeout_seconds)
        except FutureTimeoutError as exc:
            future.cancel()
            raise TimeoutError(f"TrOCR exceeded the {self.timeout_seconds:g}-second OCR timeout.") from exc

    def _extract_with_model(self, image_path: str) -> OCRResult:

        self._ensure_loaded()
        import torch

        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Image not found at path: {image_path}")

        with Image.open(image_path) as source_image:
            original = source_image.convert("RGB")
            if "handwritten" in self.model_name.lower():
                image = self._prepare_handwritten_image(original)
                preprocessing = "autocontrast_ink_crop_rgb"
            else:
                # Preserve the existing printed-model input path.
                image = original
                preprocessing = "rgb_original"
        pixel_values = self._processor(image, return_tensors="pt").pixel_values

        with torch.no_grad():
            outputs = self._model.generate(
                pixel_values,
                max_new_tokens=64,
                return_dict_in_generate=True,
                output_scores=True,
            )

        generated_ids = outputs.sequences
        text = self._processor.batch_decode(generated_ids, skip_special_tokens=True)[0].strip()

        # Derive heuristic confidence from generated token scores
        # outputs.scores is a tuple of length (seq_len - 1), each tensor shaped (batch_size, vocab_size)
        if outputs.scores:
            token_probs = []
            for step_scores, token_id in zip(outputs.scores, generated_ids[0][1:]):
                probs = torch.softmax(step_scores[0], dim=-1)
                prob = probs[token_id].item()
                token_probs.append(prob)
            avg_confidence = float(sum(token_probs) / max(len(token_probs), 1))
            confidence = round(min(max(avg_confidence, 0.0), 1.0), 4)
        else:
            confidence = 0.5

        if not math.isfinite(confidence):
            raise RuntimeError("TrOCR returned an invalid confidence value.")

        return OCRResult(
            raw_text=text,
            confidence=confidence,
            provider="trocr",
            metadata={
                "model": self.model_name,
                "heuristic": "avg_token_softmax_prob",
                "preprocessing": preprocessing,
                "model_load_seconds": self.model_load_seconds,
            },
        )

    @staticmethod
    def _prepare_handwritten_image(image: Image.Image) -> Image.Image:
        """Normalize contrast and trim whitespace without editing ink strokes."""
        gray = ImageOps.autocontrast(image.convert("L"), cutoff=(0.5, 0.5))

        # Find a conservative dark-ink bound using the lower image-intensity
        # percentile. Capping the threshold avoids treating a light paper
        # background as writing on otherwise bright images.
        histogram = gray.histogram()
        target = max(1, int(gray.width * gray.height * 0.05))
        cumulative = 0
        percentile_5 = 0
        for intensity, count in enumerate(histogram):
            cumulative += count
            if cumulative >= target:
                percentile_5 = intensity
                break
        ink_threshold = min(150, percentile_5)
        ink_mask = gray.point(lambda intensity: 255 if intensity < ink_threshold else 0)
        bounds = ink_mask.getbbox()
        if bounds is None:
            return gray.convert("RGB")

        left, top, right, bottom = bounds
        ink_width = right - left
        ink_height = bottom - top
        margin_x = max(16, round(ink_width * 0.025))
        margin_y = max(14, round(ink_height * 0.15))
        crop_bounds = (
            max(0, left - margin_x),
            max(0, top - margin_y),
            min(gray.width, right + margin_x),
            min(gray.height, bottom + margin_y),
        )
        return gray.crop(crop_bounds).convert("RGB")

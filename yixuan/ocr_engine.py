from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, ImageStat

from .logging_setup import get_logger

logger = get_logger()

_ENGLISH_TOKEN = re.compile(r"[A-Za-z]")
_ENGLISH_CHAR = re.compile(r"[A-Za-z]")


class OcrError(Exception):
    """Base class for user-facing OCR failures."""


class NoTextError(OcrError):
    pass


class NoEnglishError(OcrError):
    def __init__(self, recognized_text: str) -> None:
        super().__init__("No English text found")
        self.recognized_text = recognized_text


class OcrEngineError(OcrError):
    pass


@dataclass(frozen=True)
class OcrResult:
    text: str
    lines: tuple[str, ...]
    confidence: float
    elapsed_seconds: float
    used_inverted: bool = False


def contains_english(text: str) -> bool:
    """Return True for real English words, without accepting OCR noise.

    A lone Latin letter in an otherwise Chinese capture is usually recognition
    noise. Single-letter selections are accepted only for the standalone
    English words ``I`` and ``A``.
    """
    words = re.findall(r"[A-Za-z]+", text)
    if any(len(word) >= 2 for word in words):
        return True
    letters = "".join(char for char in text if char.isalnum())
    return letters.upper() in {"A", "I"}


def _clean_line(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


class EnglishOCR:
    """Local English OCR powered by RapidOCR/PP-OCR (ONNX Runtime)."""

    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.RLock()

    def warm_up(self) -> None:
        with self._lock:
            self._ensure_engine()

    def _ensure_engine(self):
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr import RapidOCR

            self._engine = RapidOCR(
                params={
                    "Global.log_level": "error",
                    "Global.use_cls": False,
                    "Global.max_side_len": 2400,
                    "Global.min_side_len": 24,
                    "Global.text_score": 0.45,
                    # Keep the detector within a modest maximum side length.
                    # RapidOCR's default min-side scaling can over-enlarge wide
                    # selections and fragment a single text line into boxes that
                    # are returned out of reading order.
                    "Det.limit_type": "max",
                    "Det.limit_side_len": 1280,
                }
            )
            logger.info("OCR engine loaded")
            return self._engine
        except Exception as exc:
            logger.exception("Failed to initialise OCR engine")
            raise OcrEngineError("本地文字识别组件加载失败") from exc

    def recognize(self, image: Image.Image) -> OcrResult:
        started = time.perf_counter()
        if image.width < 3 or image.height < 3:
            raise NoTextError("选区太小")

        prepared = self._prepare_image(image)
        with self._lock:
            engine = self._ensure_engine()
            try:
                primary = self._run_engine(engine, prepared)
            except Exception as exc:
                logger.exception("OCR primary pass failed")
                raise OcrEngineError("本地文字识别失败") from exc

            primary_lines, primary_confidence = self._extract_lines(primary)
            primary_text = "\n".join(primary_lines)
            primary_english = len(_ENGLISH_CHAR.findall(primary_text))
            primary_weighted = primary_confidence * min(primary_english, 80)

            chosen_lines = primary_lines
            chosen_confidence = primary_confidence
            used_inverted = False

            brightness = float(ImageStat.Stat(ImageOps.grayscale(prepared)).mean[0])
            likely_dark_background = brightness < 148
            primary_is_weak = (
                primary_english < 4
                or primary_confidence < 0.76
                or not contains_english(primary_text)
            )
            if likely_dark_background and primary_is_weak:
                inverted = ImageOps.invert(prepared)
                try:
                    secondary = self._run_engine(engine, inverted)
                    secondary_lines, secondary_confidence = self._extract_lines(secondary)
                    secondary_text = "\n".join(secondary_lines)
                    secondary_english = len(_ENGLISH_CHAR.findall(secondary_text))
                    secondary_weighted = secondary_confidence * min(secondary_english, 80)
                    # Prefer the inverted pass only if it yields a meaningfully
                    # stronger English result, not merely extra noise.
                    if secondary_weighted > primary_weighted * 1.05 and secondary_english >= 2:
                        chosen_lines = secondary_lines
                        chosen_confidence = secondary_confidence
                        used_inverted = True
                except Exception:
                    logger.exception("OCR dark-background fallback failed")

        text = "\n".join(chosen_lines).strip()
        elapsed = time.perf_counter() - started
        if not text or not any(char.isalnum() for char in text):
            raise NoTextError("没有识别到文字")
        if not contains_english(text):
            raise NoEnglishError(text)

        logger.info(
            "OCR complete chars=%d lines=%d confidence=%.3f elapsed=%.2fs inverted=%s",
            len(text),
            len(chosen_lines),
            chosen_confidence,
            elapsed,
            used_inverted,
        )
        return OcrResult(
            text=text,
            lines=tuple(chosen_lines),
            confidence=chosen_confidence,
            elapsed_seconds=elapsed,
            used_inverted=used_inverted,
        )

    @staticmethod
    def _prepare_image(image: Image.Image) -> Image.Image:
        prepared = image.convert("RGB")
        width, height = prepared.size
        scale = 1.0
        # Small/tight crops are upscaled before detection; ordinary desktop
        # selections keep their original pixels for speed.
        if width < 850 or height < 150:
            scale = 1.8
            if width < 420 or height < 72:
                scale = 2.2
        max_width = 2350
        max_height = 2350
        scale = min(scale, max_width / max(1, width), max_height / max(1, height))
        if scale > 1.12:
            prepared = prepared.resize(
                (max(1, int(width * scale)), max(1, int(height * scale))),
                Image.Resampling.LANCZOS,
            )
        return prepared

    @staticmethod
    def _run_engine(engine, image: Image.Image):
        rgb = np.asarray(image, dtype=np.uint8)
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        return engine(bgr, text_score=0.45)

    @staticmethod
    def _extract_lines(result) -> tuple[list[str], float]:
        if result is None:
            return [], 0.0
        raw_texts = getattr(result, "txts", None) or ()
        raw_scores = getattr(result, "scores", None) or ()
        lines: list[str] = []
        weighted_sum = 0.0
        weight_total = 0
        for index, raw in enumerate(raw_texts):
            text = _clean_line(str(raw))
            try:
                score = float(raw_scores[index])
            except (IndexError, TypeError, ValueError):
                score = 0.0
            if not text or score < 0.45:
                continue
            if not any(char.isalnum() for char in text):
                continue
            lines.append(text)
            weight = max(1, len(text))
            weighted_sum += score * weight
            weight_total += weight
        confidence = weighted_sum / weight_total if weight_total else 0.0
        return lines, confidence

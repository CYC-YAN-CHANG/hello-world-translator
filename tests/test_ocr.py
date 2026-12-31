from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from yixuan.ocr_engine import (
    EnglishOCR,
    NoEnglishError,
    NoTextError,
    OcrEngineError,
    OcrResult,
    _clean_line,
    contains_english,
)


def output(*items: tuple[str, float]):
    return SimpleNamespace(
        txts=tuple(text for text, _score in items),
        scores=tuple(score for _text, score in items),
    )


class OcrHelpersTests(unittest.TestCase):
    def test_english_detection_rejects_noise_but_keeps_real_words(self) -> None:
        self.assertTrue(contains_english("Hello"))
        self.assertTrue(contains_english("A test"))
        self.assertTrue(contains_english("I"))
        self.assertTrue(contains_english("A."))
        self.assertFalse(contains_english(""))
        self.assertFalse(contains_english("12345"))
        self.assertFalse(contains_english("只有中文"))
        self.assertFalse(contains_english("中文 A 文"))
        self.assertFalse(contains_english("x"))

    def test_clean_line_removes_invisible_and_control_characters(self) -> None:
        raw = "  Hello\u00a0\x00world\u200b\t !  "
        self.assertEqual(_clean_line(raw), "Hello world !")

    def test_extract_lines_filters_low_scores_empty_and_punctuation(self) -> None:
        result = output(
            ("  Hello   world  ", 0.90),
            ("...", 0.99),
            ("low score", 0.44),
            ("中文", 0.80),
            ("fine", 0.70),
        )
        lines, confidence = EnglishOCR._extract_lines(result)
        self.assertEqual(lines, ["Hello world", "中文", "fine"])
        expected = (0.90 * 11 + 0.80 * 2 + 0.70 * 4) / 17
        self.assertAlmostEqual(confidence, expected)

    def test_extract_lines_handles_missing_or_mismatched_scores(self) -> None:
        self.assertEqual(EnglishOCR._extract_lines(None), ([], 0.0))
        malformed = SimpleNamespace(txts=("hello", "world"), scores=(0.8,))
        lines, confidence = EnglishOCR._extract_lines(malformed)
        self.assertEqual(lines, ["hello"])
        self.assertAlmostEqual(confidence, 0.8)

    def test_large_image_is_not_downscaled_to_tiny_text(self) -> None:
        prepared = EnglishOCR._prepare_image(Image.new("RGB", (1920, 1080), "white"))
        self.assertEqual(prepared.size, (1920, 1080))

    def test_tight_crop_is_upscaled_for_recognition(self) -> None:
        prepared = EnglishOCR._prepare_image(Image.new("RGBA", (200, 50), "white"))
        self.assertEqual(prepared.mode, "RGB")
        self.assertEqual(prepared.size, (440, 110))

    def test_extreme_dimensions_respect_upscale_safety_limit(self) -> None:
        prepared = EnglishOCR._prepare_image(Image.new("RGB", (4000, 100), "white"))
        self.assertEqual(prepared.size, (4000, 100))


class OcrRecognitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ocr = EnglishOCR()

    def test_tiny_image_is_rejected_before_engine_load(self) -> None:
        with patch.object(self.ocr, "_ensure_engine") as ensure:
            with self.assertRaises(NoTextError):
                self.ocr.recognize(Image.new("RGB", (2, 20), "white"))
        ensure.assert_not_called()

    def test_light_background_result_is_returned_without_inversion(self) -> None:
        calls: list[tuple[int, int]] = []

        def engine(array, text_score):
            calls.append(array.shape[:2])
            return output(("Hello world", 0.94), ("Second line", 0.90))

        self.ocr._engine = engine
        result = self.ocr.recognize(Image.new("RGB", (500, 200), "white"))
        self.assertEqual(result.text, "Hello world\nSecond line")
        self.assertEqual(result.lines, ("Hello world", "Second line"))
        self.assertFalse(result.used_inverted)
        self.assertGreater(result.confidence, 0.9)
        self.assertEqual(len(calls), 1)

    def test_dark_background_weak_primary_uses_inverted_fallback(self) -> None:
        calls: list[int] = []

        def engine(array, text_score):
            mean = float(array.mean())
            calls.append(int(mean))
            if mean < 128:
                return output(("Hi", 0.80))
            return output(("Hello world", 0.97), ("Dark mode works", 0.95))

        self.ocr._engine = engine
        result = self.ocr.recognize(Image.new("RGB", (500, 200), "black"))
        self.assertTrue(result.used_inverted)
        self.assertEqual(result.text, "Hello world\nDark mode works")
        self.assertEqual(len(calls), 2)

    def test_dark_background_strong_primary_does_not_run_fallback(self) -> None:
        calls: list[int] = []

        def engine(array, text_score):
            calls.append(1)
            return output(("Hello from dark mode", 0.98), ("Second clean line", 0.97))

        self.ocr._engine = engine
        result = self.ocr.recognize(Image.new("RGB", (500, 200), "black"))
        self.assertFalse(result.used_inverted)
        self.assertEqual(len(calls), 1)

    def test_dark_fallback_failure_keeps_valid_primary(self) -> None:
        calls: list[int] = []

        def engine(array, text_score):
            mean = float(array.mean())
            calls.append(int(mean))
            if mean < 128:
                return output(("Hi", 0.90))
            raise RuntimeError("inverted failed")

        self.ocr._engine = engine
        result = self.ocr.recognize(Image.new("RGB", (500, 200), "black"))
        self.assertEqual(result.text, "Hi")
        self.assertFalse(result.used_inverted)
        self.assertEqual(len(calls), 2)

    def test_primary_engine_exception_is_wrapped(self) -> None:
        def engine(array, text_score):
            raise RuntimeError("onnx crashed")

        self.ocr._engine = engine
        with self.assertRaises(OcrEngineError):
            self.ocr.recognize(Image.new("RGB", (500, 200), "white"))

    def test_empty_result_is_reported_as_no_text(self) -> None:
        self.ocr._engine = lambda array, text_score: None
        with self.assertRaises(NoTextError):
            self.ocr.recognize(Image.new("RGB", (500, 200), "white"))

    def test_punctuation_only_result_is_reported_as_no_text(self) -> None:
        self.ocr._engine = lambda array, text_score: output(("... ---", 0.99))
        with self.assertRaises(NoTextError):
            self.ocr.recognize(Image.new("RGB", (500, 200), "white"))

    def test_chinese_only_result_is_reported_as_no_english(self) -> None:
        self.ocr._engine = lambda array, text_score: output(("这是中文", 0.99))
        with self.assertRaises(NoEnglishError) as caught:
            self.ocr.recognize(Image.new("RGB", (500, 200), "white"))
        self.assertEqual(caught.exception.recognized_text, "这是中文")

    def test_single_letter_noise_with_chinese_is_rejected(self) -> None:
        self.ocr._engine = lambda array, text_score: output(("中文 A 内容", 0.99))
        with self.assertRaises(NoEnglishError):
            self.ocr.recognize(Image.new("RGB", (500, 200), "white"))

    def test_standalone_one_letter_english_word_is_accepted(self) -> None:
        self.ocr._engine = lambda array, text_score: output(("I", 0.98))
        result = self.ocr.recognize(Image.new("RGB", (500, 200), "white"))
        self.assertEqual(result.text, "I")

    def test_real_rapidocr_reads_clean_light_text_in_order(self) -> None:
        image = Image.new("RGB", (900, 210), (248, 248, 245))
        from PIL import ImageDraw, ImageFont

        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 42)
        draw.text(
            (35, 38),
            "Artificial intelligence is changing how we work.",
            font=font,
            fill=(25, 31, 40),
        )
        draw.text(
            (35, 105),
            "Privacy and security should always come first.",
            font=font,
            fill=(25, 31, 40),
        )
        result = EnglishOCR().recognize(image)
        self.assertIn("Artificial intelligence is changing how we work", result.text)
        self.assertIn("Privacy and security should always come first", result.text)
        self.assertLess(
            result.text.index("Artificial intelligence"),
            result.text.index("Privacy and security"),
        )


if __name__ == "__main__":
    unittest.main()

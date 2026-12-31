from __future__ import annotations

import json
import unittest
from unittest.mock import Mock

from yixuan.translator import (
    TranslationError,
    Translator,
    _group_sentences,
    _split_by_words,
)


class FakeResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        text: str = "",
        json_data=None,
        headers: dict[str, str] | None = None,
        url: str = "https://example.test/",
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data
        if not text and json_data is not None:
            text = json.dumps(json_data, ensure_ascii=False)
        self.text = text
        self.headers = headers or {}
        self.url = url

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        if self._json_data is None:
            return json.loads(self.text)
        return self._json_data


class FakeSession:
    def __init__(self, *, get_responses=None, post_responses=None) -> None:
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.calls: list[tuple[str, str, dict]] = []

    def get(self, url: str, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.get_responses.pop(0)

    def post(self, url: str, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.post_responses.pop(0)


class TranslatorBehaviourTests(unittest.TestCase):
    def setUp(self) -> None:
        self.translator = Translator()

    def test_auto_uses_bing_first_and_caches_result(self) -> None:
        self.translator._translate_bing = Mock(return_value="你好，世界")
        self.translator._translate_mymemory = Mock(return_value="备用")
        self.translator._translate_google = Mock(return_value="备用")

        first = self.translator.translate("  Hello,   world!  ")
        second = self.translator.translate("Hello, world!")

        self.assertEqual(first.text, "你好，世界")
        self.assertEqual(first.provider_key, "bing")
        self.assertEqual(first.provider_name, "微软 Bing")
        self.assertEqual(second, first)
        self.translator._translate_bing.assert_called_once_with("Hello, world!")
        self.translator._translate_mymemory.assert_not_called()

    def test_auto_falls_back_when_provider_echoes_english(self) -> None:
        self.translator._translate_bing = Mock(return_value="Hello world")
        self.translator._translate_mymemory = Mock(return_value="你好，世界")
        self.translator._translate_google = Mock(return_value="谷歌结果")

        result = self.translator.translate("Hello world")

        self.assertEqual(result.provider_key, "mymemory")
        self.assertEqual(result.text, "你好，世界")
        self.translator._translate_google.assert_not_called()

    def test_one_letter_english_is_validated_and_translated(self) -> None:
        self.translator._translate_bing = Mock(return_value="I")
        self.translator._translate_mymemory = Mock(return_value="我")
        self.translator._translate_google = Mock(return_value="我")

        result = self.translator.translate("I")

        self.assertEqual(result.text, "我")
        self.assertEqual(result.provider_key, "mymemory")

    def test_explicit_provider_does_not_fall_back(self) -> None:
        self.translator._translate_bing = Mock(return_value="你好")
        self.translator._translate_mymemory = Mock(side_effect=RuntimeError("offline"))
        self.translator._translate_google = Mock(return_value="谷歌")

        with self.assertRaises(TranslationError) as caught:
            self.translator.translate("Hello", "mymemory")
        self.assertEqual(len(caught.exception.attempts), 1)
        self.assertIn("MyMemory", caught.exception.attempts[0])
        self.translator._translate_bing.assert_not_called()
        self.translator._translate_google.assert_not_called()

    def test_all_auto_providers_failing_reports_all_attempts(self) -> None:
        self.translator._translate_bing = Mock(side_effect=RuntimeError("b down"))
        self.translator._translate_mymemory = Mock(side_effect=RuntimeError("m down"))
        self.translator._translate_google = Mock(side_effect=RuntimeError("g down"))

        with self.assertRaises(TranslationError) as caught:
            self.translator.translate("Hello")
        self.assertEqual(len(caught.exception.attempts), 3)

    def test_blank_input_is_rejected_without_network(self) -> None:
        self.translator._translate_bing = Mock()
        with self.assertRaises(TranslationError):
            self.translator.translate(" \n\t ")
        self.translator._translate_bing.assert_not_called()

    def test_empty_or_punctuation_only_output_is_rejected(self) -> None:
        self.translator._translate_bing = Mock(return_value=" ... ")
        self.translator._translate_mymemory = Mock(return_value="")
        self.translator._translate_google = Mock(return_value="   ")
        with self.assertRaises(TranslationError):
            self.translator.translate("Hello", "auto")

    def test_long_text_is_chunked_below_provider_limit(self) -> None:
        calls: list[str] = []

        def fake_one(piece: str) -> str:
            self.assertLessEqual(len(piece), 40)
            calls.append(piece)
            return piece

        text = (
            "one two three four five six seven eight nine ten eleven twelve thirteen fourteen\n"
            "short second paragraph"
        )
        output = Translator._translate_long(text, fake_one, 40)
        self.assertEqual(output, text)
        self.assertGreater(len(calls), 2)
        self.assertTrue(all(len(piece) <= 40 for piece in calls))

    def test_sentence_grouping_respects_limit(self) -> None:
        text = "First sentence. Second sentence. Third sentence is much longer."
        groups = _group_sentences(text, 38)
        self.assertTrue(groups)
        self.assertTrue(all(len(group) <= 38 for group in groups))
        self.assertEqual(" ".join(groups), text)

    def test_overlong_word_is_split(self) -> None:
        pieces = _split_by_words("a " + "x" * 25 + " b", 10)
        self.assertTrue(all(len(piece) <= 10 for piece in pieces))
        self.assertEqual("".join(pieces), "axxxxxxxxxxxxxxxxxxxxxxxxxb")


class TranslatorProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.translator = Translator()

    def test_bing_page_token_and_response_parsing(self) -> None:
        page = FakeResponse(
            url="https://www.bing.com/translator",
            text='params_AbusePreventionHelper = [12345,"tok_abc",3600000]; IG:"IG_XYZ";',
        )
        translated = FakeResponse(
            json_data=[
                {
                    "translations": [
                        {"text": "你好", "to": "zh-Hans"},
                    ]
                }
            ]
        )
        session = FakeSession(get_responses=[page], post_responses=[translated])
        self.translator._get_session = Mock(return_value=session)

        self.assertEqual(self.translator._bing_once("Hello"), "你好")
        self.assertEqual(self.translator.bing_attempts, 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual((method, url), ("GET", "https://www.bing.com/translator"))
        method, url, kwargs = session.calls[1]
        self.assertEqual(method, "POST")
        self.assertIn("/ttranslatev3?", url)
        payload = kwargs["data"]
        self.assertEqual(payload["fromLang"], "en")
        self.assertEqual(payload["to"], "zh-Hans")
        self.assertEqual(payload["text"], "Hello")
        self.assertEqual(payload["token"], "tok_abc")
        self.assertEqual(payload["key"], "12345")
        self.assertIn("IG=IG_XYZ", url)

    def test_bing_redirect_is_followed_once_with_same_payload(self) -> None:
        page = FakeResponse(
            url="https://cn.bing.com/translator",
            text='params_AbusePreventionHelper = [9,"token",1000]; IG:"IG2";',
        )
        redirect = FakeResponse(
            status_code=302,
            headers={"Location": "/ttranslatev3?isVertical=1&IG=IG2"},
        )
        ok = FakeResponse(json_data=[{"translations": [{"text": "重定向结果"}]}])
        session = FakeSession(
            get_responses=[page], post_responses=[redirect, ok]
        )
        self.translator._get_session = Mock(return_value=session)

        self.assertEqual(self.translator._bing_once("Hello"), "重定向结果")
        self.assertTrue(
            session.calls[1][1].startswith(
                "https://cn.bing.com/ttranslatev3?isVertical=1&IG=IG2&IID=translator."
            )
        )
        self.assertEqual(session.calls[2][1], "https://cn.bing.com/ttranslatev3?isVertical=1&IG=IG2")
        self.assertEqual(session.calls[2][2]["data"], session.calls[1][2]["data"])

    def test_bing_missing_token_raises_clear_error(self) -> None:
        page = FakeResponse(text="<html>challenge</html>")
        session = FakeSession(get_responses=[page])
        self.translator._get_session = Mock(return_value=session)
        with self.assertRaisesRegex(TranslationError, "校验信息缺失"):
            self.translator._bing_once("Hello")

    def test_mymemory_unescapes_html_and_rejects_warnings(self) -> None:
        good = FakeResponse(
            json_data={
                "responseStatus": 200,
                "responseData": {"translatedText": "汤姆 &amp; 杰瑞"},
            }
        )
        session = FakeSession(get_responses=[good])
        self.translator._get_session = Mock(return_value=session)
        self.assertEqual(self.translator._mymemory_once("Tom & Jerry"), "汤姆 & 杰瑞")

        warning = FakeResponse(
            json_data={
                "responseStatus": 200,
                "responseData": {"translatedText": "MYMEMORY WARNING: QUERY LENGTH LIMIT"},
            }
        )
        session = FakeSession(get_responses=[warning])
        self.translator._get_session = Mock(return_value=session)
        with self.assertRaisesRegex(TranslationError, "限制"):
            self.translator._mymemory_once("long text")

    def test_google_combines_response_segments(self) -> None:
        response = FakeResponse(
            json_data=[[["你好，", "Hello, ", None], ["世界", "world", None]], None, "en"]
        )
        session = FakeSession(get_responses=[response])
        self.translator._get_session = Mock(return_value=session)
        self.assertEqual(self.translator._google_once("Hello, world"), "你好，世界")
        call = session.calls[0][2]
        self.assertEqual(call["params"]["sl"], "en")
        self.assertEqual(call["params"]["tl"], "zh-CN")


if __name__ == "__main__":
    unittest.main()

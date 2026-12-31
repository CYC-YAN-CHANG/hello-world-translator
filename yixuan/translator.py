from __future__ import annotations

import html
import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlparse

import requests

from .logging_setup import get_logger

logger = get_logger()

PROVIDER_LABELS = {
    "auto": "自动选择",
    "bing": "微软 Bing",
    "mymemory": "MyMemory",
    "google": "Google 翻译",
}

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
_ENGLISH_WORD = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class TranslationResult:
    text: str
    provider_key: str
    provider_name: str


class TranslationError(RuntimeError):
    def __init__(self, message: str, attempts: list[str] | None = None) -> None:
        super().__init__(message)
        self.attempts = attempts or []


class Translator:
    """English -> Simplified Chinese with provider fallback and small LRU cache."""

    def __init__(self) -> None:
        # requests.Session is kept per worker thread: a superseded job may still
        # be waiting on the network while a new selection starts a fresh one.
        self._local = threading.local()
        self._cache: OrderedDict[tuple[str, str], TranslationResult] = OrderedDict()
        self._cache_lock = threading.RLock()
        self._cache_limit = 64
        self.bing_attempts = 0

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": _USER_AGENT,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
                }
            )
            self._local.session = session
        return session

    def translate(self, text: str, provider: str = "auto") -> TranslationResult:
        clean = self._normalise_input(text)
        if not clean:
            raise TranslationError("没有可供翻译的文本")
        provider = provider if provider in PROVIDER_LABELS else "auto"
        order = (
            ["bing", "mymemory", "google"]
            if provider == "auto"
            else [provider]
        )

        errors: list[str] = []
        for key in order:
            cached = self._cache_get(key, clean)
            if cached is not None:
                logger.info(
                    "Translation complete provider=%s source_chars=%d target_chars=%d cached=True",
                    key,
                    len(clean),
                    len(cached.text),
                )
                return cached
            try:
                if key == "bing":
                    translated = self._translate_bing(clean)
                elif key == "mymemory":
                    translated = self._translate_mymemory(clean)
                else:
                    translated = self._translate_google(clean)
                translated = self._normalise_output(translated)
                if not translated or not any(char.isalnum() for char in translated):
                    raise TranslationError(f"{PROVIDER_LABELS[key]} 返回了空结果或无效结果")
                if (
                    _ENGLISH_WORD.search(clean)
                    and translated.casefold() == clean.casefold()
                ):
                    raise TranslationError("服务没有将英文转换为中文")
                result = TranslationResult(
                    text=translated,
                    provider_key=key,
                    provider_name=PROVIDER_LABELS[key],
                )
                self._cache_put(key, clean, result)
                logger.info(
                    "Translation complete provider=%s source_chars=%d target_chars=%d",
                    key,
                    len(clean),
                    len(translated),
                )
                return result
            except Exception as exc:
                message = str(exc) or exc.__class__.__name__
                errors.append(f"{PROVIDER_LABELS[key]}: {message}")
                logger.warning(
                    "Translation provider failed provider=%s error=%s", key, message
                )

        raise TranslationError("翻译服务暂时不可用，请检查网络后重试", errors)

    def _translate_bing(self, text: str) -> str:
        return self._translate_long(text, self._bing_once, 1500)

    def _translate_mymemory(self, text: str) -> str:
        return self._translate_long(text, self._mymemory_once, 420)

    def _translate_google(self, text: str) -> str:
        return self._translate_long(text, self._google_once, 4000)

    def _bing_once(self, text: str) -> str:
        self.bing_attempts += 1
        page = self._get_session().get(
            "https://www.bing.com/translator",
            timeout=(4.5, 9.0),
            headers={"Referer": "https://www.bing.com/"},
        )
        page.raise_for_status()
        body = page.text
        helper_match = re.search(
            r"params_AbusePreventionHelper\s*=\s*\[\s*(\d+)\s*,\s*\"([^\"]+)\"\s*,\s*(\d+)\s*\]",
            body,
        )
        ig_match = re.search(r"IG\s*:\s*\"([^\"]+)\"", body)
        if not helper_match or not ig_match:
            raise TranslationError("微软翻译页面校验信息缺失")

        key = helper_match.group(1)
        token = helper_match.group(2)
        ig = ig_match.group(1)
        parsed = urlparse(page.url)
        endpoint_host = parsed.netloc or "www.bing.com"
        iid = "translator." + secrets.token_hex(5)
        endpoint = (
            f"https://{endpoint_host}/ttranslatev3"
            f"?isVertical=1&IG={ig}&IID={iid}"
        )
        payload = {
            "fromLang": "en",
            "to": "zh-Hans",
            "text": text,
            "token": token,
            "key": key,
            "tryFetchingGenderDebloating": "1",
        }
        headers = {
            "Referer": page.url,
            "Origin": f"https://{endpoint_host}",
        }
        response = self._get_session().post(
            endpoint,
            data=payload,
            headers=headers,
            timeout=(4.5, 10.0),
            allow_redirects=False,
        )
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            if not location:
                raise TranslationError("微软翻译重定向地址缺失")
            redirect_url = urljoin(endpoint, location)
            response = self._get_session().post(
                redirect_url,
                data=payload,
                headers=headers,
                timeout=(4.5, 10.0),
                allow_redirects=False,
            )
        response.raise_for_status()
        if not response.text.strip():
            raise TranslationError("微软翻译返回空响应")
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise TranslationError("微软翻译返回格式异常") from exc
        if not isinstance(data, list) or not data:
            raise TranslationError("微软翻译没有返回译文")
        pieces: list[str] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            translations = item.get("translations") or []
            if translations and isinstance(translations[0], dict):
                piece = str(translations[0].get("text") or "")
                if piece:
                    pieces.append(piece)
        if not pieces:
            raise TranslationError("微软翻译没有返回译文")
        if len(pieces) == 1:
            return pieces[0]
        return "".join(pieces) if _contains_cjk(pieces[0]) else " ".join(pieces)

    def _mymemory_once(self, text: str) -> str:
        response = self._get_session().get(
            "https://api.mymemory.translated.net/get",
            params={"q": text, "langpair": "en|zh-CN"},
            timeout=(4.0, 8.0),
        )
        response.raise_for_status()
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise TranslationError("MyMemory 返回格式异常") from exc
        status = data.get("responseStatus")
        translated = str((data.get("responseData") or {}).get("translatedText") or "")
        translated = html.unescape(translated).strip()
        if str(status) != "200" or not translated:
            detail = str(data.get("responseDetails") or "MyMemory 没有返回译文")
            raise TranslationError(detail)
        lowered = translated.lower()
        if "mymemory warning" in lowered or "query length limit" in lowered:
            raise TranslationError("MyMemory 免费额度或长度限制已触发")
        return translated

    def _google_once(self, text: str) -> str:
        response = self._get_session().get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text},
            timeout=(3.5, 6.0),
        )
        response.raise_for_status()
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise TranslationError("Google 翻译返回格式异常") from exc
        if not isinstance(data, list) or not data or not isinstance(data[0], list):
            raise TranslationError("Google 翻译没有返回译文")
        pieces = []
        for segment in data[0]:
            if isinstance(segment, list) and segment and isinstance(segment[0], str):
                pieces.append(segment[0])
        if not pieces:
            raise TranslationError("Google 翻译没有返回译文")
        return "".join(pieces)

    @staticmethod
    def _translate_long(
        text: str,
        translate_one: Callable[[str], str],
        limit: int,
    ) -> str:
        if len(text) <= limit:
            return translate_one(text)
        paragraph_results: list[str] = []
        for paragraph in text.splitlines():
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            if len(paragraph) <= limit:
                paragraph_results.append(translate_one(paragraph))
                continue
            sentence_groups = _group_sentences(paragraph, limit)
            translated_parts = [translate_one(group) for group in sentence_groups]
            paragraph_results.append(" ".join(part.strip() for part in translated_parts))
        return "\n".join(paragraph_results)

    @staticmethod
    def _normalise_input(text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        lines = [line.strip() for line in text.splitlines()]
        return "\n".join(lines).strip()

    @staticmethod
    def _normalise_output(text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return "\n".join(line.strip() for line in text.splitlines()).strip()

    def _cache_get(self, provider: str, text: str) -> TranslationResult | None:
        key = (provider, text)
        with self._cache_lock:
            result = self._cache.get(key)
            if result is not None:
                self._cache.move_to_end(key)
            return result

    def _cache_put(self, provider: str, text: str, result: TranslationResult) -> None:
        key = (provider, text)
        with self._cache_lock:
            self._cache[key] = result
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_limit:
                self._cache.popitem(last=False)


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def _group_sentences(paragraph: str, limit: int) -> list[str]:
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[.!?。！？])\s+", paragraph)
        if part.strip()
    ]
    groups: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > limit:
            if current:
                groups.append(current)
                current = ""
            groups.extend(_split_by_words(sentence, limit))
            continue
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate) > limit:
            groups.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        groups.append(current)
    return groups or [paragraph[:limit]]


def _split_by_words(text: str, limit: int) -> list[str]:
    words = text.split()
    pieces: list[str] = []
    current = ""
    for word in words:
        if len(word) > limit:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(word[i : i + limit] for i in range(0, len(word), limit))
            continue
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > limit:
            pieces.append(current)
            current = word
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces

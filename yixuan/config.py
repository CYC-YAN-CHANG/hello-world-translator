from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import __app_id__


def _base_appdata() -> Path:
    raw = os.environ.get("APPDATA")
    return Path(raw) if raw else Path.home() / "AppData" / "Roaming"


def _base_localappdata() -> Path:
    raw = os.environ.get("LOCALAPPDATA")
    return Path(raw) if raw else Path.home() / "AppData" / "Local"


APP_DATA_DIR = _base_appdata() / __app_id__
LOCAL_DATA_DIR = _base_localappdata() / __app_id__
LOG_DIR = LOCAL_DATA_DIR / "logs"
CONFIG_PATH = APP_DATA_DIR / "config.json"

TRIGGER_CHOICES = {"xbutton1", "xbutton2", "both"}
PROVIDER_CHOICES = {"auto", "bing", "mymemory", "google"}

def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return default


DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "enabled": True,
    "trigger": "xbutton2",
    "provider": "auto",
    "autostart": False,
    "welcome_shown": False,
}


class ConfigStore:
    """Small, atomic JSON configuration store with defensive validation."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else CONFIG_PATH
        self._lock = threading.RLock()
        self._data: dict[str, Any] = dict(DEFAULT_CONFIG)

    def load(self) -> dict[str, Any]:
        with self._lock:
            loaded: dict[str, Any] = {}
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        loaded = raw
                except (OSError, UnicodeError, json.JSONDecodeError):
                    self._backup_broken_file()
            self._data = self._normalise({**DEFAULT_CONFIG, **loaded})
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._data, ensure_ascii=False, indent=2) + "\n"
            fd, temp_name = tempfile.mkstemp(
                prefix="config-", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, self.path)
            finally:
                try:
                    if os.path.exists(temp_name):
                        os.unlink(temp_name)
                except OSError:
                    pass

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def update(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            merged = {**self._data, **changes}
            self._data = self._normalise(merged)
            self.save()
            return dict(self._data)

    @property
    def data(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def _backup_broken_file(self) -> None:
        try:
            if self.path.exists():
                backup = self.path.with_suffix(".broken.json")
                os.replace(self.path, backup)
        except OSError:
            pass

    @staticmethod
    def _normalise(values: dict[str, Any]) -> dict[str, Any]:
        result = dict(DEFAULT_CONFIG)
        result["version"] = 1
        result["enabled"] = _coerce_bool(values.get("enabled"), True)
        result["autostart"] = _coerce_bool(values.get("autostart"), False)
        result["welcome_shown"] = _coerce_bool(
            values.get("welcome_shown"), False
        )

        trigger = str(values.get("trigger", "xbutton2")).lower()
        result["trigger"] = trigger if trigger in TRIGGER_CHOICES else "xbutton2"

        provider = str(values.get("provider", "auto")).lower()
        result["provider"] = provider if provider in PROVIDER_CHOICES else "auto"
        return result

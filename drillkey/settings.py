import json
from pathlib import Path
from typing import Any


SETTINGS_PATH = Path(__file__).resolve().parent.parent / "drillkey_settings.json"


def load_settings() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "scarlet_executable": "",
        "timeout_seconds": 15.0,
        "batch_size": 5000,
    }
    if not SETTINGS_PATH.exists():
        return defaults
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return defaults
        executable = data.get("scarlet_executable")
        if isinstance(executable, str):
            defaults["scarlet_executable"] = executable
        timeout = data.get("timeout_seconds")
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool):
            timeout = float(timeout)
            if 1 <= timeout <= 300:
                defaults["timeout_seconds"] = timeout
        batch_size = data.get("batch_size")
        if isinstance(batch_size, int) and not isinstance(batch_size, bool):
            if 100 <= batch_size <= 10000:
                defaults["batch_size"] = batch_size
    except (OSError, json.JSONDecodeError):
        return defaults
    return defaults


def save_settings(settings: dict[str, Any]) -> bool:
    payload = {
        "scarlet_executable": str(settings.get("scarlet_executable", "")),
        "timeout_seconds": float(settings.get("timeout_seconds", 15.0)),
        "batch_size": int(settings.get("batch_size", 5000)),
    }
    try:
        SETTINGS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def reset_settings() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "scarlet_executable": "",
        "timeout_seconds": 15.0,
        "batch_size": 5000,
    }
    if SETTINGS_PATH.exists():
        try:
            SETTINGS_PATH.unlink()
        except OSError:
            return defaults
    return defaults

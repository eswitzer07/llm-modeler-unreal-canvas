"""API keys for LLM Modeler, protected by the operating system.

Anthropic and OpenAI keys are read from ``ANTHROPIC_API_KEY`` and ``OPENAI_API_KEY`` when those are set.
Otherwise they are read from DPAPI on Windows, the login Keychain on macOS, or the Secret Service
(``secret-tool``) on Linux. Keys are never written into a job folder by this module. Stdlib only.

The command line reads a key from stdin, not from argv::

    python scripts/llm_modeler_secrets.py set anthropic
    python scripts/llm_modeler_secrets.py set openai
    python scripts/llm_modeler_secrets.py clear anthropic
    python scripts/llm_modeler_secrets.py status
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

SERVICE = "llm-modeler-unreal-canvas"
ACCOUNT = "api-keys"
NAMES = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}


def state_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        path = base / "LLMModeler" / "UnrealCanvas"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "LLMModeler" / "UnrealCanvas"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        path = base / "llm-modeler-unreal-canvas"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    entropy_bytes = SERVICE.encode()
    entropy_buffer = ctypes.create_string_buffer(entropy_bytes, len(entropy_bytes))
    entropy = Blob(len(entropy_bytes), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_char)))
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(source), None, ctypes.byref(entropy), None, None, flags,
                                      ctypes.byref(result))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, ctypes.byref(entropy), None, None, flags,
                                        ctypes.byref(result))
    if not ok:
        raise OSError("Windows could not " + ("protect" if protect else "read") + " the LLM Modeler keys")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def _session_file() -> Path:
    return state_dir() / "keys.bin"


def _read_raw() -> bytes | None:
    if sys.platform == "win32":
        path = _session_file()
        return _dpapi(path.read_bytes(), protect=False) if path.is_file() else None
    if sys.platform == "darwin":
        run = subprocess.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"],
            capture_output=True, timeout=5,
        )
        return run.stdout.strip() if run.returncode == 0 else None
    run = subprocess.run(
        ["secret-tool", "lookup", "service", SERVICE, "account", ACCOUNT],
        capture_output=True, timeout=5,
    )
    return run.stdout.strip() if run.returncode == 0 and run.stdout.strip() else None


def _write_raw(data: bytes) -> None:
    if sys.platform == "win32":
        path = _session_file()
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(_dpapi(data, protect=True))
        tmp.replace(path)
        return
    if sys.platform == "darwin":
        # `security` has no non-interactive stdin for the password. The value is on argv for a moment.
        run = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", SERVICE, "-a", ACCOUNT, "-w", data.decode()],
            capture_output=True, timeout=5,
        )
    else:
        run = subprocess.run(
            ["secret-tool", "store", "--label", "LLM Modeler for Unreal Canvas", "service", SERVICE, "account", ACCOUNT],
            input=data, capture_output=True, timeout=5,
        )
    if run.returncode != 0:
        hint = ""
        if sys.platform.startswith("linux"):
            hint = " On Linux, install secret-tool (libsecret-tools) and unlock the desktop keyring."
        raise OSError("Could not save the LLM Modeler keys in the system keychain." + hint)


def _delete_raw() -> None:
    if sys.platform == "win32":
        _session_file().unlink(missing_ok=True)
    elif sys.platform == "darwin":
        subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", ACCOUNT],
                       capture_output=True, timeout=5)
    else:
        subprocess.run(["secret-tool", "clear", "service", SERVICE, "account", ACCOUNT],
                       capture_output=True, timeout=5)


def load() -> dict:
    try:
        raw = _read_raw()
    except (OSError, subprocess.TimeoutExpired, FileNotFoundError):
        return {}
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def save(keys: dict) -> None:
    _write_raw(json.dumps(keys, separators=(",", ":")).encode())


def stored_values() -> list[str]:
    """Secret strings currently in the keychain. Empty when the store cannot be read."""
    values = []
    for value in load().values():
        if isinstance(value, str) and len(value) >= 8:
            values.append(value)
    return values


def get(name: str) -> str:
    """The key for ``anthropic`` or ``openai``. Environment wins over the keychain. Empty if unset."""
    env_name = NAMES.get(name)
    if env_name is None:
        raise KeyError(name)
    env_value = os.environ.get(env_name) or ""
    if env_value:
        return env_value
    stored = load().get(name)
    return stored if isinstance(stored, str) else ""


def put(name: str, value: str) -> None:
    if name not in NAMES:
        raise KeyError(name)
    value = value.strip()
    if len(value) < 8:
        raise ValueError("That key is too short to store")
    keys = load()
    keys[name] = value
    save(keys)


def clear(name: str) -> None:
    if name not in NAMES:
        raise KeyError(name)
    keys = load()
    keys.pop(name, None)
    if keys:
        save(keys)
    else:
        _delete_raw()


def status() -> dict[str, str]:
    """``set`` or ``unset`` per provider. Never the key itself. Environment counts as set."""
    stored = load()
    report = {}
    for name, env_name in NAMES.items():
        report[name] = "set" if os.environ.get(env_name) or stored.get(name) else "unset"
    return report


def collect() -> list[str]:
    """Every secret value this process should scrub: environment keys, then the keychain."""
    found = []
    for name in NAMES:
        env_value = os.environ.get(NAMES[name]) or ""
        if len(env_value) >= 8:
            found.append(env_value)
    with contextlib.suppress(Exception):
        for value in stored_values():
            if value not in found:
                found.append(value)
    return found


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in {"set", "clear", "status"}:
        print("usage: llm_modeler_secrets.py set|clear|status [anthropic|openai]", file=sys.stderr)
        return 2
    action = argv[1]
    if action == "status":
        for name, state in status().items():
            print(f"{name}: {state}")
        return 0
    if len(argv) < 3 or argv[2] not in NAMES:
        print("name must be anthropic or openai", file=sys.stderr)
        return 2
    name = argv[2]
    if action == "clear":
        clear(name)
        print(f"{name}: unset")
        return 0
    print(f"Paste the {name} API key and press Enter. It is not shown back.", file=sys.stderr)
    value = sys.stdin.readline()
    try:
        put(name, value)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"{name}: set")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

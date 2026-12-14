"""Find Blender, build the headless command, and talk to the Blender MCP addon socket.

The socket protocol is the one the ahujasid Blender MCP addon speaks: one JSON object
``{"type", "params"}`` per connection, and a JSON reply ``{"status", "result"|"message"}``.
Default port 9876. The addon has no authentication, so the card defaults to 127.0.0.1.

Headless modeling is the default. MCP mode is opt-in because it runs inside the Blender
that is already open.

Stdlib only. ``blender_driver.py`` is what Blender itself runs.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import socket
import sys
from pathlib import Path

import llm_modeler_redact as redact

# The install on the author's Windows PC. Detection tries it along with the usual locations.
USER_INSTALL = r"A:\blender-5.2.3-windows-x64\blender-5.2.3-windows-x64\blender.exe"

DRIVER_NAME = "blender_driver.py"
SCRUBBED_ENV = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")


class BlenderError(RuntimeError):
    pass


class ScriptRejected(ValueError):
    pass


_FORBIDDEN = (
    r"\bos\.environ\b",
    r"\bsubprocess\b",
    r"\bsocket\b",
    r"\burllib\b",
    r"\brequests\b",
    r"\bhttp\.client\b",
)


def validate_script(source: str) -> None:
    """Refuse a model script that reads the environment or opens a network connection."""
    import re
    for pattern in _FORBIDDEN:
        if re.search(pattern, source or ""):
            raise ScriptRejected(
                "The Blender script must use bpy, bmesh, and mathutils. "
                "It cannot read environment variables or open network connections.")


def candidates(explicit: str = "") -> list[str]:
    """Paths to try, in order. Missing ones are included so a test can see the known install."""
    found = []

    def add(value: str) -> None:
        value = (value or "").strip().strip('"')
        if value and value not in found:
            found.append(value)

    add(explicit)
    add(os.environ.get("BLENDER_PATH", ""))
    add(USER_INSTALL)
    which = shutil.which("blender")
    if which:
        add(which)
    if sys.platform == "win32":
        program_files = [os.environ.get("ProgramFiles", r"C:\Program Files"),
                         os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
        local = os.environ.get("LOCALAPPDATA", "")
        roots = [Path(item) / "Blender Foundation" for item in program_files if item]
        if local:
            roots.append(Path(local) / "Programs" / "Blender Foundation")
        for root in roots:
            add_globs(found, str(root / "Blender *" / "blender.exe"))
        for drive in ("C", "D", "A"):
            add_globs(found, drive + r":\blender*\blender.exe")
            add_globs(found, drive + r":\blender*\*\blender.exe")
    elif sys.platform == "darwin":
        add("/Applications/Blender.app/Contents/MacOS/Blender")
        add(str(Path.home() / "Applications" / "Blender.app" / "Contents" / "MacOS" / "Blender"))
    else:
        add("/usr/bin/blender")
        add("/usr/local/bin/blender")
        add(str(Path.home() / "blender" / "blender"))
        add_globs(found, str(Path.home() / "blender*" / "blender"))
    return found


def add_globs(found: list[str], pattern: str) -> None:
    for match in sorted(glob.glob(pattern)):
        if match not in found:
            found.append(match)


def detect(explicit: str = "") -> str | None:
    """The first candidate that is an existing file, or None."""
    for item in candidates(explicit):
        try:
            if Path(item).is_file():
                return str(Path(item))
        except OSError:
            continue
    return None


def driver_path() -> Path:
    return Path(__file__).resolve().parent / DRIVER_NAME


def headless_argv(blender: str, job_dir: str, step: int, phase: str, driver: str | None = None) -> list[str]:
    """``blender --background --factory-startup --python driver -- --job ...``"""
    return [
        blender, "--background", "--factory-startup", "--python", driver or str(driver_path()), "--",
        "--job", str(job_dir), "--step", str(step), "--phase", phase,
    ]


def scrubbed_env(base: dict | None = None) -> dict:
    """Environment for a Blender process, without the API keys this extension knows about."""
    env = dict(os.environ if base is None else base)
    for name in SCRUBBED_ENV:
        env.pop(name, None)
    return env


class BlenderMCP:
    """One command per TCP connection. Matches the addon, which reads a single JSON object from the client."""

    def __init__(self, host: str = "127.0.0.1", port: int = 9876, timeout: float = 300):
        self.host = host or "127.0.0.1"
        self.port = int(port)
        self.timeout = timeout

    def command(self, command_type: str, params: dict | None = None) -> dict:
        payload = {"type": command_type, "params": params or {}}
        raw = json.dumps(payload).encode("utf-8")
        try:
            with socket.create_connection((self.host, self.port), timeout=min(10, self.timeout)) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(raw)
                chunks = []
                while True:
                    try:
                        block = sock.recv(65536)
                    except socket.timeout:
                        break
                    if not block:
                        break
                    chunks.append(block)
                    try:
                        decoded = json.loads(b"".join(chunks).decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    else:
                        break
                else:
                    decoded = None
        except OSError as error:
            raise BlenderError(
                f"Blender MCP is not listening on {self.host}:{self.port}. "
                "Start Blender with the Blender MCP addon, or switch the card to headless Blender."
            ) from error
        if not chunks:
            raise BlenderError("Blender MCP closed the connection without a reply")
        try:
            decoded = json.loads(b"".join(chunks).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise BlenderError("Blender MCP returned a reply that was not JSON") from error
        if not isinstance(decoded, dict):
            raise BlenderError("Blender MCP returned an unexpected reply")
        if decoded.get("status") == "error":
            message = redact.redact(str(decoded.get("message") or "Blender rejected the command"))
            raise BlenderError(message)
        result = decoded.get("result", {})
        return result if isinstance(result, dict) else {"result": result}

    def ping(self) -> bool:
        try:
            reply = self.command("ping")
        except BlenderError:
            return False
        return bool(reply.get("pong"))

    def execute(self, code: str) -> str:
        result = self.command("execute_code", {"code": code})
        output = result.get("result", "")
        return output if isinstance(output, str) else json.dumps(result)


def mcp_driver_code(job_dir: str, step: int, phase: str, driver: str | None = None) -> str:
    """Source the addon should exec: the driver file, then ``main(argv)``."""
    source = Path(driver or driver_path()).read_text(encoding="utf-8")
    argv = ["blender_driver.py", "--job", job_dir, "--step", str(step), "--phase", phase]
    return source + "\nmain(" + json.dumps(argv) + ")\n"

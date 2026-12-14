"""How each LLM Modeler provider is invoked.

CLI providers become an argv list and an optional stdin. API providers become an HTTP request.
The external-agent provider has neither: the worker waits on the job folder. Custom commands are one
program plus arguments, never a shell, and placeholders are filled without expanding environment variables.

Stdlib only.
"""
from __future__ import annotations

import base64
import json
import re
import shlex
from pathlib import Path

import llm_modeler_redact as redact

PROVIDERS = ("claude-cli", "anthropic", "codex-cli", "openai", "hermes", "external", "custom")
API_PROVIDERS = ("anthropic", "openai")
CLI_PROVIDERS = ("claude-cli", "codex-cli", "hermes")

PLACEHOLDERS = (
    "job_dir", "manifest", "brief_file", "prompt_file", "output_mesh", "output_fbx", "output_blend",
    "output_dir", "previews_dir", "blender", "model", "name",
)

_SHELL = re.compile(r"&&|\|\||[|><\n;`]")
HERMES_INLINE_LIMIT = 4000

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
ANTHROPIC_VERSION = "2023-06-01"


class ProviderError(ValueError):
    """The provider or its command is not usable. The message is safe to show."""


def custom_argv(template: str, values: dict) -> list[str]:
    """Split a custom command. Placeholder values are inserted after the split, so backslashes survive."""
    template = (template or "").strip()
    if not template:
        raise ProviderError("Write a custom command. It is one program and its arguments, with {job_dir} for the job folder.")
    if _SHELL.search(template):
        raise ProviderError(
            "The custom command is not run in a shell. Use one program and its arguments, and quote placeholders.")
    tokens = {}
    rendered = template
    for key in PLACEHOLDERS:
        token = f"__PH_{key.upper()}__"
        tokens[token] = "" if values.get(key) is None else str(values[key])
        rendered = rendered.replace("{" + key + "}", token)
    try:
        parts = shlex.split(rendered, posix=True)
    except ValueError as error:
        raise ProviderError("The custom command has unbalanced quotes.") from error
    if not parts:
        raise ProviderError("Write a custom command.")
    argv = []
    for part in parts:
        for token, value in tokens.items():
            part = part.replace(token, value)
        argv.append(part)
    return argv


def hermes_prompt(prompt_file: str, turn: str) -> str:
    """``hermes -z`` takes the prompt on argv. Long turns stay in the file so the command stays short."""
    turn = turn or ""
    if len(turn) <= HERMES_INLINE_LIMIT:
        return turn
    return f"Read {prompt_file} and reply with only the JSON object it requests."


CLAUDE_SYSTEM_PROMPT = (
    "You write Blender Python scripts that build game-ready meshes. "
    "Reply with exactly the one JSON object the user asks for and nothing else. "
    "You have no tools: do not try to read files or run commands."
)


def command_for(provider: str, *, model: str = "", prompt_file: str = "", turn: str = "",
                hermes_provider: str = "", hermes_skills: str = "", custom_template: str = "",
                placeholders: dict | None = None, secrets: list[str] | None = None) -> dict | None:
    """``{"argv", "stdin"}`` for a CLI or custom provider. ``None`` for API and external providers.

    The returned argv and stdin are redacted. API keys are not placed on the command line.
    """
    secrets = list(secrets or [])
    turn = redact.redact(turn or "", secrets)
    model = (model or "").strip()
    prompt_file = prompt_file or ""

    if provider in API_PROVIDERS or provider == "external":
        return None
    if provider == "claude-cli":
        # A plain completion, not a Claude Code agent session: no tools, no MCP servers,
        # no user settings/hooks/memory, nothing saved, and a short system prompt in place
        # of the agent one. Without these, -p runs the full agent, which explores the disk
        # looking for Blender and can spend many minutes before it answers.
        argv = ["claude", "-p", "--output-format", "text",
                "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                "--no-session-persistence", "--system-prompt", CLAUDE_SYSTEM_PROMPT]
        if model:
            argv += ["--model", model]
        return {"argv": argv, "stdin": turn}
    if provider == "codex-cli":
        pointer = f"Read {prompt_file} and reply with only the JSON object it requests."
        argv = ["codex", "exec", "--skip-git-repo-check", "--color", "never"]
        if model:
            argv += ["--model", model]
        argv.append(pointer if len(turn) > HERMES_INLINE_LIMIT else turn)
        return {"argv": _redact_argv(argv, secrets), "stdin": ""}
    if provider == "hermes":
        argv = ["hermes", "-z", hermes_prompt(prompt_file, turn)]
        if model:
            argv += ["-m", model]
        if hermes_provider.strip():
            argv += ["--provider", hermes_provider.strip()]
        if hermes_skills.strip():
            argv += ["--skills", hermes_skills.strip()]
        return {"argv": _redact_argv(argv, secrets), "stdin": ""}
    if provider == "custom":
        values = dict(placeholders or {})
        values.setdefault("model", model)
        values.setdefault("prompt_file", prompt_file)
        safe_values = {key: redact.redact(str(value), secrets) for key, value in values.items()}
        return {"argv": custom_argv(custom_template, safe_values), "stdin": ""}
    raise ProviderError(f"Unknown provider {provider}")


def _redact_argv(argv: list[str], secrets: list[str]) -> list[str]:
    return [redact.redact(part, secrets) for part in argv]


def media_type_for(path: Path, head: bytes) -> str:
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return ""


def load_images(paths: list[str], *, limit: int = 6, max_bytes: int = 4_000_000) -> list[dict]:
    """Base64 image blocks for an API call. Oversized or non-image files are skipped."""
    loaded = []
    for raw in paths:
        if len(loaded) >= limit:
            break
        path = Path(raw)
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if not data or len(data) > max_bytes:
            continue
        media = media_type_for(path, data[:16])
        if not media:
            continue
        loaded.append({
            "path": str(path),
            "media_type": media,
            "b64": base64.b64encode(data).decode("ascii"),
        })
    return loaded


def http_request(provider: str, *, model: str, prompt: str, images: list[dict], api_key: str,
                 max_tokens: int = 8000) -> dict:
    """``url``, ``headers``, and ``body`` for one model call. The key is only in ``headers``."""
    if not api_key:
        raise ProviderError(f"No API key is set for {provider}")
    if not model:
        raise ProviderError(f"Set a model for {provider}")
    prompt = prompt or ""
    if provider == "anthropic":
        content: list[dict] = [{"type": "text", "text": prompt}]
        for image in images:
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": image["media_type"], "data": image["b64"]},
            })
        return {
            "url": ANTHROPIC_URL,
            "headers": {
                "x-api-key": api_key,
                "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json",
            },
            "body": {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]},
        }
    if provider == "openai":
        content = [{"type": "text", "text": prompt}]
        for image in images:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{image['media_type']};base64,{image['b64']}"},
            })
        return {
            "url": OPENAI_URL,
            "headers": {
                "Authorization": f"Bearer {api_key}",
                "content-type": "application/json",
            },
            "body": {"model": model, "messages": [{"role": "user", "content": content}]},
        }
    raise ProviderError(f"{provider} is not an API provider")


def response_text(provider: str, payload: dict) -> str:
    """The model's text from an Anthropic or OpenAI JSON body."""
    if provider == "anthropic":
        chunks = []
        for block in payload.get("content") or []:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                chunks.append(block["text"])
        return "\n".join(chunks).strip()
    if provider == "openai":
        choices = payload.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            chunks = []
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    chunks.append(block["text"])
                elif isinstance(block, str):
                    chunks.append(block)
            return "\n".join(chunks).strip()
    return ""


def public_request(request: dict, secrets: list[str]) -> str:
    """A redacted description of an HTTP request. The key never appears."""
    headers = sorted(request.get("headers") or {})
    body = json.dumps(redact.redact_mapping(request.get("body"), secrets), default=str)[:500]
    text = f"POST {request.get('url', '')} headers={headers} body={body}"
    return redact.redact(text, secrets)


_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


def parse_model_json(text: str) -> dict:
    """The model's reply: a JSON object, or a raw Blender script wrapped as one."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    candidates = [raw]
    match = _JSON_OBJECT.search(raw)
    if match:
        candidates.append(match.group(0))
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    if "bpy" in raw or raw.startswith("import "):
        return {"done": False, "notes": "", "script": raw}
    raise ProviderError("The model did not return a JSON object or a Blender script")

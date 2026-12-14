"""Unreal Canvas worker for LLM Modeler.

One run builds a job folder, asks the selected provider for Blender Python (or waits for an external agent),
runs Blender, and returns a GLB path. The mesh service maps that path to the canvas mesh output, the same
field Meshy uses (``glb_path``).

The worker does not run from a Canvas live loop: the card rejects ``live`` runs, and this process handles
a single job per invocation. Stdlib only. ``_worker_host`` comes from Unreal Canvas on PYTHONPATH.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import llm_modeler_blender as blender
import llm_modeler_job as joblib
import llm_modeler_providers as providers
import llm_modeler_redact as redact
import llm_modeler_secrets as secrets
import llm_modeler_unreal as unreal

STEP_TIMEOUT = 15 * 60
# One model call writes a whole Blender script; large models often need several minutes.
MODEL_TIMEOUT = 15 * 60
API_TIMEOUT = 10 * 60


def modeling_turn(manifest: dict, *, step: int, feedback: list[str], secrets_values: list[str]) -> str:
    """The prompt for one modeling iteration. Secret values are stripped."""
    units = manifest.get("units") or "centimeters"
    budget = manifest.get("poly_budget")
    target = manifest.get("target_size")
    lines = [
        "You are modeling a game-ready mesh in Blender for Unreal Engine.",
        "Reply with one JSON object and nothing else, in this shape:",
        '{"done": false, "notes": "what you changed", "script": "import bpy\\n..."}',
        "Set done to true only when the mesh matches the brief and the references.",
        "The script may use bpy, bmesh, and mathutils.",
        "Do not import os, subprocess, socket, urllib, or requests, and do not read environment variables.",
        "Do not export or save the file. The worker exports and saves.",
        "A factory startup scene has a cube, a camera, and a light. Delete them when you build a new mesh.",
        f"Scene units are {units}: one Blender unit is 1 {units[:-1] if units.endswith('s') else units}.",
        f"Pivot the worker applies at export: {manifest.get('pivot')}.",
        f"Poly budget: {budget if budget else 'none'}.",
        f"Target height: {target if target else 'as modeled'} {units}.",
        f"Asset name: {manifest.get('name')}.",
        f"This is model call {step} of {manifest.get('max_iterations')}.",
        "",
        "Brief:",
        manifest.get("brief") or "(none)",
        "",
        "Style:",
        manifest.get("style_notes") or "(none)",
        "",
        "References (paths are relative to the job folder):",
    ]
    if not manifest.get("references"):
        lines.append("(none)")
    for item in manifest.get("references") or []:
        where = item.get("path") or item.get("original") or ""
        missing = " missing" if item.get("missing") else ""
        lines.append(
            f"- {item.get('id')} type={item.get('type')}{missing} source={item.get('source')} "
            f"path={where} notes={item.get('notes') or ''}"
        )
    if feedback:
        lines += ["", "What happened on earlier calls:"]
        lines.extend(f"- {item}" for item in feedback[-8:])
    return redact.redact("\n".join(lines) + "\n", secrets_values)


class Jobs:
    def __init__(self, job, *, completer=None, runner=None, sleep=time.sleep, clock=time.monotonic,
                 secret_values=None, level_exporter=None):
        self.job = job
        self.completer = completer
        self.runner = runner
        self.sleep = sleep
        self.clock = clock
        self.secret_values = list(secrets.collect() if secret_values is None else secret_values)
        self.frac = 0.02
        self.log_lines: list[str] = []
        self.job_dir: Path | None = None
        self.manifest: dict = {}
        self.settings: dict = {}
        self.blender_path = ""
        self.level_exporter = level_exporter

    def dispatch(self, kind: str) -> dict:
        if kind == "status":
            return self.status()
        if kind == "model":
            return self.model()
        raise RuntimeError(f"Unknown job {kind}")

    def mapping(self) -> dict:
        data = dict(self.job) if isinstance(self.job, dict) else {}
        params = data.get("params") if isinstance(data.get("params"), dict) else {}
        inputs = data.get("inputs") if isinstance(data.get("inputs"), dict) else {}
        merged = {**params, **data, **inputs}
        bundle = merged.get("reference_bundle")
        if isinstance(bundle, str) and bundle.strip().startswith("{"):
            try:
                parsed = json.loads(bundle)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                merged = {**parsed, **merged}
        return merged

    def field(self, key: str, default=None):
        value = self.mapping().get(key, default)
        return default if value is None else value

    def tick(self, message: str, frac: float | None = None) -> None:
        if frac is not None:
            self.frac = frac
        text = redact.redact(message, self.secret_values)
        self.log_lines.append(text)
        progress = getattr(self.job, "progress", None)
        if callable(progress):
            progress(self.frac, text)

    def _mark_cancel(self) -> None:
        if self.job_dir is not None:
            try:
                (self.job_dir / "CANCEL").write_text("cancelled\n", encoding="utf-8")
            except OSError:
                pass

    def _check_cancel(self, proc=None) -> None:
        raiser = getattr(self.job, "raise_if_cancelled", None)
        if not callable(raiser):
            return
        try:
            raiser()
        except Exception:
            if proc is not None and proc.poll() is None:
                proc.kill()
            self._mark_cancel()
            raise

    def status(self) -> dict:
        mapped = self.mapping()
        found = blender.detect(str(mapped.get("blender_path") or ""))
        host = str(mapped.get("mcp_host") or "127.0.0.1")
        port = joblib._as_int(mapped.get("mcp_port"), 9876)
        listening = blender.BlenderMCP(host, port, timeout=1).ping()
        flags = secrets.status()
        lines = [
            f"Blender: {found or 'not found'}",
            f"Blender MCP {host}:{port}: {'listening' if listening else 'not listening'}",
            f"Anthropic key: {flags.get('anthropic', 'unset')}",
            f"OpenAI key: {flags.get('openai', 'unset')}",
            f"Inbox: {joblib.default_inbox()}",
            "Keys are stored in the OS keychain or read from environment variables. They are not shown here.",
        ]
        return {"text": "\n".join(lines)}

    def model(self) -> dict:
        mapped = self.mapping()
        self.settings = joblib.normalize_settings(mapped)
        provider = self.settings["provider"]
        if provider not in providers.PROVIDERS:
            raise RuntimeError(
                "Choose a provider: Claude Code CLI, Anthropic API, Codex CLI, OpenAI API, "
                "Hermes, an external agent, or a custom command.")
        model = self.settings["model"] or "provider default"
        mode = self.settings["blender_mode"]
        self.tick(
            f"LLM Modeler will use {provider} / {model}. Blender: {mode}. "
            f"Up to {self.settings['max_iterations']} model calls. This run starts once.",
            0.02,
        )
        brief = str(mapped.get("prompt") or "")
        style = str(mapped.get("style") or mapped.get("style_notes") or "")
        references = joblib.gather_references(mapped)
        level_target = str(mapped.get("level_instance") or "").strip()
        if not brief.strip() and not references and not level_target:
            raise RuntimeError("Write a brief or connect a reference before running LLM Modeler.")
        self.blender_path = blender.detect(self.settings["blender_path"]) or ""
        if self.runner is None and provider not in ("external", "custom") and mode == "headless" and not self.blender_path:
            looked = ", ".join(blender.candidates(self.settings["blender_path"])[:8])
            raise RuntimeError(
                "Blender was not found. Set the Blender path on the card or BLENDER_PATH. "
                f"Looked for: {looked}")
        if (self.runner is None and provider not in ("external", "custom") and mode == "mcp"
                and not blender.BlenderMCP(self.settings["mcp_host"], self.settings["mcp_port"], timeout=2).ping()):
            raise RuntimeError(
                f"Blender MCP is not listening on {self.settings['mcp_host']}:{self.settings['mcp_port']}. "
                "Start Blender with the Blender MCP addon, or switch the card to headless Blender.")
        out_dir = Path(str(mapped.get("out_dir") or Path.cwd() / "llm-modeler-out"))
        out_dir.mkdir(parents=True, exist_ok=True)
        self.out_dir = out_dir
        if level_target:
            brief, references = self.pull_level_instance(level_target, out_dir, brief, references, mapped)
        job_id = mapped.get("job_id") if isinstance(mapped.get("job_id"), str) and mapped.get("job_id") else ""
        job_id = job_id or uuid.uuid4().hex[:8]
        if provider == "external":
            inbox = Path(self.settings["inbox"]) if self.settings["inbox"] else joblib.default_inbox()
            inbox.mkdir(parents=True, exist_ok=True)
            root = inbox / f"{self.settings['name']}-{job_id}"
        else:
            root = out_dir / "job"
        self.manifest = joblib.build_job(
            root, brief=brief, style=style, references=references, settings=self.settings,
            blender_path=self.blender_path or self.settings["blender_path"], secrets=self.secret_values,
            job_id=job_id,
        )
        self.job_dir = root
        if provider == "external":
            inbox = root.parent
            (inbox / "LATEST.txt").write_text(str(root) + "\n", encoding="utf-8")
            self.tick(f"Job folder: {root}", 0.08)
            produced = self.wait_for_result()
            return self.finish_external(produced)
        if provider == "custom":
            self.tick("Running the custom command.", 0.08)
            self.run_custom()
            produced = self.wait_for_result()
            return self.finish_external(produced)
        return self.run_model_loop()

    def pull_level_instance(self, target: str, out_dir: Path, brief: str, references: list, mapped: dict):
        """Export a Level Instance (or the editor selection) from the open level as the blockout reference."""
        url = str(mapped.get("editor_mcp_url") or unreal.DEFAULT_URL).strip() or unreal.DEFAULT_URL
        label = "the editor selection" if target.lower() in ("selected", "selection") else f"Level Instance '{target}'"
        self.tick(f"Exporting {label} from the Unreal Editor.", 0.04)
        dest = out_dir / "level_instance" / f"{joblib.safe_name(target, 'selection')}_blockout.glb"
        exporter = self.level_exporter or unreal.export_level_instance
        try:
            info = exporter(target, str(dest), url=url)
        except unreal.EditorError as error:
            raise RuntimeError(str(error)) from None
        note = unreal.blockout_note(info)
        self.tick(note, 0.06)
        paths = info.get("paths") or [info.get("path") or str(dest)]
        references = list(references) + [("level_instance", str(path)) for path in paths]
        brief = (brief.rstrip() + "\n\n" + note).strip()
        return brief, references

    def run_model_loop(self) -> dict:
        feedback: list[str] = []
        total = self.settings["max_iterations"]
        provider = self.settings["provider"]
        for step in range(1, total + 1):
            self._check_cancel()
            self.tick(f"{provider}: model call {step} of {total}.", 0.1 + 0.7 * ((step - 1) / total))
            turn = modeling_turn(self.manifest, step=step, feedback=feedback, secrets_values=self.secret_values)
            (self.job_dir / "turn.md").write_text(turn, encoding="utf-8")
            raw = self.complete(turn, self.image_paths(feedback_previews=True))
            safe_raw = redact.redact(raw, self.secret_values)
            (self.job_dir / "steps" / f"response_{step:03d}.txt").write_text(safe_raw, encoding="utf-8")
            try:
                payload = providers.parse_model_json(safe_raw)
            except providers.ProviderError as error:
                feedback.append(str(error))
                if step == total:
                    raise RuntimeError(str(error)) from None
                continue
            notes = redact.redact(str(payload.get("notes") or ""), self.secret_values)
            script = redact.redact(str(payload.get("script") or ""), self.secret_values)
            done = bool(payload.get("done"))
            if notes:
                self.tick(notes, self.frac)
            if script.strip():
                try:
                    blender.validate_script(script)
                except blender.ScriptRejected as error:
                    feedback.append(str(error))
                    if step == total:
                        raise RuntimeError(str(error)) from None
                    continue
                script_path = self.job_dir / "scripts" / f"step_{step:03d}.py"
                script_path.write_text(script, encoding="utf-8")
                result = self.execute_phase("model", step)
                if not result.get("ok", False):
                    feedback.append(result.get("error") or "Blender rejected the script")
                    if step == total:
                        raise RuntimeError(feedback[-1])
                    continue
                count = result.get("polycount")
                feedback.append(f"Step {step} modeled {count if count is not None else '?'} faces. {notes}".strip())
            elif not done:
                feedback.append("The model returned no Blender script.")
                if step == total:
                    raise RuntimeError("The model returned no Blender script.")
                continue
            if done or step == total:
                self.tick("Exporting the mesh.", 0.86)
                exported = self.execute_phase("export", step)
                if exported.get("ok") and exported.get("glb"):
                    return self.finish_export(exported)
                feedback.append(exported.get("error") or "Export did not write a GLB")
                if step == total:
                    raise RuntimeError(feedback[-1])
        raise RuntimeError("LLM Modeler finished without a mesh.")

    def image_paths(self, feedback_previews: bool = False) -> list[str]:
        paths = []
        for item in self.manifest.get("references") or []:
            if item.get("type") == "image" and item.get("path"):
                paths.append(str(self.job_dir / item["path"]))
        if feedback_previews:
            folder = self.job_dir / "previews"
            if folder.is_dir():
                paths.extend(str(path) for path in sorted(folder.glob("*.png"))[-3:])
        return paths

    def complete(self, turn: str, images: list[str]) -> str:
        if self.completer is not None:
            return self.completer(turn, images)
        provider = self.settings["provider"]
        if provider in providers.API_PROVIDERS:
            return self.complete_api(provider, turn, images)
        prompt_file = str(self.job_dir / "turn.md")
        spec = providers.command_for(
            provider, model=self.settings["model"], prompt_file=prompt_file, turn=turn,
            hermes_provider=self.settings["hermes_provider"], hermes_skills=self.settings["hermes_skills"],
            secrets=self.secret_values,
        )
        if spec is None:
            raise RuntimeError(f"{provider} has no command")
        program = spec["argv"][0]
        if shutil.which(program) is None and not Path(program).is_file():
            raise RuntimeError(f"{program} was not found on PATH. Install it, or choose another provider.")
        code, output, err = self.run_process(spec["argv"], stdin=spec["stdin"], scrub=False, timeout=MODEL_TIMEOUT,
                                             cwd=str(self.job_dir) if self.job_dir else None)
        text = output.strip() or err.strip()
        if code != 0 and not text:
            raise RuntimeError(f"{provider} exited {code}")
        return text

    def complete_api(self, provider: str, turn: str, images: list[str], retry: bool = True) -> str:
        name = "anthropic" if provider == "anthropic" else "openai"
        key = ""
        try:
            key = secrets.get(name)
        except Exception:
            key = ""
        if not key:
            env = "ANTHROPIC_API_KEY" if name == "anthropic" else "OPENAI_API_KEY"
            raise RuntimeError(
                f"No {name} API key is set. Set {env} or run python scripts/llm_modeler_secrets.py set {name}")
        if not self.settings["model"]:
            raise RuntimeError(f"Set a model for the {name} API.")
        loaded = providers.load_images(images)
        request = providers.http_request(
            provider, model=self.settings["model"], prompt=turn, images=loaded, api_key=key,
        )
        body = json.dumps(request["body"]).encode("utf-8")
        req = urllib.request.Request(request["url"], data=body, headers=request["headers"], method="POST")
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = redact.redact(error.read().decode("utf-8", "replace")[:500], self.secret_values)
            if error.code in (429, 500, 529) and retry:
                self.sleep(2)
                return self.complete_api(provider, turn, images, retry=False)
            raise RuntimeError(f"{provider} returned HTTP {error.code}: {detail}") from None
        except urllib.error.URLError as error:
            raise RuntimeError(f"Could not reach {provider}") from error
        text = providers.response_text(provider, payload if isinstance(payload, dict) else {})
        if not text:
            raise RuntimeError(f"{provider} returned no text")
        return text

    def execute_phase(self, phase: str, step: int) -> dict:
        if self.runner is not None:
            result = self.runner(phase, step, self.job_dir)
            return result if isinstance(result, dict) else {"ok": False, "error": "Blender returned nothing"}
        if self.settings["blender_mode"] == "mcp":
            code = blender.mcp_driver_code(str(self.job_dir), step, phase)
            client = blender.BlenderMCP(self.settings["mcp_host"], self.settings["mcp_port"], timeout=STEP_TIMEOUT)
            client.execute(code)
        else:
            argv = blender.headless_argv(self.blender_path, str(self.job_dir), step, phase)
            self.run_process(argv, scrub=True, timeout=STEP_TIMEOUT)
        return self.read_phase(phase, step)

    def read_phase(self, phase: str, step: int) -> dict:
        path = self.job_dir / ("output" / "export.json" if phase == "export" else f"steps/step_{step:03d}.json")
        if not path.is_file():
            raise RuntimeError(f"Blender did not write {path.name}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise RuntimeError(f"{path.name} is not valid JSON") from error
        if not isinstance(data, dict):
            raise RuntimeError(f"{path.name} is not an object")
        if isinstance(data.get("error"), str):
            data["error"] = redact.redact(data["error"], self.secret_values)
        return data

    def run_custom(self) -> None:
        root = self.job_dir
        outputs = self.manifest["outputs"]
        values = {
            "job_dir": str(root),
            "manifest": str(root / "manifest.json"),
            "brief_file": str(root / "brief.md"),
            "prompt_file": str(root / "turn.md"),
            "output_mesh": str(root / outputs["mesh_glb"]),
            "output_fbx": str(root / outputs["mesh_fbx"]),
            "output_blend": str(root / outputs["blend"]),
            "output_dir": str(root / "output"),
            "previews_dir": str(root / "previews"),
            "blender": self.blender_path,
            "model": self.settings["model"],
            "name": self.settings["name"],
        }
        (root / "turn.md").write_text(
            "Complete this job folder. Write the mesh, result.json, and DONE. See brief.md.\n",
            encoding="utf-8",
        )
        spec = providers.command_for(
            "custom", model=self.settings["model"], prompt_file=values["prompt_file"],
            custom_template=self.settings["custom_command"], placeholders=values, secrets=self.secret_values,
        )
        program = spec["argv"][0]
        if shutil.which(program) is None and not Path(program).is_file():
            raise RuntimeError(f"{program} was not found on PATH.")
        code, output, err = self.run_process(spec["argv"], stdin=spec["stdin"], scrub=False, timeout=STEP_TIMEOUT)
        if code != 0 and not (root / "DONE").is_file() and not (root / "result.json").is_file():
            tail = redact.redact((err or output)[-1000:], self.secret_values)
            raise RuntimeError(f"Custom command exited {code}. {tail}".strip())

    def wait_for_result(self) -> dict:
        assert self.job_dir is not None
        deadline = self.clock() + self.settings["wait_minutes"] * 60
        while True:
            self._check_cancel()
            done = (self.job_dir / "DONE").is_file()
            result_file = (self.job_dir / "result.json").is_file()
            if done or result_file:
                try:
                    return joblib.resolve_output(self.job_dir, self.manifest)
                except RuntimeError as error:
                    # A half-written result.json is ignored until DONE, or until it parses.
                    if result_file and not done and "not valid JSON" in str(error):
                        pass
                    else:
                        raise
            if self.clock() >= deadline:
                raise RuntimeError(
                    f"Timed out after {self.settings['wait_minutes']} minutes "
                    f"waiting for {self.job_dir}")
            self.tick(f"Waiting for a result in {self.job_dir}", min(0.8, self.frac + 0.01))
            self.sleep(2)

    def finish_external(self, produced: dict) -> dict:
        glb = produced.get("glb")
        if not isinstance(glb, Path) or not glb.is_file():
            fbx = produced.get("fbx")
            if isinstance(fbx, Path) and fbx.is_file():
                raise RuntimeError(
                    f"The job wrote {fbx.name} but no GLB. The canvas mesh output needs a GLB "
                    "(export format both or glb).")
            raise RuntimeError("The job folder has no mesh. Write the GLB from manifest outputs, then DONE.")
        self._check_glb(glb)
        note = produced.get("log") or ""
        if note:
            self.tick(str(note), 0.9)
        return self.publish(glb, produced.get("fbx"), produced.get("blend"), produced.get("previews") or [])

    def finish_export(self, exported: dict) -> dict:
        glb = self._existing(exported.get("glb"))
        if glb is None:
            raise RuntimeError(exported.get("error") or "Blender did not write a GLB")
        self._check_glb(glb)
        if exported.get("error"):
            self.tick(str(exported["error"]), 0.9)
        return self.publish(
            glb, self._existing(exported.get("fbx")), self._existing(exported.get("blend")),
            [self.job_dir / item for item in exported.get("previews") or [] if isinstance(item, str)],
        )

    def publish(self, glb: Path, fbx, blend, previews) -> dict:
        out = self.out_dir
        out.mkdir(parents=True, exist_ok=True)
        final_glb = self._copy_out(glb, out)
        final_fbx = self._copy_out(fbx, out) if isinstance(fbx, Path) else ""
        final_blend = self._copy_out(blend, out) if isinstance(blend, Path) else ""
        preview = ""
        for item in previews:
            path = item if isinstance(item, Path) else self.job_dir / str(item)
            if isinstance(path, Path) and path.is_file():
                preview = self._copy_out(path, out)
                break
        log = redact.redact("\n".join(self.log_lines), self.secret_values)
        if self.job_dir is not None:
            (self.job_dir / "log.txt").write_text(log + "\n", encoding="utf-8")
        return {
            "glb_path": final_glb,
            "fbx_path": final_fbx,
            "blend_path": final_blend,
            "preview_path": preview,
            "log": log,
        }

    def _copy_out(self, source: Path, out: Path) -> str:
        dest = out / source.name
        if source.resolve() != dest.resolve():
            shutil.copy2(source, dest)
            return str(dest)
        return str(source)

    def _existing(self, value) -> Path | None:
        if not isinstance(value, str) or not value.strip():
            return None
        path = Path(value)
        if not path.is_absolute():
            path = self.job_dir / path
        return path if path.is_file() else None

    def _check_glb(self, path: Path) -> None:
        if path.stat().st_size < 12 or not path.read_bytes()[:4] == b"glTF":
            raise RuntimeError(f"{path.name} is not a GLB file")

    def run_process(self, argv: list[str], *, stdin: str = "", scrub: bool = False, timeout: float = STEP_TIMEOUT,
                    cwd: str | None = None):
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=blender.scrubbed_env() if scrub else None,
            cwd=cwd,
        )
        # communicate() drains stdout and stderr while it waits, so a child that prints
        # more than the pipe buffer (a long script reply, Blender's console) never stalls.
        data = stdin.encode("utf-8") if stdin else None
        started = time.monotonic()
        while True:
            try:
                output, err = proc.communicate(input=data, timeout=0.4)
                break
            except subprocess.TimeoutExpired:
                data = None  # input is sent once; later calls only keep reading
                self._check_cancel(proc)
                if time.monotonic() - started > timeout:
                    proc.kill()
                    proc.communicate()
                    raise RuntimeError(f"The command timed out after {int(timeout // 60)} min: {Path(argv[0]).name}")
        text = redact.redact(output.decode("utf-8", "replace"), self.secret_values)
        err_text = redact.redact(err.decode("utf-8", "replace"), self.secret_values)
        return proc.returncode or 0, text, err_text


def handle(kind: str):
    def run(job):
        try:
            return Jobs(job).dispatch(kind)
        except Exception as error:
            message = redact.redact(str(error))
            # collect() may see a key the first redact missed when the message contains the raw value
            message = redact.redact(message, secrets.collect())
            raise RuntimeError(message) from None
    return run


if __name__ == "__main__":
    from _worker_host import serve

    serve("LLMMODELER", {kind: handle(kind) for kind in ("model", "status")})

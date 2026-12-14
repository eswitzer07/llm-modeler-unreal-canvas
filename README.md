# LLM Modeler for Unreal Canvas

An Unreal Canvas card where an LLM agent models a mesh in Blender from your references (images, meshes, splats, video, files and Level Instances in the open level) and hands back a GLB you can import into Unreal.

Needs Unreal Canvas 0.21.0 or later (plugin API 1) and a separate Blender install. The worker uses only the Python standard library. A run costs whatever your chosen provider charges, and only runs when you press **Run**.

## Install

1. Open **Settings → Extensions → Install → From a git repository**.
2. Paste `https://github.com/eswitzer07/llm-modeler-unreal-canvas.git`.
3. Leave **Release tag** empty to follow `main`, or set it to the latest tag (see [CHANGELOG](CHANGELOG.md)). Select **Install**.
4. Under **Installed → Plugins**, find **LLM Modeler** and select **Allow**.

To update, reinstall with the newer tag and select **Allow** again if asked.

## Quick start

1. In a graph, add **LLM Modeler** (right-click, or **Insert → LLM Modeler**).
2. Wire in references: a **Toolbox → Viewport Snapshot** (not Viewport Render, which starts Play In Editor), concept art, angle shots, meshes, video, or text for **Level Instance**.
3. Write a **Brief**, pick a provider and model, and press **Run** once.
4. The **Mesh** output is a GLB. Open it in the viewer and choose **Import to Content Browser** (unrigged files import as Static Meshes). The FBX and `.blend` are saved next to it.

On a card outside a graph there are no pins; use the brief and **Extra files** instead.

## Inputs

| Pin | Type |
| --- | --- |
| Brief, Style | text |
| Viewport snapshot, Concept art, Angle ×4 | image |
| Mesh ×3 | mesh |
| Video | video |
| Files and URLs | text, one path or URL per line (also the **Extra files** field) |
| Level Instance | text: actor label, World asset path, or `selected` |

Files are typed by extension: images and frame folders, meshes (fbx, obj, glb/gltf, stl, usd*), `.blend`, splats and point clouds (`.spz`, `.splat`, `.ksplat`, `.ply`), video, and URLs (linked, not downloaded). Anything else is still attached and tagged `file`. A missing path is noted, not fatal.

### Level Instances

Name a Level Instance (or type `selected`) and on Run the worker asks the open Unreal Editor, through its MCP server (**Editor MCP URL**, default `http://127.0.0.1:8000/mcp`), to export that instance's static meshes as a GLB in its local space. It's added as a mesh reference, and its size in cm goes into the brief.

- Huge flat planes (ocean, ground) are left out and named in the brief.
- Nested Level Instances aren't exported yet; the brief lists them.
- The level isn't changed. Refuses during Play In Editor.
- Needs the Model Context Protocol, Editor Toolset, Python Editor Script Plugin and glTF Exporter plugins enabled.

## Providers

| Provider | What runs |
| --- | --- |
| Claude Code CLI | `claude -p`. Install Claude Code and sign in. |
| Anthropic API | Messages API with `ANTHROPIC_API_KEY` or a stored key. |
| OpenAI Codex CLI | `codex exec`. Install Codex and sign in. |
| OpenAI API | Chat Completions with `OPENAI_API_KEY` or a stored key. |
| Hermes Agent CLI | `hermes -z PROMPT -m MODEL`, plus `--provider` / `--skills` when set. |
| External agent / Grok Bot | Writes a job folder to the inbox and waits (see below). |
| Custom command | Your program and arguments (no shell), with placeholders. |

CLI and API providers reply with JSON, `{"done": false, "notes": "...", "script": "import bpy ..."}`. The worker runs the script in Blender, renders previews and sends them back, up to **Model calls** times (default 4). `done: true`, or the last call, exports.

### API keys

Environment variables win. Otherwise keys are stored for your OS account (DPAPI on Windows, Keychain on macOS, Secret Service on Linux). Keys never go into job folders, prompts, logs or errors.

```bash
python scripts/llm_modeler_secrets.py set anthropic   # reads the key from stdin
python scripts/llm_modeler_secrets.py status
python scripts/llm_modeler_secrets.py clear anthropic
```

## Blender

- **Headless** (default) starts a separate Blender and never touches the file you have open.
- **Blender MCP socket** talks to the [Blender MCP addon](https://github.com/ahujasid/blender-mcp) on `127.0.0.1:9876` and **replaces the scene in that Blender**. Save first.

Set **Blender path** or `BLENDER_PATH`; otherwise it searches `PATH` and common install locations.

Card settings: units (centimeters matches Unreal), pivot (bottom center, bounds center, world origin or as modeled), poly budget (0 = no limit; decimates on export if over), name and export format (GLB, FBX or both; a GLB is always written for the canvas).

## Job folder contract

Used by **External agent / Grok Bot** and **Custom command**. Inbox: `%LOCALAPPDATA%\LLMModeler\inbox` (Windows), `~/Library/Application Support/LLMModeler/inbox` (macOS), `~/.local/state/llm-modeler/inbox` (Linux), or **Inbox** / `LLM_MODELER_INBOX`. `LATEST.txt` holds the newest job path.

```text
job/
  brief.md          instructions for the agent
  manifest.json     references and settings (llm-modeler-job/1)
  references/       copied reference files
  output/Name.glb   required
  output/Name.fbx   when export is FBX or both
  output/Name.blend editable scene
  previews/*.png
  result.json       written by the agent
  DONE              empty, written after result.json
  CANCEL            written by the worker; stop if present
  log.txt
```

`manifest.json` lists each reference (`type`, `path`, `source`, `notes`, `missing`) plus `poly_budget`, `units`, `target_size`, `pivot`, `name`, `export_format` and `blender.path`.

`result.json`, with paths relative to the job folder:

```json
{"ok": true, "mesh": "output/Name.glb", "fbx": "output/Name.fbx", "blend": "output/Name.blend", "previews": ["previews/final.png"], "log": "what you did"}
```

On failure write `{"ok": false, "error": "why"}`, then `DONE`. The worker waits until `DONE` or **Wait (minutes)**. Never write keys or passwords into the folder.

Custom command placeholders (quote them): `{job_dir}` `{manifest}` `{brief_file}` `{prompt_file}` `{output_mesh}` `{output_fbx}` `{output_blend}` `{output_dir}` `{previews_dir}` `{blender}` `{model}` `{name}`. Example: `agent --job "{job_dir}"`.

## Develop

```text
manifest.json                      plugin manifest
dist/index.js                      LLM Modeler and Status cards
schemas/, worker-specs/            services and worker Canvas runs
scripts/llm_modeler_worker.py      job loop
scripts/llm_modeler_job.py         job folder and reference types
scripts/llm_modeler_providers.py   provider calls
scripts/llm_modeler_blender.py     Blender launch; blender_driver.py runs inside it
scripts/llm_modeler_unreal.py      Editor MCP client and Level Instance export
scripts/llm_modeler_secrets.py     key storage; llm_modeler_redact.py redaction
tests/
```

```bash
python -m unittest discover -s tests
node --check dist/index.js
```

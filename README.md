# LLM Modeler for Unreal Canvas

An Unreal Canvas card that models a mesh in Blender from as much reference as you can wire in, then returns a GLB the canvas can import like a Meshy result.

It needs Unreal Canvas 0.21.0 or later (plugin API 1). The worker uses only the Python standard library. Blender is a separate install. Generation spends whatever the provider you pick charges, and only when you press Run.

## Install

1. Open **Settings → Extensions → Install → From a git repository**.
2. Paste:

   `https://github.com/eswitzer07/llm-modeler-unreal-canvas.git`

3. Set **Release tag** to `v0.1.0` and select **Install**.
4. Under **Installed → Plugins**, find **LLM Modeler** and select **Allow**.

An empty release tag follows the default branch. To try a copy without Git, put this folder in the plugins folder **Settings → Extensions** names (`%APPDATA%\com.epicgames.unrealcanvas\plugins` on Windows) and select **Allow**.

## Quick start

In a graph:

1. Add **Toolbox → Viewport Snapshot** and run it. Use Viewport Snapshot, not Viewport Render (that one starts Play In Editor).
2. Add **LLM Modeler** (right-click, or **Insert → LLM Modeler**).
3. Wire the snapshot into **Viewport snapshot**. Wire any other images into the angle pins, and a mesh into **Mesh**.
4. Write a brief. The card shows the provider and model that the next Run will use.
5. Press **Run** once.
6. The **Mesh** output is a GLB. Open it in the viewer and choose **Import to Content Browser**. Unrigged meshes import as Static Meshes. The FBX and the `.blend` are written next to the GLB on disk.

Canvas cards on the outer canvas have no pins. Reference wiring belongs in the graph. On a card by itself, use the brief and **Extra files** (one path or URL per line).

A Mesh toolshelf entry, **LLM Modeler (Blender)**, accepts one picture plus the same settings. The graph node is the one that takes the full reference set.

## What you can feed it

Six image pins, three mesh pins, one video pin, and a files pin. The files pin and **Extra files** take any number of paths or URLs, one per line. Arrays are accepted when Canvas sends them.

| Kind | How it is recognized |
| --- | --- |
| Images | png, jpg, webp, and the usual still formats, including a folder of frames |
| Meshes | fbx, obj, glb/gltf, stl, usd/usda/usdc/usdz, and a mesh `.ply` |
| Blender | `.blend` |
| Splats and point clouds | `.spz`, `.splat`, `.ksplat`, Gaussian `.ply`, other `.ply` point clouds |
| Video | mp4, mov, webm, and the usual containers |
| URLs | stored as links, not downloaded |
| Anything else | copied and tagged `file` (or `text`) with the extension noted |

A missing path is recorded as missing. It does not fail the job. Unknown bytes are still attached.

## Providers

The card shows the provider and model before you run. One Run is one job. The node refuses a Canvas live loop.

| Provider | What runs |
| --- | --- |
| Claude Code CLI | `claude -p` with the turn on stdin. Install Claude Code and sign in. |
| Anthropic API | Messages API. Set `ANTHROPIC_API_KEY` or store a key (below). Set the model name. |
| OpenAI Codex CLI | `codex exec`. Install Codex and sign in. |
| OpenAI API | Chat completions. Set `OPENAI_API_KEY` or store a key. Set the model name. |
| Hermes Agent CLI | `hermes -z PROMPT -m MODEL`, plus `--provider` and `--skills` when those fields are set. |
| External agent / Grok Bot | Writes a job folder into the inbox and waits. No model call from this plugin. |
| Custom command | One program and its arguments, not a shell. Placeholders below. |

CLI and API providers do not get a free shell. Each call must answer with JSON:

```json
{"done": false, "notes": "what changed", "script": "import bpy\n..."}
```

The worker runs that script in Blender, renders previews, and sends the result back, up to **Model calls** (default 4). `done: true` exports. The last call exports anyway.

API calls attach PNG, JPEG, WebP, and GIF references under 4 MB (up to 6). Larger files stay as paths in the job folder.

### Keys

Environment variables win and are never written to disk by this plugin. Otherwise the key is stored for this OS account: DPAPI on Windows, the login Keychain on macOS, Secret Service (`secret-tool`) on Linux.

```bash
python scripts/llm_modeler_secrets.py set anthropic
python scripts/llm_modeler_secrets.py set openai
python scripts/llm_modeler_secrets.py status
python scripts/llm_modeler_secrets.py clear anthropic
```

`set` reads the key from stdin, not from the command line. **LLM Modeler Status** reports set or unset. It does not print the key. Keys are not copied into job folders, prompts, logs, or error text.

## Level Instances from the open level

Set **Level Instance** on the card, or wire text into the **Level Instance** pin, to an actor label, a World asset path, or `selected` (the Level Instances selected in the level, or any selected actors). On Run, the worker connects to the Unreal Editor's MCP server (**Editor MCP URL**, `http://127.0.0.1:8000/mcp` by default), runs one Python script there that exports the static meshes of the instance's World asset to a GLB with Unreal's glTF exporter, in the instance's local space and without textures, and adds it as a mesh reference. A flat plane far wider than everything else (an ocean or ground plane) is left out. Nested Level Instances are not included yet; the brief names them. The brief gets a line with the blockout's size in cm. The level is not changed; an unloaded instance is loaded for the export.

It needs the Model Context Protocol, Editor Toolset and Python Editor Script Plugin plugins in the editor, and Unreal's glTF Exporter. It refuses while Play In Editor runs.

## Blender

Headless is the default. It starts a separate Blender and does not edit the file you have open. MCP mode is opt-in: it talks to the [Blender MCP addon](https://github.com/ahujasid/blender-mcp) on `127.0.0.1:9876` (JSON `execute_code` / `ping`) and **replaces the scene in that Blender**. Save first.

Set **Blender path**, or `BLENDER_PATH`. If both are empty, the worker looks for `blender` on `PATH`, the usual Program Files / `Blender.app` / `/usr/bin/blender` installs, and `A:\blender-5.2.3-windows-x64\blender-5.2.3-windows-x64\blender.exe`.

The scene unit is the unit on the card (centimeters matches Unreal). The GLB is exported through Blender's glTF exporter so a real-world height stays a real-world height when Unreal imports it. FBX is written beside it when the export is FBX or both. The canvas mesh pin is always the GLB, which is the file Meshy-style mesh nodes hand back.

Pivot: bottom center on the ground, bounding-box center, origin left at the world origin, or as modeled. A poly budget of 0 means no limit. On export, a mesh that is still over the budget is decimated toward it.

## Job folder contract

External agents and the custom command finish a folder. The inbox default is `%LOCALAPPDATA%\LLMModeler\inbox` on Windows, `~/Library/Application Support/LLMModeler/inbox` on macOS, and `$XDG_STATE_HOME/llm-modeler/inbox` (or `~/.local/state/llm-modeler/inbox`) on Linux. Set **Inbox** or `LLM_MODELER_INBOX`. `LATEST.txt` in the inbox is the newest job path.

```text
job/
  brief.md            human-readable instructions (same contract as this section)
  manifest.json       machine-readable contract, version llm-modeler-job/1
  references/         copied files; manifest paths are relative
  output/Name.glb     required for the canvas
  output/Name.fbx     when export is fbx or both
  output/Name.blend   the editable scene
  previews/*.png
  result.json         written by the agent
  DONE                empty file, written after result.json
  CANCEL              written by the worker when the run is cancelled; stop if you see it
  log.txt
```

`manifest.json` lists every reference as `type`, `path`, `source`, `notes`, and `missing`. Types are `image`, `image_sequence`, `mesh`, `blend`, `splat`, `point_cloud`, `video`, `text`, `url`, and `file`. It also lists `poly_budget` (`null` means none), `units`, `target_size`, `pivot`, `name`, `export_format`, and `blender.path`.

`result.json`:

```json
{
  "ok": true,
  "mesh": "output/Name.glb",
  "fbx": "output/Name.fbx",
  "blend": "output/Name.blend",
  "previews": ["previews/final.png"],
  "log": "what you did"
}
```

Paths are relative to the job folder. Failure is `{"ok": false, "error": "why"}`. Then write `DONE`. If `CANCEL` appears, stop without another model call.

Do not read environment variables. Do not write API keys, tokens, or passwords into the folder, the blend file, or `result.json`.

Custom command placeholders (quote them; the command is not run in a shell): `{job_dir}` `{manifest}` `{brief_file}` `{prompt_file}` `{output_mesh}` `{output_fbx}` `{output_blend}` `{output_dir}` `{previews_dir}` `{blender}` `{model}` `{name}`.

Example: `agent --job "{job_dir}"`. The command should follow this contract. The worker waits until `DONE` or `result.json`, or until **Wait (minutes)**.

Grok Bot has no public API. Point it at the inbox. The job folder is the whole assignment.

## How the mesh gets back into Unreal

The worker writes a GLB and returns `glb_path`. The mesh service maps that field to the mesh output (`"mesh": "glb_path"`), the same mapping as the Meshy Canvas extension. The graph card returns `outputFilePaths: { "output.glb": <path> }`, which is how Meshy's Text to 3D, Multi-View, Remesh, and Retexture nodes hand a model to Canvas. Canvas shows the mesh on the card. **Import to Content Browser** (Epic's mesh route) imports an unrigged file as a Static Mesh. The FBX and `.blend` stay beside the GLB for a manual import or for more editing.

## Develop

```text
manifest.json                 plugin manifest (Canvas plugin API 1)
schemas/                      provider, model, and services Canvas lists
worker-specs/                 the Python worker Canvas runs
scripts/llm_modeler_worker.py job loop
scripts/llm_modeler_job.py    job folder and reference types
scripts/llm_modeler_providers.py
scripts/llm_modeler_blender.py
scripts/blender_driver.py     runs inside Blender
scripts/llm_modeler_secrets.py
scripts/llm_modeler_redact.py
dist/index.js                 LLM Modeler and Status cards
tests/                        python -m unittest
```

```bash
python -m unittest
node --check dist/index.js
```

## What was checked without Unreal

The worker tests cover job folders, reference types, provider commands, and secret redaction. They do not start Blender or call a provider. This environment has no Unreal Engine 5.9 install, so the plugin was not loaded in the editor, and a mesh was not imported into a level. The return path is the one in the published Meshy Unreal Canvas extension. A public Rodin *Canvas* extension was not found; Rodin's Unreal plugin is a conventional editor plugin, not a Canvas `manifest.json` package.

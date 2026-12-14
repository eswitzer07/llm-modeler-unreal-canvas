# Changelog

## [0.2.4] - 2026-12-14

- Faster Claude Code CLI calls: `claude -p` now runs as a plain completion (no tools, user MCP servers, settings, memory or session persistence) with its own system prompt, instead of the full agent (about 12 minutes per call before). Subscription login still works.
- The CLI model call and the user's Blender script run in the job folder, so the brief's relative `references/...` paths load (the Level Instance blockout GLB never imported before).
- Fix: blank grey previews on large models. The preview camera's clip range now fits the model's size.

## [0.2.3] - 2026-12-14

- Fix: "The command timed out" on CLI provider calls. CLI model calls now get 15 minutes (was 120 s) and Anthropic/OpenAI API calls 10 minutes.
- Fix: the worker now reads CLI and Blender output while waiting, so a long reply no longer fills the pipe and stalls until the time limit. A timeout kills and reaps the process with a clear message.

## [0.2.2] - 2026-12-14

- Fix: mesh service failed schema validation (meshMetadata.multiview must be "images"), so the LLM Modeler route never loaded.

## [0.2.1] - 2026-12-14

- Fix: a Level Instance exported an empty GLB. Unreal's glTF exporter skips actors inside a Level Instance's sub-level when given the open level, so each Level Instance now exports from its own World asset, in the instance's local space. A selection of plain actors still exports from the open level.
- Flat planes far wider than the rest (an ocean or ground plane) are left out of the blockout and its size, and named in the brief.
- An export with no geometry (under 1 KB) fails with a message instead of passing an empty file on.
- Several selected Level Instances export one GLB each.

## [0.2.0] - 2026-12-14

- Level Instance input. Name a Level Instance (actor label or World asset path), or type `selected`, in the card's **Level Instance** field or wire text into its **Level Instance** pin. On Run the worker asks the open Unreal Editor, through its MCP server, to export the static meshes inside it as one GLB, and adds it as a mesh reference with its size in cm. The level is not changed.
- The mesh service now passes the mesh, video, files, extra image pins and the reference bundle to the worker.

## [0.1.0] - 2026-12-14

- First release. LLM Modeler sends reference images, meshes, splats, video, and notes to a Blender modeling job and returns a GLB to the canvas the same way Meshy does.

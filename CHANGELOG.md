# Changelog

## [0.2.0] - 2026-12-14

- Level Instance input. Name a Level Instance (actor label or World asset path), or type `selected`, in the card's **Level Instance** field or wire text into its **Level Instance** pin. On Run the worker asks the open Unreal Editor, through its MCP server, to export the static meshes inside it as one GLB, and adds it as a mesh reference with its size in cm. The level is not changed.
- The mesh service now passes the mesh, video, files, extra image pins and the reference bundle to the worker.

## [0.1.0] - 2026-12-14

- First release. LLM Modeler sends reference images, meshes, splats, video, and notes to a Blender modeling job and returns a GLB to the canvas the same way Meshy does.

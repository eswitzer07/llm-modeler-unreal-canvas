import { createElement as h } from "react";
import {
  registerNodeKind, baseNode, pin, runWorkerJob,
  ParamRow, CustomSelect, NumericParamInput, inputStyle, useParamHelpers,
} from "@merlin/plugin-api";

// Mesh results follow Meshy's graph adapter: the worker returns glb_path, and the card hands Canvas
// outputFilePaths["output.glb"]. Unreal Canvas then shows the mesh and can import it to the content browser.
const COLOR = "#e8a54b";

const PROVIDERS = [
  { value: "claude-cli", label: "Claude Code CLI" },
  { value: "anthropic", label: "Anthropic API" },
  { value: "codex-cli", label: "OpenAI Codex CLI" },
  { value: "openai", label: "OpenAI API" },
  { value: "hermes", label: "Hermes Agent CLI" },
  { value: "external", label: "External agent / Grok Bot" },
  { value: "custom", label: "Custom command" },
];
const DEFAULT_MODELS = {
  "claude-cli": "claude-sonnet-4-5",
  anthropic: "claude-sonnet-4-5",
  "codex-cli": "",
  openai: "gpt-4.1",
  hermes: "",
  external: "",
  custom: "",
};
const UNITS = [
  { value: "meters", label: "Meters" },
  { value: "centimeters", label: "Centimeters (Unreal)" },
  { value: "millimeters", label: "Millimeters" },
];
const PIVOTS = [
  { value: "base", label: "Bottom center on the ground" },
  { value: "center", label: "Bounding-box center" },
  { value: "origin", label: "Origin at the world origin, mesh stays" },
  { value: "as_modeled", label: "Leave the pivot as modeled" },
];
const FORMATS = [
  { value: "both", label: "GLB and FBX" },
  { value: "glb", label: "GLB" },
  { value: "fbx", label: "FBX (a GLB is still written for the canvas)" },
];
const BLENDER_MODES = [
  { value: "headless", label: "Headless Blender" },
  { value: "mcp", label: "Blender MCP socket" },
];
const DEFAULTS = {
  prompt: "",
  style_notes: "",
  provider: "claude-cli",
  model: "claude-sonnet-4-5",
  poly_budget: 0,
  units: "centimeters",
  target_size: 0,
  pivot: "base",
  name: "Model",
  export_format: "both",
  max_iterations: 4,
  blender_mode: "headless",
  blender_path: "",
  extra_files: "",
  hermes_provider: "",
  hermes_skills: "",
  custom_command: "",
  inbox: "",
  wait_minutes: 60,
  mcp_host: "127.0.0.1",
  mcp_port: 9876,
  level_instance: "",
  editor_mcp_url: "http://127.0.0.1:8000/mcp",
};

const IMAGE_PINS = [
  ["image", "Viewport snapshot"],
  ["image_2", "Concept art"],
  ["image_3", "Angle"],
  ["image_4", "Angle"],
  ["image_5", "Angle"],
  ["image_6", "Angle"],
];
const MESH_PINS = [
  ["mesh_1", "Mesh"],
  ["mesh_2", "Mesh"],
  ["mesh_3", "Mesh"],
];

function shown(params) {
  return { ...DEFAULTS, ...params };
}

function providerLabel(value) {
  const found = PROVIDERS.find((item) => item.value === value);
  return found ? found.label : value;
}

function runLine(params) {
  const model = String(params.model || "").trim() || "provider default";
  const calls = params.provider === "external" || params.provider === "custom"
    ? `Waits up to ${params.wait_minutes} minutes.`
    : `Up to ${params.max_iterations} model calls.`;
  return `Next run: ${providerLabel(params.provider)} · ${model}. Blender ${params.blender_mode}. ${calls} ` +
    "Press Run once. This node does not run in a live loop.";
}

const note = (text) => h("p", {
  style: { margin: 0, fontSize: 12, lineHeight: 1.45, color: "var(--color-text-secondary)" },
}, text);

function collect(value, made, out) {
  if (value == null || value === "") return;
  if (Array.isArray(value)) {
    value.forEach((item) => collect(item, made, out));
    return;
  }
  if (typeof Blob !== "undefined" && value instanceof Blob) {
    const url = URL.createObjectURL(value);
    made.push(url);
    out.push(url);
    return;
  }
  if (typeof value === "string") {
    out.push(value);
    return;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    out.push(String(value));
    return;
  }
  if (typeof value === "object") {
    if (typeof value.path === "string") out.push(value.path);
    else if (typeof value.url === "string") out.push(value.url);
    else {
      try { out.push(JSON.stringify(value)); } catch { /* an unknown value is skipped only if it cannot be serialized */ }
    }
  }
}

function stageAll(inputs, made) {
  const staged = {};
  Object.entries(inputs || {}).forEach(([key, value]) => {
    const items = [];
    collect(value, made, items);
    if (items.length === 1) staged[key] = items[0];
    else if (items.length) staged[key] = items;
  });
  return staged;
}

function Editor({ node, canvasId }) {
  const { setParam, readOnly } = useParamHelpers(canvasId, node.id, node.pins);
  const p = shown(node.params);
  const row = (label, key, control) => h(ParamRow, { label, paramKey: key }, control);
  const text = (key, placeholder, extra = {}) => h("input", {
    value: p[key] ?? "", placeholder, style: { ...inputStyle, width: "100%" },
    onChange: (event) => setParam(key, event.target.value), ...extra,
  });
  return h("fieldset", { disabled: readOnly, style: { border: 0, padding: 0, margin: 0, display: "grid", gap: 6 } },
    note(runLine(p)),
    row("Brief", "prompt", h("textarea", {
      value: p.prompt, rows: 4, maxLength: 8000, placeholder: "What to model. A wired prompt replaces this.",
      style: { ...inputStyle, width: "100%", resize: "vertical" },
      onChange: (event) => setParam("prompt", event.target.value),
    })),
    row("Style", "style_notes", h("textarea", {
      value: p.style_notes, rows: 2, maxLength: 2000, placeholder: "Clean game mesh, hard surface, materials",
      style: { ...inputStyle, width: "100%", resize: "vertical" },
      onChange: (event) => setParam("style_notes", event.target.value),
    })),
    row("Level Instance", "level_instance", text("level_instance",
      "Actor label, World path, or 'selected'. A wired value replaces this.")),
    p.level_instance && note("On Run, the static meshes in this Level Instance are exported from the open " +
      "Unreal level as one GLB blockout reference. The level is not changed."),
    p.level_instance && row("Editor MCP URL", "editor_mcp_url", text("editor_mcp_url", "http://127.0.0.1:8000/mcp")),
    row("Provider", "provider", h(CustomSelect, {
      value: p.provider, options: PROVIDERS, onChange: (value) => {
        const previous = DEFAULT_MODELS[p.provider];
        setParam("provider", value);
        if (!p.model || p.model === previous) setParam("model", DEFAULT_MODELS[value] || "");
      },
    })),
    row("Model", "model", text("model", "Blank uses the provider's default")),
    p.provider === "hermes" && row("Hermes provider", "hermes_provider", text("hermes_provider", "Optional --provider")),
    p.provider === "hermes" && row("Hermes skills", "hermes_skills", text("hermes_skills", "Optional --skills")),
    p.provider === "custom" && row("Command", "custom_command", text("custom_command", "agent --job \"{job_dir}\"")),
    (p.provider === "external" || p.provider === "custom") && row("Inbox", "inbox", text("inbox", "Blank uses the LLM Modeler inbox")),
    (p.provider === "external" || p.provider === "custom") && row("Wait (minutes)", "wait_minutes", h(NumericParamInput, {
      value: p.wait_minutes, min: 1, max: 240, step: 1, integer: true, ariaLabel: "Wait minutes",
      onCommit: (value) => setParam("wait_minutes", value),
    })),
    row("Poly budget", "poly_budget", h(NumericParamInput, {
      value: p.poly_budget || undefined, placeholder: "No limit", min: 1, max: 2000000, step: 500, integer: true,
      ariaLabel: "Poly budget", onCommit: (value) => setParam("poly_budget", value),
      onClear: () => setParam("poly_budget", 0),
    })),
    row("Units", "units", h(CustomSelect, { value: p.units, options: UNITS, onChange: (value) => setParam("units", value) })),
    row("Height", "target_size", h(NumericParamInput, {
      value: p.target_size || undefined, placeholder: "As modeled", min: 0, max: 100000, step: 1, ariaLabel: "Height",
      onCommit: (value) => setParam("target_size", value), onClear: () => setParam("target_size", 0),
    })),
    row("Pivot", "pivot", h(CustomSelect, { value: p.pivot, options: PIVOTS, onChange: (value) => setParam("pivot", value) })),
    row("Name", "name", text("name", "Model")),
    row("Export", "export_format", h(CustomSelect, {
      value: p.export_format, options: FORMATS, onChange: (value) => setParam("export_format", value),
    })),
    p.provider !== "external" && p.provider !== "custom" && row("Model calls", "max_iterations", h(NumericParamInput, {
      value: p.max_iterations, min: 1, max: 12, step: 1, integer: true, ariaLabel: "Model calls",
      onCommit: (value) => setParam("max_iterations", value),
    })),
    row("Blender", "blender_mode", h(CustomSelect, {
      value: p.blender_mode, options: BLENDER_MODES, onChange: (value) => setParam("blender_mode", value),
    })),
    row("Blender path", "blender_path", text("blender_path", "Blank detects an install")),
    p.blender_mode === "mcp" && row("MCP host", "mcp_host", text("mcp_host", "127.0.0.1")),
    p.blender_mode === "mcp" && row("MCP port", "mcp_port", h(NumericParamInput, {
      value: p.mcp_port, min: 1, max: 65535, step: 1, integer: true, ariaLabel: "MCP port",
      onCommit: (value) => setParam("mcp_port", value),
    })),
    row("Extra files", "extra_files", h("textarea", {
      value: p.extra_files, rows: 3, placeholder: "One path or URL per line. Splats, blends, and anything else.",
      style: { ...inputStyle, width: "100%", resize: "vertical" },
      onChange: (event) => setParam("extra_files", event.target.value),
    })),
    note("Wire Viewport Snapshot, concept art, meshes, video, and file paths in a graph. Unknown files are copied " +
      "into the job and labeled, not rejected. Headless Blender does not touch the scene you have open. " +
      "MCP mode runs inside the Blender listening on the addon port and replaces that scene."),
  );
}

function inputPins() {
  return [
    pin("prompt", "text", "input", { label: "Brief" }),
    pin("style", "text", "input", { label: "Style" }),
    ...IMAGE_PINS.map(([id, label]) => pin(id, "image", "input", { label })),
    ...MESH_PINS.map(([id, label]) => pin(id, "mesh", "input", { label })),
    pin("video", "video", "input", { label: "Video" }),
    pin("files", "text", "input", { label: "Files and URLs" }),
    pin("level_instance", "text", "input", { label: "Level Instance" }),
  ];
}

registerNodeKind({
  kind: "llmModeler.model",
  editor: Editor,
  meta: {
    label: "LLM Modeler",
    color: COLOR,
    category: "Generate",
    description: "Model a game-ready mesh in Blender from images, meshes, splats, video, and a brief, " +
      "using Claude, Codex, Hermes, or an external agent. Returns a GLB to the canvas.",
  },
  factory: (position = { x: 0, y: 0 }) => baseNode("llmModeler.model", "LLM Modeler", position, [
    ...inputPins(),
    pin("mesh", "mesh", "output", { label: "Mesh" }),
    pin("preview", "image", "output", { label: "Preview" }),
    pin("log", "text", "output", { label: "Log" }),
  ], { ...DEFAULTS }),
  traits: { isGeneration: true, canvasPlacement: true },
  adapter: {
    handles: ["llmModeler.model"],
    async run({ node, inputs, signal, onProgress, canvasId, requireReviewedModels, live }) {
      if (live) throw new Error("Run LLM Modeler once, outside the live loop.");
      const made = [];
      try {
        const staged = stageAll(inputs, made);
        const params = shown(node.params);
        if (typeof staged.prompt === "string" && staged.prompt.trim()) params.prompt = staged.prompt.trim();
        if (typeof staged.style === "string" && staged.style.trim()) params.style_notes = staged.style.trim();
        if (typeof staged.level_instance === "string" && staged.level_instance.trim()) {
          params.level_instance = staged.level_instance.trim();
        }
        delete staged.level_instance;
        params.reference_bundle = JSON.stringify(staged);
        const result = await runWorkerJob("llm-modeler-mesh", { inputs: staged, params }, {
          signal, onProgress, canvasId, nodeId: node.id, requireReviewedModels,
        });
        const mesh = result.mesh || result.glb_path;
        if (!mesh) throw new Error(result.log || "LLM Modeler did not return a mesh.");
        const files = { "output.glb": mesh };
        const preview = result.preview || result.preview_path;
        if (preview) files.preview = preview;
        return { outputFilePaths: files, outputValues: { log: result.log || "" } };
      } finally {
        made.forEach((url) => URL.revokeObjectURL(url));
      }
    },
  },
});

registerNodeKind({
  kind: "llmModeler.status",
  editor: () => note("Shows the detected Blender path, whether the Blender MCP port is open, and whether an API key is stored. Keys are not displayed."),
  meta: {
    label: "LLM Modeler Status",
    color: COLOR,
    category: "Custom",
    description: "Show the detected Blender install, the Blender MCP port, and whether API keys are stored.",
  },
  factory: (position = { x: 0, y: 0 }) => baseNode(
    "llmModeler.status", "LLM Modeler Status", position, [pin("text", "text", "output")], {},
  ),
  traits: { isGeneration: true, canvasPlacement: true },
  adapter: {
    handles: ["llmModeler.status"],
    async run({ node, signal, onProgress, canvasId, requireReviewedModels, live }) {
      if (live) throw new Error("Run LLM Modeler Status once, outside the live loop.");
      const result = await runWorkerJob("llm-modeler-status", { inputs: {}, params: {} }, {
        signal, onProgress, canvasId, nodeId: node.id, requireReviewedModels,
      });
      return { outputValues: { text: result.text } };
    },
  },
});

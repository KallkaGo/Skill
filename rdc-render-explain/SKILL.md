---
name: rdc-render-explain
description: Analyze RenderDoc .rdc captures read-only with rdc_fusion. Explain frame passes, Draw or Dispatch inputs and outputs, pixel changes, resource origins, and shader algorithms. Generate offline HTML reports on request. Not for capturing frames, standalone decompilation, or replay with replacements.
---

# Start with the rendering question

Identify the moment, region, or data the user cares about. If you already have an event, coordinates, a selection, or a reliable evidence file, start there rather than scanning the frame. **The claim determines how far to investigate. The reader determines what to deliver.** A one-sentence answer may require tracing several resources; one before-and-after comparison may suffice for a page of changes.

Choose the check that best distinguishes competing explanations. If key evidence is missing, investigate within the authorized scope without waiting for the user to name a tool. Stop when the evidence answers the question across the requested scope. If it cannot, say what is missing and which conclusion it affects. Do not widen the investigation to fill a report or substitute an overview for a requested close examination.

## Match the evidence to the claim

- **What was bound?** Check the actual stages, slots, resources, and read/write configuration for this call. A binding does not prove access. A sample instruction does not prove that this pixel took that branch.
- **What changed?** Compare the same subresource against the immediately preceding action. To explain the rendering sequence, first inspect color, grayscale depth, and stencil regions. An unchanged preview does not rule out a write. Use `--diff native` for subtle changes and pixel history to explain acceptance or rejection. Neither cumulative output nor geometric coverage isolates this call's changes.
- **Why does it look this way?** Check whether the effect was already present, which write produced the relevant data, and whether later calls consumed that version and preserved the effect until the observation point. Choose control locations, test records, resource usage, or shader math as needed. If there is no pixel to inspect, check the actual data ranges read and written.

These are evidence requirements for different claims, not three mandatory phases. Do not assume the object, pass, main color slot, or shader implementation. Samples, similar draws, and automatic image choices are leads. If they miss, return to the action index, resource versions, or actual region before ruling out unusual calls.

## Choose a tool

In the guides, replace `<tool>` with the absolute path to this skill's `scripts/rdc.py` and `<out>` with the absolute task directory. For direct MCP queries, use the `capture_id` opened and verified on this connection. Read only the sections needed:

- [Frame index and bindings](references/frame.md): use `scan` for a whole frame and `inspect --eids` for known events. Answer simple value or binding questions directly.
- [Pixels and selections](references/region.md): use `trace` for known coordinates and `mark` only when a reader needs to select a location.
- [Resource origins and consumers](references/contributions.md): follow actual reads and writes. Check versions across copies, clears, and overwrites.
- [Comparisons and reports](references/report.md): if attachments and adjacent actions are known, specify comparisons with `report --details`. Use `--auto-io` to fill in this call's reads and writes. Name an explicit target rather than relying on automatic selection.
- [Multi-event studies](references/study.md): keep all comparisons, then sample points only where the cause needs explaining. Investigate only new events on follow-up and combine multiple `--study` inputs for the final report. Routine nodes can use generated facts.
- [Shader algorithms](references/shader.md): for detailed analysis, reconstruct the calculations that determine the result. Separate formulas, pipeline state, and inferred purpose. Reconstruct every specified program in full only when full source is explicitly requested.

## Replay and delivery

When discussing or editing this skill, do not enumerate, open, or replay RDC files. Bind a capture only for authorized analysis. Do not inject, modify resources or shaders, or upload private data. Reuse sufficient results unless the user asks for a fresh check. In strictly offline mode, use existing material only.

[Connection, caching, and recovery](references/replay.md): default to `analysis/<capture-name>/` in the current workspace. Do not overwrite previous results. For “start from scratch” or “disable caching,” isolate prior reports, evidence, and caches in a fresh empty directory. Reuse that directory and `--cache-dir` within the run rather than passing `--no-cache` on every command. Honor explicit flags and no-write requests.

Use the user's language for the answer and all authored report text unless they request another language. For Chinese reports pass `--lang zh` to **every** `rdc.py` command in the run. Otherwise use the English interface (default) and write explanations in the requested language. Keep identifiers, code, and quoted evidence intact.

Lead with the finding, then cite the events, resources, or code that let the reader verify it. Use a few chapters for a frame's visual progression. Group local results by call, keeping its MRTs and depth/stencil together. Show only verified reconstructed HLSL in reports. Check the current evidence, images, and requested scope. Mention only limitations that affect the answer; omit internal review labels.

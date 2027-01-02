---
name: shader-reconstruction
description: Reconstruct readable HLSL from DXBC or DXIL using local Ruri and optional Unity metadata. Trace key calculations or a complete shader to original lines. Use for standalone bytecode or specific events and shader stages in a RenderDoc .rdc capture. Read-only by default.
---

# Reconstruct a shader

For “How does this effect work?”, deliver **readable HLSL for the key calculations**. For a request for full source, cover the entire entry point, branches, and outputs. If the user wants only the decompiler output, stop after Ruri. Keep the raw decompilation, symbol-named version, and reviewed reconstruction separate locally. Show only the reconstruction in RDC reports.

**Write the reconstruction yourself in the current Codex session.** The scripts prepare, check, and reuse material. A worklist or a renamed shader alone does not fulfill a reconstruction request. Do not start another model or send code or captures to external services.

Use the user's language for explanations, new section titles, and new explanatory HLSL comments unless they request another language. Keep identifiers, original source, verified cached code, and quotations intact. For Chinese worksheets, use `readable.py prepare --lang zh`; `slice` inherits the job language. The default for new standalone work is English.

For “disable caching” or “start from scratch,” do not read earlier worksheets or reconstruction libraries. For an RDC handoff, use this run's `--shader-cache-dir`, or its `--cache-dir` if no separate shader directory was specified, as `readable.py`'s `--cache-dir`. For a fresh standalone reconstruction, use an empty directory as the library. Only explicit `--no-cache` skips persistent reads and writes.

## Identify the input

- Prefer genuine source that matches the shader, and say where it came from. Decompilation needs actual binary data, not text disassembly exported from RenderDoc, even if the file ends in `.dxbc` or `.dxil`.
- For a capture, confirm the same capture, event ID (EID), and shader stage. Use `rdc-render-explain` when needed to identify the draw, session, and bindings. In Fusion GUI, check `list_backend_tools` first. If available, use `export_shader_raw_bytes` to export that EID and stage to a fresh path. Keep the export receipt, entry point, shader identity, and actual resource slots. If export is unavailable, use only verifiable evidence at hand. Distinguish pseudocode from decompiled source.
- For standalone bytecode, identify the format from the container. Without replay of that frame, do not claim to have verified runtime branches, EIDs, or resource IDs. Match symbols to the same shader; similar materials or filenames are insufficient.

## Run Ruri locally

Check the decompiler path only when needed. Prefer this run's `--ruri`, then `RURI_SHADER_DECOMPILER`. On Windows, check the saved user variable if the current process did not inherit it. Use a working path directly.

If no valid path is available, ask for both details together: “What is the full path to `Ruri.ShaderDecompiler.exe`? Should I use it once, or verify it and save it in your user environment for future runs?” Follow the [local runtime guide](references/ruri-runtime.md) to validate a new path or use a DLL. Save a path only with explicit consent. If the user supplies only a path, pass `--ruri` without changing settings.

Run `scripts/reconstruct.py`. It distinguishes SM5 bytecode from DXIL by the program chunk inside the DXBC container, checks the optional stage, and saves the unmodified decompilation as `shader.raw.hlsl` with its `reconstruction.json` receipt. Standalone input needs no Bread installation, system changes, or MCP connection.

## Reconstruct the calculation

Follow the [worksheet guide](references/readable.md) for the current work directory. **Start when the first program is ready.** Check `status` and whether cache hits cover the question. For independent programs you are authoring alone, write a `parts.json` per job and run `check --jobs` once. For variant references or shared work, claim each job with `next` and save it with `check --job`. Compare shared functions in `reuse.json` with differences in `changes.json`. After verification, write the changed calculations and current checks; the scripts generate citations. Similarity does not establish equivalence. Older worksheets still accept `shader.readable.hlsl` and `review.json` directly. Verify the complete worklist with `finish` or the RDC report.

1. **Work backward from outputs.** Start with `focus.txt` for required jobs. [Trace original lines](references/readable.md#trace-original-lines) for missing definitions. Slices help locate code, not rule it out. Preserve types, `precise`, literal precision, and bit casts. Find the actual coordinate spaces, samples, registers, constant offsets, and control conditions. Use the named version to recognize parameters and the raw version to check operations. Keep unknowns neutral and distinguish original symbols, metadata names, and reconstructed names.
2. **Rewrite by purpose.** Check the inputs, conditions, and precision of parallel components and repeated expressions before combining them into vectors. Extract repeated calculations into functions and pass differences as parameters. Comment on the reasons and limits. Preserve `precise`, multiplication and addition order, bit casts, channels, thresholds, and both branches. If XY both multiply by W but only X gets an aspect correction, write `precise float2 delta = directionXY * clipW;` followed by `delta.x *= aspectYOverX;`. Do not scale Y by that ratio.
3. **Check each function against the original.** Cite raw line ranges and exact expressions, plus the matching named lines if available. Check inputs, formulas, branches, and outputs, especially asymmetric lanes, endpoints, reversed conditions, and multiple render targets. Where possible, compare boundary and interior samples against the original. Retain the original expression when a discrepancy remains. Never cache a guess.
4. **Keep draw-specific facts in the report.** Only parameters and algorithms belong in reusable code. Take EIDs, SIDs, RIDs, material values, pixels, fixed-function state, and actual execution claims from the current capture. Preserve the chain from EID and stage to raw lines to bytecode instructions or exact bindings.

## State what was verified

Successful decompilation means Ruri produced readable HLSL. Compiling a snippet, compiling the full shader for its original target, matching the binding interface, and reproducing replay outputs are separate checks. Do not change registers or expressions to make code compile and present it as unmodified output.

Remain read-only by default. Only when the user asks about replacement compatibility, separately check full compilation for the matching target, bindings, and an authorized replay comparison of the same outputs. Do not apply a shader replacement without authorization. Keep the original and specific diagnostics if compilation fails.

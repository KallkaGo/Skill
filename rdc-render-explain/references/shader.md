# Work backward from shader outputs

Identify the output, channel, or unwritten pixel to explain. For the same EID, stage, and SID, trace the target assignment back through parameters and branches that affect the result. For an algorithm question, give the formula and actual values directly. For a report, put calculations in the node's `code` in an order readers can reproduce. Keep complete decompiled and renamed versions local for verification only.

**Explain fewer programs without cutting key calculations short.** For a shared stage and SID, explain the algorithm once using a representative event. For other events, add only differing parameters and branches. Use `debug_pixel` at a hit only if the exact branch, UV, or intermediate would change the answer and bindings, constants, and existing receipts cannot distinguish the alternatives. Address every program or path the user explicitly requested.

## Reconstruct key programs

When explaining an algorithm, **the current Codex instance** reconstructs the calculations that determine the result. Binding and change-location questions alone do not need reconstruction. If you found only an intermediate material write, follow actual consumers to the relevant calculations. Before DXBC/DXIL decompilation and reconstruction, read the local `shader-reconstruction/SKILL.md` and its `references/readable.md`. For separate installations, look under `$CODEX_HOME/skills` (default `~/.codex/skills`). Scripts perform deterministic tasks only and never call another model in the background.

Check for Ruri only when decompiling DXBC/DXIL. Prefer `--ruri` specified for this run, then `RURI_SHADER_DECOMPILER`. Without a valid path, follow the Ruri instructions in `shader-reconstruction/SKILL.md` to ask for a path and whether to save it. If `$env:LOCALAPPDATA\RenderDocMCPFusion\ruri\Ruri.ShaderDecompiler.exe` exists locally, offer it as a candidate. After validation, continue with `--ruri` for this task. Do not save the path without consent.

Do not ask for a Ruri path for image changes or bindings alone, when matching complete source exists, or for non-DX bytecode. Do not label other languages as HLSL.

1. Use [`shaders --targets`](report.md#provide-complete-shaders-per-draw) for needed EIDs and stages, or reuse a `study` with reconstruction enabled. Export scope and readable scope differ: `--targets` limits exports. In default `key` mode, `--key-shaders 48:vs 48:ps` requires those programs to be reconstructed without excluding other stages. For all requested source, cover every specified stage with `--readable full`. For local originals only, use `--readable off`; it does not disable decompilation.
2. For user-supplied metadata, first check the correspondence between plaintext bytecode and variants. Follow the worksheet guide above and pass `--metadata <paired-directory-or-index>`. If the actual variant is unknown, obtain the full original first. After pairing, run `prepare` offline from the study into a new directory and add `--reading-dir <new-directory>` to the final report command. Without reliable mapping, reconstruct from the original without guessing fields.
3. Once `<study-name>.media/reading/.worklist.sqlite` appears, follow `shader-reconstruction/references/readable.md` to check live `status`. Handle required items first, then select others by actual outputs and consumers. Publish ready key programs first without changing replay order. For required jobs missing from the reconstruction store, first inspect parallel components and matching formulas in `<job>/focus.txt`; `assist.json` lists all candidates. Check component order, precision, and dependencies against original lines. Candidates are neither reconstructions nor citations. Trace inputs, bit conversions, `precise`, control conditions, and all writes through the original. For missing intermediates, run `readable.py slice --work <work-dir> --job E48-ps --lines 73 96`. Slices may miss functions, multiline statements, and dynamic branches. Check the original for omitted code and unrecognized forms. When working alone on independent programs, write `parts.json` in each ready job's directory by ID and run `readable.py check --work <work-dir> --worker A --jobs E48-vs E48-ps` once. Recheck only `failed` items. For similar variant reuse or collaboration, use `next → check --job` and claim each job before writing. Keep uncertain expressions unchanged. Even on full cache hits, verify current bindings, constants, and images per draw. Explain only current evidence in node `code`.
4. For reports, `report --study` or `report --shaders` automatically rechecks and embeds results. Inspect `reading_plan.warnings`, `readable_programs`, `named_programs`, and `missing_shader_sources`. A complete original does not mean reconstruction is complete. A static program match does not establish branch execution or resource access in this call.

The reconstruction store defaults to the workspace's `analysis` directory. RDC's `--cache-dir` also moves that store unless `--shader-cache-dir` is specified separately. For “start from scratch” or “disable caching,” [isolate a fresh run](replay.md#isolate-a-fresh-run) and keep `readable.py`'s `--cache-dir` pointed at this run's reconstruction store. Explicit `--no-cache` skips persistent reads and writes but still produces worksheets.

First check `locate.txt` and `.bindings.txt` for stages, SIDs, and shader resource names (full names in `bound.shader_names`). Names are for navigation only. Do not query the pipeline again for known names. `study` reuses just-verified bindings. Different SIDs are exported separately. Share decompilation only after confirming identical stages and complete byte sequences. Verify symbol layouts separately. For follow-up texture reads, prefer available originals. Deduplicate missing source by stage and SID and query in batches. Debug source can help locate reads but cannot replace a reconstruction or its citations.

The **HLSL** view shows verified reconstructions only, labeled as key calculations or full reconstructions. Navigate by stage and calculation section. Copy and save export only the current reconstruction. Never fall back to another version. Write new explanatory comments in the requested language. Preserve existing verified HLSL, names, and citations without automatic translation. `named_programs` counts local renamed versions; `readable_programs` describes what readers actually see.

## Map symbols

The current draw's parameters in HLSL show constants, textures, and buffers. For stages without a reconstruction, see event details for draw parameters. A jump is available only if an original line maps uniquely to one reconstructed section. Link a texture only when stage, SID, space, slot, unique descriptor, and read code match. Never map tN to uN. Locating sampling code does not prove any fragment executed that branch.

By default, `study` finds static indices and components in Ruri originals, verifies stage, SID, slot, bound range, and block size against the event's reflection, combines read ranges by buffer, and retains referenced components only. Automatic values display as declared floats; hover for raw bits. Reading a value does not establish branch execution. For dynamic indices, ambiguous layouts, missing reflection, or insufficient budget, check `constant_gaps` and retain the expression.

First inspect `constantSamples` in `study.json` and `constant_gaps` in the receipt. **If the HLSL declaration and reflected block byte count disagree**, extra bytes cannot justify interpreting that array. Keep symbols and omit manual values. Otherwise reuse current raw bytes and bindings first. If values are missing and replay is authorized, locate `bound` with `inspect_cbuffer_values` for the same EID, stage, and slot. Confirm SID, resource, bound range, and array layout, then read the corresponding 16 bytes with `get_buffer_contents`. Append a record with the following fields to the node's `constants` array. Manual interpretation covers only selected components, but all 16 bytes participate in verification. Conflicting bindings or raw bits for overlapping components stop report generation.

- `eid`, `stage`, `sid`, `slot`: actual event number, lowercase shader stage, complete shader resource ID, and b register number. Keep the original `bound` including rid, descriptorType, arrayElement, byteOffset, byteSize, blockByteSize, and bufferSize.
- `offset` is the absolute buffer byte offset: `bound.byteOffset + 16 × rowIndex`. `hex` contains all 32 hexadecimal characters of that row. Choose one x/y/z/w `component` and a `format` of float, uint, or int for bit interpretation. Follow final use, especially for integer mode switches versus asuint/asfloat round trips.
- Optional `inference` gives an evidence-backed purpose, such as “fur shell index.” Values come from bytes; purposes are labeled separately as inferences. Handle only a single float4 array in space0 starting at packoffset(c0) with static indices. Keep original expressions for dynamic indices, packed members, and values without receipts. Never guess.

## Compare draws

Select a stage in HLSL, then open draw comparison. References are other draw nodes in the report sharing this stage's SID, with complete program-set matches first. Without candidates, switch stages or inspect this draw's own parameters. The reference appears on the left, the current draw on the right.

- **Constants:** Match values available on both sides by stage, SID, slot, index, and component. Compare raw 32-bit patterns rather than rounded values. Count one-sided components separately. Arrows on changed entries jump to the current draw's reconstructed calculation.
- **Textures and state:** Distinguish slots by purpose, space, register, and array element. Skip stages with incomplete slot records. Matching RIDs do not guarantee identical contents. Compare pipeline and submission fields recorded on both sides, including depth, stencil, blending, culling, and work counts.
- **Changed regions:** Orange marks raw channel bit changes for each draw against its own preceding action. Choose color, alpha, depth, or stencil. Neither region overlap nor coincident parameter differences alone establish causation. Check current HLSL usage and pixel history at the same position.

## Verify calculations and citations

Read backward from snippet outputs before delivery:

- Define each intermediate in the snippet or identify its input, register, or earlier step. Give `b0[i]`, `tN`, and similar symbols evidence-backed aliases, retaining locations and components in `fact`. Keep unknown symbols as-is rather than claiming recovered original names.
- Preserve branch conditions and both outcomes. For a hit example, annotate substituted values separately. Do not turn a result for one pixel into a general constant. Remove unused condition calculations.
- If reconstruction reaches only a lookup or blend weight, stop there and explain its next use. Do not assign unsourced placeholders such as `shadedColor` directly to an RT. For final pixel explanations, continue to the actual output and cover blending and storage quantization separately.

Flow sampling or read code requires matching texture register, space, and Sample / Gather / Load operation in local decompiled or actual source, plus complete slot and resource information for this event. Check original code and reflection for ambiguous arrays, duplicate names, or conditional compilation. Dynamic descriptor access establishes event-level resource access only, not a particular fragment. Neither `static_reflection` nor `accessed=null` is dynamic evidence.

1. **Locate the write.** Match output semantics to slots. Distinguish MRT channels, depth, UAV addresses, and write conditions. Trace the actual entry-point return value. An intermediate with the same name may not be the output.
2. **Expand decisive operations.** Preserve channel selection, coordinate space, numeric types and conversion order, constants, normalization, truncation, and weights. For branches, discard, and early returns, explain the condition's origin and both write outcomes. Static code shows possible paths. To claim a particular pixel took one, verify its inputs, parameters, and execution evidence.
3. **Verify reads.** Follow declarations to actual stage, register, space, array element, and RID. Distinguish `Load` from sampler filtering. Preserve mip, sample offsets, and CBuffer byte positions or indices. Declaration or binding alone does not prove a read. Keep symbols and explain gaps for dynamic indices or unresolved parameters. When data from the same execution point is available, select points distinguishing candidate algorithms and recompute key intermediates.
4. **Check write conditions separately.** For PS, check depth/stencil tests and write enables, previous target values, and separate RGB and alpha blending and write masks. Account for format conversions when comparing shader outputs with attachment changes. Do not express draw state as HLSL or infer the screen result from an output expression alone.

## Map calculations to source lines

With `rdc.py study … -o study.json`, search the adjacent `study.hlsl.txt` by EID or SID first. Each stage/SID pair appears once. `L` denotes original line numbers and `…` skipped lines or truncated endings. The summary selects declarations, reads, branches, calculations, and writes by keyword and may omit intermediate steps. Follow variable names back into the event's `shader.raw.hlsl`, read entire cited ranges, and trace through to output. Missing summary lines do not rule out reads or branches.

**With `report --study study.json`**, use shorthand in the node's `code` array. This example cites the same PS original as the full recipe below:

```json
{
  "stage":"ps",
  "why":"Color and depth share integer coordinates. The PS does not add the background color.",
  "parts":[
    [["uint2 p = uint2(int2(position.xy));"], "Convert screen XY to int, then uint.",
     [10,10,"SV_Position"], [21,22,"uint(int(gl_FragCoord.x))"]],
    [["SV_Target0 = t0.Load(int3(p, 0));"], "t0 space0 (RID 40) supplies mip 0 RGBA unchanged to target 0.",
     [1,1,"register(t0,"], [15,15,"SV_Target0"], [23,27,"_8.Load("]],
    [["SV_Depth = t1.Load(int3(p, 0)).x;"], "t1 space0 (RID 41) supplies only mip 0 X for depth.",
     [2,2,"register(t1,"], [16,16,"SV_Depth"], [28,28,"_9.Load("]]
  ],
  "fixed":"Depth comparison is Equal and depth writes are disabled. On a pass, RT0 adds RGB with One + One. Write mask 0x7 preserves destination alpha."
}
```

Write each section as `[readableLines, fact, [originalStart, end, exactExcerpt], …]`. Choose a contiguous excerpt identifying the operation. The script resolves SID by EID and stage (manual values must match), joins readable lines, computes section spans, verifies excerpts, and expands them into full citations. `focus` defaults to the last nonempty readable line. Do not mix `parts` with `reading` or `steps`.

### Full recipe and line-by-line verification

When preparing recipes in Python, import the following helpers from this skill's `scripts` directory. Read the local original, identify lines and expressions, then generate complete citations without hand-copying long code. Citations stay in the local recipe and are checked line by line during report generation. Continuing the PS example:

```python
from readings import programs_from, quote
from rdc import read_json

# receipt is the Path to this run's shaders.json. Use actual EID, stage, lines, and expressions.
ps = programs_from(receipt, read_json(receipt))[48, "ps"]
refs = [quote(ps, 1, 1, "register(t0"), quote(ps, 23, 27, "_8.Load(")]
```

Put `refs` in the corresponding `steps` entry. Out-of-range lines, missing originals, or missing excerpts cause errors. Do not give line numbers alone and expect the script to infer the algorithm.

Example: Why is the background visible when the PS directly outputs a texture's color? Start with both outputs at L15–16. Trace L24–28 backward: color uses all four t0 components, depth only t1's X. Check RT0 blending separately to explain retained background. This is one `code` array element. Substitute actual evidence for the sample SID, bindings, and draw state.

```json
{
  "stage":"ps", "sid":"ResourceId::70", "focus":3,
  "why":"PS  reads color and depth at the same pixel coordinates without branching or adding background color in code.",
  "reading":[
    "uint2 p = uint2(int2(position.xy));",
    "SV_Target0 = t0.Load(int3(p, 0));",
    "SV_Depth = t1.Load(int3(p, 0)).x;"
  ],
  "steps":[
    {"span":[1,1], "fact":"Convert screen XY to int, then uint, to get the shared integer coordinates for both Load operations.",
     "refs":[[10,10,"float4 gl_FragCoord : SV_Position;"],
             [21,22,"uint _25 = uint(int(gl_FragCoord.x));\nuint _26 = uint(int(gl_FragCoord.y));"]]},
    {"span":[2,2], "fact":"PS t0 space0 (RID 40) reads mip 0 RGBA and sends all four components unchanged to target 0.",
     "refs":[[1,1,"Texture2D<float4> _8 : register(t0, space0);"],
             [15,15,"float4 SV_Target : SV_Target0;"],
             [23,27,"float4 _28 = _8.Load(int3(uint2(_25, _26), 0u));\nSV_Target.x = _28.x;\nSV_Target.y = _28.y;\nSV_Target.z = _28.z;\nSV_Target.w = _28.w;"]]},
    {"span":[3,3], "fact":"PS t1 space0 (RID 41) reads mip 0 at the same coordinates and sends only X to the depth output.",
     "refs":[[2,2,"Texture2D<float4> _9 : register(t1, space0);"],
             [16,16,"float gl_FragDepth : SV_Depth;"],
             [28,28,"gl_FragDepth = _9.Load(int3(uint2(_25, _26), 0u)).x;"]]}
  ],
  "inference":"The two input images suggest a separate layer composited by depth.",
  "fixed":"Depth comparison is Equal and depth writes are disabled. On a pass, RT0 adds RGB with One + One. Write mask 0x7 preserves destination alpha."
}
```

- `focus` and `span` refer to the readable version. Each nonempty line belongs to exactly one section, which may span multiple lines. Use `fact` for verifiable calculations, `inference` for inferred purpose, and `fixed` for draw state. Omit irrelevant optional fields.
- Each `refs` entry is **[original start line, end line, complete range text]** with one-based inclusive endpoints. Check against the local original line by line, ignoring surrounding whitespace per line. Never replace intervening lines with ellipses. Cite noncontiguous declarations, conditions, and assignments separately. The script derives `ranges` from citations. Page line numbers locate only this explanation. Matching citations do not validate semantic rewrites, branch execution, or replay equivalence.
- Use UTF-8 .hlsl originals relative to the `--shaders` receipt directory. Legacy recipes with only `ranges` support line-range checks only. Verification requires originals. For new explanations, resolve missing originals, incorrect citations, or conflicting line counts first.

Within a task, the cache reuses HLSL generated with default parameters by capture, actually bound SID, stage, and reconstruction tool file version. Share programs across EIDs, but verify resources, constants, branches, and blending per event. Cache hits write originals and corresponding receipts in the new output directory without exporting bytecode or running Ruri again. Start a new run for changed tool dependencies or fresh raw bytecode.

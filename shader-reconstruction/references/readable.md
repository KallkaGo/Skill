# Turn decompiled HLSL into a readable reconstruction

Use the worklist yourself in the current Codex session; the user does not fill it in. Keep the raw and named versions and section citations locally for verification. RDC reports show only verified reconstructions.

## Start with the first ready program

The `study` and `shaders` commands in `rdc-render-explain` run `prepare`. Work from the workspace root and replace the example paths below. As soon as `<receipt-name>.media/reading/.worklist.sqlite` appears, you can claim jobs without waiting for `requests.json` or all images. Standalone inputs use their own `--work` directory.

**If this run specifies a reconstruction library**, add `--cache-dir "<library-for-this-run>"` to `next`, `check`, and any manual `prepare` and `finish` commands. This corresponds to RDC's `--shader-cache-dir`, or its `--cache-dir` if not specified separately. For a fresh analysis use a new directory. Omitting the flag would return to the shared workspace library. Keep the same RDC options when the report rechecks the work.

New worksheets default to English. For Chinese, use `--lang zh` on `readable.py prepare` or the RDC command that prepares the work. The job remembers the language for subsequent slices and generated binding comments. Write new explanations, section titles, and HLSL comments in the requested language. Do not translate original code, identifiers, citations, or previously verified reconstructions in place.

```powershell
$reader = '<shader-reconstruction>/scripts/readable.py'
$work = '<out>/study.media/reading'
python -B -X utf8 $reader status --work $work
# For independent programs, first write parts.json in each ready job directory.
python -B -X utf8 $reader check --work $work --worker A --jobs E48-ps E53-cs
```

**Batch-check independent work.** Start with the required jobs in `pending` and add relevant `candidates`. Write directly into these directories only when you have the worklist to yourself. Review each original, formula, and branch. When using metadata, check each job's `named` and `warning` in `requests.json`. If the manifest is not ready, use `next` below to claim and inspect the job.

Use either `parts.json` or the two-file format described below. `--jobs` deduplicates ready job IDs, claims each job, checks it, and saves the result. It does not search for similar variants or assign `reuse` indices to unclaimed jobs.

Read `checked` and `failed` in the receipt. Any failure produces exit code 1. Successful jobs stay saved; failed jobs acquire no new claim. After correction, resubmit only failed IDs. Jobs held by others, already saved, or not ready cannot be claimed. Check or release your own unfinished job first. A successful batch does not replace the final check of the whole worklist.

**For variant references or shared work**, claim a job before writing instead of using the batch command:

```powershell
python -B -X utf8 $reader next --work $work --worker A
# Work in the returned directory. Replace E48-ps with job.id.
python -B -X utf8 $reader check --work $work --worker A --job E48-ps
```

- `next` prioritizes the most complex ready required program. It tries to stagger similar variants so the first can serve as a reference. When parallel work is authorized, use a different `--worker` per person and one exclusive directory per job. After a successful `check`, claim the next job. Calling `next` again with the same worker resumes unfinished work. To stop, use `release --work $work --worker A --job E48-ps` to return the job without deleting files.
- `waiting` means preparation is still running or others hold the remaining required jobs. Review other evidence meanwhile. `complete` means only that no required jobs remain right now. In normal analysis, select additional `candidates` from `status` with `next … --job E48-ps`. In `full` mode, cover all programs. If preparation fails, stop using that worklist rather than polling it.
- `requests.json` is the manifest at the end of preparation. Use `status` for live assignments. Each job's `uses` lists the current draws; `members` lists the representatives sharing the program. Even a `cached: true` job needs a coverage check. If an old excerpt covers only color and the question concerns depth, complete the reconstruction and citations in that directory and recheck with `finish`. Full mode does not accept a partial excerpt as a hit.
- Read the complete `shader.raw.hlsl` for each `job.id`. If `named: true`, also read `shader.named.hlsl` and `symbols.json`. Line numbers can differ. Check `warning` first. If pairing is ambiguous, keep the original and neutral names. Check `ruri.log` for decompiler errors. To change symbols or tools, rerun `prepare` from a receipt containing bytecode into a new directory and point the report to it with `--reading-dir`.

## Trace original lines

For a required job that needs new work, start with `<job>/focus.txt`. It traces writes, returns, discards, and resource accesses back to definitions, listing the original line numbers, inputs, bit casts, precision qualifiers, conditions, and outputs. For multiple assignments, check which writes each branch can reach.

Use the same worklist to inspect candidate jobs, intermediate values, or the named version without claiming the job or repeating preparation:

```powershell
python -B -X utf8 $reader slice --work $work --job E48-ps --lines 73 96 --depth 12
python -B -X utf8 $reader slice --work $work --job E48-ps --named --lines 104
```

Omit `--lines` to choose starting points from the program. The default depth is 10, with at most 384 source lines shown. `--named` uses its own line numbers. To change only the navigation text for one slice, add `--lang en` or `--lang zh`. Check the complete source for unexpanded definitions, multiline statements, functions, loops, or dynamic indexing. Slices do not determine which path ran. If no starting point was recognized, inspect the actual outputs. Preserve literal precision, types, `precise`, and bit casts. Document the evidence for inputs, formulas, branches, and outputs for every program.

**Inspect parallel lanes and repeated expressions first.** The slice lists up to 12 candidates, prioritizing selected lines. For example, `L35-36 · a, b ← precise float2 lanes_L35 = v.yx * gain;` maps a on line 35 to x and b on line 36 to y. Preserve the y, x order of the inputs. If a alone is multiplied by another factor later, apply that correction to x alone. The temporary name `lanes_L35` says nothing about the physical meaning of the vector.

The job's `assist.json` preserves candidates, original lines, and lane order. In `repetitions`, `declaration` combines adjacent independent float scalars at the same precision. `sameAs` points to an earlier matching expression in the same straight-line code. Detection covers single-line declarations, known float inputs, fixed indices, individual lanes, and basic arithmetic. It does not propagate across assignments, control flow, or unknown operations. Inspect the original for calls, bit casts, and dynamic subscripts. Candidates are local editing aids, not citations, numerical samples, or validation results.

## Write only the differences between variants

After claiming a job, inspect its inputs, samplers, constant offsets, and write conditions before consulting the following local files. Without a candidate, reconstruct from the raw source.

- `bindings.hlsl` declares resources at their actual slots. It retains original declarations for uncertain layouts. Recheck unmapped fields, matrix orientation, dynamic indices, and bit casts.
- `reuse.json` contains only function sections whose citations can be located again. Indices start at 1. Check current inputs, call sites, required structures, and `dependencies` before selecting a section. A section may include several overloads. Do not edit this file.
- `changes.json` contains functions from a similar base that **did not match**. Use them only for comparison. Check `changedBindings` and `inspect` first. `near` approximates the location, `changedRanges` identifies changed range indices, and `checkLine` identifies a dependency line to verify. Adapt `reference` to the target and choose new citations from the target source; do not import it with `reuse`. Write the entry point, resources, and actual branches for this program.

Prefer a single `parts.json`. Use the same `scope`, `focus`, `checks`, and optional `samples` as in `review.json` below, but write `sections` in the following form. This array illustrates three section types, not a full program:

```json
[
  {"title":"Resource declarations","bindings":true},
  {"reuse":1},
  {"title":"Projection offset","code":"precise float2 Offset(float2 v, float w) { return v * w; }",
   "raw":"383-384","named":"417-418"}
]
```

Use `bindings` only for declarations you verified and can adopt unchanged. To edit them, use `code`. Cite target raw ranges for each authored section and named ranges when available. In `parts.json`, `"raw":"12,18-20"` is equivalent to `"raw":[[12,12],[18,20]]`; the same applies to `named`. Line numbers are 1-based and inclusive. Cite only ranges supporting the section, not the entire slice index. `check` joins sections in order, generates spans, exact quotations, and the two files below, and rejects missing dependencies or conflicting drafts. Do not mix authoring methods. For older directories without a work queue, use the two-file method.

## Write HLSL and review evidence directly

Write two UTF-8 files in the same program directory. Leave the bytecode, raw source, named source, and worklist unchanged. The example shows how code relates to citations. Use real line numbers in your own work.

**`shader.readable.hlsl`** contains plain HLSL. Name parameters to show dependencies. Use comments in the requested language to explain only non-obvious reasons and limits. Omit Markdown fences, ellipses, external includes, and frame-specific identifiers. For a key excerpt, include the complete local calculation and its boundaries. For a full program, inline required declarations, structures, resource registers, functions, and `main`, covering every write and discard path.

```hlsl
// Cancel the perspective divide first. Only X needs the aspect correction.
float2 OutlineDelta(float2 directionXY, float clipW, float aspectYOverX, float vertexRed)
{
    precise float2 delta = directionXY * clipW;
    delta.x *= aspectYOverX;
    delta *= 0.01f;
    delta *= vertexRed;
    return delta;
}
```

**`review.json`** lists sections in reading order. `focus` is the **1-based section index** shown on opening. Each `span` refers to lines of the reconstruction. Spans must be ordered, nonoverlapping, and cover every nonblank line. Cite at least one `raw` range per section, plus `named` when available. Each citation is `[first line, last line, exact expression within the range]`, using inclusive 1-based lines. Cite separated declarations, reads, branches, and writes separately. Use `checks` to explain what was verified and how, rather than writing “passed” or repeating the field name.

```json
{
  "scope": "key",
  "focus": 1,
  "sections": [{
    "title": "Outline offset · correct X only",
    "span": [1, 9],
    "raw": [[383,389,"_977 * _1085"], [236,236,"_659 ="]],
    "named": [[417,423,"_659 * _1086"], [290,290,"_ScreenParams.y"]]
  }],
  "checks": {
    "inputs": "The direction comes from normalized XY, W from the current projection, and the aspect ratio is height divided by width.",
    "math": "Both components multiply by W, only X gets the aspect ratio, then both multiply by the percentage and vertex red.",
    "branches": "This function is branchless. The caller determines whether to use the absolute aspect ratio.",
    "outputs": "Returns two offset components. The caller scales them by width before adding them to the projected position."
  }
}
```

Use `"scope": "full"` only for a complete program. Verify matrix rows and columns, actual input and output signatures, and resource slots. In particular, compare generated TEXCOORD indices against the bytecode signature. Any missing output path rules out full coverage. If a bit operation, derivative, nonlinear interpolation, or precision-sensitive expression is hard to simplify, retain it and explain it in a comment.

## Verify the reconstruction

Trace each output back to its inputs, conditions, and components. Where numerical checks are possible, evaluate the original scalar and reconstructed expressions independently. Use asymmetric inputs, both sides of thresholds, and equality. Put the calculated vector pairs in the top-level `samples` array in `review.json`. Each sample has `original`, `readable`, and optional `absoluteTolerance` (default 0). Justify any tolerance. Do not copy a single result into both fields. Keep the per-point evidence in this run's work directory.

`finish` rechecks the programs, originals, citations, section coverage, and supplied numerical comparisons. Full mode also checks the entry point, explicit registers and spaces, selected system semantics, and resource operation kinds. It does not execute code from review files or prove equivalence across GPU inputs. Fix the calculation or citation rather than loosening checks. Missing required items and failed drafts are not published.

RDC's `report --study` and `report --shaders` run this check automatically. To check earlier, run `finish` below with the same work directory as the report.

## Use standalone binaries or existing RDC receipts

Run from this skill directory and substitute actual paths. With the [environment variable configured](ruri-runtime.md), omit both `--ruri` arguments. For a standalone binary, first generate the original without `--symbols`. If you have a verified single parameter table, supply it to **prepare** with `--symbols`; otherwise omit that option. Use a new work directory for each preparation. If only the reconstruction or citations change, rerun `finish` in place.

```powershell
$ruri = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
python -B -X utf8 scripts/reconstruct.py pixel.dxbc out/pixel --ruri $ruri --expect-stage ps
python -B -X utf8 scripts/readable.py prepare pixel.dxbc --raw out/pixel/shader.raw.hlsl --symbols pixel.metadata.json --ruri $ruri --work out/reading
# After writing the two files in out/reading/shader:
python -B -X utf8 scripts/readable.py finish pixel.dxbc --raw out/pixel/shader.raw.hlsl --work out/reading
```

For an existing RDC receipt, use the following commands without starting Fusion. The receipt's `shaders[].bytecode` and `file` identify the bytecode and raw HLSL relative to the receipt directory. Older receipts without bytecode still work in the original reporting flow. Add paths only in a new copy and only with exact export records.

```powershell
python -B -X utf8 scripts/readable.py prepare study.json --metadata symbols --ruri $ruri --key-shaders 48:vs 48:ps --work reading
python -B -X utf8 scripts/readable.py finish study.json --work reading
```

For full coverage use `prepare --scope full`. When preparing again from a receipt, keep the earlier required programs and full-mode requirements. The shared library defaults to `analysis/.shader-readings.sqlite` under the command's working directory. Run from the workspace root to share it across captures. RDC's `--shader-cache-dir`, or its `--cache-dir` when no separate path was specified, maps to `--cache-dir` here. `--no-cache` skips the persistent library; completed functions in the same worklist remain available for reference.

Whole-program reuse compares program bytes, stage, target, raw source, normalized layout, and version. Programs without resources and with empty parameter tables can be reused. Conflicting, unmatched, or failed symbol mappings prevent cross-capture reuse. The library holds only static program data and verification evidence. Package paths, EIDs, actual material values, and numerical samples stay in the current analysis directory.

## Match Unity metadata to a program

Point `--metadata` to a directory or `shader-symbols.json`. For a verified single variant, pair `name.bin` with `name.metadata.json` in that directory. The binary may also use `.dxbc` or `.dxil`. It must contain the **complete bytecode known to belong to that variant**. The JSON contains Ruri's `Parameters` object. Pair by byte-for-byte comparison against the current export, not by name, SID, or file size.

If a full Unity `metadata.json` contains multiple parameter sets, use the supplied plaintext assets or verified export records to write an index in the analysis directory. Do not modify assets or ask the user to fill in the index. The examples below select a variant or provide a parameter table directly. Paths are relative to the index directory and must stay within it. An index takes precedence over directory discovery.

```json
{
  "programs": [
    {"binary":"vs.bin", "metadata":"asset/metadata.json",
     "variant":{"subShader":0, "pass":2, "blob":23, "parameterBlob":17, "keywords":[]}},
    {"binary":"ps.bin", "metadata":"ps.metadata.json", "with":"vs.bin"}
  ]
}
```

Determine the stage from the bytecode. Resolve BlobIndex, ParameterBlobIndex, and optional keyword indices in that stage of the target SubShader and Pass. Do not carry indices across passes. If identical bytecode has different layouts, narrow each candidate with `with`, using the actual bytecode of **another stage in the same draw**. If the conflict remains, keep the original. With only a parameter JSON file and no bytecode or reliable variant match, use the symbol-free path. Do not force a guessed table to match by attaching the current export to it.

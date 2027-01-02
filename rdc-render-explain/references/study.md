# Collect evidence for multiple events

Use `study` when multiple draws or dispatches need shared bindings, diffs, pixel samples, and shader material. It prepares report images in the cache, samples pixels based on actual state, and prepares shaders when Ruri is configured. **Many events do not automatically require the full package.** Use [inspect](frame.md) for bindings, [trace](region.md) for specified positions, or a [direct diff](report.md#see-which-pixels-changed) for known attachments.

## Choose the scope

Run directly with known EIDs. Substitute actual event numbers. For a [fresh run](replay.md#isolate-a-fresh-run), keep the same `--cache-dir` for subsequent commands.

```powershell
python -B -X utf8 "<tool>" study "<capture>" --eids 41-48 53 79 --probe-eids 48 79 --progress -o "<out>/study.json"
```

`--eids` accepts individual EIDs and inclusive ranges together. Ranges select every draw and dispatch, with one node per call. Add `--index "<out>/overview.json"` for an existing action index. To find key events, use `scan "<capture>" --locate -o "<out>/locate.json"`. Its index is reusable.

- `locate.txt` groups by call type and marker, sampling long runs and requesting at most 192 sets of bindings. It lists only some inputs; see JSON for omitted slots. Small draws, unmarked calls, nonzero color slots, and compute writes can all matter. For missing targets, check [usage records](contributions.md), [actual pixels](region.md), or unsampled events.
- Read actual bindings as `RT<slot>=<resource-number>`. Slots need not be contiguous. Overlay hints use effective blending per color slot. Writeback hints also consider paths through UAVs. Both describe sampled binding combinations, not proven reads or visible contributions. Use similar submissions, programs, and bindings to choose comparisons, never to merge nodes or trim the user's requested scope.

## Choose what to collect

- **Diffs:** Default `--diff preview` compares full-size in-memory previews before resizing and WebP encoding. Show grayscale for depth and partitions for stencil when explaining flow. Clipped highlights, negative values, and small depth changes may be invisible. Use `--diff native` for relevant events only when precision matters. `report --study` inherits each study's mode.
- **[Algorithms and initial setup](shader.md#reconstruct-key-programs):** For DXBC/DXIL, supply `--ruri "<local Ruri DLL or EXE>"`. The default exports active stages of selected events. Limit known subsets with `--targets 48:vs 48:ps`. Require a readable version for a branch with `--key-shaders 48:ps`, or reconstruct all specified programs with `--readable full`. Pass `--metadata` only with matching symbols.
- **Diffs only:** A set `RURI_SHADER_DECOMPILER` still triggers decompilation in `study`. Omit the variable and shader arguments only for this subprocess. Preserve user settings. `--readable off` disables readable versions, not decompilation.
- **Parameters:** With original decompiled code, collect values by [static reference](shader.md#map-symbols). Check `constantSamples` and `constant_gaps` per event. For shape alone or when constants are irrelevant, add `--no-constants`. Missing values do not establish equality.
- **Views:** `--flip-y` affects display only, not original sample coordinates. Mesh export is off by default. Add `--mesh` only for an explicit request for projected geometry.
- **Budget:** `--max-queries` defaults to 256 uncached items. Local diffs and pixels take priority, followed by reflection and constants. Use `query_budget` and actual gaps to choose follow-ups.

## Read the study by question

`--progress` announces available material on stderr; stdout remains the final JSON. During long runs, inspect bindings first. Start interpreting key programs as soon as they are ready while replay prepares diffs and images. The final `study.json` is the completion receipt. After a replay restart, discard pre-interruption material.

| Question | Files sharing the study prefix |
|---|---|
| What was bound and configured? | `.bindings.txt` and full JSON. Truncation does not mean unbound. |
| Which channels changed? | `.deltas.txt` counts by attachment. Preview labels indicate display diffs. Stencil arrows appear only for a common before/after pair across all changed pixels. Boxes include top-left and exclude bottom-right. A hit does not guarantee a history query. |
| Where did it change? | `.regions.png` shows one mask per call, preferring RGB, then alpha, stencil, and depth. Use `.sheet.png` for recognition; distinguish diff crops from accumulated images. A missing mask does not rule out execution. |
| Why did it change? | `.pixels.txt` gives candidates and sample points. See `pixels` in JSON for exact values and check fragment tests, coverage, and versions. |
| How do the algorithm and draws differ? | Worksheets in `.media/reading`, the `.hlsl.txt` index, and measured comparisons in `.writing.txt`. Slices, matching formulas, and descriptions of operations are candidates only. |
| How do I make a report? | Save `.draft.json` separately as `notes.json`, retaining real EIDs. [Fill in facts automatically](report.md#fill-in-facts-from-a-study). |

`phase_ms.writing` measures preparation of writing material. `reading_wait` measures time waiting for worksheets after media preparation. Neither measures model writing time. See the receipt for [export statistics](report.md#generate-details).

## When to query pixel history

For “Where did it change?” use `--changes-only` for diffs and change maps. To explain selected events, prefer `--probe-eids 48 79` or ranges within `--eids`. Selected events can still use prior stencil changes and producer coordinates from events not selected for probing. Keep producers and consumers being compared in one batch. Both modes retain all events and attachments and can still sample within budget if diffs are unavailable. Samples do not represent the entire image.

Without probe options, point selection follows state across the batch. Ordinary coverage does not trigger color history on every draw. A depth test with a new depth write usually needs only the depth/stencil attachment (DSV). `pixels` may be empty. For known coordinates only, use `--points`, mutually exclusive with the options above.

For “Why did this pixel change but not its neighbor?” find hits and comparisons in `.pixels.txt`, then verify raw fragments:

- For blending or logic operations, sample the actual color attachment and seek nearby unchanged points. For read-only depth comparisons, potentially rejecting stencil tests, or stencil-only changes, query the same-size main color and DSV separately. For potentially rejecting stencil tests, the script looks back at prior stencil changes on the same DSV, excludes positions observed changing again, and compares the union of RGB and alpha changes per attachment. It selects up to two sources per call and two positions per source, prioritizing intersections and comparisons and reusing points already inside the relevant regions this run. Check other requested sources or positions separately. **Attachments at one coordinate have separate histories.** Passing a test need not change color.
- If a later selected call binds main color or depth as a texture, keep changed producer points as leads, not consumer sampling coordinates. Use `focusSources` on the consumer for provenance. Use `links[].proof` with actual receipts for specified relationships.
- For known original coordinates, replace automatic selection with `study … --points plan.json`. Include the same `capture` and `"traces":{"edge.json":{"eid":48,"rid":"ResourceId::40","points":[[12,16],[13,16]]}}`. Give each attachment its own entry. Coordinates start at the original texture's top-left regardless of preview flips. If an existing study lacks key points, [supplement it with trace](region.md) and pass a distinctly named `--trace` at rendering time instead of rerunning the study.

## Add only new events

Keep the output directory, cache, and orientation. Use the existing study as the index and specify only new `--eids`. Merge at report time without modifying earlier studies.

```powershell
python -B -X utf8 "<tool>" study "<capture>" --index "<out>/study.json" --eids 55-57 --changes-only -o "<out>/more.json"
python -B -X utf8 "<tool>" report "<capture>" "<out>/notes.json" --study "<out>/study.json" --study "<out>/more.json" --media none -o "<out>/result.html"
```

Batches must have disjoint EIDs and match in capture, action index, display orientation, and replay generation. Each study uses its original worksheets; omit `--reading-dir` for multiple studies. Later automatically named probe receipts with colliding names get a ` · E<end-event>` suffix. Keep custom names unique. Use `--trace` for new coordinates at an existing event rather than collecting the whole event again.

For the same capture, stage, and SID, decompile a representative event and [verify in batches](shader.md#reconstruct-key-programs). The report shares code by actual bindings, but constants, resources, and diffs still require per-event checks. To collect parameters during follow-up, specify stages for the new events and reuse this run's decompilation cache.

When old recipe reuse is allowed, verify numbers, coordinates, and explanations against current diffs and pixel records. Raw bits of floating-point attachments may differ across replays of a capture. To test lossless compression, compare decoded pixels against the same batch of original data.

## Write only the explanations you need

To keep all draws while explaining only key mechanisms, prefer top-level `"includeStudy":true` in a region recipe to [fill ordinary nodes automatically](report.md#fill-in-facts-from-a-study). Write key changes and reasons yourself. Use a [guide](report.md#effect-walkthrough-recipe), `materials`, `code`, and `focusSources` as needed. To deliver a subset, omit this switch and list the desired EIDs.

Check `study_scope` in the final receipt. `missing_nodes` compares against selected EIDs, `missing_rt_slots` checks color slots and resources per call, and `missing_output_views` lists outputs lacking views. Unless delivering an explicit subset, fill omissions first and explain any unavailable evidence that affects the result. Empty lists confirm agreement with the selection, not that the selection covers the intended scope of the full index.

```powershell
python -B -X utf8 "<tool>" report "<capture>" "<out>/notes.json" --study "<out>/study.json" --media none -o "<out>/result.html"
```

`--study` supplies the index, selected bindings, shaders, and pixel receipts and implies `--auto-io`. It adds before/after comparisons for successfully diffed main and depth/stencil attachments, retaining other MRTs. Custom views for the same RID take precedence. The companion `.recipe.json` preserves the full recipe and citations. Only selected material is used; nearby old JSON is not silently included. Do not repeat `--index` or `--shaders`. You can add matching `--details`, distinctly named `--trace`, and `--selection`.

- To establish a dependency, add `"focusSources":[{"rid":"ResourceId::40","use":"stencil"}]` on the **consumer**, using the real RID. Choices: `depth`, `stencil`, `blend`, `resource`. Check meaningful sources at selected tests, prior blend values, and key resource handoffs rather than merely ordering images. The script connects nodes only after checking samples, test state, or usage timelines. For exact source coordinates, use [links and proof](report.md#generate-details). Set `trace` to the actual key in `pixels` or the added receipt filename.
- Verify off-graph writes with actual receipts or `focusSources` even if intermediate events stay out of the report. Distinguish a resource version change from the write to a particular channel. If one call writes R and the next changes only G, a later R read may still come from the first call.
- Verify the receipt and current evidence. Confirm HTML was written. Inspect `quality.gaps`, `open_sources`, `slider_only`, query budget, and missing key shaders. Use actual images, channel diffs, and access relationships to close gaps affecting the answer. Candidates and inadequate samples cannot establish a requested relationship. End-to-end timing includes interpretation, necessary follow-ups, and receipt checks. Reformatting cached results is not a new analysis.

## Browser checks when needed

Ordinary capture analysis ends with receipt checks. Only when the user requests page verification, a report template or viewer changes, or display or interaction problems appear, select the relevant checks below. There is no need to run all of them.

Check that the opening screen explains an effect without typing an EID. Move back and forth through the steps at the top. Images, marks, and explanations should update together. Open the full image to verify the location. Do not describe a draw that only marks pixels as a color change. Use the effect switcher to find the final image and another topic.

In standalone Flow, zoom and select an input texture. Details should fill the content area for the same event and resource. Verify the entire image is visible, scroll to usage and code, and return to Flow to check zoom and position. Try a shorter window to ensure a fixed canvas does not obstruct details.

Open the newly generated HTML in a browser. Check the final node's accumulated image and orientation. Choose a key draw with a diff. The default change highlight should show changed pixels in orange. Switch between original colors for this call and the accumulated result. Match changed positions, pixel count, and comparison baseline for the main attachment to the receipt. Open HLSL, switch stages and calculation sections, and check highlighting, copying, and saving against the reconstruction. Stages without reconstructions must not show original or renamed code. If no stage has a reconstruction, the HLSL button should be absent.

For shared programs, open draw comparison and select reference and current EIDs. Check actual resources or constant bits, changed regions, and respective baseline EIDs on both sides. Constants with arrows should jump to the corresponding reconstructed section of the **current draw**. Ambiguous locations should show values only. Without values on both sides, do not report an unchanged parameter.

If `scripts/check-report.cjs`, Node.js, and Chrome or Edge are available locally, take batch screenshots with this command. Replace 79 with a key draw whose main attachment has RGB changes and whose first code section includes step-by-step citations.

```powershell
if ($LASTEXITCODE -eq 0) { node "<skill>/scripts/check-report.cjs" "<out>/result.html" 79 }
```

Inspect screenshots in the new `result.html.check/` directory against the receipt. Check projected geometry only when the selected draw has a mesh. An existing directory is not overwritten.

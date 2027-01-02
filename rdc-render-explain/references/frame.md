# Explore a frame

## Navigate the whole frame

```powershell
python -B -X utf8 "<tool>" scan "<capture>" -o "<out>/overview.html"
```

For a question about frame flow, provide `overview.html` and the key observations. The overview reads only pass summaries and the action list. Keep `overview.json` as the index. An overview alone requires no binding queries, image exports, or decompilation. For JSON only, use `scan -o "<out>/frame.json"`. In the HTML, users can select draws and dispatches across groups and copy the capture name and EID list. If they already identified an EID, pixel, or target, query it directly without asking them to use the page.

Groups aid navigation; they do not establish resource dependencies. Pass lists can be truncated, and a marker's parent EID can exceed a child draw's EID. Do not infer hierarchy from partial or segmented lists. Check actions for render pass boundaries, Copy, Resolve, Clear, and Present. Distinguish zero work from unknown indirect arguments. With multiple presents, stereo VR, or offscreen rendering, the largest EID alone cannot identify the final surface.

## Inspect only events that affect the answer

Skip the overview for known EIDs. Use JSON for values or bindings, the [draw preview](report.md#preview-key-draws) for the accumulated main image, and an [attachment diff](report.md#see-which-pixels-changed) for what changed in one call.

Start from a specific target, final write, composite, or genuinely uncertain stage boundary. Use the example below for bindings alone. For causes, [trace contributions](contributions.md) only through relevant resources. Do not backtrack during an initial overview. Substitute real event numbers from this capture:

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" "<out>/overview.json" --eids 41 48 53 -o "<out>/detail.json"
```

Omit `"<out>/overview.json"` without an index. For multiple events, `--brief` shows up to eight candidate groups. `omitted` counts hidden groups. The full JSON is unchanged, and grouping does not mean identical inputs. The same output directory automatically reuses the cache. To specify an existing inspection receipt, use `--reuse "<out>/detail.json"`. Write to a new filename. Check `binding_queries`, `reused`, `binding_errors`, `truncated_eids`, and `incomplete_stages`. Locate truncated fields in `bound.truncated_fields`. Truncated `out_next` means only that the examples of subsequent use are incomplete.

**If shader IDs disagree for the same EID**, verify bindings before interpreting code. The GUI bridge's `replay_seeks=0` means only that it skipped seeking, not that the controller is still on this draw. Inspection queries suspicious entries separately. Newer windows support `view="full"` to force a seek. If `--details` points to a known bad response, rerun `inspect --eids` for the affected events and use the new receipt. Never pair old slots with a new shader.

During inspection, `batch_query → get_bindings` defaults to `texture_stages="auto"`: it requests bound PS/CS stages, or all stages if the input or UAV summary is truncated. With `--follow` or `--upstream`, starting events and events requiring further tracing use `"all"`. Find actual slots in `bound.stage_textures[stage].textures[].location`. Missing stages are queried separately for older bridges or summary-only caches. Explicitly incomplete results retain `complete` and `errors` and are not reused as complete cache entries. Texture lists exclude buffers. For copies and presents, use resource usage or pixel history rather than the preceding draw's pipeline.

- Only use `scan --start 100 --end 260 --bindings -o "<out>/range.json"` to subdivide a contiguous range. Verify shaders and state even for candidate segments grouped by marker, RT, depth, UAV, and operation type. Run unrestricted `scan --bindings` only if the user explicitly requests full bindings for every event.
- For direct MCP calls, first check `context`, `pipe.sh`, `io.in_tex/out_rt/out_ds/out_uav`, and `state.blend` in the `get_bindings` result's `result.data`. Check each `*_meta.truncated` and binding error. Summary slots may be list indices; confirm actual binding points with stage texture locations and shader reflection. Query `get_bound_textures(stage=...)` for missing stages. Compute does not inherit the last draw's color attachments. Use `get_pipeline_state` for a pipeline overview. Missing fields do not mean disabled.
- Trace backward from the final image, then explain in execution order. For each key dependency, record the producer EID, RID, consumer EID, evidence of actual sampling or access, and how the result feeds later images. Use `find_draws_by_resource` for candidates. Check for intervening overwrites, clears, partial accumulation, different mips or slices, and inputs from other frames. The same RID need not mean the same version. Multiple MRTs from one draw are parallel outputs. Leave gaps rather than drawing unsupported causal links.
- Inspect actual images for representative outputs and packed channels. Infer channel meanings from shader calculations and consumers, not format alone when identifying normals or depth. Check that the final image includes the expected post-processing and UI, rather than just the last layer. Show key branches and merges instead of thousands of draw cards.

## Support both forward reading and texture tracing

Create a `mode: frame` recipe following the [report guide](report.md). Group visible changes into a few chapters and write a `guide` for one representative event per chapter. For example, summarize repeated downsampling and upsampling as “Soften the background light” on the home page, then show the individual resolutions inside the chapter. Reuse existing previews for navigation without further captures.

Within chapters, split stages by resource version and actual purpose. Minimize overlaps between `range` values. Choose an actual output event as each stage's representative `eid`. Preserve key intermediates for separate depth builds, successive resolution changes, effect composites, and the transition to UI. Each thumbnail must show the actual resource after its anchor event. A later image cannot substitute once the resource is discarded, cleared, or reused.

- For a detailed report, pass `--index` and `--auto-io`. Collect reads and writes at anchors. Add `focusSources` or `links` only where provenance needs explanation; do not trace every event in the range backward. Pass individual `--details` arguments only to restrict inspection receipts. Events without bindings can still expand to show calls. Check coverage for omissions, truncation, and zero work. Draw, Dispatch, Copy, and Clear count toward coverage; Present is separate. Check other important operations under Action. Do not widen ranges to hide gaps.
- For multi-target draws, check each `rt_slots` entry against the PS output signature. Binding RT5, emitting SV_Target5, and changing pixels are distinct. Explain the differences using write masks, depth state, and before/after comparisons. When indirect arguments contain zero, do not count a binding as a new contribution.
- Verify access and cross-event relationships against receipts. In Flow, readers can click a blue EID to reach the consumer and follow inputs back to their source. Do not infer provenance from a solid line. `why` explains the interpretation; `proof` references actual evidence. Sources outside the graph appear in access details without a jump link.

Method reference: [Bread frame workflow](https://github.com/Straw1997/renderdocBread/blob/3906e66b19a30521cc5f6c8f486bd43de2eb9e80/.agents/skills/renderdoc-explain-event/references/frame-rendering-flow.md). This implementation does not require its host tools.

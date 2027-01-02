# Build an offline report from evidence

Write the UTF-8 JSON recipe yourself using facts from this run. Use scan directly for an overview. Generate all reports with `rdc.py`, the shared `assets/viewer.html`, and Flow scripts. Keep Kettu's gray-white background, orange accents, light and dark themes, and equal preview frames. Change recipe content rather than rewriting HTML, CSS, or interactions per page. Reports embed images and archive originals according to `--media`.

Reports present conclusions without requiring another analysis run. Use a [quick preview](#preview-key-draws) for accumulated results, a [diff](#see-which-pixels-changed) for a specific attachment, or [generate details](#generate-details) to collect access records or particular sources automatically. Reuse a [batch study](study.md#write-only-the-explanations-you-need) for shared evidence across draws. A question about causes may warrant deep investigation but only a text answer.

## See which pixels changed

When you know the output attachment, immediately preceding action, and current bindings, specify the view to compare in a [minimal recipe](#minimal-report-recipe). Pass `--details` with an existing `inspect` receipt. Without one, inspect the EID first. Here E30's RT1 is the target and E29 the preceding action. Use the actual index and bindings, never EID minus one.

```json
{"eid":30,"title":"Mask changes","note":"Highlights show where stored values changed in the selected channels.",
 "displayRid":"ResourceId::2",
 "views":[{"rid":"ResourceId::2","slot":1,"label":"Mask","before":29,"isolate":true}]}
```

```powershell
python -B -X utf8 "<tool>" report "<capture>" "<out>/region.recipe.json" --details "<out>/detail.json" --media none -o "<out>/changes.html"
```

Use the complete `capture` from the receipt and replace the example node with your target. This keeps other attachments from the same draw but compares only the specified output. It still needs images but does not automatically query source, pixel history, or upstream events. Verify identical subresources, defined contents, and a usable diff. Before/after images alone do not establish isolated changes for this call.

`displayRid` selects the attachment, not a channel. `channels` supplies descriptions only. If both RGB and alpha changed, the page defaults to RGB. For an alpha question, describe what switching to A reveals and answer from the raw A diff and coordinates. Automatic image selection does not identify the reader's region of interest. Use `--auto-io` when the preceding action is unknown or multiple calls need access records. You can specify `before` and `isolate` explicitly for targets such as depth or stencil.

## Preview key draws

For accumulated images, `inspect` can produce HTML and a reusable binding receipt together without a recipe. Substitute actual event numbers:

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" --eids 48 41 -o "<out>/first.html"
```

- Place an existing action index after the capture path. The first EID supplies the opening image; the contents list follows event order. For many candidates, first group with `inspect --brief -o "<out>/candidates.json"`, then pass `--reuse "<out>/candidates.json"` and selected EIDs to the preview command. Add `--flip-y` only when these outputs are uniformly upside down.
- Each event gets at most one accumulated image after execution. Prefer a low-numbered writable color slot, then a texture UAV or depth attachment. Do not attribute the accumulated image to this call alone. See bindings for inputs and other MRTs. Events without suitable images remain listed. Quick previews skip diffs, meshes, upstream tracing, pixel debugging, and shader reads. Use separate JSON output for `--follow`, `--upstream`, or `--diagnose`.
- Deliver `first.html` for a preview alone. The companion `first.json` is an ordinary inspection receipt. Later, pass it via `--reuse` or let `report --auto-io` include it automatically. Specify `--details` only to restrict receipts. Use a new filename and the same cache for full reports; never replace the page a reader is viewing.

## Provide complete shaders per draw

For algorithm explanations, obtain originals for stages that affect the conclusion. The current Codex instance reconstructs key calculations. For an explicit request for all source, use `--readable full` and cover every active stage of selected draws and dispatches by actual bindings, including VS stages without texture reads, stencil-only draws, and reused programs. Prepare in batches with `study --ruri` or selectively with `shaders --targets`. Skip unrelated events. Never invent a PS for a draw without one.

When `scan --bindings` has not confirmed replay positioning at that event, use only its action index. Do not apply another event's code based on candidate bindings. Fill bindings with `--auto-io` or `--details` and verify reconstruction using only the event's own `--shaders` receipt.

Use matching genuine source for verification when available. Otherwise, for key events with original DXBC/DXIL, first read the local `shader-reconstruction` skill's SKILL.md and local execution instructions. Substitute confirmed EIDs and stages below. Reuse existing results for this capture.

```powershell
python -B -X utf8 "<tool>" shaders "<capture>" --targets 48:vs 48:ps 53:cs --ruri "<local Ruri DLL or EXE>" -o "<out>/shaders.json"
python -B -X utf8 "<tool>" report "<capture>" "<out>/region.recipe.json" --auto-io --shaders "<out>/shaders.json" --read-constants --media none -o "<out>/region.html"
```

The command calls `$CODEX_HOME/skills/shader-reconstruction/scripts/reconstruct.py` (default home: .codex under the user directory). Omit `--ruri` if `RURI_SHADER_DECOMPILER` is set. Receipt `file` paths point to local HLSL originals relative to shaders.json. HLSL lists only stages with reconstructions. Each stage/SID algorithm is embedded once, with parameters per draw. The [per-draw explanation](shader.md) retains calculation evidence. When that stage already has a reconstruction, explain current parameters and conclusions without repeating code.

Between commands, [complete the worksheets](shader.md#reconstruct-key-programs). Explicitly pass `--study` or `--shaders` for the final report. The script checks original and renamed code locally and embeds only reconstructed code in HTML. Automatically discovered old receipts can support binding and access analysis but cannot replace reconstruction. Stages without reconstructed code offer no code entry point.

`--study` reuses existing constants without implicitly querying constants for old studies. When replay is authorized, add `--read-constants` to an old study's report or an automatic report with a shader receipt. It spends remaining `--max-queries` on events without constant receipts. For events with partial receipts after budget exhaustion, prepare them again following the [study guide](study.md). `constant_lanes` counts displayed components and `automatic_lanes` the subset generated directly from code references. `constant_gaps` lists only gaps encountered in attempted reads. An empty list does not establish that all programs have values.

Compare `missing_shader_sources` with the requested or explained scope. Fill only relevant gaps. For an empty list, verify actual event stages first. If a required program lacks a complete original, name the affected events and stages rather than falling back to disassembly. Bindings, diffs, and accumulated images alone need no decompilation.

## Minimal report recipe

Start with a title, conclusions for key events, and any necessary algorithm explanations. Use the complete `capture` from this run's receipt rather than sample values. Usually you need not write `reads`, `writes`, or per-slot `views` manually or export images individually. Add fields only for aliases, specific event comparisons, gain, subresources, or explicit connections.

```json
{
  "capture":{"name":"scene.rdc","size":12345,"mtime_ns":"1234567890000000000"},
  "mode":"region","title":"How highlights return to the scene","summary":"Extract bright areas, blur them, and add them back to the original color.",
  "start":48,
  "nodes":[
    {"eid":41,"title":"Extract highlights","note":"Only areas above the brightness threshold reach the smaller target."},
    {"eid":48,"title":"Add the glow","note":"Add blurred highlights while preserving the scene color."}
  ]
}
```

If all outputs share an orientation and need inversion, set top-level `"flipOutputs":true`. This flips color, UAV, and depth attachments but not material inputs. An explicit per-image `flipY` wins. Accumulated images and automatic diffs need no manual `before`. Custom diffs need `before` and `isolate:true`. Use `before` alone for an interval comparison slider. Explicit `links` still require matching `writes` and `reads` at their endpoints.

## Fill in facts from a study

**Write only key events while keeping every detail.** Set top-level `"includeStudy":true` in a region recipe. List only events to explain in `nodes`, in ascending EID order without `range`. Keep events referenced by `start`, `highlight`, guide steps, both ends of manual dependencies, and required shaders. Other events are inserted in order into the preceding chapter, or the first chapter before the first node. Inspect actual images and diffs and describe any exceptional draw affecting the conclusion regardless of area.

Inserted nodes state facts only. Titles describe measured changes to the displayed attachment, or just bindings if changes are uncertain. Details list attachments, state, and access evidence without guessing purposes or causes. `auto_facts.supplementary` counts insertions. Without this switch, `nodes` still selects a subset. Existing nodes and draft validation are unchanged.

For a [region report with `report --study`](study.md#write-only-the-explanations-you-need), you may write only the operation. For example, save a separate `notes.json` retaining the draft EID and use this node:

```json
{"eid":41,"chapter":"Glow","title":"Select bright areas","story":"Darken colors below the threshold.","extraNote":"The threshold comes from this draw's constants."}
```

- A single operation sentence in `story` is equivalent to `["","Operation",""]`. In a guide, `"steps":[41,[48,"Add the glow"]]` reuses E41's title and operation, then a custom short label with E48's operation. Use authored sentences only; do not reference automatically filled operations. You can mix these forms with full triples.
- Omit `note` or leave it empty to fill input textures, depth and stencil settings, known slot write masks and blend modes, attachments for this call, and measured changes from current evidence. Pipeline settings do not prove fragments passed. Raw diffs count separately by baseline and channel. For samples alone, report only sampled points. Distinguish bindings, read code, and observed access. None alone establishes a final visible contribution.
- Add `extraNote` for one extra sentence. A nonempty `note` replaces the automatic paragraph. By default, only blank first and last `story` sentences are filled. Omitting `story` entirely retains the ordinary layout. The first automatic description of a consecutive group also lists changes to commonly measured constants. Compare each draw within the group without assuming identical execution paths.
- After checking original code and actual images, if an ordinary draw needs only read instructions and output state, **explicitly set the middle sentence to `null`**: `"story":["",null,""]`. An empty string still means unfinished. The script prechecks current programs and slots, then verifies final inputs and channel diffs. `auto_facts.operation` counts filled operations. Eligibility does not imply insignificance. Write key programs, guides, causal relationships, multiple color outputs, complex calculations, and evidence gaps yourself. Do not infer a copy, fullscreen coverage, or final visibility from instructions.
- The script writes only new HTML and a matching `.recipe.json`, leaving drafts and input recipes unchanged. `auto_facts.note/input/result` counts automatically filled notes, input sentences, and result sentences respectively. Keep editing `notes.json`. Nonempty text in expanded recipes is treated as authored content.

## Effect walkthrough recipe

To explain an effect visually, organize chapters and steps by visual purpose on top of the minimal recipe. Give each step one image and one sentence. Keep access records, constants, and code in details. Simple diff, binding, or data reports need no story.

~~~json
{
  "eid":41,
  "chapter":"Glow",
  "guide":{
    "title":"What creates the glow around lights?",
    "note":"Keep bright areas, spread them to nearby pixels, then composite with the original scene.",
    "steps":[
      [41,"Select bright areas","Reduce darker colors so only lights and other bright areas remain."],
      [48,"Add the glow","Adding the spread-out colors back gives the lights a soft halo."]
    ]
  },
  "title":"Isolate highlights",
  "story":["The scene color rendered so far","Compare brightness with the threshold and suppress darker areas.","The smaller image retains bright areas for the next step to spread."],
  "materials":{"ResourceId::24":"Scene color: RGB determines brightness"},
  "note":"Include sample points, actual changes, and limitations that let readers verify this conclusion."
}
~~~

- Choose a visually clear representative EID with `story` for top-level `highlight` to open at that step. Set `start` to the observation result relevant to the question. For the final image, verify orientation and final color. Without `highlight`, readers see the final image and overview first. Explain the approach in two or three sentences in `summary` or `guideIntro`. Older recipes without `story` still open in per-draw inspection.
- Group by visual purpose in `chapter`. Put `guide` on one representative node per chapter. Use a concrete question for `title`, an effect summary for `note`, and ordered `[EID, shortLabel, plainExplanation]` triples for `steps`. If two to four steps suffice, skip listing every draw. Do not split a single draw artificially. Use unique anchor EIDs from the report, including the representative node. Earlier images can be starting points. Sequence does not establish dependency. Retain other draws in details and full Flow; do not cut evidence for brevity.
- For a particular output, specify `"displayRid":"ResourceId::24"` on the node. It must be an actual output preview for that step. Otherwise the suggestion uses change magnitude, preview detail, and independent blending state, prioritizing RGB then alpha. For depth- or stencil-only changes, a same-size color image can help locate the change. Suggestions neither determine visual purpose nor alter attachment order, diffs, or evidence scope.
- To compare the same region, set `guide.focus` to one step's EID to share its framing. Verify comparable coordinates, orientation, and extent first. Share only framing, not another draw's change markers.
- Expanded `story` has one sentence each for input, operation, and output in draw details. Use intuitive names and explain terms on first use. State only what evidence supports. Keep numbers and shader explanations in `note` and `code`. Shared algorithms do not justify copying representative parameters.
- Optional `materials` accepts only actual resource IDs from this call's `io.inputs`. Prioritize key textures with “short name: channels and purpose.” Verify against textures, channels, bindings, and HLSL rather than filenames. Label uncertain purposes as inferences. Keep resource numbers and slots in detailed views.
- Local images are framed automatically from actual diffs. Orange highlights mark changes in the selected channels. The full view shows the region in a white box. Detail counts cover the entire attachment. Distinguish stencil-marked area, color changes, geometric coverage, and final visible area. Without a diff, show only the accumulated result.

## Resolve recipe errors

Run `report … --study "<out>/study.json" --media none` normally. The script checks the recipe against this run's study and specified receipts first. Locally detectable constant conflicts fail before connecting to replay or exporting diffs or previews. Success proceeds directly to rendering without another validation command.

For example, `nodes[2] E48:ps b2: invalid constant sample at constants[0].bound.blockByteSize` identifies the third node's first manual constant. Check E48's PS, b2, and the original declaration. If the reflected block size disagrees, retain the symbol and explain the gap. Do not inflate the recorded block size to force a value. Correct `notes.json` and reuse the original study. See [constant values](shader.md).

Supplied pixel references, attachments, and materials are also checked first. Automatic mode retrieves missing stage bindings before checking that call's inputs. Conclusions requiring actual pixels, resource versions, or new `--read-constants` values must wait for that evidence. Passing preflight does not establish visible contribution.

## Generate details

```powershell
python -B -X utf8 "<tool>" report "<capture>" "<out>/region.recipe.json" --auto-io --media none -o "<out>/region.html"
python -B -X utf8 "<tool>" report "<capture>" "<out>/frame.recipe.json" --index "<out>/overview.json" --auto-io --shaders "<out>/shaders.json" -o "<out>/flow.html"
```

Explicitly pass `--shaders` for an existing standalone reconstruction receipt. Reuse a full action index with `--index`. Omit it for local tracing without an index rather than scanning solely for this. Add `--selection "<marks.json>"` for marks. Choose a new output name each time. If the connector cannot reach the local shared Fusion service, use only authorized rdc_fusion tools for verifiable analysis and state whether a report was generated.

**Where did time go?** `elapsed_ms` measures only this command. Full-report `phase_ms` records recipe and index loading (prepare), automatic evidence and bindings (evidence, including automatic diffs), previews (media, including explicit isolation, code, and optional meshes), and final disk writes (finalize). `cache.wait_ms` gives real request waits by tool. The first call may include connection time. Batches count as whole requests. Do not add waits to phase times again. If commands are fast but delivery is slow, check repeated exploration and recipe preparation between commands before increasing replay concurrency.

**Presentation diffs:** `study` and `report --auto-io --media none` without a study default to `--diff preview`. Fusion with `export_textures_memory_v1` streams TGA by EID over a local pipe in batches of up to eight images. The script compares channels before resizing, color adjustment, or WebP encoding, then reuses those images for previews. TGA streams are not written to temporary files or SQLite. `cache.memory_previews` counts streamed previews.

`report --study` uses each study's mode. Older studies and standalone manual diffs default to native mode. Request `--diff native` to compare stored DDS channel bits without reusing preview diffs. Native evidence may be used directly for unsuitable preview formats such as integers, older windows, or existing native diffs. Receipt `diff_basis` counts views by actual `preview` or `native` basis. The evidence budget counts comparison snapshots, not display-only images.

For actual exports, `cache.texture_exports.items` counts images (also `cache.fetched.export_texture`). `calls` counts actual calls: `batches` plus `singles`. `cache.texture_formats` counts images by format. See `export_textures:*` and `export_texture:*` under `cache.wait_ms` for export waits. Mixed batches use `export_textures:mixed`. Mixed exports and early encoding shift some preview work into the diff phase. Compare complete commands or workflows rather than `media` alone. Full cache hits need no GUI connection and produce no export statistics.

**By default, collect only this call's access records.** `--auto-io` combines anchor bindings, shader reads, and output changes. Do not search for origins merely because an SRV, RT, UAV, or DSV exists. Existing receipts may still establish upstream or external inputs.

**For provenance questions**, keep `--auto-io` and add `focusSources` to the **consumer node** based on the question and actual bindings. For example, to explain occlusion, use the draw's bound depth attachment:

```json
{"eid":48,"title":"Edge occlusion","note":"Compare depth test results on either side of the edge.","focusSources":[{"rid":"ResourceId::40","use":"depth"}]}
```

- `depth` checks prior depth, `stencil` checks stencil, `blend` checks pre-blend color, and `resource` checks the texture version read by the shader. Include only relevant items. Two entries can check depth and stencil on one DSV. No need to guess producer EIDs. Omit this field for simple input identification or RT destination questions.
- When both endpoints are known and you need coordinates, channels, or retained background, use `links[].proof`. Use `boundaries` only with an explicit stopping reason. Choose one of these three forms per RID on a consumer. Named links automatically check both ends and the version without searching for other draws.
- Focused sources default to one hop. Increase `--hops` only when necessary, as it also follows other inputs of upstream events. For an explicit request to examine all anchors' histories comprehensively, remove `focusSources` and use `--auto-sources` instead (default two hops). The automatic modes are mutually exclusive.

**Receipts and budgets.** Both automatic modes recognize inspect, trace, and shaders receipts directly in the HTML output directory when capture name, size, and modification time match. Bindings merge by EID. Complete timelines covering the current event are reused by RID. Samples are referenced by filename. `--details`, `--trace`, and `--shaders` each restrict one receipt type. The first two are repeatable. If receipts conflict, explicitly name files from the same run.

The report shares `--max-events 12 --max-queries 256`. The first limits additional upstream events. The second limits new queries for bindings, stages, resource timelines, source and descriptors, preceding actions, diff exports, pixels, and diagnostics. Count batches by item and pixels by point and page. Indexes, previews, geometry, and recipe-specified comparisons count separately. `auto_sources.scope` is `io` or `all`. `focused` lists specified source EIDs and RIDs. For reordering alone, omit both automatic flags and `focusSources` and name receipts explicitly. Images may still be requested. For strictly offline work, use only existing HTML or offline data without starting replay.

Reuse the task directory and cache arguments for copy, order, or illustration edits. For [a fresh run](replay.md#isolate-a-fresh-run), pass this run's `--cache-dir` through final rendering. `cache.reused.report_png` counts retrieved preview groups, `preview_masks` reused preview diff groups, `change_masks` reused native diff groups, and `reused_unwritten` attachments reused across events because an MRT was not written. Size or encoding changes trigger re-encoding from available full-size lossless images. Changing the EID pair recomputes the mask.

For a subset of study draws, `cache.reused.preview_origin` indicates a preview source with the same input version or zero native changes across all channels. `source_event` indicates a source query location for the same stage and SID. Check `cache.fetched` for actual new retrievals. Preview origins cannot establish pixel history, native diffs, or visible contributions.

- For HTML alone, `--media none` leaves no media directory. Default `--media shared` shares `.rdc-media/` by capture and skips original exports on preview hits. Use `--media full` to archive original Fusion exports separately per report. Do not distribute the task cache. `--no-cache` disables SQLite reads and writes.
- DDS and other file exports are stored in chunks in the task cache. Only byte-identical chunks for the same resource and format are shared. Old caches remain readable without automatic compaction. `cache.texture_bytes.raw` and `shared` count original bytes before caching and redundant bytes saved, excluding in-memory streams.
- In-memory previews cache only encoded images and diff masks. Size or encoding changes require replay again without a usable lossless original. `cache.reused.identical_stream` counts reuse for the same event, resource, and display settings. `identical_png` and `identical_tga` count reuse of identical file contents.
- In `none` and `shared` modes, single-layer, single-mip, single-sample RG8 / RGBA8 / BGRA8 textures already obtained for diffs supply native preview pixels directly when DDS confirms tightly packed UNORM. The shared directory gets lossless PNGs as needed. Skip conversion for floating-point, compressed, packed, sRGB, depth, or mismatched layouts. Do not export extra DDS files for ordinary inputs without requested diffs.

Both report types accept repeated `--details` for inspection receipts from the same capture. Prefer `region` for specific effects, with one node per key EID. Separate interleaved draws rather than widening ranges for continuity. Region reports check specified events only and do not count whole-frame omissions. Only `frame` assesses the full action range.

- Detailed anchors include all MRTs from the same call by actual slot. Secondary color slots (`slot > 0`) and depth on draws not dedicated to depth default to 960 px thumbnails; read-only depth defaults to 512 px. Explicit `isolate`, `thumb`, or marked views retain the original size. If binding evidence proves an MRT slot was not written (`write_mask == 0` or the PS signature lacks its `SV_TargetN` and it was not bound as a UAV), keep it in the group and indicate no write or no output. If contiguous action coverage or a complete resource timeline rules out intervening writes from the previous snapshot to this event, reuse that snapshot without another export.
- Single-layer, single-sample 2D SRV previews have a 512 px maximum edge. Studies and `report --study --media none` share input images only when a complete usage timeline proves the version is unchanged. Copies can overwrite even small or block-compressed textures. Obtain separate images per event when evidence is insufficient. UAVs show post-execution state. Keep bindings for array, cube, and volume textures. Label layer 0 when explicitly viewing it.
- Single-file HTML defaults to WebP previews. Alpha is stored separately as PNG or smaller lossless WebP. Constant alpha uses only a 1×1 PNG. Choose `--image-format png` for pixel-exact lossless RGB. Identical images are embedded once. Check `html_bytes` for size. `--media none` saves external archive space without lowering embedded preview quality or shrinking HTML.
- Full-size diff masks are 1-bit indexed PNGs. `--diff native` checks raw byte chunks first and separates channels only in potentially changed regions.
- By default, `study` and `report` neither export meshes nor load old projection caches. `--no-mesh` makes this explicit. Add `--mesh` to `report` only when the user asks to see post-vertex-shader triangles. Add it to `study` too to warm the projection cache. Projected geometry does not show actual pixel changes.
- Automatic follow-ups do not turn candidate events into new nodes. For manual imports without automatic follow-up, entry EIDs specified for `--follow` or `--upstream` need separate anchors. Example `boundaries`: `{"ResourceId::40":"The question covers only the added layer. Treat the background as a given input."}`. A stopping reason does not establish an external origin.
- To show actual changes from one call, set `"before":47,"isolate":true` on an output view. Use the verified preceding action's EID, not simply EID minus one. Confirm defined contents on the same subresource. The script verifies no intervening action and creates a mask in the chosen mode. HTML shows post-execution colors at changed positions. Enable only for selected single-layer, single-sample, uncompressed 2D outputs. Native diffs require Pillow with `DdsImagePlugin.DXGI_FORMAT`. For unsupported formats, thumbnails, or multi-event intervals, use `before` alone for a slider. Unchanged values do not rule out execution. For a target both read and written, use the output's before image. Never label a post-execution image as input.

## Explain this call before its dependencies

Answer the node's question first. Do not infer causes for change-only questions. Explain downstream survival when claiming final visibility. Show useful facts only in prose, access details, Flow, thumbnails, and tooltips. Keep sample misses, per-point test logs, follow-up suggestions, and backend errors in evidence receipts. Do not paste `io.reason`, `sourceGaps`, or `quality.gaps` as explanations. For a position-dependent conclusion, give one hit and necessary comparisons only. Explain the actual effect of occlusion, blending, or access in `why`.

For example, if depth writes are enabled but stencil configuration is missing, label the attachment “Depth writable.” This implies neither changed depth nor disabled stencil writes. Describe any observed local stencil change separately. Mention limitations only where they affect the requested causal explanation, such as “This call changed stencil, but that alone cannot establish that the next draw used it.”

Flow resource lines describe **this call**. Solid lines indicate a read path, test record, or observed write change. Dashed lines indicate only binding or configuration. Gray lines indicate disabled writes, an empty draw, or no observed change. A value can be written again unchanged. Expand access details for slots, comparisons, and changes. Omit audit labels and pass rates from reports and replies.

- **Inputs:** First match HLSL for the same SID and stage to this call's SRV slots. If originals are unavailable, try genuine source from the capture. Query `get_descriptor_access` as needed when operation evidence is missing. Static reflection, names, and manually written readings do not establish sampling. An external input label requires a complete in-frame timeline, read evidence for the current stage, and no earlier potential writes. Do not infer a file or historical frame as its origin.
- **Outputs:** Keep MRTs from one draw together. Prefer reliable per-target pixel changes or specified `isolate`. Compare writable color attachments lacking evidence individually against the immediately preceding action, never using WebP. Automatic diffs use `deltaFrom`. Existing `before` controls manual comparison only. When diffs are unavailable or dependencies need verification, combine sampling by resource, prioritizing marks, changed regions, and hits on same-size MRTs, up to four points per resource. Sampled writes apply only to listed points. Leave gaps where subresources cannot be established for arrays, MSAA, or other targets.
- **Dependencies:** Blue EIDs are navigable. Off-graph events appear only in details with EIDs and sampling evidence. When blending and logic operations are both disabled, do not automatically trace prior color for newly written channels. Treat explicit retained backgrounds and SRV use of the same RID separately.

Automatic follow-ups sample first, then seek writers based on actual changes at each point. For tests and blending, use only coordinates with a fragment from this call. For SRV reads, rely on actual slots and continuous resource timelines. Both on- and off-graph events must pass `verify()`. Draw a link only when both endpoints are in the graph. If a fragment was rejected and background remained, record the observation without automatically inferring a dependency.

For specific points or retention claims, give each conclusion its own `proof` in `links`. Reference `trace` by unique filename only. Coordinates `xy` are original pixels **on this resource**. The observation EID must not precede the consumer. Match capture, RID, subresource, and coordinates in the receipt. Do not fill verification status manually.

| `use` | Required evidence |
|---|---|
| `retained` | Original color was written at this point and survived through the current event. This does not prove shader sampling. |
| `blend` | Same color target, test pass at this point, writable channel. Automatic verification covers addition and subtraction with destination factor One. Verify dynamic weights separately. |
| `depth` / `stencil` | Prior value on the same test attachment and test evidence at the point. Rejected fragments can also demonstrate a test's effect. |
| `resource` | Supply `stage` and zero-based `slot`. Verify an actual write to a single subresource, continuous usage records, and the consumer slot. This establishes use of the resource version, not that a particular branch sampled this pixel. |

`channel` defaults to RGB. Specify R/G/B/A for individual channels or integer textures. Verify tests by depth/stencil. For unclear mappings, intervening writes, or missing records, explain the specific reason instead of drawing the link. Rejected writes or blends rule out only the corresponding claim at that point. A link establishes evidence only through the consumer. Check later survival separately in pixel records.

## Close evidence gaps before delivery

The receipt and HTML use the same `quality` criteria. `resources` counts by anchor, direction, and RID. For `status=partial`, first locate EIDs, RIDs, directions, and reasons in `gaps` that affect the question.

1. **Only bindings for a claimed read:** Check stage and slot. Obtain missing originals for relevant programs with `shaders` and pass `--shaders`. If execution remains unproven, say only that the code contains this sample.
2. **No output hit for a change question:** Check write masks, target format, subresource, and test state. Run `trace` on changed and edge comparison points, or specify `before` plus `isolate`. Do not attribute another MRT's changes to this attachment.
3. **Provenance affects the answer:** Compare `open_sources`, `source_gaps`, and `auto_sources.query_budget` in the receipt. Check coverage first at overwrites, copies, clears, or version breaks. Do not relabel candidate writes as boundaries. Events without requested provenance are not counted in `unchecked`. Zero change is a comparison result, not proof of disabled writes.

Reuse the task cache and regenerate under a new filename after filling key gaps. An explicit stopping boundary is not a gap. `complete` covers only selected report anchors and evidence levels. `slider_only` means explicit isolation failed and before/after images remain.

## Example structure

This example illustrates field relationships only. Do not reuse its values. Copy the full `capture` from this run's scan or trace output or mark receipt. For local questions investigated directly, mark can pin down the target and provide capture identity. Exclude absolute paths, credentials, and session handles.

```json
{
  "capture": {"name":"scene.rdc","size":12345,"mtime_ns":"1234567890000000000"},
  "mode":"region",
  "title":"Where does the halo come from?",
  "summary":"Blur the highlights, add them back to the scene, then tone-map the combined image.",
  "nodes":[
    {"eid":41, "range":[35,41], "title":"Extract and spread highlights",
     "note":"Scene colors above the threshold enter a weighted average.",
     "reads":["ResourceId::40"], "writes":["ResourceId::77"],
     "views":[{"rid":"ResourceId::77","label":"Blurred highlights","channels":{"RGB":"Brightness after spreading"}}]},
    {"eid":48, "title":"Add to the scene",
     "note":"PS  reads the original scene and blurred result. The slider covers all changes between the two events.",
     "reads":["ResourceId::40","ResourceId::77"], "writes":["ResourceId::99"],
     "links":[{"from":41,"rid":"ResourceId::77","why":"This version of the blur is the input at PS t2",
               "proof":{"trace":"pixels.json","xy":[84,35],"use":"resource","stage":"ps","slot":2,"channel":"R"}}],
     "views":[{"rid":"ResourceId::99","label":"Composite","before":47}]}
  ]
}
```

- Set `mode` to frame or region. Order `nodes` by execution. Each node needs a unique `eid` and a `title`. Supply `note` except for `region` with `--study`. The `range` must include the anchor. Omit it for a single event. Group adjacent stages with the same `chapter`. State the main conclusion in `summary` and missing evidence in the relevant note. Keep the marked observation EID in region reports even for a copy.
- When every node has `chapter` and there are at least two chapters, the frame home page opens with an illustrated guide. Use top-level `guideIntro` for a one-sentence thread or let it show summary. Add `"guide":{"title":"Soften the background light","note":"Downsample the background light in stages, upsample it, then add it back to the scene."}` to one representative node per chapter. The guide reuses that node's first preview or shows only a schematic without an image. Without a designated representative, prefer the chapter's first available preview.
- Optional top-level `start` sets the default EID on first entering stage details. Entering from the guide shows the chapter's representative event directly. Reports with marks prioritize the marked view.
- `reads/writes` are arrays of input/output RID strings. `links` point from an earlier node to the current one. The RID must appear in source writes and current reads. For retained background, list the original target in current reads and explain retained contents in why without implying another sample.
- The first `views` entry is the default preview. Output example: `{"rid":"ResourceId::99","label":"Scene color","slot":0}`. `slot` means only the actual zero-based color attachment slot. Input example: `{"rid":"ResourceId::77","label":"PS t2","role":"input","thumb":512}`. `thumb` limits the longest preview edge; omit it for original size. `gain` is an integer from 1 to 256 that brightens display only. Inputs and outputs appear separately. Click images to switch. Bindings without images still show IDs.
- Optional `channels` keys are RGB, R, G, B, A. `flipY` defaults to false. Optional `before` is an earlier event with defined contents for the same RID and display settings. Check the images are comparable. When passing marks, at least one view must match observation EID, RID, and flipY.
- Omit `code` or include multiple sections. `ranges` points to one-based inclusive ranges in the corresponding Ruri HLSL original. Each `reading` item is one line. `focus` is the one-based highlighted line in the **readable version**. The script checks capture, EID, stage, SID, and line numbers. Verify meaning against original code and actual resources. Limit each section to 120 lines. Legacy source snippets and assembly are hidden. Check `omitted_source` and `omitted_assembly` and add readable code for algorithm explanations.
- Select previews, code, and links by evidence. Verify the receipt and actual images from this run. For consequential truncation, view mismatches, or export failures, fix the underlying evidence before regenerating under a new filename. See [browser checks](study.md#browser-checks-when-needed).

## View and deliver

Verify the generation receipt, requested scope, and decisive current images. Deliver HTML that opens directly. Target five minutes end to end for an ordinary full report, including locating relevant events, evidence collection, interpretation, follow-ups, generation, and checks. Never cut evidence to meet this target. If likely to exceed it, state the outstanding key evidence and current findings. Do not expand simple value, overview, or specified local questions to meet this workflow. See [browser checks](study.md#browser-checks-when-needed).

To trace an image, open **Flow**. Inputs are on the left and outputs on the right. Read the card's operations and changes, then click blue EIDs to navigate upstream or downstream. Vertical dashed lines in the event graph indicate execution order. Drag to pan, zoom with the wheel or two fingers, and click the percentage to fit all nodes. Use the event list for bindings. Offline pages neither replay nor send messages. Copy location details or use mark JSON for further investigation.

Outputs with diffs open with change highlighting. Orange marks changed positions in the selected channels against a dimmed background. View the call's original colors at those positions, the accumulated result for the whole attachment, or slide between before and after. No visible preview change does not establish equal raw values. Rewriting identical values will not highlight them.

Color defaults to RGB, or A when only alpha changed. Depth grayscale uses a common curve; brightness does not indicate linear distance. Stencil partitions use the same color per ID across draws. The legend shows IDs without guessing material or purpose. Stencil changes can be located but do not establish another draw's dependency. Thumbnails list preview resolution separately. Diffs and mark coordinates still use original dimensions.

To avoid ordinary PNG exports showing black integer masks, R8, R8G8, and R8G8B8A8 UINT previews use raw DDS bytes. R32 and R32G32 UINT previews show each component's high eight bits. Read original pixels for exact values.

For frame order, open the overview and click a chapter or enter an EID directly. Details start with the left contents panel collapsed. Open it to see the current chapter or all stages. Click a source or destination event to jump across chapters to the corresponding texture. Missing previews are indicated. Reports merged with a quick overview also offer an event directory on the home page for cross-group selection. Frame and merged pages do not generate long images. Export annotated images and mark JSON from the marking area.

For large reports in Kettu, use the adjacent `preview.py` to package a single page or region and frame pages from the same capture, optionally with an overview. Set `-o` to a new preview subdirectory each time. `--compact` shrinks only input and secondary output images in the preview package (longest edges 256 and 1280 px respectively), preserving the first output, comparison images, and marked images. Check receipt `bytes` against the version's capacity limit. Supply `index.html` and all `textures-*.js` files together under their original names. Never replace them with external PNG URLs. In ordinary browsers, open the original self-contained HTML directly.

```powershell
python -B -X utf8 "<scripts-dir>/preview.py" "<out>/overview.html" "<out>/region.html" "<out>/flow.html" --compact -o "<out>/preview"
```

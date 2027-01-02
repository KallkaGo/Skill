# Trace contributions from a result

## Choose evidence that distinguishes explanations

Describe the effect and observation point: capture, EID, RID, subresource, and pixel or buffer range. For a question about one call, inspect that call. For image provenance, start at the **last relevant result showing the effect**, not the first intermediate you find. Assume no particular object, mesh, or pass order.

- For a spatial target, verify a hit on the original image and choose comparison points that distinguish competing explanations. For a thin edge or transparent overlay, compare interior, boundary, and adjacent background. A center point alone may miss the target. Use [trace](region.md) at actual coordinates.
- Without sampleable pixels, inspect the output slot, elements, or byte range used downstream. Confirm the version, compare contents before and after, and locate the consumer's read.

## Trace key branches first

For “What did this call read and write?” inspect only this call. For occlusion, stencil, blending, or input provenance, check pixel history, actual test state, or resource versions as appropriate. To collect evidence automatically in a [report](report.md), set `focusSources` on the consumer node and use `report --auto-io`. For example, even when depth and stencil share an attachment, trace only `depth` if a depth test explains the occlusion in question. When fragment records exist, exclude attachment coordinates with no hit for that call. A texture read does not require a consumer fragment on the input texture.

To trace back through several events, start at the observation event. Supply existing [local evidence](region.md) receipts with `--trace`, repeating for different resources. Omit it without coordinates. Numbers illustrate syntax only, not an object class or pipeline type.

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" --eids 48 --upstream --trace "<out>/pixels.json" -o "<out>/chain.json"
```

Check `discovery.walk`. Defaults: **two hops upstream and up to 12 additional events**, excluding specified events. Prioritize writes at sampled points, then prior target contents, depth, and other inputs. Keep separate writes for different positions. Match `candidates[].bound_output` to real outputs and read `stops` for stopping reasons. `hop` measures distance from a specified event, not confidence.

The default `--max-queries 256` covers **all new queries** in this walk, including specified events, bindings, tool listings, each resource, and every continuation page. A combined binding and stage texture query counts once. Batch items count individually, failures count, and cache hits do not. Check `spent / limit` in the receipt or `discovery.walk.query_budget`. When `limited=true`, `skipped` lists omissions by tool. Locate the EID/RID in `stops` and narrow `--hops`, `--max-events`, or input scope first. For follow-ups, reuse the cache with a new output filename. `cache.requests` counts actual round trips.

When the GUI lists `inspect_texture_usage`, queries for the same RID at one hop share the latest observation point; each `follow[].uses` is then cut off at its own EID. Offset pagination (128 entries per page) requires schema support for `timeline_only`. Older bridges resume by EID, preserving distinct uses at the same EID. Without the tool, draw searches and known bindings still work. Old tool listings are not cached indefinitely, so the same directory can retry automatically after a service upgrade. Check `usage_complete` and `usage_error` and state any gaps. `version_eid` suggests the latest possible write; it cannot replace pixel, version, or read evidence.

## Follow a write downstream

For “Who used this resource later?” follow usage records forward from the version at the specified write. Verify sampling, read ranges, and channels at actual consumer stages and slots. Overwrites, clears, and copies can change versions; partial writes affect only some positions. Label consumers identified only by usage as candidates. Do not chain every call sharing an RID.

## Copies and breaks in history

At Clear or Discard, check coverage before assuming earlier draws survived. At Copy or Resolve, specify a candidate source with `--copy-source "ResourceId::35"`.

An empty draw list from `find_draws_by_resource` does not rule out writes. First locate writes in pixel history. If the GUI supports a usage timeline, prefer `inspect --upstream` with `--copy-source` to check both ends of a copy. If usage records are still missing and the user permits headless replay, explicitly open a separate `backend="headless"` handle through the same MCP for the same path. Verify capture, event, and resource identifiers, then:

1. Call `list_backend_tools` with that handle. If it lists `get_resource_usage`, follow the actual schema: `call_backend_tool(capture_id=handle, tool_name="get_resource_usage", arguments={"resourceId":"ResourceId::…"})`.
2. Match CopyDst / CopySrc or corresponding Resolve entries with the same eventId on destination and candidate source. Check dimensions, subresources, and contents, then continue from the prior valid source write. A barrier is not a draw. Similar colors alone do not confirm a copy. Release this extra handle afterward.

If restricted to headless mode, use only supported queries. Distinguish declarations from actual bindings and identify specific missing capabilities for pixel history, source, or interactive reports. The scripts require the GUI and never switch backends automatically.

## Stencil can change with read-only depth

Suppose a draw disables depth writes but changes stencil at one point on the same depth/stencil attachment (DSV) from 3 to 2. The next draw tests Equal there with reference 2 and read mask 0xFF. The old 3 would fail and the actual pre-test 2 passes. Matching fragment records confirm the stencil dependency. This conclusion fails if the mask removes changed bits, the comparison always passes, face rules differ and orientation is unknown, or unknown values such as -2 appear. Treat intervening unknowns as incomplete evidence, not presumed overwrites.

For a requested source with relevant pixel receipts but missing test configuration, automatic reports call `diagnose_draw` as needed. To check only one draw's DSV state:

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" --eids 48 --diagnose -o "<out>/tests-48.json"
```

This checks the same attachment for a single draw with a DSV bound, without exporting images or repeating pixel queries. Inspect `diagnosis`, `bound.depth_state`, and `bound.stencil_state`. Windows without `draw_diagnostics_v1` retain the original bindings. Note gaps when diagnostics are missing, contradict bindings, or refer to another generation. Configuration shows permitted operations; fragments show actual changes.

## Find candidates one hop away

Use a known EID directly. If you have a scan index for the same capture, place it after the capture path. Numbers illustrate syntax.

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" --eids 48 --follow -o "<out>/join.json"
```

Each `actions[].follow` entry gives an RID, purpose, and earlier candidate EIDs. Prioritize likely effects on the target:

| Observation | Next check | Pitfall |
|---|---|---|
| Shader input | Actual slot, sample coordinates or elements, branch, earlier producer | Binding does not prove sampling. Mip, layer, or time can change contents at one RID. |
| Blending, logic operations, write masks, or partial coverage | Compare prior contents at changed and preserved positions | The output can retain the background. Trace more than the overlay. |
| Depth/stencil tests, discard, or unchanged color | Tests, write enables, failures, earlier depth/stencil writes | Rejection, same-value writes, or changes to other channels may explain no color difference. |
| UAV, indirect arguments, Copy / Resolve | Exact versions before and after, access range, consumer | UAVs may be write-only. Barriers, nearby events, and prior pipeline state do not prove origin. |

`inspect --follow` does not recursively replay candidates. List input RIDs after the flag to limit material queries. Prior color, depth/stencil, and UAV targets remain listed. By default it queries textures for all bound stages. Match buffers to actual resources and byte offsets; explicitly supply RIDs for buffers visible in the summary. Check `usage_errors`, `incomplete_stages`, and `truncated_fields`.

Use `report --auto-sources` only for requested exhaustive upstream tracing. It uses effective independent blending state to exclude branches not needing prior color, still checking MRT writes individually. Explicit `links` / `boundaries` and other read purposes for the same RID remain. When a complete timeline establishes a read-only input throughout the frame, stop at the external input instead of inventing a producer.

**Look for missed parallel paths.** Compare `discovery.indexed_matches` (same index and instance counts), `shader_matches` (same stage and program in known bindings), and usage records. Inspect key candidates normally. For meshes, compare indices, instances, transformed positions, and culling direction. For fullscreen or compute work, compare versions, access ranges, and code. Matching counts, shader, or depth target alone never establishes a dependency.

```powershell
python -B -X utf8 "<tool>" inspect "<capture>" --eids 17 31 42 -o "<out>/candidates.json"
python -B -X utf8 "<tool>" inspect "<capture>" --eids 48 --reuse "<out>/candidates.json" --follow "ResourceId::77" -o "<out>/join-refined.json"
```

**When candidates are missing or timing conflicts:** Even fully paginated GUI `find_draws_by_resource` results may omit dispatches. Query `pixel_history` at texture coordinates read by the consumer. For `directShaderWrite`, check the event's UAV, write coordinates, and before/after values, then inspect the consumer's Load or sample. Without history support, follow `bound.next_uses` from inspected events or query dispatches only in the suspect interval. Include known writes with `--reuse` or an index containing bindings. Verify copies, clears, and prior frames as [breaks in history](#copies-and-breaks-in-history).

## Test counterexamples before stopping

1. Check existing color, depth, or data **before the earliest event claimed to produce the effect**. If the feature already existed, follow that resource branch. State where you stop for undefined contents or pre-frame inputs. No need to trace back to a completely black image.
2. Verify at the consumer: was the upstream change read, did it pass tests, and did it survive to observation? If one pixel changed during composition while its neighbor was already present, explain both paths. A change seen only in an intermediate is not a final contribution.
3. Default to `--auto-io` in [reports](report.md). Point `links[].proof` at actual receipts and coordinates for specific claims. Use `boundaries` only for explicitly terminated branches. Different positions in one RID can come from different events. Off-graph producers can support claims; add only key events readers need to visit.

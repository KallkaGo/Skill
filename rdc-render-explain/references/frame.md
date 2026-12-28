# 看一帧

## 需要整帧导航时

```powershell
python -B -X utf8 "<工具>" scan "<场景.rdc>" -o "<输出>/overview.html"
```

问整帧流程时，给出 `overview.html` 和关键观察。它只读 Pass 摘要与动作目录；同名 `overview.json` 留作索引。只看概览不查绑定、不导图、不反编译。只需 JSON 时用 `scan -o "<输出>/frame.json"`。用户可在 HTML 里跨组勾选 Draw / Dispatch，点“复制定位”取得捕获名与 EID 列表。已指定 EID、像素或目标时直接查，不要求用户操作页面。

分组用于导航，不代表已验证的资源链。Pass 可能截断，Marker 父 EID 可能大于子绘制；分段或不完整的目录不推断父子关系。检查 Action 中的 render pass 开始/结束、Copy、Resolve、Clear 和 Present，区分无工作量与间接参数未知。多个 Present、VR 双眼或离屏渲染不能凭最大 EID 决定最终表面。

## 精查：只请求影响结论的事件

已知 EID 不必生成概览。只查数值或绑定用 JSON。需要看累计主图可用[关键绘制速览](report.md#关键绘制速览)，要看本次实际改动则用[指定附件差分](report.md#只看哪些像素变了)。

从明确的目标、最终写入、合成点或真正不确定的阶段边界开始。单查绑定用下例；解释成因时按 [贡献追踪](contributions.md) 只追影响结论的资源。初次概览不做回溯。示例数字要换成实际捕获中的事件：

```powershell
python -B -X utf8 "<工具>" inspect "<场景.rdc>" "<输出>/overview.json" --eids 41 48 53 -o "<输出>/detail.json"
```

没有索引就省略 `"<输出>/overview.json"`。多事件可加 `--brief` 看最多 8 组候选，`omitted` 是未展示组数；完整 JSON 不变，分组不表示输入相同。同一输出目录自动复用缓存，也可用 `--reuse "<输出>/detail.json"` 指定已有精查回执。输出用新文件名。检查 `binding_queries`、`reused`、`binding_errors`、`truncated_eids` 与 `incomplete_stages`。用 `bound.truncated_fields` 定位截断字段；`out_next` 截断只说明后续使用举例不全。

**事件号相同，Shader ID 却不一致时**，先核对绑定，再解读代码。GUI 桥接返回 `replay_seeks=0` 只表示跳过了定位，不能证明控制器仍在这笔绘制。精查会单独补查可疑项；新版窗口支持用 `view="full"` 强制定位。若 `--details` 指向已识别的错包，用 `inspect --eids` 重取所需事件并换用新回执。不要把旧回执里的槽位与新 Shader 拼在一起。

精查的 `batch_query → get_bindings` 默认带 `texture_stages="auto"`：取已绑定的 PS/CS，输入或 UAV 摘要截断时取全部。指定 `--follow` 或 `--upstream` 时，入口和还要继续追的事件用 `"all"`。实际槽位看 `bound.stage_textures[阶段].textures[].location`。旧桥接或只有摘要的缓存会按缺失阶段补查；显式返回的不完整结果保留 `complete` 和 `errors`，不作为完整缓存复用。纹理列表不包含缓冲区。复制与呈现用资源使用记录或像素历史，不沿用上一次绘制的管线。

- 需要细分连续区间时才用 `scan --start 100 --end 260 --bindings -o "<输出>/range.json"`。按 Marker、RT、深度、UAV 和操作类型合并的候选段仍要核对 Shader 与状态。只有用户明确要求逐事件全量绑定时才做无范围的 `scan --bindings`。
- 直接查 MCP 时，先用 `get_bindings` 的 `result.data` 核对 `context`、`pipe.sh`、`io.in_tex/out_rt/out_ds/out_uav` 和 `state.blend`。检查各 `*_meta.truncated` 与绑定查询错误；摘要中的 slots 可能是列表索引，真实绑定点用阶段纹理的 location 与 Shader 反射确认。缺阶段时再查 `get_bound_textures(stage=...)`。Compute 不继承上一次绘制的颜色附件。管线概览用 `get_pipeline_state`，缺失字段不能当成关闭。
- 从最终图像逆向追踪，再按执行顺序解释。对每条关键边记录生产 EID、RID、消费 EID、实际采样/读写依据和该结果如何合入后续画面。用 `find_draws_by_resource` 定位候选，检查中间是否有重写、清除、局部累积、不同 mip / slice 或跨帧输入。资源 ID 相同不等于版本相同；单次绘制的多个 MRT 是并列输出。缺少证据宁可保留缺口，不画因果边。
- 对代表性的输出和打包通道查看真实图像。结合 Shader 公式与使用者判断通道语义，不凭格式猜法线或深度。确认最终画面包含应有的后处理和 UI，而非只看最后一层。只展示关键分支和合流，不做几千张逐绘制卡片。

## 让人既能顺着看，也能沿纹理反查

按 [报告格式](report.md) 创建 `mode: frame` 配方。先按画面的变化分成少量章节，每章挑一个有代表性的事件写 `guide`。例如多次缩小、放大的背景光处理，在首页只讲“柔化背景光”，进章后再看每个尺寸。首页用现有预览，不为导览追加抓取。

章内按资源版本和实际用途拆阶段。每段的 `range` 尽量不重叠，`eid` 选能代表该段输出的实际事件。遇到前后两次深度构建、分辨率连续变化、效果层合成或 UI 接管，分别保留关键中间结果。缩略图必须对应锚点执行后的真实资源；资源被丢弃、清理或复用后，不能用晚一刻的截图替代。

- 精查报告传 `--index` 和 `--auto-io`。给锚点补读写，仅为需要解释来源的节点填 `focusSources` 或 `links`，不对整个 range 逐事件回溯。需要限定精查回执时才逐个传 `--details`。没有绑定的事件仍能展开看调用。检查覆盖统计中的遗漏、截断和零工作量。Draw、Dispatch、Copy、Clear 计入覆盖，Present 单列；核对归在 Action 中的其他重要操作，不扩大区间掩盖空白。
- 多目标绘制逐项核对 `rt_slots` 与 PS 输出签名。绑定了 RT5、输出了 SV_Target5、实际改变了像素是三件事；结合写掩码、深度状态和前后对比解释差别。间接参数中有 0 时不要把绑定当作新增贡献。
- 用回执核对本次读写和跨事件关系。读者可在 Flow 点蓝色 EID 跳到消费方，再沿输入回到来源。不要由实线推断上游。`why` 是分析说明，`proof` 才引用实际证据。图外来源显示在“读写详情”，不生成跳转。

方法参考：[Bread 整帧工作流](https://github.com/Straw1997/renderdocBread/blob/3906e66b19a30521cc5f6c8f486bd43de2eb9e80/.agents/skills/renderdoc-explain-event/references/frame-rendering-flow.md)。本实现不依赖它的宿主工具。

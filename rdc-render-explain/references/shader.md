# 从输出反推 Shader 算法

先确定要解释的输出、通道或未写入的像素。对同一 EID、stage、SID，从目标赋值回查影响结果的参数和分支。只问算法时可直接说明公式和本次实值；要做报告时才把计算按读者能复算的顺序写进节点的 `code`。完整原稿与命名版只在本地用于核对。

**减少讲解的程序数，不截断关键计算。** 同一阶段和 SID 选一个代表事件讲算法，其他事件只补本次不同的参数和分支。仅当具体分支、UV 或中间值会改变答案，且绑定、常量和已有回执不能区分时，才对命中的点用 `debug_pixel`。用户已明确要求的程序或路径仍逐项回答。

## 重构关键程序

需要解释算法时，由**当前 Codex** 整理决定结果的关键计算。只问绑定或哪里有变化不必重构。若找到的只是中间材质写入，沿实际消费者找到相关计算。DXBC / DXIL 反编译与重构先读本机 `shader-reconstruction/SKILL.md` 和它的 `references/readable.md`。两个 Skill 独立安装时用 `$CODEX_HOME/skills`（默认 `~/.codex/skills`）定位。脚本只做确定性工作，不会在后台另调模型。

只在需要反编译 DXBC / DXIL 时检查 Ruri。优先用本次指定的 `--ruri`，否则读取 `RURI_SHADER_DECOMPILER`。缺少有效路径时，按 `shader-reconstruction/SKILL.md` 的「运行 Ruri」引导用户提供路径并选择是否保存。若本机已有 `$env:LOCALAPPDATA\RenderDocMCPFusion\ruri\Ruri.ShaderDecompiler.exe`，可把它作为候选提供给用户。验证通过后用 `--ruri` 继续本次任务，未经同意不保存。

只看画面变化或绑定、已有匹配的完整源码或处理非 DX 字节码时，不询问 Ruri 路径。不把其他语言标成 HLSL。

1. 用 [`shaders --targets`](report.md#逐笔提供完整着色器) 取所需 EID 和阶段，或复用启用了重构的 `study`。导出范围与阅读版范围分开：`--targets` 限定导出；默认 `key` 模式下，`--key-shaders 48:vs 48:ps` 指定必须重构的程序，不排除其他阶段。若用户要求全部源码，覆盖所有指定阶段并用 `--readable full`。只要本地原稿用 `--readable off`，它不关闭反编译。
2. 用户给元数据时先核对明文字节码与变体的对应关系，按上述工作单说明传 `--metadata <配对目录或索引>`。若此时还不知道实际变体，先取完整原稿，配对后从底稿离线 `prepare` 到新目录，成稿追加 `--reading-dir <新目录>`。没有可靠映射时仍可按原稿重构，不能猜字段。
3. `<底稿名>.media/reading/.worklist.sqlite` 出现后，按 `shader-reconstruction/references/readable.md` 查看实时 `status`，先做必选项，再按实际输出和消费者补选。优先发布已经就绪的关键程序，不改变回放顺序。未命中重构库的必选任务先看 `<任务>/focus.txt` 的并行分量与同式候选，完整候选见 `assist.json`。按原行核实分量顺序、精度与依赖，不能把候选直接当成重构版或引文。从原行回查输入、位转换、`precise`、控制条件和各路写出；缺中间量用 `readable.py slice --work <工作单目录> --job E48-ps --lines 73 96` 续查。切片不穷尽函数、跨行语句和动态分支，片外代码和未识别写法回原稿。单人解读独立程序时，按就绪的任务 ID 在各自目录写 `parts.json`，一次运行 `readable.py check --work <工作单目录> --worker A --jobs E48-vs E48-ps`，只重查 `failed` 中的项。要复用近似变体或多人协作时仍用 `next → check --job`，先领取再写。无法确认的计算保留原式。即使全部命中，也要逐笔核实本轮绑定、常量和画面；节点的 `code` 只讲本次证据。
4. 需要报告时用 `report --study` 或 `report --shaders` 自动复核并嵌入结果。检查 `reading_plan.warnings`、`readable_programs`、`named_programs` 和 `missing_shader_sources`。原稿完整不等于重构完成。命中的静态程序不证明本次分支执行或资源访问。

重构库默认在工作区的 `analysis`。给 RDC 传了 `--cache-dir`，重构库也会随它走；可用 `--shader-cache-dir` 单独指定。用户说“从零开始”或“禁用缓存”时按[本轮独立目录](replay.md#本轮独立目录)操作，`readable.py` 的 `--cache-dir` 始终指向本轮重构库。明确传 `--no-cache` 时跳过持久库读写，仍会生成本轮工作单。

先在 `locate.txt`、`.bindings.txt` 看阶段、SID 和 Shader 资源名（完整名见 `bound.shader_names`）。名字只供定位，不必为已有名字重查管线。`study` 沿用刚核对的绑定；不同 SID 仍各自导出，核对阶段和完整字节一致才共用一次原稿反编译，符号布局另查。补查纹理读法时，已有原稿优先；缺源码的阶段与 SID 去重后合批查询。调试源码只能辅助定位读取，不能替代重构稿或其引文。

报告的 **HLSL** 只显示已核对的重构版，标明「关键计算」或「完整重构」。从阶段和计算段定位，复制与保存只导出当前重构稿。未重构时不回退到其他版本。`named_programs` 统计本地命名结果；实际展示范围看 `readable_programs`。

## 符号对照

「HLSL → 本次参数」展示当前绘制的常量值、纹理与缓冲区。没有重构版的阶段可从事件详情查看绘制参数。只有原稿行唯一对应一段重构计算时才提供跳转。纹理只在阶段、SID、空间、槽位、唯一描述符及读取代码匹配时关联；不要把 tN 映射到 uN。定位到采样代码不证明任一片元真的执行了该分支。

`study` 默认在 Ruri 原稿中找静态下标和分量，用本次事件的反射核对阶段、SID、槽位、绑定范围和块大小，按缓冲区合并区间读取，只保留被引用的分量。自动值按声明显示为 float，悬停查看原始位。读取到数值不证明分支被执行。动态下标、布局不明确、缺少反射或预算不足时，查 `constant_gaps`，保留原式。

先查 `study.json` 的 `constantSamples` 和回执 `constant_gaps`。**HLSL 声明与反射块字节数不一致**时，补读字节也不能按该数组解释，保留符号，不填手动值。其余情况先复用本轮原始字节和绑定记录。缺值且已获准回放时，按同一 EID、stage、slot 的 `inspect_cbuffer_values` 找到 bound；确认 SID、资源、绑定范围和数组布局后，用 `get_buffer_contents` 读取对应 16 字节。把以下字段组成一条记录，追加到该节点的 `constants` 数组。手动解释只覆盖所选分量，但整行 16 字节都参与核对。绑定或重叠分量的原始位冲突时，报告会停止生成：

- `eid`、`stage`、`sid`、`slot`：实际事件号、小写着色阶段、完整 Shader 资源 ID、b 寄存器号。保留原 `bound`（含 rid、descriptorType、arrayElement、byteOffset、byteSize、blockByteSize、bufferSize）。
- `offset` 是缓冲区内的绝对字节偏移，即 `bound.byteOffset + 16 × 行索引`；`hex` 是该行完整的 32 个十六进制字符。用 `component` 指定 x/y/z/w 中一个分量，`format` 指定 float、uint 或 int 的位解释。按最终用法选择，尤其区分整型模式开关和 asuint/asfloat 往返。
- 可选 `inference` 只写有证据支持的用途，例如“毛绒壳层编号”。值由字节计算，用途单独标成推断。只处理 space0、packoffset(c0) 开始的单一 float4 数组及静态下标。对动态索引、打包成员、无回执的量保留原式；不填猜测值。

## 绘制对比

在「HLSL」先选阶段，再点「绘制对比」。参考列表只含报告中与当前阶段 SID 相同的其他 Draw 节点，整组程序一致的排在前面。没有候选时切换阶段，或查该绘制自己的「本次参数」。参考在左、当前在右。

- **常量**：只对齐同阶段、同 SID、同槽位、同下标和同分量的双侧取值，按原始 32 位比较，不按舍入后的数字。单侧取到的分量单独计数。带箭头的变化项可跳到当前绘制的重构计算段。
- **纹理和状态**：槽位按用途、空间、寄存器和数组元素区分；槽位记录不完整时跳过该阶段。资源 ID 相同不保证内容相同。管线和提交参数比较双方有记录的字段，包括深度、模板、混合、剔除和提交量。
- **变化区域**：橙色显示两笔绘制各自相对前一动作的原始通道位变化。可选择颜色、Alpha 或深度、模板。区域重合或同时出现参数差异都不能单独证明因果；结合当前 HLSL 用法和同位置像素历史判断。

## 核对计算和引文

交付前从片段输出往回读一遍：

- 每个中间量要么在片段中定义，要么明确说明来自哪个输入、寄存器或先前步骤。给 `b0[i]`、`tN` 等起有依据的用途别名，在 `fact` 里保留位置和分量。用途不明就保留原符号，不假装恢复了原变量名。
- 解释分支时保留条件与两侧取值；只演示命中样本时，把代入值放在旁注，不把某个像素算出的常量写成通用公式。不要留下算了却没用到的条件。
- 若只还原到查表或混合权重，就在该结果停下，说明它后面还要参与什么计算。不要用没有来源的 `shadedColor` 等占位量直接赋给 RT。解释最终像素时则继续追到实际输出，把混合和存储量化另列。

Flow 的“采样代码”或“读取代码”要求同时匹配本地原稿或真实源码中的纹理寄存器、空间、Sample / Gather / Load 操作，以及本次事件的完整槽位和资源。数组、重名、条件编译等不能唯一对应时，查看原稿和反射。动态描述符访问只证明该事件访问过资源，不能定位某个片元；`static_reflection` 或 `accessed=null` 不能当作动态证据。

1. **找写入点。** 对照输出语义与槽位，分清 MRT 的各通道、深度、UAV 地址和写入条件。追到入口的实际返回值；中间同名变量不一定就是输出。
2. **展开决定结果的运算。** 保留通道选择、坐标空间、数值类型与转换次序、常数、归一化、截断和权重。遇到分支、丢弃或提前返回，交代条件来自哪里、两侧分别写什么。静态代码能说明可走的路径；要断言某个像素走了哪侧，需核对该点输入、参数和执行证据。
3. **核实读取。** 将参与算式的变量经声明对到实际绑定的阶段、寄存器、space、数组元素和 RID。区分 `Load` 与采样器过滤；保留 mip、采样偏移、CBuffer 字节位置或索引。只声明或只绑定的资源不可写成已读取。遇到动态索引或未还原的参数，保留符号并写明缺什么。能取到同一执行时刻的数据时，选能区分候选算法的点，代值复算关键中间量。
4. **另查写入条件。** 对 PS，分别核对深度/模板测试与写开关、目标旧值、RGB 和 A 各自的混合及写掩码。比较 Shader 输出与附件实际变化时考虑格式转换。不要把绘制状态写成 HLSL，或由输出表达式直接断言屏幕结果。

## 一段计算对应哪些行

用 `rdc.py study … -o study.json` 时，先在同目录的 `study.hlsl.txt` 搜 EID 或 SID。每个阶段和 SID 只列一次，`L` 是原稿行号，`…` 表示跳行或行尾截断。摘要按关键字选取声明、读取、分支、计算与写入，可能漏掉中间步骤。按变量名回到该事件的 `shader.raw.hlsl`，读完要引的区间并追到输出。不能根据摘要缺行断定没有读取或分支。

**配合 `report --study study.json`**，节点的 `code` 数组可用简写。下例与下方完整配方引用同一份 PS 原稿：

```json
{
  "stage":"ps",
  "why":"颜色和深度共用整数坐标。PS 没有叠加背景色。",
  "parts":[
    [["uint2 p = uint2(int2(position.xy));"], "屏幕 XY 先转 int 再转 uint。",
     [10,10,"SV_Position"], [21,22,"uint(int(gl_FragCoord.x))"]],
    [["SV_Target0 = t0.Load(int3(p, 0));"], "t0 space0（RID 40）的 mip 0 RGBA 原样写到目标 0。",
     [1,1,"register(t0,"], [15,15,"SV_Target0"], [23,27,"_8.Load("]],
    [["SV_Depth = t1.Load(int3(p, 0)).x;"], "t1 space0（RID 41）的 mip 0 只取 X 作深度。",
     [2,2,"register(t1,"], [16,16,"SV_Depth"], [28,28,"_9.Load("]]
  ],
  "fixed":"深度比较 Equal，禁写深度。通过时 RT0 的 RGB 按 One + One 相加，写掩码 0x7 保留目标 A。"
}
```

每段写 `[阅读版行数组, fact, [原稿起行, 止行, 关键原文], …]`。选能识别该运算的连续原文。脚本按 EID 和阶段取 SID（手填须一致），自动拼接阅读版、计算每段覆盖的行号，核对片段并展开为整段引文。`focus` 默认指向最后一个非空阅读行。不要混用 `parts` 与 `reading`、`steps`。

### 完整配方与逐行复核

用 Python 整理配方时，可从本 Skill 的 `scripts` 导入下列函数。先读本地原稿，选准行号和关键表达式，再一次生成该段的完整引文，避免手抄长代码。引文保存在本地配方，报告生成时会重新逐行核对。下例接续本节的 PS 示例：

```python
from readings import programs_from, quote
from rdc import read_json

# receipt 是本次 shaders.json 的 Path。用本次实际的 EID、阶段、行号和表达式。
ps = programs_from(receipt, read_json(receipt))[48, "ps"]
refs = [quote(ps, 1, 1, "register(t0"), quote(ps, 23, 27, "_8.Load(")]
```

将 `refs` 放到相应的 `steps` 项。区间越界、缺少原稿或指定片段不存在会报错。不要只给行号让脚本猜算法。

例：PS 直接输出一张纹理的颜色，为什么还能看到原来的背景？先看原稿 L15–16 的两个输出。沿 L24–28 往回看，颜色取 t0 的四个分量，深度只取 t1 的 X。背景是否保留，要另看 RT0 的混合状态。下面是一个 `code` 数组元素；SID、绑定和绘制状态是示例，实际填写以本次证据为准。

```json
{
  "stage":"ps", "sid":"ResourceId::70", "focus":3,
  "why":"PS 用同一像素坐标分别读取颜色与深度，没有条件分支，也没有在代码里叠加背景色。",
  "reading":[
    "uint2 p = uint2(int2(position.xy));",
    "SV_Target0 = t0.Load(int3(p, 0));",
    "SV_Depth = t1.Load(int3(p, 0)).x;"
  ],
  "steps":[
    {"span":[1,1], "fact":"屏幕坐标 XY 先转 int 再转 uint，作为两个 Load 共用的整数坐标。",
     "refs":[[10,10,"float4 gl_FragCoord : SV_Position;"],
             [21,22,"uint _25 = uint(int(gl_FragCoord.x));\nuint _26 = uint(int(gl_FragCoord.y));"]]},
    {"span":[2,2], "fact":"PS t0 space0（RID 40）在 mip 0 读取 RGBA，四个分量原样送至目标 0。",
     "refs":[[1,1,"Texture2D<float4> _8 : register(t0, space0);"],
             [15,15,"float4 SV_Target : SV_Target0;"],
             [23,27,"float4 _28 = _8.Load(int3(uint2(_25, _26), 0u));\nSV_Target.x = _28.x;\nSV_Target.y = _28.y;\nSV_Target.z = _28.z;\nSV_Target.w = _28.w;"]]},
    {"span":[3,3], "fact":"PS t1 space0（RID 41）用同一坐标读取 mip 0，只把 X 分量传给深度输出。",
     "refs":[[2,2,"Texture2D<float4> _9 : register(t1, space0);"],
             [16,16,"float gl_FragDepth : SV_Depth;"],
             [28,28,"gl_FragDepth = _9.Load(int3(uint2(_25, _26), 0u)).x;"]]}
  ],
  "inference":"结合两张输入的画面，可能是在按深度合成一个独立图层。",
  "fixed":"该绘制深度比较 Equal，禁写深度。通过测试时 RT0 的 RGB 按 One + One 相加，写掩码 0x7 保留目标 A。"
}
```

- `focus`、`span` 指向阅读版。每个非空行恰好归入一段；一段可跨多行。`fact` 写可查的计算关系。用途推断填 `inference`，绘制状态填 `fixed`，无关可省略。
- `refs` 每项为 **[原稿起行，止行，区间完整文本]**，行号均从 1 开始、含两端。逐行核对本地重建稿，忽略行首尾空白，不用省略号代替中间行。不相邻的声明、条件、赋值分开引。脚本从引文生成 `ranges`，不用另填。页面中的行号只定位本段解读。引文匹配不验证语义改写、分支执行或回放等价。
- 原稿文件应是相对 `--shaders` 回执目录的 UTF-8 .hlsl。旧配方只有 `ranges` 时只能核对行范围；没有原稿时无法复核。新讲解缺原稿、引文有误或行数冲突时应先修复证据。

同任务缓存按捕获、实际绑定的 SID、stage 和重建工具文件版本复用默认参数生成的 HLSL。同一程序跨 EID 可复用，资源、常量、分支与混合必须按事件核实。命中时在新输出目录写出原稿和对应回执，不重复导出字节码或运行 Ruri。更换工具依赖或需要新的原始字节码时另开一轮。

# 用当前 Codex 整理可读 HLSL

RDC 报告只展示重构版。原稿、命名版与逐段引用留在本地用于核对。**工作单是交给当前 Codex 的输入，不是要用户填写的表单。**

## 一支就绪就开工

`rdc-render-explain` 的 `study` 和 `shaders` 会调用 `prepare`。在工作区根目录操作；把下例路径换成实际位置。看到 `<底稿名>.media/reading/.worklist.sqlite` 后就能领任务，不用等 `requests.json` 或整批图片。独立输入使用自己的 `--work`。

**本轮指定了重构库时**，给下例的 `next`、`check` 和单独执行的 `prepare`、`finish` 都加 `--cache-dir "<本轮重构库>"`。它对应 RDC 的 `--shader-cache-dir`，没单独指定则对应 RDC 的 `--cache-dir`。从零分析时用新目录，不要省略参数而回到工作区的共享库。报告自动复核时也要沿用 RDC 的本轮参数。

```powershell
$reader = '<shader-reconstruction>/scripts/readable.py'
$work = '<输出>/study.media/reading'
python -B -X utf8 $reader status --work $work
# 单人解读独立程序：先在各目录写好 parts.json，用实际就绪的任务 ID
python -B -X utf8 $reader check --work $work --worker A --jobs E48-ps E53-cs
```

**批量核对独立稿。** 从 `pending` 选必做项，按问题从 `candidates` 补选。只在自己独用的工作单上直接写这些目录。每支仍需审阅原稿、核对公式和分支。若用了元数据，从 `requests.json` 确认各项的 `named`、`warning`，清单尚未生成时可先用下方的 `next` 领取查看。

用下文的 `parts.json` 或双文件写法。`--jobs` 按已就绪的任务 ID 去重，逐支领取、核对和入库；它不搜索近似变体，也不为未领取的程序生成 `reuse` 编号。

看回执的 `checked` 和 `failed`。有失败时退出码为 1，已通过的保留，失败项不会新增占用。修正后只重传失败的 ID。其他人占用的、已入库的或尚未就绪的项不能领；若自己有未完任务，先核对或归还它。整单仍须通过成稿复核，不能用批次成功代替。

**需要变体参考或多人协作时**，先领取再写，用下面的命令代替批量核对：

```powershell
python -B -X utf8 $reader next --work $work --worker A
# 按返回的 work 目录完成这一支；这里的 E48-ps 换成 job.id
python -B -X utf8 $reader check --work $work --worker A --job E48-ps
```

- `next` 先领最复杂的就绪必选程序，近似变体尽量错开，让第一支先成为参考。获准并行时每人用不同的 `--worker`，独占一个目录，`check` 通过即入库，马上再领。原名再次 `next` 会接回未完任务；停止前用 `release --work $work --worker A --job E48-ps` 归还，保留文件。
- `waiting` 表示仍在准备或其余必选项有人在做，可先核对其他证据。`complete` 只代表当前必选已清空。普通分析按目标从 `status` 的 `candidates` 补选，用 `next … --job E48-ps` 指定；`full` 必须覆盖全部。发现准备命令失败就停止用这份工作单，不要循环等候。
- `requests.json` 是准备完成时的清单，实时领取情况看 `status`。每项 `uses` 列出本次绘制，`members` 是共用该程序的代表项。命中 `cached: true` 仍要看是否覆盖问题。旧摘录只讲颜色而本轮需要深度时，直接补全该目录的重构稿与引文，再用 `finish` 复核；完整模式不会命中局部摘录。
- 按 `job.id` 读完整的 `shader.raw.hlsl`。有 `named: true` 再读 `shader.named.hlsl` 和 `symbols.json`，行号可能不同。先看 `warning`：配对冲突时保留原稿和中性名字，反编译器报错查 `ruri.log`。需要换符号或工具时从含字节码的底稿重新 `prepare` 到新目录，报告用 `--reading-dir` 指定它。

## 按原行切片

已就绪且需要新写的必选任务先读 `<任务>/focus.txt`。它按写出、返回、丢弃和资源访问向上找定义；列出原始行号、输入、位转换、精度、条件和写出。遇到多个赋值，核对各分支实际能到达哪些写出。候选任务、指定中间量或命名版用同一工作单续查，无需领取或重跑：

```powershell
python -B -X utf8 $reader slice --work $work --job E48-ps --lines 73 96 --depth 12
python -B -X utf8 $reader slice --work $work --job E48-ps --named --lines 104
```

省略 `--lines` 按程序选入口。默认回查 10 层，最多展示 384 行。`--named` 的行号独立。遇到未展开定义、跨行、函数、循环或动态索引，回完整原稿确认。切片不分析执行路径；没有识别到入口也要检查实际输出。不要压缩数值、删除类型、`precise` 或位转换。每支仍须逐项说明输入、公式、分支和输出的核对依据。

**先看切片中的并行分量和同式候选。** 最多列 12 条，优先选定行。比如 `L35-36 · a, b ← precise float2 lanes_L35 = v.yx * gain;` 表示第 35 行算出 a、第 36 行算出 b，对应向量的 x、y；保留输入的 y、x 顺序。后续只有 a 单独再乘一个系数时，另写 x 分量的修正。`lanes_L35` 是临时名字，不能据此认定物理含义或把候选当成成稿。

任务目录的 `assist.json` 保留原稿候选、原行和分量顺序。`repetitions` 中的 `declaration` 合并相邻、互不读取、精度相同的 float 标量；`sameAs` 指向同一直线代码里先出现的同式。只识别逐行声明、已知 float 输入、固定索引、单分量和基础算术；不跨赋值、控制流或未知操作传播。函数调用、位转换和动态下标等仍读原行。候选仅供本地核对，不生成引文、数值样本或验收结论。

## 变体只写差异

领取后先查本支输入、采样器、常量偏移和写出条件，再对照以下本地材料。没有候选就按原稿写。

- `bindings.hlsl` 按真实槽位生成声明。布局不明的块保留原声明；复查未映射字段、矩阵方向、动态下标和位转换。
- `reuse.json` 只列能重新定位引文的函数段。索引从 1 起，核对当前输入、调用点、所需结构体和 `dependencies` 后才能选用。多个重载可同属一段。不要改这个文件。
- `changes.json` 是相近基础稿中**未通过匹配**的函数，仅供对照。先查 `changedBindings` 和 `inspect`；`near` 是大致范围，`changedRanges` 指变动区间序号，`checkLine` 指需核对的依赖行。按目标源码修订 `reference`，重新选取目标引文，不可用 `reuse` 导入。入口、资源和实际分支必须按本支编写。

推荐只写一个 `parts.json`。复用下文 `review.json` 的 `scope`、`focus`、`checks` 和可选 `samples`，把 `sections` 换成下列形式。示例只展示三种段的写法，不是一份完整程序：

```json
[
  {"title":"资源声明","bindings":true},
  {"reuse":1},
  {"title":"投影偏移","code":"precise float2 Offset(float2 v, float w) { return v * w; }",
   "raw":"383-384","named":"417-418"}
]
```

`bindings` 只适用于检查后可原样采用的声明；需要调整时改写为 `code`。自行编写的段给出目标原稿区间；有命名版时同时给它的区间。`parts.json` 中可写 `"raw":"12,18-20"`，等价于 `"raw":[[12,12],[18,20]]`，`named` 同理。行号从 1 起，含两端；只选支持本段的区间，不能整份照搬切片索引。`check` 按顺序拼接，自动生成段行号、确切引文和下面两个文件，拒绝缺失依赖或冲突稿件。不要混用两种写法。没有工作队列的旧目录继续用双文件写法。

## 直接写 HLSL 和核对记录

在同一程序目录写两个 UTF-8 文件，不改字节码、原稿、命名版或工作单。下例演示代码与引文的关系，不要照搬行号。

`shader.readable.hlsl`：直接写 HLSL，参数名说明依赖，中文注释只交代必要原因。不要有 Markdown 围栏、省略号、外部 include 或本帧标识。局部模式给出完整的局部计算及边界；完整模式内联必要声明、结构体、资源寄存器、函数和 `main`，覆盖所有写出与丢弃路径。

```hlsl
// 先抵消透视除法，宽高比仅作用在水平分量。
float2 OutlineDelta(float2 directionXY, float clipW, float aspectYOverX, float vertexRed)
{
    precise float2 delta = directionXY * clipW;
    delta.x *= aspectYOverX;
    delta *= 0.01f;
    delta *= vertexRed;
    return delta;
}
```

`review.json`：按阅读顺序分段，`focus` 是打开时显示的**段序号**（从 1 开始）。`span` 是重构版行号，按序且不重叠，覆盖所有非空行。每段的 `raw` 至少一处；有对应命名版时也给 `named`。每个引用为 `[起行, 止行, 该区间内的确切表达式]`，行号从 1 起，含两端。声明、取值、分支和写出不连续就分开引。字段 `checks` 写核对依据，不填“通过”或复述检查项。

```json
{
  "scope": "key",
  "focus": 1,
  "sections": [{
    "title": "描边偏移 · 只校正 X",
    "span": [1, 9],
    "raw": [[383,389,"_977 * _1085"], [236,236,"_659 ="]],
    "named": [[417,423,"_659 * _1086"], [290,290,"_ScreenParams.y"]]
  }],
  "checks": {
    "inputs": "方向来自归一化后的 XY，W 取当前投影，宽高比为屏高除以屏宽。",
    "math": "逐分量先乘 W，仅 X 乘宽高比，再乘百分比和顶点红色。",
    "branches": "本函数无分支，调用方决定是否对宽高比取绝对值。",
    "outputs": "返回两个偏移分量，后续另乘宽度再加回投影位置。"
  }
}
```

使用 `scope: "full"` 表示覆盖整支程序。核对矩阵行列、实际输入输出签名和资源槽，尤其检查工具生成的 TEXCOORD 序号是否与字节码签名一致。一个写出路径尚未还原时不要标成完整。位运算、导数、非线性插值或精度敏感的公式难以化简时，保留原式并注释。

## 核对结果

先从输出回查每个输入、条件和分量；能数值复算的公式对原标量式与重构式分开求值，选能暴露错误的非对称输入、阈值两侧和等号。将实际算得的对应向量放在 `review.json` 顶层的 `samples` 数组，每项有 `original`、`readable` 和可选的 `absoluteTolerance`（默认 0）。允许误差须说明来源。不能复制同一结果充作两侧。逐点取样依据留在本次工作目录。

`finish` 复核本轮程序、原稿、引用、段覆盖与提供的数值对照；完整模式还检查入口、显式寄存器与空间、部分系统语义和资源操作种类。它不执行审阅文件内的代码，也不能证明两种程序在 GPU 上处处等价。失败先改计算或引用，不放宽条件；缺失的必选项和未通过的稿件不会发布。

RDC 的 `report --study` 或 `report --shaders` 自动做这一步。需要提前核对时，使用下方的 `finish`，与成稿指向相同的工作目录。

## 独立二进制与已有底稿

在本 Skill 目录下运行。输入和路径换成真实文件；[已配置环境变量](ruri-runtime.md)时两条命令都能省略 `--ruri`。独立输入先不传 `--symbols` 生成未改名原稿；有经核对的单个参数表时，在 **prepare** 传 `--symbols`，没有时省略它。每次 prepare 使用新工作目录；仅修改重构稿或引文时在原处重新 finish。

```powershell
$ruri = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
python -B -X utf8 scripts/reconstruct.py pixel.dxbc out/pixel --ruri $ruri --expect-stage ps
python -B -X utf8 scripts/readable.py prepare pixel.dxbc --raw out/pixel/shader.raw.hlsl --symbols pixel.metadata.json --ruri $ruri --work out/reading
# 在 out/reading/shader 写好两个文件后
python -B -X utf8 scripts/readable.py finish pixel.dxbc --raw out/pixel/shader.raw.hlsl --work out/reading
```

对已有的 RDC 底稿，改用以下命令，不需要启动 Fusion。底稿的 `shaders[].bytecode` 和 `file` 分别是底稿目录内的字节码和原稿相对路径。旧底稿没有字节码时仍可走原来的报告流程；有确切的导出记录才在新副本中补路径。

```powershell
python -B -X utf8 scripts/readable.py prepare study.json --metadata symbols --ruri $ruri --key-shaders 48:vs 48:ps --work reading
python -B -X utf8 scripts/readable.py finish study.json --work reading
```

完整模式用 `prepare --scope full`。从已有底稿重新准备时，保留之前指定的必选程序和完整模式要求。跨抓帧重构库默认在命令当前目录的 `analysis/.shader-readings.sqlite`，建议从工作区根目录调用。RDC 传入的 `--shader-cache-dir`（未指定时沿用其 `--cache-dir`）对应这里的 `--cache-dir`。用 `--no-cache` 跳过持久库，仍可参考同一工作单内已完成的函数。

整支复用比对程序字节、阶段、目标、原稿、规范化布局与版本。无资源且参数表为空的程序可以复用；符号冲突、找不到配对或命名失败时不跨抓帧复用。库只保留静态程序和核对依据，包路径、EID、材质实值和数值样本留在本次分析目录。

## 用 Unity 元数据匹配程序

`--metadata` 指向一个目录或 `shader-symbols.json`。已经核对过的单变体表，可以按 `name.bin` 与 `name.metadata.json` 配对放在目录下（也认 `.dxbc`、`.dxil`）。前者必须是**已知与该变体对应的完整字节码**，后者是 Ruri 的 `Parameters` 对象。程序逐字节与当前导出比对，不按名称、SID 或文件大小匹配。

完整的 Unity `metadata.json` 含多套参数时，依据用户提供的明文资产或已验证的导出记录，在本次分析目录写索引。不改资产，不让用户手填。下例中两种写法分别是选变体和直接给参数表；路径相对索引所在目录、不能越界。目录里有索引时以索引为准。

```json
{
  "programs": [
    {"binary":"vs.bin", "metadata":"asset/metadata.json",
     "variant":{"subShader":0, "pass":2, "blob":23, "parameterBlob":17, "keywords":[]}},
    {"binary":"ps.bin", "metadata":"ps.metadata.json", "with":"vs.bin"}
  ]
}
```

以字节码确定阶段，在目标 SubShader 和 Pass 的对应阶段按 BlobIndex、ParameterBlobIndex 和可选关键词索引解析，不能跨 Pass 复用同一个编号。若同一字节码在多处配有不同布局，可给各候选用 `with` 指定**同一绘制中另一阶段**的实际字节码缩小范围。仍有冲突就保留原稿。只有参数 JSON，没有字节码或可靠变体对应关系时，先用无符号路径，不要拿当前导出的字节强行给猜测的参数表配对。

# 用当前 Codex 整理可读 HLSL

RDC 报告只展示重构版。原稿、命名版与逐段引用留在本地用于核对。**工作单是交给当前 Codex 的输入，不是要用户填写的表单。**

## 接手 RDC 的工作单

`rdc-render-explain` 的 `study` 和 `shaders` 已调用 `prepare`。读 `<底稿名>.media/reading/requests.json`，按程序目录 `id` 工作。`uses` 列出本次绘制；`members` 是共用同一份代码的代表项。不要把目录里的 EID 当缓存键。

- 普通分析选解释目标所需的程序，完成所有 `required` 项，并根据本轮证据补选关键项。未命中项由你直接写，不要停在“等待 AI”。完整模式对每项都写完整源码。只对本次各程序做一次重构。
- `cached: true` 时打开重构版，核对是否覆盖本轮问题。若旧摘录只讲颜色、新问题是深度，保留正确部分并补全缺失路径及引文。不能从旧报告带入材质值。完整模式不会把缓存的局部摘录当作完整源码。
- 在同一程序目录读 `shader.raw.hlsl`。有 `named: true` 再读 `shader.named.hlsl` 和 `symbols.json`。二者声明、行号可能不同。先看 `warning`：符号缺失或冲突时查变体和配对记录，不能凭文件名推断字段；反编译器报错时看 `ruri.log`。保留原稿，无依据时用寄存器与中性参数名。
- 若要改元数据或换工具，从已有含 `bytecode` 的底稿重新 `prepare` 到新目录，成稿用 `report --reading-dir <新目录>`。不要覆盖原底稿或重复回放。

## 写一份可以复用的阅读版

每个选中的目录只需写两个 UTF-8 文件。**不要改**程序字节、原稿、命名版或工作单。下例演示代码与引文的关系，不要照搬行号。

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

完整模式用 `prepare --scope full`。从已有底稿重新准备时，保留之前指定的必选程序和完整模式要求，换目录不会跳过。跨抓帧缓存默认在当前工作区的 `analysis/.shader-readings.sqlite`。在 prepare 和 finish 两端可传同一 `--cache-dir`，或用 `--no-cache` 禁用。缓存比较程序字节、阶段、目标、原稿、规范化符号布局和版本；不把包路径、EID、材质或数值样本作为可复用内容。缓存留在本机。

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

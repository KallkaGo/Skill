# 本地运行 Ruri

使用本机已经安装或构建的 Ruri CLI。保留原目录中的运行时文件和原生依赖，不要只复制 EXE。把下面的示例路径替换为实际的 **`Ruri.ShaderDecompiler.exe` 文件路径**。在 `shader-reconstruction` 目录中运行：

```powershell
python -B -X utf8 .\scripts\reconstruct.py ".\pixel.dxbc" ".\out\pixel" --ruri "C:\Tools\Ruri\Ruri.ShaderDecompiler.exe" --expect-stage ps
```

如果要连续重建多个 Shader，可在当前 PowerShell 中设置环境变量。独立命令和 `rdc-render-explain` 的 `shaders`、`study` 都可读取它。显式传入的 `--ruri` 优先。

```powershell
$env:RURI_SHADER_DECOMPILER = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
python -B -X utf8 .\scripts\reconstruct.py ".\vertex.dxil" ".\out\vertex" --expect-stage vs
```

已有 DLL 构建时，`--ruri` 也接受 `Ruri.ShaderDecompiler.dll`。确保对应的 .NET 运行时可用；如果 `dotnet` 不在 PATH，给 `reconstruct.py` 传 `--dotnet` 和它的完整路径。

输入和输出路径可包含空格。输出目录必须是新的。`--expect-stage` 核对程序块的阶段；不确定就先不传该选项。默认按输入 Shader Model 生成，可显式传 `--shader-model` 改变**反编译文本的后端目标**，这不会改变记录的原捕获目标，也不是可回编证明。只有实际有匹配的 Ruri metadata / 符号 JSON 时才传 `--symbols`；默认不读取输入旁的同名 sidecar，以免混入别的 Shader 的符号。

成功时读取 `shader.raw.hlsl` 和 `reconstruction.json`，再把捕获路径、EID、绑定和映射跟阅读版一起交接。失败时看进程诊断和输出目录内的 `ruri.log`（若 Ruri 已加载），保留有效的反汇编证据。若要判断符号或转换阶段的问题，按本机 CLI 的 `--help` 查 `--debug-dump`；通常不需要额外导出中间 SPIR-V。

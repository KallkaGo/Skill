# 本地运行 Ruri

## 首次配置与验证

`reconstruct.py`、`readable.py prepare` 和 RDC 的 `shaders`、`study` 共用 `RURI_SHADER_DECOMPILER`。Windows 下可用 `[Environment]::GetEnvironmentVariable('RURI_SHADER_DECOMPILER', 'User')` 读取当前用户保存的路径。若进程尚未继承，用 `--ruri` 显式传入。

把用户提供的完整路径赋给 `$ruri`，确认它指向 **`Ruri.ShaderDecompiler.exe` 文件**，保留同目录的运行时和原生依赖。运行 `& $ruri --help`，确认正常退出且显示 Ruri 用法。若验证失败，说明原因，请用户修正路径或安装，不写入配置。

**验证通过且用户明确同意保存或更新默认路径后**，在该用户的 PowerShell 中写入并读回核对：

```powershell
$key = 'RURI_SHADER_DECOMPILER'
if (-not $ruri -or -not (Test-Path -LiteralPath $ruri -PathType Leaf)) { throw '请先验证 Ruri 文件路径' }
[Environment]::SetEnvironmentVariable($key, $ruri, 'User')
if ([Environment]::GetEnvironmentVariable($key, 'User') -ne $ruri) { throw '未能保存 Ruri 路径' }
```

当前会话用 `--ruri` 立即继续。保存失败时说明本次仍可使用，但下次可能要重新指定。已打开的应用可能需要重新启动才能继承新值。

## 直接运行

在 `shader-reconstruction` 目录中运行。下列路径仅为示例：

```powershell
python -B -X utf8 .\scripts\reconstruct.py ".\pixel.dxbc" ".\out\pixel" --ruri "C:\Tools\Ruri\Ruri.ShaderDecompiler.exe" --expect-stage ps
```

仅供当前 PowerShell 及其子进程使用时，可临时设置：

```powershell
$env:RURI_SHADER_DECOMPILER = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
python -B -X utf8 .\scripts\reconstruct.py ".\vertex.dxil" ".\out\vertex" --expect-stage vs
```

已有 DLL 构建时，`--ruri` 也接受 `Ruri.ShaderDecompiler.dll`。确保对应的 .NET 运行时可用；如果 `dotnet` 不在 PATH，给 `reconstruct.py` 传 `--dotnet` 和它的完整路径。

输入和输出路径可包含空格。输出目录必须是新的。`--expect-stage` 核对程序块的阶段；不确定就先不传该选项。默认按输入 Shader Model 生成，可显式传 `--shader-model` 改变**反编译文本的后端目标**，这不会改变记录的原捕获目标，也不是可回编证明。只有实际有匹配的 Ruri metadata / 符号 JSON 时才传 `--symbols`；默认不读取输入旁的同名 sidecar，以免混入别的 Shader 的符号。

成功时读取 `shader.raw.hlsl` 和 `reconstruction.json`，再把捕获路径、EID、绑定和映射跟阅读版一起交接。失败时看进程诊断和输出目录内的 `ruri.log`（若 Ruri 已加载），保留有效的反汇编证据。若要判断符号或转换阶段的问题，按本机 CLI 的 `--help` 查 `--debug-dump`；通常不需要额外导出中间 SPIR-V。

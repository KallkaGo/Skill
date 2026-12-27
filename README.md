# Skill

两套可独立安装的 Codex Skill。看一帧是怎么画出来的，用 `rdc-render-explain`；从 Shader 字节码读懂计算过程，用 `shader-reconstruction`。想从抓帧一路追到 HLSL，两个都装。

| Skill | 能做什么 | 运行条件 |
| --- | --- | --- |
| [rdc-render-explain](rdc-render-explain/SKILL.md) | 只读分析 RenderDoc 抓帧，查看 Draw / Dispatch 的输入输出、像素变化和资源来源，生成离线 HTML | Python 3.11+、RenderDoc、[RenderDoc MCP Fusion](https://github.com/KallkaGo/RenderDocMCPFusion) 和 Pillow |
| [shader-reconstruction](shader-reconstruction/SKILL.md) | 将 DXBC / DXIL 字节码反编译为 HLSL，按效果整理有原稿行号可查的阅读版 | Python 和本机的 `Ruri.ShaderDecompiler.exe`。处理独立字节码时不需要 RenderDoc 或 MCP |

## 安装到 Codex

直接把这句话发给 Codex：

> 请用 $skill-installer 从 https://github.com/KallkaGo/Skill 安装 rdc-render-explain 和 shader-reconstruction。

也可以在 Windows PowerShell 里运行 Codex 自带的安装脚本。只需要其中一个时，在 `--path` 后只留对应的目录名。

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
python "$codexHome/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo KallkaGo/Skill --path rdc-render-explain shader-reconstruction
```

安装后，两套 Skill 分别位于 `$CODEX_HOME/skills/` 下，默认是 `~/.codex/skills/`。手动安装时把两个目录并排放在这里，不要再套一层 `Skill`。

## 分析抓帧

按 [Fusion 安装说明](https://github.com/KallkaGo/RenderDocMCPFusion#安装) 配好 GUI 回放，在安装 Fusion 的同一个 Python 环境里运行 `python -m pip install Pillow`。只看整帧概览、绑定和绘制变化时不需要反编译器。

> 用 $rdc-render-explain 分析 scene.rdc，先看整帧流程，再解释角色轮廓是哪几次绘制产生的。

默认输出目录是当前工作区的 `analysis/<抓帧名>/`。

## 指定 Shader 反编译器

仓库不附带 Ruri。请保留它的完整运行目录，提供 **`Ruri.ShaderDecompiler.exe` 文件的完整路径**，而不是它所在的文件夹。下面的路径仅为示例。

**只用一次**，直接在请求中给出路径：

> 用 $shader-reconstruction 重建 pixel.dxbc，反编译器路径是 `C:\Tools\Ruri\Ruri.ShaderDecompiler.exe`。请解释透明度的计算。

**多次使用**，在启动 Codex 的 PowerShell 中设置环境变量，让两个 Skill 共用这个路径：

```powershell
$env:RURI_SHADER_DECOMPILER = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
```

这个设置只影响当前终端和从它启动的进程。脚本也可以用 `--ruri` 单次指定路径，优先于环境变量。命令示例和 DLL 用法见 [Ruri 运行说明](shader-reconstruction/references/ruri-runtime.md)。

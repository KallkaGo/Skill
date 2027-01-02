# Skill

[English](README.md) · 简体中文

这里的 Codex Skill 可独立安装。用 `adr` 记录项目决策。要从抓帧一路追到 HLSL，可以搭配使用 `rdc-render-explain` 和 `shader-reconstruction`。

| Skill | 能做什么 | 运行条件 |
| --- | --- | --- |
| [adr](adr/SKILL.md) | 手动记录决策及其理由，在 `docs/adr/` 下按主题维护，每个主题一份文档 | 无额外依赖 |
| [rdc-render-explain](rdc-render-explain/SKILL.md) | 只读分析 RenderDoc 抓帧，查看 Draw / Dispatch 的输入输出、像素变化和资源来源，生成离线 HTML | Python 3.11+、RenderDoc、[RenderDoc MCP Fusion](https://github.com/KallkaGo/RenderDocMCPFusion) 和 Pillow |
| [shader-reconstruction](shader-reconstruction/SKILL.md) | 将 DXBC / DXIL 字节码反编译为 HLSL，按效果整理有原稿行号可查的阅读版 | Python 和本机的 `Ruri.ShaderDecompiler.exe`。处理独立字节码时不需要 RenderDoc 或 MCP |

## 安装到 Codex

直接把这句话发给 Codex：

> 请用 $skill-installer 从 https://github.com/KallkaGo/Skill 安装 adr。

也可以在 Windows PowerShell 里运行 Codex 自带的安装脚本。只需要其中一个时，在 `--path` 后只留对应的目录名。

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
python "$codexHome/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo KallkaGo/Skill --path adr rdc-render-explain shader-reconstruction
```

安装后，各个 Skill 位于 `$CODEX_HOME/skills/` 下，默认是 `~/.codex/skills/`。手动安装时把所需目录并排放在这里，不要再套一层 `Skill`。

## 记录项目决策

确定方案后，输入 `$adr` 记录刚刚敲定的一项决策，也可以指定主题，例如 `$adr 记录本地存储为什么选 SQLite`。只有手动调用才会记录。

首次写入时，技能会在目标项目下创建 `docs/adr/`。每个主题只用一份文档，文件名用英文 `kebab-case`，只写主题。标题和正文分别写明当前结论和理由。你可以指定写作语言；未指定时沿用现有文档或项目的语言约定，没有约定时跟随你的提问语言。

例如，本地存储选用 SQLite 时，记录保存在 `docs/adr/local-storage.md`。重复记录会跳过，新理由会补入正文。如果改用 PostgreSQL，技能会更新同一文件的标题、日期和正文，把原日期、结论和理由简记在文末的「变更记录」中。结论没变过时，不设这一节。

## 分析抓帧

按 [Fusion 安装说明](https://github.com/KallkaGo/RenderDocMCPFusion#安装) 配好 GUI 回放，在安装 Fusion 的同一个 Python 环境里运行 `python -m pip install Pillow`。只看整帧概览、绑定和绘制变化时不需要反编译器。

> 用 $rdc-render-explain 分析 scene.rdc，先看整帧流程，再解释角色轮廓是哪几次绘制产生的。

默认输出目录是当前工作区的 `analysis/<抓帧名>/`。中文提问时，Codex 会用中文讲解并生成中文界面。手动运行 `rdc.py` 时界面默认为英文；需要中文时，本次分析的每条命令都加 `--lang zh`。这不会翻译已有配方、源码或用户写的文字。

## 阅读效果报告

打开离线 HTML，点上方的流程步骤，查看对应的局部画面和解释。用「切换效果」换主题或回到成片。橙色标记表示这一步改动的位置，不一定是颜色变化；例如，先在脸上标出投影范围，下一笔才压暗肤色。

要查一张纹理的用途，在 **Flow** 里点它。详情会占满页面，点「返回 Flow」可回到原来的位置。多次绘制共用程序时，可用「绘制对比」查看常量、纹理和管线状态的差异。

## 阅读重构后的 Shader

> 用 $rdc-render-explain 分析 scene.rdc 的角色描边，使用 symbols 目录中与字节码配对的 Unity 元数据。

同时安装两个 Skill 并配置 Ruri 后，当前 Codex 会把关键计算整理成有名称和注释的 HLSL，无需额外模型 API。点 **HLSL**，选着色阶段和计算段即可阅读、复制或保存重构版。原稿和命名版留在本地工作目录，不打包进报告。

新写的讲解、章节标题和 HLSL 注释默认跟随你的提问语言，也可以另行指定。独立运行脚本时，工作单提示默认为英文；需要中文时，给 `readable.py prepare` 或生成工作单的 RDC 命令加 `--lang zh`。切片沿用工作单语言，也可用 `readable.py slice --lang en` 或 `--lang zh` 临时切换。切换语言不会改写源码或已核对的重构版。

默认重构关键效果。需要每个选中程序的整支源码时，明确说“完整重构所有 Shader”。首支就绪即可开始解读，复杂程序优先，核对一支就保存一支。相同程序可跨抓帧复用，近似变体会标出共同函数、变化的绑定与需要重查的计算，绘制参数仍取本帧。

两套 Skill 默认共用工作区的 `analysis/.shader-readings.sqlite`。回放缓存分开存放时，用 `rdc.py … --shader-cache-dir <重构库目录>` 指定共用位置。脚本不调用模型，首次分析仍由 Codex 核对公式、分支与输出。见[重构工作单和元数据配对](shader-reconstruction/references/readable.md)。

## 指定 Shader 反编译器

仓库不附带 Ruri。首次需要反编译且没有可用路径时，Codex 会询问 **`Ruri.ShaderDecompiler.exe` 的完整路径**，以及是否保存。请保留 Ruri 的完整运行目录。

**只用一次**，直接在请求中给出路径即可。例如：

> 用 $shader-reconstruction 重建 pixel.dxbc，反编译器路径是 `C:\Tools\Ruri\Ruri.ShaderDecompiler.exe`。请解释透明度的计算。

**以后自动使用**，在回复时说明“验证后保存”。Codex 会先验证路径，再写入 Windows 用户环境变量 `RURI_SHADER_DECOMPILER`，供两个 Skill 共用。本次可以直接继续。手动运行时，`--ruri` 优先于环境变量。临时设置和 DLL 用法见 [Ruri 运行说明](shader-reconstruction/references/ruri-runtime.md)。

## 维护报告页面

修改页面时，从 [rdc-render-explain/assets](rdc-render-explain/assets) 下的源文件入手：`viewer.html` 只放页面结构，`viewer.css` 管样式，`viewer.js` 管页面启动和切换。绘制详情、图片操作和 Shader 阅读分别在 `draw_details.js`、`media.js` 和 `shader.js` 中。生成报告时，`scripts/rdc.py` 的 `report_parts()` 会把这些文件内联到同一个 HTML，离线查看无需另带资源目录。

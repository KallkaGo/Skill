# Codex skills

English · [简体中文](README.zh-CN.md)

Install each skill independently, or pair `rdc-render-explain` with `shader-reconstruction` to trace a rendered pixel back to the HLSL that produced it.

| Skill | What it does | Requirements |
| --- | --- | --- |
| [rdc-render-explain](rdc-render-explain/SKILL.md) | Inspect RenderDoc captures read-only, trace Draw/Dispatch inputs and outputs, explain pixel changes, and generate offline HTML reports. | Python 3.11+, RenderDoc, [RenderDoc MCP Fusion](https://github.com/KallkaGo/RenderDocMCPFusion), Pillow |
| [shader-reconstruction](shader-reconstruction/SKILL.md) | Decompile DXBC/DXIL to HLSL and organize readable reconstructions by effect, with line references to the original. | Python and a local `Ruri.ShaderDecompiler.exe`. Standalone bytecode needs neither RenderDoc nor MCP. |
| [adr](adr/SKILL.md) | Record a decision and its rationale on explicit request, one document per topic in `docs/adr/`. | No additional dependencies |

## Install in Codex

Ask Codex:

> Use $skill-installer to install rdc-render-explain from https://github.com/KallkaGo/Skill.

Or install all three with the bundled installer in Windows PowerShell. To install a subset, keep only the desired directory names after `--path`.

```powershell
$codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
python "$codexHome/skills/.system/skill-installer/scripts/install-skill-from-github.py" --repo KallkaGo/Skill --path adr rdc-render-explain shader-reconstruction
```

Skills live in `$CODEX_HOME/skills/` (default: `~/.codex/skills/`). For manual installation, place the skill directories side by side there, without an extra `Skill` parent directory.

## Analyze a capture

Configure GUI replay using the [Fusion setup instructions](https://github.com/KallkaGo/RenderDocMCPFusion#安装). Run `python -m pip install Pillow` in the Python environment used by Fusion. Frame overviews, bindings, and draw comparisons do not require a decompiler.

> Use $rdc-render-explain to analyze scene.rdc. Show the frame sequence, then explain which draws produced the character outline.

Results go to `analysis/<capture-name>/` in the current workspace by default. Codex writes explanations in your language unless you request another. The offline interface supports English and Simplified Chinese. When running `rdc.py` manually, English is the default. For Chinese, pass `--lang zh` on every command in the analysis. This selects generated labels and explanations; it does not translate existing recipes, source code, or user-written text.

## Read an effect report

Open the offline HTML and select a step at the top to see the affected area and its explanation. **Switch effect** changes topics or returns to the final image. Orange marks what changed at that step, not necessarily a color change. One draw might mark a shadow region on a face; the next might darken the skin.

Select a texture in **Flow** to open its details. **Back to Flow** restores your place. When draws share a program, use **Compare draws** to see differences in constants, textures, and pipeline state.

## Read reconstructed shaders

> Use $rdc-render-explain to explain the character outline in scene.rdc. Use the Unity metadata in symbols that matches the bytecode.

With both rendering skills installed and Ruri configured, Codex reconstructs the key calculations as named, commented HLSL without a separate model API. Select **HLSL**, a shader stage, and a section to read, copy, or save the reconstruction. Original decompiler output and intermediate named versions stay in the local working directory, outside the report.

Codex writes new explanations, section titles, and HLSL comments in your language unless you request another. Standalone worksheet hints default to English. For Chinese, use `readable.py prepare --lang zh` or pass `--lang zh` to the RDC command that prepares the worksheet. Use `readable.py slice --lang en` or `--lang zh` to change the hints for just one slice. These options leave source code and verified reconstructions intact.

By default, reconstruction focuses on the key effects. To get complete source for every selected program, ask to “reconstruct all shaders in full.” Codex can begin as soon as the first program is ready, prioritize complex programs, and save each verified result. Identical programs can be reused across captures. For similar variants, check shared functions, changed bindings, and calculations that need another look. Draw parameters always come from the current frame.

Both skills use `analysis/.shader-readings.sqlite` in the workspace by default. If replay caches are separate, use `rdc.py … --shader-cache-dir <directory>` to share the reconstruction library. The scripts do not call a model. Codex checks formulas, branches, and outputs on the first analysis. See [reconstruction tasks and metadata matching](shader-reconstruction/references/readable.md).

## Configure the shader decompiler

Ruri is not bundled. Keep its runtime directory intact. If decompilation is needed and no working path is available, Codex asks for the **full path to `Ruri.ShaderDecompiler.exe`** and whether to save it.

For a single use, supply the path in your request:

> Use $shader-reconstruction to reconstruct pixel.dxbc with `C:\Tools\Ruri\Ruri.ShaderDecompiler.exe`. Explain the alpha calculation.

To reuse it, ask Codex to verify and save the path. Once verified, it is stored in the Windows user environment variable `RURI_SHADER_DECOMPILER` for both skills. You can continue in the current session. On the command line, `--ruri` takes precedence over the environment variable. See the [Ruri runtime guide](shader-reconstruction/references/ruri-runtime.md) for temporary configuration and DLL use.

## Record a project decision

After settling on an approach, invoke `$adr` explicitly. For example: `$adr Record why we chose SQLite for local storage`.

On first use, the skill creates `docs/adr/` in the target project. Each topic has one English `kebab-case` filename such as `local-storage.md`. Unless you specify a language, it follows the existing document or project convention, then your language. Duplicate entries are skipped; new reasons are added to the existing document. A switch to PostgreSQL would update the same document and move the previous date, decision, and rationale to a change history, which appears only when a decision changes.

## Maintain the report viewer

Edit the sources in [rdc-render-explain/assets](rdc-render-explain/assets). The page structure lives in `viewer.html`, styling in `viewer.css`, and startup and navigation in `viewer.js`. Draw details, image controls, and shader reading live in `draw_details.js`, `media.js`, and `shader.js`. The `report_parts()` function in `scripts/rdc.py` inlines these files into a single HTML report for offline viewing.

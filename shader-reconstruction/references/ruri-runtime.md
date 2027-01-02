# Run Ruri locally

## Find and verify the decompiler

`reconstruct.py`, `readable.py prepare`, and RDC's `shaders` and `study` commands share `RURI_SHADER_DECOMPILER`. On Windows, read a saved user path with `[Environment]::GetEnvironmentVariable('RURI_SHADER_DECOMPILER', 'User')`. If the current process did not inherit it, pass the path explicitly with `--ruri`.

Set `$ruri` to the full path supplied by the user. Verify that it points to the **`Ruri.ShaderDecompiler.exe` file**, with its runtime and native dependencies alongside it. Run `& $ruri --help` and confirm a successful exit and Ruri usage text. If verification fails, explain why and ask for the corrected path or installation. Do not save it.

**Only after verification and explicit consent to save or update the default**, set and read back the variable in that user's PowerShell session:

```powershell
$key = 'RURI_SHADER_DECOMPILER'
if (-not $ruri -or -not (Test-Path -LiteralPath $ruri -PathType Leaf)) { throw 'Verify the Ruri file path first' }
[Environment]::SetEnvironmentVariable($key, $ruri, 'User')
if ([Environment]::GetEnvironmentVariable($key, 'User') -ne $ruri) { throw 'Could not save the Ruri path' }
```

Continue immediately with `--ruri` in the current session. If saving failed, explain that the path still works for this run but may need to be supplied again. Applications already open may need to restart to inherit the new value.

## Decompile a binary

Run from the `shader-reconstruction` directory. Substitute the actual paths:

```powershell
python -B -X utf8 .\scripts\reconstruct.py ".\pixel.dxbc" ".\out\pixel" --ruri "C:\Tools\Ruri\Ruri.ShaderDecompiler.exe" --expect-stage ps
```

To configure only the current PowerShell process and its children:

```powershell
$env:RURI_SHADER_DECOMPILER = 'C:\Tools\Ruri\Ruri.ShaderDecompiler.exe'
python -B -X utf8 .\scripts\reconstruct.py ".\vertex.dxil" ".\out\vertex" --expect-stage vs
```

For a DLL build, `--ruri` also accepts `Ruri.ShaderDecompiler.dll`. Use the matching .NET runtime. If `dotnet` is not on PATH, pass its full path to `reconstruct.py` with `--dotnet`.

- Input and output paths can contain spaces. The output directory must be new.
- `--expect-stage` checks the stage in the program chunk. Omit it if the stage is unknown.
- The input Shader Model is the default. `--shader-model` changes the **decompiler backend target** for the generated text. It neither changes the recorded capture target nor proves that the result recompiles.
- Pass `--symbols` only for a verified matching Ruri metadata or symbol JSON file. The script does not automatically use a same-named sidecar, which might belong to another shader.

On success, read `shader.raw.hlsl` and `reconstruction.json`. Hand off the readable version with the capture path, EID, bindings, and mappings when applicable. On failure, check the process diagnostics and the output directory's `ruri.log` if Ruri started. Retain valid disassembly evidence. To isolate symbol or conversion issues, consult the local CLI's `--help` for `--debug-dump`. An extra intermediate SPIR-V export is usually unnecessary.

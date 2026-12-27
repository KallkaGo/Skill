"""Reconstruct one Direct3D shader with an existing local Ruri CLI."""

import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


STAGES = ("ps", "vs", "gs", "hs", "ds", "cs")


def inspect_program(blob):
    if len(blob) < 32 or blob[:4] != b"DXBC":
        raise ValueError("Expected a DXBC container with raw DXBC/DXIL bytes, not text disassembly")
    size, count = struct.unpack_from("<II", blob, 24)
    table_end = 32 + 4 * count
    if size != len(blob) or table_end > size:
        raise ValueError("DXBC container size or chunk table does not match the input")
    programs = []
    for (offset,) in struct.iter_unpack("<I", blob[32:table_end]):
        if offset < table_end or offset + 8 > size:
            raise ValueError("DXBC chunk header is outside the container")
        kind, length = struct.unpack_from("<4sI", blob, offset)
        if offset + 8 + length > size:
            raise ValueError("DXBC chunk extends beyond the container")
        if kind in (b"SHDR", b"SHEX", b"DXIL"):
            if length < 8:
                raise ValueError("Shader program header is truncated")
            (token,) = struct.unpack_from("<I", blob, offset + 8)
            programs.append((kind, token))
    if len(programs) != 1:
        raise ValueError("Expected exactly one shader program chunk (SHDR, SHEX or DXIL)")
    kind, token = programs[0]
    major, minor = (token >> 4) & 15, token & 15
    shader_kind = token >> 16
    stage = STAGES[shader_kind] if shader_kind < len(STAGES) else f"kind-{shader_kind}"
    fmt = "dxil" if kind == b"DXIL" else "dxbc"
    return {
        "format": fmt,
        "chunk": kind.decode("ascii"),
        "stage": stage,
        "shaderModel": major * 10 + minor,
        "profile": f"{stage}_{major}_{minor}",
    }


def reconstruct(args):
    source = args.input.resolve(strict=True)
    blob = source.read_bytes()
    program = inspect_program(blob)
    if args.expect_stage and args.expect_stage != program["stage"]:
        raise ValueError(f"Expected {args.expect_stage}, but the program is {program['profile']}")
    if not args.ruri or not Path(args.ruri).is_file():
        raise ValueError("Set --ruri or RURI_SHADER_DECOMPILER to the full path of "
                         "Ruri.ShaderDecompiler.exe or Ruri.ShaderDecompiler.dll")
    ruri = Path(args.ruri).resolve(strict=True)
    if ruri.suffix.lower() == ".dll":
        dotnet = args.dotnet or shutil.which("dotnet")
        if not dotnet:
            raise ValueError("dotnet is not on PATH; supply the existing runtime via --dotnet")
        command = [str(dotnet), str(ruri)]
    elif ruri.suffix.lower() == ".exe":
        command = [str(ruri)]
    else:
        raise ValueError("Ruri CLI must be an existing .exe or .dll")

    symbols = args.symbols.resolve(strict=True) if args.symbols else None
    output_model = args.shader_model or program["shaderModel"]
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=False)
    raw = output / "shader.raw.hlsl"
    log = output / "ruri.log"
    with tempfile.TemporaryDirectory(prefix="ruri-input-", dir=output) as tmp:
        # A private input copy prevents unnoticed auto-discovery of unrelated metadata.
        binary = Path(tmp) / f"input.{program['format']}"
        binary.write_bytes(blob)
        generated = Path(tmp) / "shader.hlsl"
        command += [str(binary), str(generated), "--format", program["format"],
                    "--shader-model", str(output_model)]
        if symbols is not None:
            command += ["--symbols", str(symbols)]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                check=False)
        log.write_bytes(result.stdout)
        if result.returncode != 0:
            raise RuntimeError(f"Ruri exited with code {result.returncode}; see {log}")
        if not generated.is_file() or not generated.read_text(encoding="utf-8-sig").strip():
            raise RuntimeError(f"Ruri returned no HLSL; see {log}")
        shutil.move(generated, raw)

    metadata = {
        "input": str(source),
        "inputBytes": len(blob),
        "program": program,
        "ruri": str(ruri),
        "symbols": str(symbols) if symbols else None,
        "outputShaderModel": output_model,
        "rawHlsl": str(raw),
        "status": "generated",
    }
    (output / "reconstruction.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(metadata, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output_dir", type=Path, help="new directory for raw HLSL and Ruri receipt")
    parser.add_argument("--ruri", metavar="PATH", default=os.environ.get("RURI_SHADER_DECOMPILER"),
                        help="Path to Ruri.ShaderDecompiler.exe or .dll (default: RURI_SHADER_DECOMPILER)")
    parser.add_argument("--dotnet", type=Path)
    parser.add_argument("--symbols", type=Path)
    parser.add_argument("--expect-stage", choices=STAGES)
    parser.add_argument("--shader-model", type=int)
    try:
        reconstruct(parser.parse_args())
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()

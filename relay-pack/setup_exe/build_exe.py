"""Compile Relay-Setup.exe, the Windows setup window, with the C# compiler that is part of every Windows.

    python build_exe.py [--out Relay-Setup.exe] [--pack RelayPack.zip]

Without --pack: the bare program. It runs the Install-Relay.ps1 that lies beside it.
With --pack: one file with the pack inside: exe bytes + zip bytes + a 48-byte trailer (zip length as 8 bytes
little-endian, the zip's SHA-256 as 32 raw bytes, the 8 ASCII bytes RELAYPK1).
Nothing is downloaded or installed. Python standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ICON = HERE.parent.parent / "relay" / "app" / "relay.ico"
MAGIC = b"RELAYPK1"
SOURCES = ("RelaySetup.cs", "Installer.cs", "Wizard.cs", "Pages.cs", "Report.cs", "Checks.cs")
RESOURCES = ("RelaySetup.xaml", "Drawings.xaml")
FRAMEWORK_DLLS = ("System.dll", "System.Core.dll", "System.Xaml.dll", "System.IO.Compression.dll",
                  "System.IO.Compression.FileSystem.dll", "System.Web.Extensions.dll")
WPF_DLLS = ("PresentationCore.dll", "PresentationFramework.dll", "WindowsBase.dll")


def find_csc() -> Path | None:
    """The .NET Framework 4 compiler, or None (Linux, macOS, or a Windows without its WPF files)."""
    if os.name != "nt":
        return None
    root = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Microsoft.NET"
    for bits in ("Framework64", "Framework"):
        csc = root / bits / "v4.0.30319" / "csc.exe"
        if csc.is_file() and all((csc.parent / "WPF" / d).is_file() for d in WPF_DLLS):
            return csc
    return None


def build_stub(out: Path) -> Path:
    """Compile the program to `out`. Raises RuntimeError with the compiler's own words when that fails.
    It compiles copies in a temporary folder under short relative names, so no path of this PC can get into the file,
    and never with /debug, so there is no pdb path either."""
    csc = find_csc()
    if csc is None:
        raise RuntimeError("the C# compiler of the .NET Framework (csc.exe) was not found, so Relay-Setup.exe cannot be built here")
    out = Path(out).resolve()
    tmp = Path(tempfile.mkdtemp(prefix="relay-csc-"))
    try:
        sources = [n for n in SOURCES if (HERE / n).is_file()]
        resources = [n for n in RESOURCES if (HERE / n).is_file()]
        for name in sources + resources + ["app.manifest"]:
            shutil.copy2(HERE / name, tmp / name)
        shutil.copy2(ICON, tmp / "relay.ico")
        cmd = [str(csc), "/nologo", "/target:winexe", "/platform:anycpu", "/optimize+", "/codepage:65001", "/warn:4",
               "/out:Relay-Setup.exe", "/win32icon:relay.ico", "/win32manifest:app.manifest", "/resource:relay.ico,relay.ico"]
        cmd += [f"/resource:{n},{n}" for n in resources]
        cmd += [f"/reference:{csc.parent / d}" for d in FRAMEWORK_DLLS]
        cmd += [f"/reference:{csc.parent / 'WPF' / d}" for d in WPF_DLLS]
        p = subprocess.run(cmd + sources, cwd=tmp, capture_output=True, stdin=subprocess.DEVNULL, timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        made = tmp / "Relay-Setup.exe"
        if p.returncode != 0 or not made.is_file():
            raise RuntimeError("Relay-Setup.exe did not compile:\n" + (p.stdout + p.stderr).decode("utf-8", "replace").strip())
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made, out)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def attach_pack(stub: Path, pack_zip: Path, out: Path) -> Path:
    """One file: the program, the pack's zip and the trailer the program finds the zip with."""
    exe, pack = Path(stub).read_bytes(), Path(pack_zip).read_bytes()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(exe + pack + len(pack).to_bytes(8, "little") + hashlib.sha256(pack).digest() + MAGIC)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Compile Relay-Setup.exe.")
    ap.add_argument("--out", default="Relay-Setup.exe", help="the file to write (default: here)")
    ap.add_argument("--pack", default=None, help="a RelayPack.zip to put inside")
    a = ap.parse_args(argv)
    out = Path(a.out)
    try:
        if a.pack:
            with tempfile.TemporaryDirectory(prefix="relay-stub-") as d:
                attach_pack(build_stub(Path(d) / "stub.exe"), Path(a.pack), out)
        else:
            build_stub(out)
    except (RuntimeError, OSError) as e:
        print("BUILD FAILED: " + str(e), file=sys.stderr)
        return 1
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

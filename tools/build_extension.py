"""Build LEMlab extension zips with Landlab bundled, one per target.

    python tools/build_extension.py                 # all targets
    python tools/build_extension.py macos-x64-blender4.5

Each target gets its own zip in dist/, containing the add-on, a
blender_manifest.toml and the Python wheels Landlab needs for that
platform and Python version. NumPy is left out: Blender ships its own, and
the other wheels are resolved against that exact NumPy version.

Needs pip, uv (pip install uv) and internet access (PyPI). Dependencies are
resolved with ``uv pip compile`` for the target's Python version and
platform: plain ``pip download --platform`` evaluates dependency markers
such as ``python_version < "3.12"`` or ``sys_platform == "win32"`` against
the machine running the build, and silently drops packages the target needs. The zips install with Blender's
Edit > Preferences > Get Extensions > Install from Disk, or by dragging the
zip onto Blender.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "lemlab")

# Blender's own Python and NumPy decide which wheels fit.
TARGETS = {
    # Blender 4.5 LTS is the last release for Intel Macs: Python 3.11, NumPy 1.26.
    # landlab 2.12 needs Python >= 3.12, so 2.11 (LEMlab bundles the Model code 2.11 lacks).
    "macos-x64-blender4.5": dict(
        platform="macos-x64", python="3.11", numpy="1.26.4", landlab="2.11.0",
        uv_platform="x86_64-apple-darwin", macos_min="13.0",  # your colleague: Sonoma 14.6
        pip_platforms=[f"macosx_{v}_x86_64" for v in
                       ("10_9", "10_10", "10_12", "10_13", "10_14", "10_15", "11_0", "12_0", "13_0", "14_0")]
        + ["macosx_10_9_universal2", "macosx_11_0_universal2"],
        blender_min="4.5.0", blender_max="5.0.0",
    ),
    # Blender 5.2: Python 3.13, NumPy 2.3.
    "windows-x64-blender5.2": dict(
        platform="windows-x64", python="3.13", numpy="2.3.4", landlab="2.12.0",
        uv_platform="x86_64-pc-windows-msvc",
        pip_platforms=["win_amd64"],
        blender_min="5.2.0", blender_max=None,
    ),
}

MANIFEST = '''schema_version = "1.0.0"

id = "lemlab"
version = "{version}"
name = "LEMlab"
tagline = "Landscape evolution models in Blender, built on Landlab"
maintainer = "rtuckerer"
type = "add-on"
website = "https://github.com/rtuckerer/LEMlab"
tags = ["Geometry Nodes", "Scene", "Animation"]

blender_version_min = "{blender_min}"
{blender_max_line}
license = ["SPDX:MIT"]
copyright = ["2026 rtuckerer", "2013 The Landlab Team (bundled ll_core/_landlab_model)"]

platforms = ["{platform}"]

wheels = [
{wheels}
]

[permissions]
files = "Read and write simulation caches, inputs and renders"

[build]
paths_exclude_pattern = ["__pycache__/", "*.pyc"]
'''


def versions() -> dict[str, str]:
    """The version as written in bl_info and in ll_core (must agree)."""
    init = open(os.path.join(SRC, "__init__.py"), encoding="utf-8").read()
    bl_info = ast.literal_eval(re.search(r"bl_info\s*=\s*(\{.*?\n\})", init, re.S).group(1))
    core = open(os.path.join(SRC, "ll_core", "models.py"), encoding="utf-8").read()
    toolkit = re.search(r'TOOLKIT_VERSION = "([^"]+)"', core).group(1)
    return {"bl_info": ".".join(map(str, bl_info["version"])), "ll_core": toolkit}


def resolve(t: dict, workdir: str) -> list[str]:
    """Exact pins (name==version) for landlab and its dependencies on the target."""
    req, con, out = (os.path.join(workdir, n) for n in ("_req.in", "_constraints.txt", "_req.txt"))
    with open(req, "w") as fh:
        fh.write(f"landlab=={t['landlab']}\n")
    with open(con, "w") as fh:
        fh.write(f"numpy=={t['numpy']}\n")
    env = dict(os.environ)
    if t.get("macos_min"):  # oldest macOS the wheels may require
        env["MACOSX_DEPLOYMENT_TARGET"] = t["macos_min"]
    subprocess.run(["uv", "pip", "compile", "-q", req, "-c", con, "--python-version", t["python"],
                    "--python-platform", t["uv_platform"], "--only-binary", ":all:",
                    "--no-header", "--no-annotate", "-o", out], check=True, env=env)
    pins = [ln.strip() for ln in open(out) if "==" in ln and not ln.lstrip().startswith("#")]
    for f in (req, con, out):
        os.remove(f)
    return pins


def download_wheels(t: dict, dest: str) -> list[str]:
    os.makedirs(dest, exist_ok=True)
    pins = [p for p in resolve(t, dest) if not p.lower().startswith("numpy==")]  # Blender provides NumPy
    cmd = [sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
           "--python-version", t["python"], "--implementation", "cp", "-d", dest, "-q", *pins]
    for p in t["pip_platforms"]:
        cmd += ["--platform", p]
    subprocess.run(cmd, check=True)
    wheels = sorted(f for f in os.listdir(dest) if f.endswith(".whl"))
    got = {re.split(r"-\d", w, maxsplit=1)[0].lower().replace("_", "-") for w in wheels}
    want = {p.split("==")[0].lower().replace("_", "-") for p in pins}
    if got != want:
        raise SystemExit(f"wheel set does not match the resolution: missing {sorted(want - got)}, "
                         f"extra {sorted(got - want)}")
    return wheels


def build(name: str) -> str:
    t = TARGETS[name]
    v = versions()
    if len(set(v.values())) != 1:
        raise SystemExit(f"Version numbers disagree: {v}. Make bl_info and TOOLKIT_VERSION match.")
    version = v["bl_info"]

    stage = os.path.join(ROOT, "build", name)
    shutil.rmtree(stage, ignore_errors=True)
    shutil.copytree(SRC, stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("README.md", "LICENSE"):
        if os.path.exists(os.path.join(ROOT, extra)):
            shutil.copy(os.path.join(ROOT, extra), stage)

    print(f"[{name}] downloading wheels (Python {t['python']}, NumPy {t['numpy']}, landlab {t['landlab']})")
    wheels = download_wheels(t, os.path.join(stage, "wheels"))
    manifest = MANIFEST.format(
        version=version, blender_min=t["blender_min"], platform=t["platform"],
        blender_max_line=f'blender_version_max = "{t["blender_max"]}"' if t["blender_max"] else "",
        wheels="\n".join(f'  "./wheels/{w}",' for w in wheels))
    with open(os.path.join(stage, "blender_manifest.toml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(manifest)

    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", f"lemlab-{version}-{name}.zip")
    if os.path.exists(out):
        os.remove(out)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, _dirs, files in os.walk(stage):
            for f in files:
                full = os.path.join(folder, f)
                z.write(full, os.path.relpath(full, stage).replace(os.sep, "/"))
    size = os.path.getsize(out) / 1e6
    print(f"[{name}] {len(wheels)} wheels -> {os.path.relpath(out, ROOT)} ({size:.0f} MB)")
    return out


if __name__ == "__main__":
    names = sys.argv[1:] or list(TARGETS)
    for n in names:
        if n not in TARGETS:
            raise SystemExit(f"unknown target {n!r}; targets: {', '.join(TARGETS)}")
    for n in names:
        build(n)

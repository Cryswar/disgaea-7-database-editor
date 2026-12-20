# SPDX-License-Identifier: GPL-3.0-or-later
"""Build native release from reviewed files. Run with Python containing pip-installed uv."""
import os
import platform
import shutil
import subprocess
import zipfile
from importlib.metadata import distribution
from pathlib import Path

import uv

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
SUFFIX = ".exe" if WINDOWS else ""
HELPER = "d7db-tool" + SUFFIX
UV = "uv" + SUFFIX


def build():
    crate = ROOT / "tools_src/d7db-tool"
    env = os.environ.copy()
    env["CARGO_ENCODED_RUSTFLAGS"] = f"--remap-path-prefix={Path.home()}=/home/builder"
    subprocess.run(["cargo", "build", "--locked", "--release", "--manifest-path",
                    str(crate / "Cargo.toml"), "--target-dir", str(crate / "target")],
                   check=True, env=env)
    tools = ROOT / "tools"
    tools.mkdir(exist_ok=True)
    shutil.copy2(crate / "target/release" / HELPER, tools / HELPER)
    shutil.copy2(uv.find_uv_bin(), tools / UV)
    package = distribution("uv")
    for name in ("LICENSE-MIT", "LICENSE-APACHE"):
        license_file = next(f for f in package.files if f.name == name)
        shutil.copyfile(license_file.locate(), tools / ("uv-" + name))


def package():
    system = platform.system()
    cpu = platform.machine().lower().replace("amd64", "x86_64")
    name = f"D7-Editor-{system.replace('Darwin', 'macOS')}-{cpu}"
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    paths = (ROOT / "publish.txt").read_text().splitlines()
    paths += ["publish.txt", "tools/" + HELPER, "tools/" + UV,
              "tools/uv-LICENSE-MIT", "tools/uv-LICENSE-APACHE"]
    archive = out / (name + ".zip")
    with zipfile.ZipFile(archive, "w") as z:
        for rel in paths:
            if rel.startswith(".github/") or rel.endswith(".bat" if not WINDOWS else ".sh"):
                continue
            file = ROOT / rel
            if not file.resolve().is_relative_to(ROOT) or ".." in Path(rel).parts:
                raise ValueError(rel)
            data = file.read_bytes()
            if rel.endswith(".bat"):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            if rel.endswith(".sh"):
                data = data.replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo("D7 Editor/" + rel)
            info.create_system = 3
            executable = rel.endswith(".sh") or file.name in (UV, HELPER)
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    print(archive)


if __name__ == "__main__":
    build()
    package()

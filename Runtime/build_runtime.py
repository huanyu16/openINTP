"""Assemble a relocatable CPython 3.12 + MLX runtime from trusted local installs.

Run with the standalone CPython 3.12 interpreter and -I -B. No package install,
network access, model files, venv launchers or user site directories are needed.
"""
import argparse
import ast
import csv
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata

STDLIB = Path("lib/python3.12")
SITE = STDLIB / "site-packages"
PYTHON = Path("bin/python3")
SYS_CFG = "_sysconfigdata__darwin_darwin.py"
SKIP = {"__pycache__", ".DS_Store", ".git", ".pytest_cache", ".mypy_cache"}
UNSAFE = {".db", ".sqlite", ".sqlite3", ".safetensors", ".gguf", ".key", ".pem",
          ".pth", ".pkl", ".pickle", ".pfx", ".p12", ".env", ".pt"}
SYSTEM = ("/usr/lib/", "/System/Library/")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def copy(src, dst, root):
    check(src.resolve().is_relative_to(root) and src.is_file() and not src.is_symlink(),
          f"Source not a regular in-tree file: {src.name}")
    check(dst.suffix.lower() not in UNSAFE, f"Not a runtime file: {dst.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    # copyfile does not propagate ownership, extended attributes or original paths.
    shutil.copyfile(src, dst)
    dst.chmod(0o755 if dst.suffix in {".dylib", ".so"} or dst.name == "python3" else 0o644)


def copy_python(base, target):
    copy(base / "bin/python3.12", target / PYTHON, base)
    for component in (base / "lib").iterdir():
        if component.name == "pkgconfig":
            continue
        for src in component.rglob("*") if component.is_dir() else [component]:
            rel = src.relative_to(base)
            if src.is_dir() or SKIP.intersection(rel.parts) or src.suffix in {".pyc", ".pyo", ".pickle"}:
                continue
            if rel.is_relative_to(SITE) or "config-3.12-darwin" in rel.parts:
                continue
            if src.suffix == ".a" or src.name.endswith("Config.sh"):
                continue
            if "demos" in rel.parts and src.name != "license.terms":
                continue
            if src.name == SYS_CFG:
                # uv substitutes its installation directory into build_time_vars.
                # Recompute that prefix on import, without retaining the build host.
                tree = ast.parse(src.read_text())
                config = ast.literal_eval(tree.body[0].value)
                prefix, build = config["prefix"], config["abs_builddir"]
                check(prefix and build and prefix != "/", "Unrecognized standalone configuration")
                config = {k: v.replace(prefix, "{runtime}").replace(build, ".")
                          .replace("{runtime}/bin/python3.12", "{runtime}/bin/python3")
                          if isinstance(v, str) else v for k, v in config.items()}
                out = target / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("# Standalone configuration with runtime-relative prefix.\n"
                               "import sys\nbuild_time_vars = " + repr(config) + "\n"
                               "build_time_vars = {k: v.replace('{runtime}', sys.base_prefix) "
                               "if isinstance(v, str) else v for k, v in build_time_vars.items()}\n")
            else:
                copy(src, target / rel, base)
    check((target / STDLIB / "LICENSE.txt").is_file(), "CPython license missing")


def closure(site):
    # Only the source wheel set is eligible. Never traverse a user's other environments.
    sys.path.insert(0, str(site))
    try:
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
    finally:
        sys.path.pop(0)
    available = {canonicalize_name(d.name): d for d in metadata.distributions(path=[str(site)])}
    selected = {}
    pending = [Requirement("mlx-lm")]
    while pending:
        need = pending.pop()
        name = canonicalize_name(need.name)
        dist = available.get(name)
        check(dist and need.specifier.contains(dist.version, prereleases=True), f"Unsatisfied: {need}")
        if name in selected:
            continue
        selected[name] = dist
        for raw in dist.requires or ():
            req = Requirement(raw)
            if not req.marker or req.marker.evaluate():
                pending.append(req)
    check({"mlx-metal", "mlx", "transformers", "tokenizers"} <= selected.keys(), "MLX wheels missing")
    return selected


def keep_wheel_file(rel):
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        return False
    if rel.parts[0].endswith(".dist-info"):
        return (rel.name in {"METADATA", "WHEEL", "top_level.txt"} or
                rel.name.lower().startswith(("license", "licence", "notice", "copying")) or
                "licenses" in rel.parts)
    if SKIP.intersection(rel.parts) or rel.suffix in {".pyc", ".pyo", ".a"}:
        return False
    if "tests" in rel.parts or rel.name.endswith("_tests.cpython-312-darwin.so"):
        return False
    if rel.parts[0] == "mlx" and {"include", "cmake", "share"}.intersection(rel.parts):
        return rel.name.lower().startswith(("license", "notice"))
    return True


def copy_packages(site, target):
    packages = closure(site)
    dest = target / SITE
    for name, dist in sorted(packages.items()):
        checked = []
        check(dist.files, f"No RECORD in {name}")
        for f in dist.files:
            rel = Path(f)
            if keep_wheel_file(rel):
                copy(site / rel, dest / rel, site)
                checked.append(rel)
        info = next(p.parent for p in checked if p.name == "METADATA")
        # Three Apache packages omit the text from their wheels. Include the
        # unmodified Apache 2.0 text already shipped in the packaging wheel.
        if name in {"kernels", "sentencepiece", "tokenizers"}:
            apache = next(p for p in packages["packaging"].files if p.name == "LICENSE.APACHE")
            dst = info / "licenses" / "LICENSE.APACHE"
            copy(site / apache, dest / dst, site)
            checked.append(dst)
        check(any(p.name.lower().startswith(("license", "licence", "copying")) for p in checked),
              f"No packaged license for {name}")
        # Drop stale hashes, install scripts and records outside site-packages.
        with (dest / info / "RECORD").open("w", newline="") as stream:
            csv.writer(stream).writerows((p.as_posix(), "", "") for p in checked + [info / "RECORD"])
    return {name: d.version for name, d in sorted(packages.items())}


def inspect_binaries(root):
    paths = [root / PYTHON, *sorted(root.rglob("*.so")), *sorted(root.rglob("*.dylib"))]
    for path in paths:
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True)
    raw = subprocess.check_output(["/usr/bin/otool", "-arch", "arm64", "-l", *paths], text=True)
    commands = {}
    minimum = {}
    for section in re.split(r"(?m)^(?=/)", raw):
        if not section:
            continue
        header = section.splitlines()[0].removesuffix(":")
        file = Path(header.removesuffix(" (architecture arm64)"))
        check(file in paths, "Unrecognized Mach-O header")
        versions = re.findall(r"(?m)^\s*(?:minos|version) (\d+(?:\.\d+)+)\s*$", section)
        check(versions, f"No minimum macOS version in {file.name}")
        minimum[file] = tuple(map(int, versions[0].split(".")))
        loaders, libs = [], []
        for cmd in section.split("Load command ")[1:]:
            kind = re.search(r"(?m)^\s*cmd (LC_\w+)", cmd)
            if not kind or kind[1] not in {"LC_RPATH", "LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB",
                                           "LC_REEXPORT_DYLIB", "LC_LOAD_UPWARD_DYLIB"}:
                continue
            item = re.search(r"(?m)^\s*(?:path|name) (.+?) \(offset \d+\)", cmd)[1]
            if item.startswith(SYSTEM):
                continue
            if kind[1] == "LC_RPATH":
                check(item.startswith(("@loader_path/", "@executable_path/")), f"External rpath: {item}")
                loader = Path(item.replace("@loader_path", str(file.parent))
                              .replace("@executable_path", str(root / "bin"))).resolve()
                check(loader.is_relative_to(root) and loader.is_dir(), f"Unresolved rpath: {item}")
                loaders.append(loader)
            else:
                libs.append(item)
        commands[file] = (loaders, libs)
    check(len(commands) == len(paths), "All binaries must include arm64")
    visited = set()

    def verify(file, inherited):
        if file in visited:
            return
        visited.add(file)
        local, libs = commands[file]
        paths = local + inherited
        for dep in libs:
            if dep.startswith("@rpath/"):
                candidates = [p / dep.removeprefix("@rpath/") for p in paths]
            else:
                check(dep.startswith(("@loader_path/", "@executable_path/")), f"External library: {dep}")
                candidates = [Path(dep.replace("@loader_path", str(file.parent))
                                   .replace("@executable_path", str(root / "bin"))).resolve()]
            library = next((p for p in candidates if p in commands), None)
            check(library, f"Missing dependency {dep} in {file.name}")
            verify(library, paths)

    for file in paths:
        verify(file, commands[root / PYTHON][0])
    macos = max(minimum.values())
    return dict(arch="arm64", minimum_macos=".".join(map(str, macos)), macho_count=len(paths),
                limiting_binaries=[str(p.relative_to(root)) for p in paths if minimum[p] == macos])


def audit(root):
    check((root / PYTHON).is_file() and os.access(root / PYTHON, os.X_OK), "Missing executable")
    leaks = tuple(s.encode() for s in (str(Path.home()), str(root), "/Volumes/") if len(s) > 3)
    for path in root.rglob("*"):
        check(not path.is_symlink(), f"Unexpected link: {path.name}")
        if not path.is_file():
            continue
        check(path.suffix.lower() not in UNSAFE | {".pyc", ".pyo"}, f"Unexpected file: {path.name}")
        data = path.read_bytes()
        check(not any(s in data for s in leaks), f"Local path retained: {path.relative_to(root)}")
    return inspect_binaries(root)


def smoke(root):
    code = """
import bz2, ctypes, decimal, gzip, hashlib, json, lzma, multiprocessing, os, platform
import sqlite3, ssl, sys, sysconfig, tkinter, urllib.request, xml.etree.ElementTree
from google.protobuf.internal import api_implementation
from pathlib import Path
root = Path(sys.executable).resolve().parent.parent
assert Path(sys.base_prefix) == root == Path(sys.prefix)
assert all(Path(path).resolve().is_relative_to(root) for path in sys.path)
assert Path(sysconfig.get_config_var('BINDIR')) == root / 'bin'
assert Path(tkinter.Tcl().eval("info library")).resolve().is_relative_to(root)
assert api_implementation.Type() == "upb"
assert sqlite3.connect(':memory:').execute('select 17').fetchone() == (17,)
assert platform.machine() == 'arm64' and sys.version_info[:2] == (3, 12)
print('CPython', platform.python_version(), 'SQLite', sqlite3.sqlite_version, 'isolated')
"""
    subprocess.run([root / PYTHON, "-I", "-B", "-c", code], cwd="/",
                   env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}, check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venv", type=Path, help="Trusted local MLX virtual environment")
    ap.add_argument("--output", type=Path, required=True, help="New runtime directory")
    ap.add_argument("--verify", action="store_true", help="Audit an existing or relocated runtime")
    opts = ap.parse_args()
    out = opts.output.resolve()
    if opts.verify:
        print(json.dumps(audit(out), indent=2))
        smoke(out)
        return
    check(opts.venv and sys.version_info[:2] == (3, 12) and platform.machine() == "arm64",
          "Run with the standalone arm64 CPython 3.12 and provide --venv")
    check(not out.exists(), "Choose a new empty destination path")
    base = Path(sys.base_prefix).resolve()
    site = (opts.venv / SITE).resolve(strict=True)
    check(not out.is_relative_to(base) and not out.is_relative_to(opts.venv.resolve()),
          "Destination must be separate from both input trees")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".runtime-", dir=out.parent) as workspace:
        staging = Path(workspace) / "Runtime 移动验证"
        copy_python(base, staging)
        packages = copy_packages(site, staging)
        # The universal protobuf wheel includes an unsigned Intel slice.
        # Retain the original signed ARM slice without changing the deployment target.
        for binary in staging.rglob("*.so"):
            archs = subprocess.check_output(["/usr/bin/lipo", "-archs", binary], text=True).split()
            if len(archs) > 1:
                subprocess.run(["/usr/bin/lipo", binary, "-thin", "arm64", "-output", binary], check=True)
        manifest = dict(python=platform.python_version(), packages=packages, **audit(staging))
        (staging / "runtime.json").write_text(json.dumps(manifest, indent=2) + "\n")
        smoke(staging)
        staging.rename(out)
    smoke(out)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()

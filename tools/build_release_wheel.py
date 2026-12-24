"""Build one ``ktradelink`` wheel that already contains the Rust decoders.

Development keeps the two separate packages. A release puts the compiled module
into the ordinary wheel, so users need neither Rust nor a second install. The
license texts of the Rust crates and of Rust's standard library go with it.
Nothing is uploaded. Needs ``build``, ``maturin`` and ``wheel``.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = "_ktradelink_native"
LICENSES = "THIRD_PARTY_LICENSES.txt"
STD_NOTICES = ROOT / "bindings/python/RUST_STD_NOTICES.txt"
# Parts of Rust's own repository, covered by COPYRIGHT-library.html.
RUST_ITSELF = {
    "alloc", "compiler_builtins", "core", "panic_abort", "panic_unwind", "proc_macro", "profiler_builtins",
    "rustc_std_workspace_alloc", "rustc_std_workspace_core", "rustc_std_workspace_std", "std", "std_detect",
    "sysroot", "test", "unwind", "windows_link"}
SECTION = re.compile(r"^={78}\n(\S+) (\S+) \(", re.MULTILINE)


def run(*args: object) -> None:
    subprocess.run([sys.executable, "-m", *map(str, args)], check=True, cwd=ROOT)


def unpack(folder: Path) -> Path:
    wheel, = folder.glob("*.whl")
    run("wheel", "unpack", wheel, "--dest", folder / "content")
    content, = (folder / "content").iterdir()
    return content


def crate_licenses() -> str:
    """License texts of every locked crate, read from the sources that cargo built."""
    listing = subprocess.run(
        ["cargo", "metadata", "--locked", "--format-version", "1",
         "--manifest-path", str(ROOT / "bindings/python/Cargo.toml")],
        check=True, cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
    parts = [f"The compiled module contains code of the crates below. Some are used only to build it. It also\n"
             f"contains Rust's standard library, see COPYRIGHT-library.html and {STD_NOTICES.name}.\n"]
    for crate in sorted(json.loads(listing)["packages"], key=lambda item: (item["name"], item["version"])):
        if crate["source"] is None:  # This repository, under LICENSE.
            continue
        files = sorted(path for path in Path(crate["manifest_path"]).parent.iterdir()
                       if path.is_file() and re.match(r"(?i)(licen[cs]e|copying|notice|unlicense)", path.name))
        if not files:
            raise SystemExit(f"no license text in {crate['name']} {crate['version']}")
        parts.append(f"{'=' * 78}\n{crate['name']} {crate['version']} ({crate['license']})\n{crate['repository']}\n")
        parts += [f"--- {path.name}\n\n{path.read_text('utf-8').strip()}\n" for path in files]
    return "\n".join(parts)


def rust_notices() -> Path:
    """Rust's own notice file, after a check that the crates it can miss are in STD_NOTICES."""
    sysroot = Path(subprocess.run(["rustc", "--print", "sysroot"], check=True, cwd=ROOT, capture_output=True,
                                  text=True, encoding="utf-8").stdout.strip())
    linked = {re.sub(r"-[0-9a-f]+$", "", path.stem).removeprefix("lib")
              for path in sysroot.glob("lib/rustlib/*/lib/lib*.rlib")}
    known = {name.replace("-", "_") for name, _ in SECTION.findall(STD_NOTICES.read_text("utf-8"))}
    if "std" not in linked or linked - RUST_ITSELF - known:
        raise SystemExit(f"no notice for {sorted(linked - RUST_ITSELF - known)}, see tools/update_rust_std_notices.py")
    return sysroot / "share/doc/rust/COPYRIGHT-library.html"


def check_covered(module: Path, *notices: str) -> None:
    """The module names the source files of crates with their versions. Each needs its license text."""
    found = {(name.decode(), version.decode()) for name, version in
             re.findall(rb"([a-z0-9_-]+)-(\d+\.\d+\.\d+)[/\\]src[/\\]", module.read_bytes())}
    missing = found - {crate for text in notices for crate in SECTION.findall(text)}
    if not found or missing:
        raise SystemExit(f"no license text for {sorted(missing)}")


def contents(folder: Path) -> dict[Path, bytes]:
    return {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*")
            if path.is_file() and (path.suffix == ".py" or path.name == "py.typed")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("maturin_options", nargs="*", help="after --, for example --target or --zig")
    options = parser.parse_args()
    out = options.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        python, native = Path(temporary, "python"), Path(temporary, "native")
        run("build", "--wheel", "--outdir", python)
        run("maturin", "build", "--release", "--locked", "--features", "abi3",
            "--manifest-path", ROOT / "bindings/python/Cargo.toml", "--interpreter", sys.executable,
            "--out", native, *options.maturin_options)
        package, extension = unpack(python), unpack(native)
        if contents(package / "ktradelink") != contents(ROOT / "src/ktradelink"):
            raise SystemExit("the wheel and src/ differ, delete the old build/ folder")
        module, = [*extension.glob(f"{MODULE}*"), *extension.glob(f"{MODULE}/{MODULE}*")][-1:]
        shutil.copy2(module, package / module.name)
        info, = package.glob("*.dist-info")
        native_info, = extension.glob("*.dist-info")
        if (native_info / "sboms").is_dir():
            shutil.copytree(native_info / "sboms", info / "sboms")
        crates = crate_licenses()
        check_covered(module, crates, STD_NOTICES.read_text("utf-8"))
        (info / "licenses" / LICENSES).write_text(crates, "utf-8", newline="\n")
        added = [LICENSES]
        for notice in (STD_NOTICES, rust_notices()):
            shutil.copy2(notice, info / "licenses" / notice.name)
            added.append(notice.name)
        metadata = (info / "METADATA").read_text("utf-8")
        if metadata.count("License-File: LICENSE\n") != 1:
            raise SystemExit("unexpected license metadata")
        metadata = metadata.replace(
            "License-File: LICENSE\n", "".join(f"License-File: {name}\n" for name in ["LICENSE", *added]))
        (info / "METADATA").write_text(metadata, "utf-8", newline="\n")
        tags = re.findall(r"^Tag: .+$", (native_info / "WHEEL").read_text("utf-8"), re.MULTILINE)
        text = (info / "WHEEL").read_text("utf-8")
        text = text.replace("Root-Is-Purelib: true", "Root-Is-Purelib: false")
        text = text.replace("Tag: py3-none-any", "\n".join(tags))
        if not tags or "py3-none-any" in text or "Purelib: true" in text:
            raise SystemExit("unexpected wheel metadata")
        (info / "WHEEL").write_text(text, "utf-8")
        run("wheel", "pack", package, "--dest-dir", out)


if __name__ == "__main__":
    main()

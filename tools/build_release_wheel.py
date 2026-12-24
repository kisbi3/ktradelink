"""Build one ``ktradelink`` wheel that already contains the Rust decoders.

Development keeps the two separate packages. A release puts the compiled module
into the ordinary wheel, so users need neither Rust nor a second install. The
licenses of the Rust crates go with it.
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
    parts = ["The compiled module contains code of the Rust standard library (MIT OR Apache-2.0,\n"
             "https://github.com/rust-lang/rust) and of the crates below. Some are used only to build it.\n"]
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
        source = ROOT / "src"
        if ({path.relative_to(package) for path in (package / "ktradelink").rglob("*.py")}
                != {path.relative_to(source) for path in (source / "ktradelink").rglob("*.py")}):
            raise SystemExit("the wheel and src/ differ, delete the old build/ folder")
        module, = [*extension.glob(f"{MODULE}*"), *extension.glob(f"{MODULE}/{MODULE}*")][-1:]
        shutil.copy2(module, package / module.name)
        info, = package.glob("*.dist-info")
        native_info, = extension.glob("*.dist-info")
        if (native_info / "sboms").is_dir():
            shutil.copytree(native_info / "sboms", info / "sboms")
        (info / "licenses" / LICENSES).write_text(crate_licenses(), "utf-8", newline="\n")
        metadata = (info / "METADATA").read_text("utf-8")
        if metadata.count("License-File: LICENSE\n") != 1:
            raise SystemExit("unexpected license metadata")
        metadata = metadata.replace("License-File: LICENSE\n", f"License-File: LICENSE\nLicense-File: {LICENSES}\n")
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

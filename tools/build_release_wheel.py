"""Build one ``ktradelink`` wheel that already contains the Rust decoders.

Development keeps the two separate packages. A release puts the compiled module
into the ordinary wheel, so users need neither Rust nor a second install.
Nothing is uploaded. Needs ``build``, ``maturin`` and ``wheel``.
"""

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = "_ktradelink_native"


def run(*args: object) -> None:
    subprocess.run([sys.executable, "-m", *map(str, args)], check=True, cwd=ROOT)


def unpack(folder: Path) -> Path:
    wheel, = folder.glob("*.whl")
    run("wheel", "unpack", wheel, "--dest", folder / "content")
    content, = (folder / "content").iterdir()
    return content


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
        module, = [*extension.glob(f"{MODULE}*"), *extension.glob(f"{MODULE}/{MODULE}*")][-1:]
        shutil.copy2(module, package / module.name)
        info, = package.glob("*.dist-info")
        native_info, = extension.glob("*.dist-info")
        if (native_info / "sboms").is_dir():
            shutil.copytree(native_info / "sboms", info / "sboms")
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

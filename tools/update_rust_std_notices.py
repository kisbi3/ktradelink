"""Write ``bindings/python/RUST_STD_NOTICES.txt`` for the pinned Rust toolchain.

Run it by hand after a change of ``rust-toolchain.toml``. It reads public files of
Rust and crates.io only, and checks each crate against the checksum in Rust's lock file.
"""

import hashlib
import io
import re
import tarfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "bindings/python/RUST_STD_NOTICES.txt"
LINE = "=" * 78
LICENSE_FILE = re.compile(r"(?i)(licen[cs]e|copying|notice|unlicense)[^/]*")
# Crates from outside Rust's repository that its standard library links on the released platforms.
CRATES = ("addr2line", "adler2", "cfg-if", "getopts", "gimli", "hashbrown", "libc", "memchr",
          "miniz_oxide", "object", "rustc-demangle", "rustc-literal-escaper")


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as answer:
        return answer.read()


def main() -> None:
    rust = tomllib.loads((ROOT / "rust-toolchain.toml").read_text("utf-8"))["toolchain"]["channel"]
    source = f"https://raw.githubusercontent.com/rust-lang/rust/{rust}/library/Cargo.lock"
    locked = tomllib.loads(fetch(source).decode())["package"]
    parts = [f"Crates that the standard library of Rust {rust} contains, from\n{source}\n"]
    for name in CRATES:
        crate, = [item for item in locked if item["name"] == name]
        version = crate["version"]
        data = fetch(f"https://static.crates.io/crates/{name}/{name}-{version}.crate")
        if hashlib.sha256(data).hexdigest() != crate["checksum"]:
            raise SystemExit(f"wrong checksum: {name} {version}")
        folder = f"{name}-{version}/"
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            texts = {member.name.removeprefix(folder): archive.extractfile(member).read().decode()  # type: ignore[union-attr]
                     for member in archive.getmembers() if member.isfile()}
        licenses = sorted(path for path in texts if LICENSE_FILE.fullmatch(path))
        if not licenses:
            raise SystemExit(f"no license text: {name} {version}")
        package = tomllib.loads(texts["Cargo.toml"])["package"]
        parts.append(f"{LINE}\n{name} {version} ({package['license']})\n{package['repository']}\n")
        parts += [f"--- {path}\n\n{texts[path].strip()}\n" for path in licenses]
    TARGET.write_text("\n".join(line.rstrip() for line in "\n".join(parts).splitlines()) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()

"""Render deterministic notices from locked Cargo metadata, including build and target deps."""

import json
from pathlib import Path
import sys


# Only reviewed expressions. A new licensing choice needs review, not a substring match.
MIT_OPTIONS = {
    "MIT",
    "MIT OR Apache-2.0",
    "Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT",
    "Unlicense OR MIT",
    "(MIT OR Apache-2.0) AND Unicode-3.0",
}


def notices(metadata):
    groups = {}
    for package in sorted(metadata["packages"], key=lambda p: (p["name"], p["version"])):
        if package["id"] == metadata["resolve"]["root"]:
            continue
        name = f"{package['name']} {package['version']}"
        zlib = package["name"] == "zlib-rs" and package["license"] == "Zlib"
        if not zlib and package["license"] not in MIT_OPTIONS:
            raise ValueError(f"Review license options for {name}")
        root = Path(package["manifest_path"]).parent
        files = {p.name.upper(): p for p in root.iterdir() if p.is_file()}
        required = ["LICENSE"] if zlib else ["LICENSE-MIT"]
        if "Unicode-3.0" in package["license"]:
            required.append("LICENSE-UNICODE")
        required.extend(key for key in ("COPYRIGHT", "COPYING", "NOTICE") if key in files)
        for key in required:
            text = files[key].read_text(encoding="utf-8").strip()
            if not text:
                raise ValueError(f"Empty {key} for {name}")
            text = "\n".join(line.rstrip() for line in text.splitlines())
            groups.setdefault(text, []).append(f"{name} ({files[key].name})")
    print("Inkroute: third-party Cargo notices")
    print("All locked crates, including build and platform-specific dependencies.")
    print("MIT terms selected where offered; Unicode terms also apply to unicode-ident.")
    print("The optional draft PNG decoder uses zlib-rs under the Zlib license.")
    for text, sources in groups.items():
        print("\n" + "-" * 72)
        print("\n".join(sources))
        print("\n" + text)


if __name__ == "__main__":
    notices(json.load(sys.stdin))

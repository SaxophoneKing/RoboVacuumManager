"""Compile frontend sources into the installable integration, without dependencies."""
import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/vacuum_manager"
SOURCES = [ROOT / "frontend/geometry.mjs", ROOT / "frontend/card.mjs"]


ROOM_SOURCES = [ROOT / "frontend/room-geometry.mjs", ROOT / "frontend/room-editor.mjs"]


def compile_assets():
    component_paths = [p for p in COMPONENT.rglob("*")
                       if p.is_file() and p.suffix in (".py", ".json", ".yaml") and p.name != "_release.py"]
    brand_paths = (COMPONENT / "brand").glob("icon*.png")
    inputs = sorted([*component_paths, *SOURCES, *ROOM_SOURCES, *brand_paths])
    digest = hashlib.sha256()
    for path in inputs:
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        content = path.read_bytes() if path.suffix == ".png" else path.read_text(encoding="utf-8").encode()
        digest.update(content + b"\0")
    build_id = digest.hexdigest()[:20]
    version = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-rc\.[1-9][0-9]*)?", version):
        raise ValueError("Expected MAJOR.MINOR.PATCH in manifest")
    geometry, card = (file.read_text(encoding="utf-8") for file in SOURCES)
    geometry = re.sub(r"^export ", "", geometry, flags=re.M)
    card, n = re.subn(r"\Aimport[^\n]+['\"]\./geometry\.mjs['\"];\n", "", card)
    if n != 1 or card.count("__VM_VERSION__") != 1 or card.count("__VM_BUILD_ID__") != 1:
        raise ValueError("Unexpected frontend source layout")
    card = card.replace("__VM_VERSION__", version).replace("__VM_BUILD_ID__", build_id)
    room_geom, editor = (file.read_text(encoding="utf-8") for file in ROOM_SOURCES)
    room_geom = re.sub(r"^export ", "", room_geom, flags=re.M)
    editor, n = re.subn(r"\Aimport[^\n]+from './room-geometry\.mjs';\n", "", editor)
    if n != 1 or editor.count("__VM_ROOM_BUILD_ID__") != 1:
        raise ValueError("Unexpected room editor source layout")
    editor = editor.replace("__VM_ROOM_BUILD_ID__", build_id)
    return version, build_id, {
        COMPONENT / "_release.py": f'"""Generated build identity. Do not edit."""\nVERSION = "{version}"\nBUILD_ID = "{build_id}"\n',
        COMPONENT / "www/vacuum-manager-rooms.js": f"// Vacuum Manager Room Editor {version} / build {build_id}\n(() => {{\n{room_geom}\n{editor}\n}})();\n",
        COMPONENT / "www/vacuum-manager-card.js": f"// Vacuum Manager {version} / build {build_id}\n(() => {{\n{geometry}\n{card}\n}})();\n",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if committed assets do not match their source")
    args = parser.parse_args()
    version, build_id, artifacts = compile_assets()
    for path, text in artifacts.items():
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                raise SystemExit(f"Out of date: {path.relative_to(ROOT)}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Vacuum Manager v{version} / build {build_id}")

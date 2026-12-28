"""Build relay/ext/dist/relay-brave.zip: the extension files only, ready to copy to the laptop.

    python ext/build_zip.py

The zip holds exactly the files the manifest needs (no tests, no fixture, no README). Timestamps are fixed so
the same files always give the same zip. Prints the path, the size and the extension id the pinned key gives
(it must match config.json extension.ext_id, or the Relay server refuses the extension).
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import zipfile
from pathlib import Path

EXT = Path(__file__).resolve().parent
CONFIG = EXT.parent / "config.json"
DIST = EXT / "dist"
ZIP = DIST / "relay-brave.zip"
ICONS = ("icon16.png", "icon32.png", "icon48.png", "icon128.png")   # the Relay mark the owner picked (option C, 4 Dec 2026)
# The Relay Free Chat page (14 Dec 2026): the manifest's side_panel, also opened as a small window where there is none
FREE_CHAT = ("freechat.html", "freechat.js", "freechat.css")
HUMANIZE = ("humanize.js", "humanize_prompt.txt")   # rule 247: the chatgpt.com script and the request text
FILES = ("manifest.json", "background.js", "content.js", "stopguard.js", "chip.css", "engine.js", "logic.js", "policy.json") + HUMANIZE + FREE_CHAT + ICONS
FIXED_TIME = (2026, 11, 27, 0, 0, 0)


def ext_id_from_key(key_b64: str) -> str:
    digest = hashlib.sha256(base64.b64decode(key_b64)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def check() -> str:
    """Refuse to build a zip that would not work; return the extension id."""
    for name in FILES:
        if not (EXT / name).is_file():
            raise SystemExit(f"missing {name}")
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    json.loads((EXT / "policy.json").read_text(encoding="utf-8"))
    listed = set(manifest["background"]["service_worker"].split())
    for cs in manifest.get("content_scripts", []):
        listed.update(cs.get("js", []))
        listed.update(cs.get("css", []))
    listed.update((manifest.get("icons") or {}).values())
    page = (manifest.get("side_panel") or {}).get("default_path")
    if page:
        listed.add(page)
    for name in listed:
        if name not in FILES:
            raise SystemExit(f"manifest uses {name}, which the zip would not contain")
    ext_id = ext_id_from_key(manifest["key"])
    wanted = json.loads(CONFIG.read_text(encoding="utf-8")).get("extension", {}).get("ext_id", "")
    if wanted != ext_id:
        raise SystemExit(f"config.json ext_id {wanted!r} does not match the manifest key ({ext_id})")
    return ext_id


def build(dest: Path = ZIP) -> Path:
    ext_id = check()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in FILES:
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, (EXT / name).read_bytes())
    tmp.replace(dest)
    print(f"built {dest} ({dest.stat().st_size} bytes), extension id {ext_id}")
    return dest


if __name__ == "__main__":
    build()
    sys.exit(0)

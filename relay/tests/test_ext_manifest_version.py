"""The extension's own manifest (the copy the owner loads from his working folder) carries the real release (4 Dec 2026).

Friend packs get their manifest stamped by relay-pack/build_pack.py (a build date-time as `version`, the label as
`version_name`); that is untouched. The owner's copy is never stamped, so it is kept by hand: `version_name` is the
newest label in VERSIONS in relay-pack/invite/site.js, and `version` is that label as a Chrome version ("5.2"), so it
changes with every release and background.js (which reloads when the number on disk differs) reloads the extension."""
import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
MANIFEST = HERE / "ext" / "manifest.json"
SITE = HERE.parent / "relay-pack" / "invite" / "site.js"


def newest_label() -> str:
    text = SITE.read_text(encoding="utf-8")
    block = text[text.index("export const VERSIONS = ["):]
    block = block[:block.index("\n];")]
    labels = re.findall(r'\{ v: "(\d{1,3}\.\d{1,3})",', block)
    return labels[-1]


@unittest.skipUnless(SITE.is_file(), "relay-pack is not in this copy")
class ManifestVersion(unittest.TestCase):
    def setUp(self):
        self.man = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_readable_version_is_the_newest_label(self):
        self.assertEqual(self.man.get("version_name"), newest_label(),
                         "ext/manifest.json version_name must be the newest label in VERSIONS (invite/site.js)")

    def test_version_is_chrome_valid_and_from_the_label(self):
        v = self.man["version"]
        self.assertRegex(v, r"\d{1,5}(\.\d{1,5}){0,3}")
        self.assertTrue(all(0 <= int(p) <= 65535 for p in v.split(".")))
        self.assertTrue(all(p == str(int(p)) for p in v.split(".")), "no leading zeros")
        self.assertRegex(v, rf"^{re.escape(newest_label())}(\.\d+)?$")     # a second build of a label gets a third number, or no browser reloads


if __name__ == "__main__":
    unittest.main()

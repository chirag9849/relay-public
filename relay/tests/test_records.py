import json
import tempfile
import time
import unittest
from pathlib import Path

import records

NOW = time.struct_time((2026, 11, 29, 19, 5, 0, 6, 333, 0))


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.root = Path(self._d.name)
        self.addCleanup(self._d.cleanup)

    def w(self, name, data):
        (self.root / name).write_bytes(data)

    def r(self, name):
        return (self.root / name).read_bytes()

    def run_(self, spec):
        return records.run(spec, self.root, NOW)

    def test_log_before_next_section_and_progress_line(self):
        self.w("LOG.md", b"# L\n\n## Prompt log\n\n- 2026-11-29 18:08 old\n\n## Next\nx\n")
        self.w("PROGRESS.md", b"Last updated: 2026-11-29 18:08 (PC clock). Keep.\n")
        self.run_({"log": "new entry"})
        self.assertEqual(self.r("LOG.md"),
                         b"# L\n\n## Prompt log\n\n- 2026-11-29 18:08 old\n- 2026-11-29 19:05 new entry\n\n## Next\nx\n")
        self.assertEqual(self.r("PROGRESS.md"), b"Last updated: 2026-11-29 19:05 (PC clock). Keep.\n")

    def test_log_without_section_appends_at_end(self):
        self.w("LOG.md", b"top\n")
        self.run_({"log": "a"})
        self.assertEqual(self.r("LOG.md"), b"top\n- 2026-11-29 19:05 a\n")

    def test_crlf_and_bom_kept(self):
        self.w("a.md", b"\xef\xbb\xbfone\r\ntwo\r\n")
        self.run_({"edits": [{"file": "a.md", "old": "one\ntwo", "new": "1\n2"}],
                   "append": [{"file": "a.md", "text": "end"}]})
        self.assertEqual(self.r("a.md"), b"\xef\xbb\xbf1\r\n2\r\n\r\nend\r\n")

    def test_edits_in_order_before_and_unicode(self):
        self.w("a.md", "alpha é\nMARK\n".encode())
        self.run_({"edits": [{"file": "a.md", "old": "alpha", "new": "beta"},
                             {"file": "a.md", "old": "beta", "new": "gamma"}],
                   "before": [{"file": "a.md", "marker": "MARK", "text": "ins\n"}]})
        self.assertEqual(self.r("a.md"), "gamma é\nins\nMARK\n".encode())

    def test_all_or_nothing(self):
        self.w("a.md", b"x\n")
        self.w("b.md", b"y y\n")
        for bad in ({"file": "b.md", "old": "y", "new": "z"},      # twice
                    {"file": "b.md", "old": "q", "new": "z"},       # missing
                    {"file": "nope.md", "old": "q", "new": "z"}):   # no file
            with self.assertRaises(records.Fail):
                self.run_({"edits": [{"file": "a.md", "old": "x", "new": "X"}, bad]})
            self.assertEqual(self.r("a.md"), b"x\n")
            self.assertEqual(self.r("b.md"), b"y y\n")

    def test_main_exit_codes_and_absolute_path(self):
        a = self.root / "a.md"
        a.write_bytes(b"x\n")
        spec = self.root / "s.json"
        spec.write_text(json.dumps({"edits": [{"file": str(a), "old": "x", "new": "y"}]}))
        self.assertEqual(records.main(["r", str(spec), "--root", str(self.root)]), 0)
        self.assertEqual(a.read_bytes(), b"y\n")
        spec.write_text(json.dumps({"edits": [{"file": "a.md", "old": "zzz", "new": "y"}]}))
        self.assertEqual(records.main(["r", str(spec), "--root", str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()

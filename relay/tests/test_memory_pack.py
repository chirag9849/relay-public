"""Tests for memory_pack.py. Temp folders only; the real memory sources are never touched.
All personal data here is fake.

Run:  python -m unittest tests.test_memory_pack -v   (from the relay folder)
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import CI_SLOW

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import memory_pack  # noqa: E402
from memory_pack import MemoryPack  # noqa: E402

HEADER = "About the user (from his saved Claude memory):"
STYLE = "STYLE DIGEST: lead with the answer. Use short sentences."


def make_db(path: Path, observations=(), summaries=(), with_tables=True) -> None:
    con = sqlite3.connect(str(path))
    if with_tables:
        con.execute("""CREATE TABLE observations (id INTEGER PRIMARY KEY, project TEXT, type TEXT,
            title TEXT, subtitle TEXT, facts TEXT, narrative TEXT, created_at_epoch INTEGER)""")
        con.execute("""CREATE TABLE session_summaries (id INTEGER PRIMARY KEY, project TEXT,
            request TEXT, learned TEXT, completed TEXT, next_steps TEXT, created_at_epoch INTEGER)""")
        for o in observations:
            con.execute("INSERT INTO observations (project,type,title,subtitle,facts,narrative,created_at_epoch)"
                        " VALUES ('p','note',?,?,?,?,?)", o)
        for s in summaries:
            con.execute("INSERT INTO session_summaries (project,request,learned,completed,next_steps,"
                        "created_at_epoch) VALUES ('p',?,?,?,?,?)", s)
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.style = self.tmp / "style.md"
        self.style.write_text(STYLE, encoding="utf-8")
        self.claude_md = self.tmp / "CLAUDE.md"
        self.mem_dir = self.tmp / "projects" / "proj1" / "memory"
        self.mem_dir.mkdir(parents=True)
        self.db = self.tmp / "mem.db"

    def tearDown(self):
        self._tmp.cleanup()

    def pack(self, **over) -> MemoryPack:
        sources = {
            "claude_md": self.claude_md,
            "memory_glob": str(self.tmp / "projects" / "*" / "memory" / "*.md"),
            "claude_mem_db": self.db,
            "style": self.style,
        }
        sources.update(over)
        return MemoryPack(sources=sources, data_dir=self.data)


class BuildBasics(Base):
    def test_header_and_style_first(self):
        self.claude_md.write_text("Ravi studies finance at a college in Pune.\n", encoding="utf-8")
        out = self.pack().build("finance college question")
        self.assertTrue(out.startswith(HEADER))
        self.assertLess(out.index(STYLE), out.index("finance at a college"))

    def test_ranks_relevant_first_and_drops_irrelevant(self):
        self.claude_md.write_text(
            "He likes cricket and chess.\n\nHis internship is at a boutique equity research firm.\n\n"
            "He writes LinkedIn posts about his internship weekly.\n", encoding="utf-8")
        out = self.pack().build("rewrite my LinkedIn post about my internship")
        self.assertIn("internship", out)
        self.assertNotIn("cricket", out)
        self.assertLess(out.index("LinkedIn posts"), out.index("boutique"))

    def test_budget_respected(self):
        self.claude_md.write_text("\n\n".join(f"Fact {i} about internship details {i}" * 5 for i in range(40)),
                                  encoding="utf-8")
        for budget in (300, 800, 2000):
            out = self.pack().build("internship details", budget_chars=budget)
            self.assertLessEqual(len(out), budget)
            self.assertTrue(out.startswith(HEADER))

    def test_style_missing_ok(self):
        self.claude_md.write_text("He has an internship.\n", encoding="utf-8")
        out = self.pack(style=self.tmp / "nope.md").build("internship")
        self.assertIn("internship", out)

    def test_nothing_at_all_gives_empty_string(self):
        self.assertEqual(MemoryPack(sources={}, data_dir=self.data).build("anything"), "")

    def test_recency_breaks_ties(self):
        old, new = int(time.time()) - 9000, int(time.time())
        make_db(self.db, observations=[
            ("Old note", "", "[]", "internship offer letter details", old),
            ("New note", "", "[]", "internship offer letter details", new),
        ])
        out = self.pack().build("internship offer letter")
        self.assertLess(out.index("New note"), out.index("Old note"))


class Sources(Base):
    def test_memory_files_read_and_index_skipped(self):
        (self.mem_dir / "MEMORY.md").write_text("- [index](a.md) zebra index line\n", encoding="utf-8")
        (self.mem_dir / "a.md").write_text(
            "---\nname: pref\ndescription: prefers plain words\ntype: feedback\n---\n"
            "He prefers plain words and no jargon in emails.\n", encoding="utf-8")
        p = self.pack()
        out = p.build("plain words in emails")
        self.assertIn("plain words", out)
        self.assertNotIn("zebra", p.build("zebra index line"))
        self.assertNotIn("type: feedback", out)
        self.assertEqual(p.stats()["memory_files"], 1)

    def test_claude_mem_db(self):
        now = int(time.time())
        make_db(self.db,
                observations=[("Resume tailoring", "for banks", json.dumps(["uses one page", "adds metrics"]),
                               "He rewrote the resume for banking roles.", now)],
                summaries=[("Fix resume", "one page works best", "rewrote resume", "send to mentor", now)])
        p = self.pack()
        out = p.build("resume for banking roles one page")
        self.assertIn("Resume tailoring", out)
        self.assertIn("uses one page", out)
        self.assertIn("one page works best", out)
        st = p.stats()
        self.assertEqual(st["claude_mem_observations"], 1)
        self.assertEqual(st["claude_mem_summaries"], 1)

    def test_db_never_modified(self):
        make_db(self.db, observations=[("T", "", "[]", "narrative about internship", int(time.time()))])
        before = (self.db.stat().st_mtime_ns, self.db.read_bytes())
        p = self.pack()
        p.build("internship")
        p.stats()
        after = (self.db.stat().st_mtime_ns, self.db.read_bytes())
        self.assertEqual(before, after)

    def test_db_opened_read_only(self):
        make_db(self.db, observations=[("T", "", "[]", "x", int(time.time()))])
        seen = []
        real = sqlite3.connect

        def spy(target, *a, **k):
            seen.append((target, k))
            return real(target, *a, **k)

        with mock.patch.object(memory_pack.sqlite3, "connect", spy):
            self.pack().build("x")
        self.assertTrue(seen)
        for target, k in seen:
            self.assertIn("mode=ro", str(target))
            self.assertTrue(k.get("uri"))

    def test_missing_db_and_tables_tolerated(self):
        self.assertEqual(self.pack().stats()["claude_mem_observations"], 0)
        make_db(self.db, with_tables=False)
        self.assertEqual(self.pack().stats()["claude_mem_observations"], 0)

    def test_corrupt_db_tolerated(self):
        self.db.write_bytes(b"this is not a database" * 50)
        self.assertEqual(self.pack().stats()["claude_mem_observations"], 0)

    def test_missing_columns_tolerated(self):
        con = sqlite3.connect(str(self.db))
        con.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, title TEXT)")
        con.execute("INSERT INTO observations (title) VALUES ('Lonely title about internship')")
        con.commit()
        con.close()
        self.assertIn("Lonely title", self.pack().build("internship title"))

    def test_locked_db_tolerated(self):
        make_db(self.db, observations=[("T", "", "[]", "x", int(time.time()))])
        con = sqlite3.connect(str(self.db), isolation_level=None)
        con.execute("BEGIN EXCLUSIVE")
        try:
            st = self.pack().stats()  # must not raise or hang
            self.assertIn("claude_mem_observations", st)
        finally:
            con.execute("ROLLBACK")
            con.close()

    def test_remember_roundtrip(self):
        p = self.pack()
        p.remember("He supports Arsenal and watches every match")
        line = (self.data / "memory.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1]
        rec = json.loads(line)
        self.assertEqual(set(rec), {"ts", "text", "personal"})
        self.assertTrue(rec["personal"])
        self.assertIn("Arsenal", p.build("which football team Arsenal"))
        self.assertEqual(p.stats()["remembered"], 1)

    def test_remember_creates_data_dir(self):
        d = self.tmp / "fresh" / "data"
        MemoryPack(sources={}, data_dir=d).remember("note")
        self.assertTrue((d / "memory.jsonl").exists())

    def test_bad_jsonl_lines_skipped(self):
        (self.data / "memory.jsonl").write_text(
            'not json\n{"ts": 1, "text": "He collects stamps", "personal": true}\n\n', encoding="utf-8")
        p = self.pack()
        self.assertIn("stamps", p.build("stamps collection"))
        self.assertEqual(p.stats()["remembered"], 1)

    def test_stats_counts(self):
        self.claude_md.write_text("Para one about alpha.\n\nPara two about beta.\n", encoding="utf-8")
        (self.mem_dir / "a.md").write_text("Memory file about gamma.\n", encoding="utf-8")
        p = self.pack()
        p.remember("delta")
        st = p.stats()
        self.assertEqual(st["claude_md"], 2)
        self.assertEqual(st["memory_files"], 1)
        self.assertEqual(st["remembered"], 1)
        self.assertEqual(st["style"], 1)


class Audiences(Base):
    def setUp(self):
        super().setUp()
        self.claude_md.write_text(
            "His internship firm is Acme Research.\n\n"
            "His internship contact email is mentor.person@example.com.\n", encoding="utf-8")

    def test_local_allows_sensitive(self):
        out = self.pack().build("internship contact email", audience="local")
        self.assertIn("mentor.person@example.com", out)

    def test_cloud_no_training_drops_sensitive_keeps_rest(self):
        out = self.pack().build("internship contact email", audience="cloud_no_training")
        self.assertNotIn("mentor.person@example.com", out)
        self.assertIn("Acme Research", out)

    def test_cloud_style_only(self):
        out = self.pack().build("internship contact email", audience="cloud")
        self.assertIn(STYLE, out)
        self.assertNotIn("Acme", out)
        self.assertNotIn("mentor.person", out)

    def test_unknown_audience_is_treated_as_cloud(self):
        out = self.pack().build("internship", audience="weird")
        self.assertNotIn("Acme", out)

    def test_cloud_gets_only_non_personal_remembered_items(self):
        p = self.pack()
        p.remember("He likes concise tables for comparisons", personal=False)
        p.remember("He likes his tea strong at home", personal=True)
        out = p.build("concise tables tea strong", audience="cloud")
        self.assertIn("concise tables", out)
        self.assertNotIn("tea strong", out)

    def test_private_terms_file_applies(self):
        (self.data / "private_terms.txt").write_text("Acme\n", encoding="utf-8")
        out = self.pack().build("internship firm", audience="cloud_no_training")
        self.assertNotIn("Acme", out)


class Caching(Base):
    def _big(self, n=2000):
        self.claude_md.write_text(
            "\n\n".join(f"Paragraph {i} about topic{i % 50} and internship notes number {i}" for i in range(n)),
            encoding="utf-8")
        now = int(time.time())
        make_db(self.db, observations=[(f"Obs {i}", "sub", json.dumps([f"fact {i}"]), f"narrative about topic{i % 50}", now - i)
                                       for i in range(1500)])

    def test_repeat_build_is_fast(self):
        self._big()
        p = self.pack()
        p.build("internship topic7")
        t = time.perf_counter()
        for _ in range(5):
            p.build("internship topic7 notes")
        per = (time.perf_counter() - t) / 5
        self.assertLess(per, 0.05 * CI_SLOW, f"{per * 1000:.1f} ms")

    def test_sources_parsed_once_until_files_change(self):
        self._big(50)
        p = self.pack()
        with mock.patch.object(MemoryPack, "_read_db", wraps=p._read_db) as spy:
            p.build("internship")
            p.build("internship again")
            self.assertEqual(spy.call_count, 1)
            p.remember("new fact about internship")
            p.build("internship")
            self.assertEqual(spy.call_count, 1)  # only the jsonl changed, db not reparsed

    def test_edit_to_claude_md_is_seen(self):
        self.claude_md.write_text("He likes tea.\n", encoding="utf-8")
        p = self.pack()
        self.assertIn("tea", p.build("tea"))
        self.claude_md.write_text("He likes coffee a lot.\n", encoding="utf-8")
        os.utime(self.claude_md, (time.time() + 5, time.time() + 5))
        out = p.build("coffee")
        self.assertIn("coffee", out)


class ShippedStyleDigest(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "context" / "style.md").read_text(encoding="utf-8")

    def test_short_enough(self):
        self.assertLess(len(self.text), 2500)

    def test_no_dashes_or_personal_data(self):
        self.assertNotIn(chr(0x2014), self.text)
        self.assertNotIn(chr(0x2013), self.text)
        self.assertNotIn("@", self.text)

    def test_not_sensitive(self):
        import privacy
        self.assertFalse(privacy.is_sensitive(self.text))


if __name__ == "__main__":
    unittest.main()

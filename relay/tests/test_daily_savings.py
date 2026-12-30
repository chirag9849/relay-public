"""daily_savings.py on small synthetic transcripts in a temp folder (never his real chats or data)."""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import daily_savings as DS
import savings_replay as SR

PTS = ("chat_pts", "helpers_pts", "window_pts", "effort_pts")
ROW_KEYS = {"saved_pct", "gross_pct", "relay_pts", "requests", "base_usd", "actual_usd", "relay_usd", *PTS}


def ist(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=DS.IST).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relay-daily-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "projects")
        os.makedirs(self.root)
        self.db = os.path.join(self.tmp, "usage.db")
        self.out = os.path.join(self.tmp, "daily_savings.json")
        self.n = 0

    def chat(self, reqs, sid="s1", helper=None, folder="proj-a"):
        """reqs: dicts with t, ctx, and optionally fam, out, think, effort. helper: a name for a subagent file."""
        d = os.path.join(self.root, folder)
        path = os.path.join(d, sid + ".jsonl")
        if helper:
            path = os.path.join(d, sid, "subagents", helper + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in reqs:
                self.n += 1
                line = {"type": "assistant", "effort": r.get("effort", "medium"),
                        "timestamp": datetime.fromtimestamp(r["t"], timezone.utc).isoformat() if r["t"] is not None else None,
                        "message": {"id": "msg_%d" % self.n, "model": "claude-%s-5-5" % r.get("fam", "opus"),
                                    "content": [{"type": "text", "text": "private words %d" % self.n}],
                                    "usage": {"input_tokens": 0, "cache_read_input_tokens": r["ctx"],
                                              "output_tokens": r.get("out", 1000),
                                              "output_tokens_details": {"thinking_tokens": r.get("think", 200)}}}}
                f.write(json.dumps(line, separators=(",", ":")) + "\n")

    def meta(self, helper, agent_type, built_in, sid="s1"):
        path = os.path.join(self.root, "proj-a", sid, "subagents", helper + ".meta.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"agentType": agent_type, "isBuiltIn": built_in}, f)

    def spend(self, t, inr, kind="classify"):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE IF NOT EXISTS api_spend (ts REAL, month TEXT, kind TEXT, usd REAL, inr REAL)")
        con.execute("INSERT INTO api_spend VALUES (?,?,?,?,?)", (t, "2026-11", kind, inr / 88.0, inr))
        con.commit()
        con.close()

    def run_it(self, **base):
        return DS.run(root=self.root, db=self.db, out=self.out, base=dict(DS.BASE, **base), window_now_k=300)

    def assert_adds_up(self, row):
        self.assertAlmostEqual(sum(row[k] for k in PTS), row["gross_pct"], places=6)
        self.assertAlmostEqual(row["gross_pct"] - row["relay_pts"], row["saved_pct"], places=6)
        self.assertAlmostEqual(100 * (row["base_usd"] - row["actual_usd"]) / row["base_usd"], row["gross_pct"],
                               delta=0.05)


def grow(t0, sizes, step=60, **kw):
    return [dict(t=t0 + i * step, ctx=c, **kw) for i, c in enumerate(sizes)]


class Replay(Base):
    def test_zero_saving_when_the_setup_equals_the_base(self):
        # all Opus, medium effort, and a real compaction where the 750k window would also make one
        self.chat(grow(ist(28, 9), [100_000, 500_000, 700_000, 120_000, 150_000]))
        self.chat(grow(ist(28, 10), [60_000, 70_000]), helper="agent-1")
        res = self.run_it()
        t = res["total"]
        self.assertEqual(t["requests"], 7)
        self.assertGreater(t["base_usd"], 0)
        self.assertEqual(t["base_usd"], t["actual_usd"])
        for k in PTS + ("gross_pct", "saved_pct", "relay_pts"):
            self.assertEqual(t[k], 0, k)

    def test_a_request_with_no_time_does_not_crash_the_replay(self):
        reqs = grow(ist(28, 9), [100_000, 500_000, 700_000, 120_000, 150_000])
        reqs[2]["t"] = None                  # no time on the request before the compaction
        self.chat(reqs)
        t = self.run_it()["total"]
        self.assertGreater(t["base_usd"], 0)

    def test_a_cheaper_helper_is_counted_under_helpers_not_chat(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(28, 10), [60_000, 70_000], fam="sonnet"), helper="agent-1")
        t = self.run_it()["total"]
        self.assertGreater(t["helpers_pts"], 0)
        self.assertEqual((t["chat_pts"], t["window_pts"], t["effort_pts"]), (0, 0, 0))
        self.assert_adds_up(t)

    def test_only_built_in_helpers_that_default_to_haiku_stay_on_haiku(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        for i, (kind, built_in) in enumerate((("web-fetch", True), ("claude-code-guide", True))):
            self.chat(grow(ist(28, 10 + i), [60_000, 70_000], fam="haiku"), helper="agent-%d" % i)
            self.meta("agent-%d" % i, kind, built_in)
        self.assertEqual(self.run_it()["total"]["helpers_pts"], 0)
        # Explore is no longer on Haiku by default, and a custom agent with a built-in's name is not built in
        for name, kind, built_in in (("agent-x", "Explore", True), ("agent-y", "web-fetch", False)):
            os.remove(self.out)
            self.chat(grow(ist(28, 15), [60_000, 70_000], fam="haiku"), helper=name)
            self.meta(name, kind, built_in)
            self.assertGreater(self.run_it()["total"]["helpers_pts"], 0, kind)
            os.remove(os.path.join(self.root, "proj-a", "s1", "subagents", name + ".jsonl"))

    def test_haiku_helpers_can_be_left_alone(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(28, 10), [60_000, 70_000], fam="haiku"), helper="agent-1")
        self.assertGreater(self.run_it()["total"]["helpers_pts"], 0)
        os.remove(self.out)
        self.assertEqual(self.run_it(keep_haiku_helpers=True)["total"]["helpers_pts"], 0)

    def test_a_dearer_model_is_left_unchanged(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="fable"))
        self.assertEqual(self.run_it()["total"]["gross_pct"], 0)

    def test_the_four_factors_sum_to_gross(self):
        self.chat(grow(ist(28, 9), [100_000, 200_000, 265_000] + [120_000 + 500 * i for i in range(100)], step=5,
                       fam="sonnet", effort="low"))
        self.chat(grow(ist(28, 10), [60_000, 70_000], fam="haiku"), helper="agent-1")
        self.chat(grow(ist(28, 11), [100_000] * 120, step=5, effort="low", think=100), sid="s2")
        self.chat(grow(ist(28, 12), [100_000] * 120, step=5, think=300), sid="s3")
        self.spend(ist(28, 9, 30), 8.8)
        t = self.run_it()["total"]
        self.assertGreater(t["chat_pts"], 0)
        self.assertGreater(t["helpers_pts"], 0)
        self.assertGreater(t["window_pts"], 0)
        self.assertGreater(t["effort_pts"], 0)
        self.assert_adds_up(t)

    def test_compaction_below_the_base_window_is_undone_in_the_base_only(self):
        # a compaction costs more than it saves until enough requests follow, so give it a long tail
        self.chat(grow(ist(28, 9), [100_000, 200_000, 265_000] + [120_000 + 500 * i for i in range(100)], step=5))
        t = self.run_it()["total"]
        self.assertGreater(t["window_pts"], 0)
        self.assertEqual((t["chat_pts"], t["helpers_pts"], t["effort_pts"]), (0, 0, 0))

    def test_relay_cost_is_taken_off(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="sonnet"))
        self.spend(ist(28, 2), 880.0)                 # before the start: not counted
        self.spend(ist(28, 9, 30), 4.4)
        self.spend(ist(28, 9, 31), 4.4, "judge-rubric")
        t = self.run_it()["total"]
        self.assertAlmostEqual(t["relay_usd"], 0.1, places=6)
        self.assertAlmostEqual(t["relay_pts"], 100 * 0.1 / t["base_usd"], delta=0.01)
        self.assertGreater(t["relay_pts"], 0)
        self.assert_adds_up(t)


class Effort(unittest.TestCase):
    def test_factor_needs_enough_samples(self):
        stats = {"high": (200, 300.0), "medium": (150, 200.0), "xhigh": (500, 600.0), "max": (99, 3000.0)}
        f = DS.effort_factors(stats, "high")
        self.assertEqual(f, {"medium": 1.5, "xhigh": 0.5})
        self.assertEqual(DS.effort_factors({"high": (99, 300.0), "medium": (500, 200.0)}, "high"), {})


class HigherEffort(Base):
    def test_a_higher_effort_than_the_base_counts_against_the_saving(self):
        self.chat(grow(ist(28, 9), [100_000] * 120, step=5, effort="xhigh", think=600, out=2000))
        self.chat(grow(ist(28, 12), [100_000] * 120, step=5, think=300), sid="s2")
        t = self.run_it()["total"]
        self.assertLess(t["effort_pts"], 0)
        self.assert_adds_up(t)


class OpusFloorMedium(Base):
    """router_v5.opus_floor "medium" (4 Dec 2026): the base is default Claude at MEDIUM, so an Opus turn at medium
    saves nothing on effort, and a turn at high costs more than the base, never a saving."""

    def test_an_opus_turn_at_medium_adds_zero_effort_saving(self):
        self.assertEqual(DS.BASE["effort"], "medium")
        self.chat(grow(ist(28, 9), [100_000] * 120, step=5, effort="medium", think=300))
        self.chat(grow(ist(28, 12), [100_000] * 120, step=5, effort="high", think=600), sid="s2")
        self.assertNotIn("medium", DS.effort_factors(DS.effort_stats(DS.load(self.root)), "medium"))
        t = self.run_it()["total"]
        self.assertLess(t["effort_pts"], 0)              # the high turns are a cost against the medium base
        os.remove(self.out)
        os.remove(os.path.join(self.root, "proj-a", "s2.jsonl"))
        t = self.run_it()["total"]                       # medium alone: exactly zero
        self.assertEqual(t["effort_pts"], 0)
        self.assertEqual(t["base_usd"], t["actual_usd"])


class Days(Base):
    def test_days_split_in_indian_time_from_the_start(self):
        self.chat([dict(t=ist(28, 3, 50), ctx=100_000),      # before 03:51: context only
                   dict(t=ist(28, 3, 52), ctx=105_000),
                   dict(t=ist(28, 23, 59), ctx=110_000),     # 18:29 UTC on the 28th
                   dict(t=ist(29, 0, 1), ctx=115_000),       # 18:31 UTC on the 28th, the 29th in India
                   dict(t=ist(29, 1, 0), ctx=120_000, fam="sonnet")])
        self.spend(ist(29, 0, 5), 8.8)
        res = self.run_it()
        self.assertEqual([(d["date"], d["requests"]) for d in res["days"]], [("2026-11-28", 2), ("2026-11-29", 2)])
        self.assertEqual(res["days"][0]["relay_usd"], 0)
        self.assertAlmostEqual(res["days"][1]["relay_usd"], 0.1, places=6)
        self.assertEqual(res["total"]["requests"], 4)
        for k in ("base_usd", "actual_usd"):
            self.assertAlmostEqual(res["total"][k], sum(d[k] for d in res["days"]), places=5)

    def test_a_request_copied_into_a_forked_chat_counts_once(self):
        reqs = grow(ist(28, 9), [100_000, 110_000])
        self.chat(reqs)
        self.chat(reqs, sid="s2")
        self.assertEqual(self.run_it()["total"]["requests"], 2)

    def test_relay_test_folders_are_left_out(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(28, 10), [100_000]), sid="s2", folder="C--x-relay-judge-y")
        self.assertEqual(self.run_it()["total"]["requests"], 2)


class Filters(Base):
    """savings_replay's own filters, and the owner's optional ones from data/savings_filters.json."""

    def setUp(self):
        super().setUp()
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(28, 10), [100_000]), sid="s2", folder="C--x-ownerscratch-y")

    def prompt(self, folder, sid, text):
        """A typed prompt added to a session's main file."""
        line = {"type": "user", "message": {"role": "user", "content": text}, "timestamp": "2026-11-28T04:00:00Z"}
        with open(os.path.join(self.root, folder, sid + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, separators=(",", ":")) + chr(10))

    def count(self, filters):
        convs = SR.clean(SR.parse_all(self.root, filters))
        return sum(len(c["rs"]) for c in convs)

    def test_no_owner_filters_means_only_the_built_in_test_folders_are_left_out(self):
        self.assertEqual(self.count(((), None)), 3)
        self.assertEqual(self.count((("ownerscratch",), None)), 2)

    def test_a_session_matching_the_mode_regex_is_left_out_with_its_helpers(self):
        self.chat(grow(ist(28, 11), [100_000, 110_000]), sid="m1", folder="proj-b")
        self.chat(grow(ist(28, 11), [60_000]), sid="m1", folder="proj-b", helper="a1")
        self.prompt("proj-b", "m1", "/zed-mode on")
        self.assertEqual(self.count(((), None)), 6)
        self.assertEqual(self.count(((), SR.re.compile("/(zed|yon)-mode"))), 3)

    def test_a_session_that_starts_with_relay_test_is_left_out(self):
        self.chat(grow(ist(28, 11), [100_000]), sid="t1", folder="proj-c")
        self.assertEqual(self.count(((), None)), 4)
        self.prompt("proj-c", "t1", "[relay-test] hello")
        self.assertEqual(self.count(((), None)), 3)

    def test_the_filters_file_is_optional_and_read_from_the_data_folder(self):
        path = Path(self.tmp) / "savings_filters.json"
        self.assertEqual(SR.load_filters(path), ((), None))
        path.write_text(json.dumps({"project_parts": ["ownerscratch"], "mode_re": "/(zed)-mode"}), encoding="utf-8")
        parts, rx = SR.load_filters(path)
        self.assertEqual(parts, ("ownerscratch",))
        self.assertTrue(rx.search("/zed-mode"))
        path.write_text("{ broken", encoding="utf-8")
        self.assertEqual(SR.load_filters(path), ((), None))
        path.write_text(json.dumps({"mode_re": "(unclosed"}), encoding="utf-8")
        self.assertEqual(SR.load_filters(path), ((), None))

    def test_the_replay_names_no_one_and_no_path(self):
        text = Path(SR.__file__).read_text(encoding="utf-8")
        for word in ("USERNAME", "asha", "meera", "Work Temp", "0123456789abcdef", "Users" + chr(92)):
            self.assertNotIn(word, text)


class FriendStart(Base):
    def test_a_friend_pc_counts_only_from_its_activation(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.chat(grow(ist(29, 9), [100_000, 110_000, 120_000]), sid="s2")
        self.spend(ist(28, 9, 30), 8.8)
        self.spend(ist(29, 9, 30), 8.8)
        with mock.patch.object(DS, "ROOT", Path(self.tmp)),                 mock.patch.object(DS.activation, "activated_at", return_value=ist(29, 0, 0)):
            (Path(self.tmp) / "activation_policy.json").write_text("{}", encoding="utf-8")
            self.assertEqual(DS.start_time(), ist(29, 0, 0))
            res = self.run_it()
        self.assertEqual([(d["date"], d["requests"]) for d in res["days"]], [("2026-11-29", 3)])
        self.assertAlmostEqual(res["total"]["relay_usd"], 0.1, places=6)

    def test_never_earlier_than_the_owners_start_and_unknown_means_nothing_counts(self):
        with mock.patch.object(DS, "ROOT", Path(self.tmp)):
            self.assertEqual(DS.start_time(), DS.START)                   # no policy file: the owner's copy
            (Path(self.tmp) / "activation_policy.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(DS.activation, "activated_at", return_value=ist(1, 0, 0)):
                self.assertEqual(DS.start_time(), DS.START)
            with mock.patch.object(DS.activation, "activated_at", return_value=None):
                self.assertEqual(DS.start_time(), float("inf"))
                self.chat(grow(ist(29, 9), [100_000, 110_000]))
                self.spend(ist(29, 9, 30), 8.8)
                res = self.run_it()
        self.assertEqual((res["days"], res["total"]["requests"], res["total"]["relay_usd"]), ([], 0, 0))


class History(Base):
    def test_an_older_day_with_deleted_transcripts_stays_as_stored(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000, 120_000], fam="sonnet"))
        self.chat(grow(ist(29, 9), [100_000, 110_000]), sid="s2")
        first = self.run_it()
        os.remove(os.path.join(self.root, "proj-a", "s1.jsonl"))
        self.chat(grow(ist(28, 15), [100_000]), sid="s3")        # fewer requests on the 28th than stored
        second = self.run_it()
        self.assertEqual(second["days"][0], first["days"][0])
        self.assertEqual(second["total"]["requests"], 5)
        for k in ("base_usd", "actual_usd"):
            self.assertAlmostEqual(second["total"][k], first["total"][k], places=5)
        self.assertAlmostEqual(second["total"]["chat_pts"], first["total"]["chat_pts"], delta=0.02)
        self.assert_adds_up(second["total"])

    def test_a_damaged_stored_file_is_set_aside_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "daily_savings.json"
            self.assertEqual(DS.stored_days(p), [])
            for bad in ("", "{{{", "[]", '{"days": 4}'):
                p.write_text(bad, encoding="utf-8")
                self.assertEqual(DS.stored_days(p), [], bad)
                self.assertFalse(p.exists())
            self.assertTrue((Path(d) / "daily_savings.damaged.json").exists())
            p.write_text('{"days": [{"date": "2026-11-29", "requests": 1}, 7]}', encoding="utf-8")
            self.assertEqual(len(DS.stored_days(p)), 1)

    def test_a_day_that_vanished_completely_is_kept(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="sonnet"))
        first = self.run_it()
        os.remove(os.path.join(self.root, "proj-a", "s1.jsonl"))
        self.assertEqual(self.run_it()["days"], first["days"])

    def test_a_day_with_more_requests_is_replaced(self):
        self.chat(grow(ist(28, 9), [100_000]))
        self.run_it()
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.assertEqual(self.run_it()["total"]["requests"], 2)

    def test_the_file_has_the_agreed_shape_and_no_words_paths_or_chat_ids(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="sonnet"), sid="secretchatid")
        res = self.run_it()
        with open(self.out, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(json.loads(text), res)
        self.assertEqual(set(res), {"generated_at", "base", "window_now_k", "total", "days"})
        self.assertEqual(res["base"], {"main": "opus", "helpers": "opus", "window_k": 750, "effort": "medium"})
        self.assertTrue(res["generated_at"].endswith("+05:30"))
        self.assertEqual(set(res["total"]), ROW_KEYS)
        self.assertLessEqual(ROW_KEYS | {"date"}, set(res["days"][0]))
        for word in ("private words", "secretchatid", "proj-a"):
            self.assertNotIn(word, text)
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".tmp")], [])


class Kept(Base):
    def test_only_changed_files_are_read_again_and_the_figures_stay(self):
        self.chat(grow(ist(28, 9), [100_000, 110_000], fam="sonnet"))
        self.chat(grow(ist(28, 10), [50_000, 60_000], fam="haiku"), helper="agent-a")
        first = self.run_it()
        with mock.patch.object(SR, "_parse", side_effect=AssertionError("read again")):
            second = self.run_it()
        self.assertEqual((second["total"], second["days"]), (first["total"], first["days"]))
        self.chat(grow(ist(28, 9), [100_000, 110_000, 120_000], fam="sonnet"))
        with mock.patch.object(SR, "_parse", wraps=SR._parse) as parse:
            self.assertEqual(self.run_it()["total"]["requests"], 5)
        self.assertEqual([os.path.basename(c.args[0]) for c in parse.call_args_list], ["s1.jsonl"])
        with open(os.path.join(self.tmp, SR.CACHE_NAME), "wb") as f:
            f.write(b"not a database" * 100)
        self.assertEqual(self.run_it()["total"]["requests"], 5)       # a damaged cache never stops the run


if __name__ == "__main__":
    unittest.main()


class HaikuFirst(Base):
    """The Haiku-first test (4 Dec 2026): checks and redos are not in the base, the Haiku pass counts once."""
    HID = "h00000001"
    BRIEF = "Write a regex for an Indian PIN code.\nCHECK: it must match 560001 and not 56001."

    def helper(self, name, fam, brief, t0, sizes):
        self.chat(grow(t0, sizes, fam=fam), helper=name)
        path = os.path.join(self.root, "proj-a", "s1", "subagents", name + ".jsonl")
        with open(path, encoding="utf-8") as f:
            body = f.read()
        first = json.dumps({"type": "user", "isSidechain": True, "message": {"role": "user", "content": brief}},
                           separators=(",", ":")) + "\n"
        with open(path, "w", encoding="utf-8") as f:
            f.write(first + body)

    def setup_task(self, check_sizes=(60_000, 70_000), redo_sizes=(60_000, 70_000)):
        self.chat(grow(ist(28, 9), [100_000, 110_000]))
        self.helper("agent-h", "haiku", self.BRIEF, ist(28, 10), [40_000, 50_000])
        self.helper("agent-c", "sonnet", "RELAY CHECK %s: brief, check and result follow." % self.HID,
                    ist(28, 10, 5), list(check_sizes))
        self.helper("agent-r", "sonnet", "SONNET REDO %s: %s" % (self.HID, self.BRIEF), ist(28, 10, 10),
                    list(redo_sizes))
        return [{"t": ist(28, 10) - 3, "id": self.HID, "event": "haiku", "type": "general-purpose", "from": "inherit",
                 "chars": len(self.BRIEF)},
                {"t": ist(28, 10, 5) - 3, "id": self.HID, "event": "check"},
                {"t": ist(28, 10, 10) - 3, "id": self.HID, "event": "redo"}]

    def priced(self, convs, **base):
        """US$ of the given conversations on their own models (nothing re-priced)."""
        b = dict(DS.BASE, **base)
        for c in convs:
            for r in c["rs"]:
                r["_day"] = "2026-11-28"
        days, _ = DS.replay(convs, (), b, {}, 0)
        return sum(days.values())

    def test_baseline_is_one_opus_helper_and_relay_pays_haiku_check_and_redo(self):
        rows = self.setup_task()
        with mock.patch.object(DS, "haiku_rows", return_value=rows):
            t = self.run_it()["total"]
        convs = DS.load(self.root)
        main = [c for c in convs if c["kind"] == "main"]
        subs = sorted((c for c in convs if c["kind"] == "sub"), key=lambda c: c["rs"][0]["t"])
        haiku, check, redo = subs
        self.assertEqual(check["relay_tag"], ("check", self.HID))
        self.assertEqual(redo["relay_tag"], ("redo", self.HID))
        self.assertIsNone(haiku["relay_tag"])
        import copy
        as_opus = copy.deepcopy(haiku)
        for r in as_opus["rs"]:
            r["fam"] = "opus"
        H, C, R = (self.priced([copy.deepcopy(c)]) for c in (haiku, check, redo))
        M = self.priced(copy.deepcopy(main))
        baseline_helper = self.priced([as_opus])
        self.assertAlmostEqual(t["base_usd"], M + baseline_helper, places=5)
        self.assertAlmostEqual(t["actual_usd"], M + H + C + R, places=5)
        saving = t["base_usd"] - t["actual_usd"]
        self.assertAlmostEqual(saving, baseline_helper - (H + C + R), places=5)
        self.assertAlmostEqual(t["helpers_pts"], 100 * saving / t["base_usd"], delta=0.02)
        self.assert_adds_up(t)

    def test_the_saving_can_be_below_zero(self):
        rows = self.setup_task(check_sizes=(90_000, 100_000, 110_000), redo_sizes=(90_000, 100_000, 110_000))
        with mock.patch.object(DS, "haiku_rows", return_value=rows):
            t = self.run_it()["total"]
        self.assertLess(t["base_usd"] - t["actual_usd"], 0)
        self.assertLess(t["saved_pct"], 0)

    def test_the_haiku_pass_is_lifted_even_when_haiku_helpers_are_left_alone(self):
        rows = self.setup_task()
        with mock.patch.object(DS, "haiku_rows", return_value=rows):
            kept = self.run_it(keep_haiku_helpers=True)["total"]
        os.remove(self.out)
        with mock.patch.object(DS, "haiku_rows", return_value=rows):
            lifted = self.run_it()["total"]
        self.assertAlmostEqual(kept["base_usd"], lifted["base_usd"], places=6)
        # without the hook's record it is an ordinary Haiku helper: kept on Haiku in the base
        os.remove(self.out)
        with mock.patch.object(DS, "haiku_rows", return_value=[]):
            plain = self.run_it(keep_haiku_helpers=True)["total"]
        self.assertLess(plain["base_usd"], kept["base_usd"])

    def test_rows_of_the_ended_test_are_still_read(self):
        Path(self.tmp, "haiku_helpers.jsonl").write_text('{"event": "haiku"}\nnot json\n[1]\n', encoding="utf-8")
        with mock.patch.object(DS.budget, "data_dir", return_value=Path(self.tmp)):
            self.assertEqual(DS.haiku_rows(), [{"event": "haiku"}])

    def test_no_brief_words_are_kept(self):
        self.setup_task()
        for c in DS.load(self.root):
            self.assertNotIn("regex", json.dumps(c, default=str))


class FreeBlocks(HaikuFirst):
    """free_estimate and free_brain blocks (13 Dec 2026): numbers only, from temp data dirs."""
    # HaikuFirst's own tests run once, in HaikuFirst; only its setup is shared here
    test_baseline_is_one_opus_helper_and_relay_pays_haiku_check_and_redo = test_the_saving_can_be_below_zero = None
    test_the_haiku_pass_is_lifted_even_when_haiku_helpers_are_left_alone = None
    test_rows_of_the_ended_test_are_still_read = test_no_brief_words_are_kept = None

    def est(self, **kw):
        d = {"generated_at": "2026-12-13T10:00:00+05:30", "samples": {"chat": 120, "code": 80},
             "free_share": {"chat": 0.31, "code": 0.12}, "part_share": {"chat": 0.2, "code": 0.1}, "pass_rate": 0.8,
             "monthly_inr_avoidable": 1000, "haircut": 0.2, "estimate_inr_after_haircut": 800, "basis": "sample", "estimate_pct_after_haircut": 9.5,
             "text": "secret words", "samples_text": ["x"]}
        d.update(kw)
        p = Path(self.tmp) / "free_estimate.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return p

    def test_estimate_block_keeps_numbers_only(self):
        b = DS.free_estimate_block(self.est())
        self.assertEqual(b["estimate_inr_after_haircut"], 800)
        self.assertEqual(b["estimate_pct_after_haircut"], 9.5)
        self.assertEqual(b["samples"], {"chat": 120, "code": 80})
        self.assertNotIn("secret", json.dumps(b))
        self.assertNotIn("text", b)

    def test_estimate_block_drops_bad_surface_names_and_values(self):
        b = DS.free_estimate_block(self.est(free_share={"Bad Name!": 0.5, "chat": 7, "code": "x", "ok": 0.4}))
        self.assertEqual(b["free_share"], {"ok": 0.4})

    def test_no_file_or_no_estimate_is_none(self):
        self.assertIsNone(DS.free_estimate_block(Path(self.tmp) / "nope.json"))
        self.assertIsNone(DS.free_estimate_block(self.est(estimate_inr_after_haircut="lots")))
        bad = Path(self.tmp) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertIsNone(DS.free_estimate_block(bad))

    def test_free_brain_all_zero_is_none(self):
        fake = mock.Mock()
        fake.summary.return_value = {"days": 30, "saved_inr": 0.0, "by_surface": {"chat": {"asked": 0, "answered": 0}},
                                     "verdicts": {"free": 0, "claude": 0}}
        with mock.patch.dict("sys.modules", {"free_brain": fake}):
            self.assertIsNone(DS.free_brain_block(30))

    def test_free_brain_absent_is_none(self):
        with mock.patch.dict("sys.modules", {"free_brain": None}):
            self.assertIsNone(DS.free_brain_block())

    def test_free_brain_summary_is_filtered(self):
        fake = mock.Mock()
        fake.summary.return_value = {"days": 30, "saved_inr": 12.5, "note": "text",
                                     "by_surface": {"chat": {"asked": 4, "answered": 3, "saved_inr": 12.5, "text": "x"}},
                                     "verdicts": {"good": 2, "bad": 1, "words": "no"}}
        with mock.patch.dict("sys.modules", {"free_brain": fake}), mock.patch.object(DS, "offload_on", return_value=False):
            b = DS.free_brain_block(30)
        fake.summary.assert_called_with(30, offload=False)
        self.assertEqual(b["saved_inr"], 12.5)
        self.assertEqual(b["by_surface"]["chat"]["asked"], 4)
        self.assertNotIn("text", json.dumps(b))
        self.assertEqual(b["verdicts"]["good"], 2)

    def test_run_carries_the_blocks_when_present(self):
        self.setup_task()
        self.est()
        fake = mock.Mock()
        fake.summary.return_value = {"days": 30, "saved_inr": 3}
        with mock.patch.dict("sys.modules", {"free_brain": fake}), \
                mock.patch.object(DS.budget, "data_dir", return_value=Path(self.tmp)):
            p = self.run_it()
        self.assertEqual(p["free_estimate"]["haircut"], 0.2)
        self.assertEqual(p["free_brain"]["saved_inr"], 3)

    def test_run_without_them_keeps_the_old_shape(self):
        self.setup_task()
        with mock.patch.dict("sys.modules", {"free_brain": None}), \
                mock.patch.object(DS.budget, "data_dir", return_value=Path(self.tmp)):
            p = self.run_it()
        self.assertNotIn("free_estimate", p)
        self.assertNotIn("free_brain", p)

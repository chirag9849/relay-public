"""Tests for message_share.py: friends' messages, only with the owner's switch and after the person was shown the notice.

Fakes only: no network (the service is a fake urlopen), no real window (the window is a fake), a temp data folder.
Run from relay/: python -m unittest tests.test_message_share -v
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chat_capture  # noqa: E402
import learning  # noqa: E402
import learning_switch  # noqa: E402
import message_share as M  # noqa: E402
import shared_learning as SL  # noqa: E402

NOW = 1_795_800_000.0
EPOCH = 1_795_700_000_000
PROOF = {"payload": "p", "sig": "s"}
YES_AT = NOW - 1000
URL = "http://127.0.0.1:9"


class Service:
    """A fake urlopen. codes: the status for each post in turn (the last one repeats)."""

    def __init__(self, codes=(200,)):
        self.codes, self.posts = list(codes), []

    def __call__(self, req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        self.posts.append((req.full_url.replace(URL, ""), body))
        code = self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]
        if code == 0:
            raise OSError("down")
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b"{}"))
        return io.BytesIO(b'{"stored": 1}')

    def messages(self):
        return [m for path, b in self.posts if path == "/v1/messages" for m in b["messages"]]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="relay-share-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now = NOW
        self.proof = PROOF
        self.svc = Service()
        self.learn = learning.Learning(self.dir / "learning.db", clock=lambda: NOW - 600)
        p = mock.patch("privacy.load_terms", return_value=[])
        p.start()
        self.addCleanup(p.stop)
        self.set_switch()
        self.say("yes")

    def set_switch(self, state="on", at=None, changed=EPOCH, drop=False):
        at = NOW * 1000 - 60_000 if at is None else at
        body = {"state": "on", "changed": 1, "at": at}
        if not drop:
            body["messages"] = {"state": state, "changed": changed}
        (self.dir / "learning_switch.json").write_text(json.dumps(body), encoding="utf-8")

    def say(self, answer, epoch=EPOCH, at=YES_AT):
        (self.dir / "message_share.json").write_text(
            json.dumps({"epoch": epoch, "answer": answer, "at": at}), encoding="utf-8")

    def sl(self, **cfg):
        shared = {"enabled": True, "endpoint": URL, **cfg}
        return SL.SharedLearning({"shared": shared}, data_dir=self.dir, clock=lambda: self.now, urlopen=self.svc,
                                 proof_fn=lambda: self.proof, savings_runner=lambda *a: None)

    def code(self, text="fix the sort", ts=NOW - 600, source="claude-code", session="s1", sensitive=False,
             model="sonnet", shown="haiku", pick="opus"):
        self.learn.clock = lambda: ts
        t = self.learn.log_task(source, "coding", pick, "ask", text, session=session, sensitive=sensitive)
        self.learn.update_task(t, routed_to=shown, model=model)
        return t

    def sync(self, **kw):
        return M.sync(self.sl(), refresh_fn=lambda d: None, ask_fn=lambda *a: "x",
                      sensitive_fn=kw.pop("sensitive_fn", lambda t: False), **kw)

    def queue(self, items):
        (self.dir / "share_queue.jsonl").write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")

    def item(self, n=1, text="hello there", at=None):
        return {"id": f"{n:032x}", "at": int(NOW - 5 if at is None else at), "source": "web", "text": text,
                "pick": "sonnet", "shown": "sonnet", "used": "opus", "effort": "high", "category": "chat"}


class SwitchField(Base):
    def test_messages_only_when_on_and_fresh_with_no_end_date(self):
        self.assertEqual(learning_switch.messages(self.dir, NOW), {"epoch": EPOCH})
        self.set_switch("off")
        self.assertIsNone(learning_switch.messages(self.dir, NOW))
        self.set_switch(drop=True)
        self.assertIsNone(learning_switch.messages(self.dir, NOW))
        self.set_switch(at=NOW * 1000 - 25 * 3600_000)                       # stale
        self.assertIsNone(learning_switch.messages(self.dir, NOW))
        self.set_switch(at=NOW * 1000 + 11 * 60_000)                         # from the future
        self.assertIsNone(learning_switch.messages(self.dir, NOW))
        self.set_switch(at=NOW * 1000 + 5 * 60_000)
        self.assertIsNotNone(learning_switch.messages(self.dir, NOW))
        self.assertEqual(learning_switch.messages(self.dir, NOW + 400 * 86400), None, "a year on the answer is stale")
        self.set_switch(at=(NOW + 400 * 86400) * 1000 - 60_000)              # but a fresh answer a year later is still on
        self.assertEqual(learning_switch.messages(self.dir, NOW + 400 * 86400), {"epoch": EPOCH})

    def test_an_old_4_12_client_reads_an_answer_without_ends_as_off(self):
        # 4.12's rule, copied: the field needs state, changed and ends, else it is stored as off and messages() is None
        def old_field(m):
            n = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
            if isinstance(m, dict) and m.get("state") in ("on", "off") and n(m.get("changed")) and n(m.get("ends")):
                return {"state": m["state"], "changed": m["changed"], "ends": m["ends"]}
            return {"state": "off", "changed": 0, "ends": 0}
        self.assertEqual(old_field({"state": "on", "changed": EPOCH})["state"], "off")

    def test_refresh_keeps_a_good_field_and_stores_a_bad_one_as_off(self):
        for field, want in (({"state": "on", "changed": EPOCH}, "on"), ("junk", "off"),
                            ({"state": "on", "changed": "x"}, "off"), (None, "off")):
            got = learning_switch._messages_field(field)
            self.assertEqual(got["state"], want)
        self.assertEqual(learning_switch._messages_field(None), {"state": "off", "changed": 0})


class Refresh(Base):
    def test_refresh_stores_the_field_from_a_signed_answer(self):
        from tests import activation_fakes as fakes
        key = fakes.key()
        keyfile = self.dir / "pub.json"
        keyfile.write_text(json.dumps({"n": format(key.n, "x"), "e": 65537}), encoding="utf-8")
        folder = self.dir / "Relay"
        folder.mkdir()
        (self.dir / "learning_switch.json").unlink()
        at = int(NOW * 1000)
        msg = {"state": "on", "changed": EPOCH}
        web = lambda req, timeout=None: io.BytesIO(json.dumps(key.signed(
            {"kind": "learning", "state": "on", "changed": 1, "at": at, "messages": msg})).encode())
        with mock.patch.object(learning_switch, "KEY_FILE", keyfile):
            learning_switch.refresh(self.dir, now=NOW, urlopen=web, folder=folder)
        self.assertEqual(learning_switch.messages(self.dir, NOW), {"epoch": EPOCH})


class Consent(Base):
    def test_stopped_or_not_told_means_no_sharing(self):
        for answer in ("no",):
            self.say(answer)
            self.assertFalse(M.active(self.dir, NOW))
        (self.dir / "message_share.json").unlink()
        self.assertFalse(M.active(self.dir, NOW))
        self.assertIsNone(M.consent(self.dir))

    def test_yes_for_an_old_epoch_does_not_count(self):
        self.say("yes", epoch=EPOCH - 1)
        self.assertFalse(M.active(self.dir, NOW))

    def test_active_needs_the_switch(self):
        self.assertTrue(M.active(self.dir, NOW))
        self.set_switch("off")
        self.assertFalse(M.active(self.dir, NOW))
        self.set_switch(at=NOW * 1000 - 25 * 3600_000)
        self.assertFalse(M.active(self.dir, NOW))

    def test_an_unsigned_or_missing_answer_means_off(self):
        (self.dir / "learning_switch.json").unlink()
        self.assertFalse(M.active(self.dir, NOW))


class Sizes(Base):
    def test_cut_counts_as_the_service_does(self):
        self.assertEqual(M._cut("abc", 2000), "abc")
        self.assertEqual(M._cut("a" * 2500, 2000), "a" * 2000)
        cut = M._cut("\U0001f600" * 1500, 2000)
        self.assertEqual(len(cut.encode("utf-16-le")) // 2, 2000)
        self.assertEqual(M._cut("a" + "\U0001f600" * 1500, 2000)[-1], "\U0001f600")     # never half an emoji

    def test_long_hindi_messages_go_in_several_posts_that_fit(self):
        self.queue([self.item(n, "\u0928\u092e\u0938\u094d\u0924\u0947 " * 285) for n in range(1, 61)])
        with mock.patch.object(M, "_post", wraps=M._post) as post:
            self.assertEqual(self.sync(), {"status": "sent", "sent": 60})
        for call in post.call_args_list:
            body = json.dumps(call.args[2], separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            self.assertLess(len(body), 262_144)
        self.assertEqual(len(self.svc.messages()), 60)

    def test_one_message_the_service_refuses_does_not_hold_up_the_rest(self):
        self.queue([self.item(n, "bad one" if n == 3 else "fine") for n in range(1, 8)])
        svc = self.svc

        def picky(req, timeout=None):
            if b"bad one" in req.data:
                raise urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(b"{}"))
            return svc(req, timeout)
        self.svc = picky
        self.assertEqual(self.sync(), {"status": "sent", "sent": 6})
        self.assertEqual(len(svc.messages()), 6)
        self.assertFalse((self.dir / "share_queue.jsonl").exists())


class Asking(Base):
    def setUp(self):
        super().setUp()
        (self.dir / "message_share.json").unlink()
        self.shown = []

    def box(self, answer):
        def f(text, title):
            self.shown.append((text, title))
            return answer
        return f

    def ask(self, answer=True, **kw):
        return M.maybe_ask(self.dir, NOW, lambda: self.proof, box=self.box(answer), wait=True,
                           paused_fn=kw.pop("paused_fn", lambda: False), game_fn=kw.pop("game_fn", lambda: None), **kw)

    def test_told_is_stored_once_for_the_epoch_and_the_window_is_not_shown_again(self):
        self.assertEqual(self.ask(True), "asking")
        c = M.consent(self.dir)
        self.assertEqual([c["answer"], c["epoch"], c["at"]], ["yes", EPOCH, NOW])
        self.assertEqual(self.ask(True), "answered")
        self.assertEqual(len(self.shown), 1)
        self.assertEqual(self.shown[0], (M.INFO_TEXT, M.INFO_TITLE))

    def test_a_stopped_person_stays_stopped_for_a_later_switch_on_until_they_start_again(self):
        self.ask(True)
        M.forget(self.sl())                                              # stop in Message Sharing
        self.assertEqual(M.consent(self.dir)["answer"], "no")
        self.assertEqual(self.ask(True), "stopped")
        self.set_switch(changed=EPOCH + 5)                               # the owner turned it off and on again
        self.assertEqual(self.ask(True), "stopped")
        self.assertEqual(len(self.shown), 1)
        self.assertFalse(M.active(self.dir, NOW))
        M.main([], input_fn=lambda p: "start", out=lambda *a: None, sl=self.sl())
        self.assertIsNone(M.consent(self.dir))
        self.assertEqual(self.ask(True), "asking")                       # the window comes again, then it is active
        self.assertEqual(len(self.shown), 2)
        self.assertTrue(M.active(self.dir, NOW))

    def test_a_stop_while_the_window_is_open_wins(self):
        def stops(text, title):
            M._store(self.dir, EPOCH, "no", NOW)
            return True
        M.maybe_ask(self.dir, NOW, lambda: self.proof, box=stops, wait=True, paused_fn=lambda: False, game_fn=lambda: None)
        self.assertEqual(M.consent(self.dir)["answer"], "no")

    def test_told_counts_from_when_the_window_was_closed(self):
        with mock.patch.object(M.time, "monotonic", side_effect=[100.0, 400.0]):
            M.maybe_ask(self.dir, NOW, lambda: self.proof, box=lambda t, ti: True, wait=False,
                        paused_fn=lambda: False, game_fn=lambda: None)
            for th in threading.enumerate():
                if th.name == "message-share-ask":
                    th.join()
        self.assertEqual(M.consent(self.dir)["at"], NOW + 300)

    def test_a_new_epoch_shows_the_window_again(self):
        self.ask(True)
        self.set_switch(changed=EPOCH + 5)
        self.assertEqual(self.ask(True), "asking")
        self.assertEqual(len(self.shown), 2)

    def test_owner_pc_never_asks(self):
        self.proof = None
        self.assertEqual(M.maybe_ask(self.dir, NOW, lambda: None, box=self.box(True), wait=True), "owner")
        self.assertEqual(self.shown, [])

    def test_nothing_asked_when_off_paused_or_gaming(self):
        self.set_switch("off")
        self.assertEqual(self.ask(), "off")
        self.set_switch()
        self.assertEqual(self.ask(paused_fn=lambda: True), "paused")
        self.assertEqual(self.ask(game_fn=lambda: {"name": "x"}), "paused")
        self.assertEqual(self.shown, [])

    @unittest.skipUnless(sys.platform == "win32", "Windows only: mocks ctypes MessageBoxW")
    def test_the_window_has_only_ok_and_one_that_cannot_be_shown_stores_nothing(self):
        calls = []
        fake = mock.Mock()
        fake.windll.user32.MessageBoxW.side_effect = lambda *a: calls.append(a) or 1      # IDOK
        with mock.patch.dict(sys.modules, {"ctypes": fake}):
            self.assertTrue(M._message_box("t", "T"))
        flags = calls[0][3]
        self.assertEqual(flags & 0xF, 0x0, "MB_OK only")
        self.assertTrue(flags & 0x40 and flags & 0x10000 and flags & 0x40000)   # information icon, foreground, topmost
        failing = mock.Mock()
        failing.windll.user32.MessageBoxW.return_value = 0
        with mock.patch.dict(sys.modules, {"ctypes": failing}):
            with self.assertRaises(OSError):
                M._message_box("t", "T")

        def broken(text, title):
            raise OSError("no window")
        M.maybe_ask(self.dir, NOW, lambda: self.proof, box=broken, wait=True, paused_fn=lambda: False,
                    game_fn=lambda: None)
        self.assertIsNone(M.consent(self.dir))
        self.assertEqual(self.sync()["status"], "no_consent")
        M.maybe_ask(self.dir, NOW, lambda: self.proof, box=lambda t, ti: False, wait=True, paused_fn=lambda: False,
                    game_fn=lambda: None)
        self.assertIsNone(M.consent(self.dir))

    def test_only_one_window_at_a_time_and_the_caller_is_not_blocked(self):
        release, entered = threading.Event(), threading.Event()

        def slow(text, title):
            entered.set()
            release.wait(5)
            return True
        kw = dict(paused_fn=lambda: False, game_fn=lambda: None)
        self.assertEqual(M.maybe_ask(self.dir, NOW, lambda: self.proof, box=slow, **kw), "asking")
        self.assertTrue(entered.wait(5))
        self.assertEqual(M.maybe_ask(self.dir, NOW, lambda: self.proof, box=slow, **kw), "busy")
        release.set()
        for _ in range(100):
            if M.consent(self.dir):
                break
            threading.Event().wait(0.05)
        self.assertEqual(M.consent(self.dir)["answer"], "yes")

    def test_text_names_the_essentials_and_no_owner_name_and_no_question_or_end_date(self):
        t = M.INFO_TEXT
        for must in ("300 characters", "2,000", "Claude's replies", "your files", "Message Sharing", "deleted",
                     "person who gave you Relay", "turns it off", "can miss some", "model Relay picked"):
            self.assertIn(must, t)
        for never in ("hirag", "two weeks", "14 days", "Share my messages?", "Yes", "No?"):
            self.assertNotIn(never, t)
        self.assertEqual(M.INFO_TITLE, "Relay: your messages are shared")
        t.encode("ascii")


class Sending(Base):
    def test_nothing_before_the_window_was_closed_or_after_a_stop(self):
        self.code()
        self.say("no")
        self.assertEqual(self.sync()["status"], "no_consent")
        self.say("yes", epoch=EPOCH - 1)
        self.assertEqual(self.sync()["status"], "no_consent")
        self.assertEqual(self.svc.posts, [])

    def test_off_and_stale_never_send_and_empty_the_queue_and_it_stays_on_for_months(self):
        self.queue([self.item()])
        for kw in ({"state": "off"}, {"at": NOW * 1000 - 25 * 3600_000}, {"drop": True}):
            self.set_switch(**kw)
            self.queue([self.item()])
            self.assertEqual(self.sync()["status"], "off")
            self.assertFalse((self.dir / "share_queue.jsonl").exists())
        self.assertEqual(self.svc.posts, [])

    def test_no_end_date_a_message_months_later_is_sent(self):
        later = NOW + 60 * 86400
        self.now = later
        self.set_switch(at=later * 1000 - 60_000)
        self.queue([self.item(at=later - 5)])
        self.assertEqual(self.sync(), {"status": "sent", "sent": 1})

    def test_owner_pc_never_sends(self):
        self.code()
        self.queue([self.item()])
        self.proof = None
        self.assertEqual(self.sync()["status"], "no_proof")
        self.assertEqual(self.svc.posts, [])
        self.assertFalse((self.dir / "share_queue.jsonl").exists())

    def test_config_can_turn_it_off(self):
        self.code()
        r = M.sync(self.sl(messages=False), refresh_fn=lambda d: None, sensitive_fn=lambda t: False)
        self.assertEqual(r["status"], "disabled")
        self.assertEqual(self.svc.posts, [])

    def test_learning_closed_sends_nothing_and_clears_the_queue(self):      # rule 236, the final version
        self.code()
        self.queue([self.item()])
        sl = self.sl()
        sl.closed = True
        r = M.sync(sl, refresh_fn=lambda d: None, sensitive_fn=lambda t: False)
        self.assertEqual(r["status"], "closed")
        self.assertEqual(self.svc.posts, [])
        self.assertFalse((self.dir / "share_queue.jsonl").exists())
        full = SL.SharedLearning({"shared": {"enabled": True, "endpoint": "https://x.invalid"},
                                  "learning": {"closed": True}}, data_dir=self.dir)
        self.assertTrue(full.closed)

    def route(self, task, **kw):
        row = {"ts": NOW, "task": task, "surface": "code", "first": False, **kw}
        with open(self.dir / "v5_routes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + chr(10))

    def sent_pick(self):
        self.assertEqual(self.sync(), {"status": "sent", "sent": 1})
        return self.svc.posts[-1][1]["messages"][0]["pick"]

    def test_the_code_pick_is_the_final_route_then_routed_then_suggested(self):
        t = self.code("fix the sort")
        self.route(t, rec="sonnet")
        self.route(t, rec="opus")
        self.assertEqual(self.sent_pick(), "opus")                     # the last route row, not the first suggestion

    def test_a_kept_model_is_what_was_picked(self):
        t = self.code("fix the sort", pick="opus")
        self.route(t, rec="opus", kept_model="sonnet")
        self.assertEqual(self.sent_pick(), "sonnet")

    def test_no_route_row_falls_back_to_routed_then_suggested(self):
        self.code("fix the sort", shown="haiku", pick="opus")
        self.assertEqual(self.sent_pick(), "haiku")

    def test_no_route_and_nothing_routed_uses_the_suggestion(self):
        self.code("fix the sort", shown=None, pick="opus")
        self.assertEqual(self.sent_pick(), "opus")

    def test_a_code_message_goes_with_its_fields_and_the_post_follows_the_contract(self):
        t = self.code("fix the sort")
        self.route(t, rec="opus")
        self.assertEqual(self.sync(), {"status": "sent", "sent": 1})
        path, body = self.svc.posts[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual((body["epoch"], body["proof"], set(body)), (EPOCH, PROOF, {"version", "proof", "epoch", "messages"}))
        m = body["messages"][0]
        self.assertEqual({k: m[k] for k in ("source", "text", "pick", "shown", "used", "category")},
                         {"source": "code", "text": "fix the sort", "pick": "opus", "shown": "haiku", "used": "sonnet",
                          "category": "coding"})
        self.assertRegex(m["id"], "^[0-9a-f]{32}$")
        self.assertNotIn("_row", m)

    def test_nothing_older_than_the_yes_nothing_too_young_no_drafts_no_tests(self):
        self.code("old", ts=YES_AT - 5)
        self.code("young", ts=NOW - 30)
        self.code("a test", source="claude-code-test")
        self.code("a chip", source="extension")
        self.code("fine one")
        self.sync()
        self.assertEqual([m["text"] for m in self.svc.messages()], ["fine one"])

    def test_sensitive_private_and_excluded_never_leave(self):
        self.code("my card is 4111 1111 1111 1111", sensitive=True)
        self.code("/asha-mode please")
        self.code("from the other person", session="other")
        self.code("secret stuff")
        self.code("ordinary")
        (self.dir / "hook_state.json").write_text(json.dumps({"sessions": {"other": {"excluded": True}}}))
        self.sync(sensitive_fn=lambda t: "secret" in t)
        self.assertEqual([m["text"] for m in self.svc.messages()], ["ordinary"])

    def test_the_real_privacy_check_drops_a_card_number(self):
        self.code("pay with 4111 1111 1111 1111 now")
        self.code("sort a list")
        M.sync(self.sl(), refresh_fn=lambda d: None, ask_fn=lambda *a: "x")
        self.assertEqual([m["text"] for m in self.svc.messages()], ["sort a list"])

    def test_no_privacy_check_means_nothing_is_sent(self):
        self.code()
        with mock.patch.object(M, "_sensitive_checker", return_value=None):
            r = M.sync(self.sl(), refresh_fn=lambda d: None, ask_fn=lambda *a: "x")
        self.assertEqual(r["status"], "no_privacy")
        self.assertEqual(self.svc.posts, [])

    def test_a_sent_row_is_not_sent_twice_and_the_record_holds_no_text(self):
        self.code("once")
        self.sync()
        self.now += 3600
        self.set_switch(at=self.now * 1000 - 1000)
        self.sync()
        self.assertEqual(len(self.svc.messages()), 1)
        state = (self.dir / "message_share_state.json").read_text(encoding="utf-8")
        self.assertNotIn("once", state)
        self.assertEqual(json.loads(state)["sent"], 1)

    def test_batches_of_fifty(self):
        for n in range(120):
            self.code(f"message number {n}")
        self.sync()
        sizes = [len(b["messages"]) for p, b in self.svc.posts]
        self.assertEqual(sizes, [50, 50, 20])

    def test_a_403_clears_the_queue_and_waits_for_the_next_signed_answer(self):
        self.svc.codes = [403]
        self.code()
        self.queue([self.item()])
        self.assertEqual(self.sync()["status"], "refused")
        self.assertFalse((self.dir / "share_queue.jsonl").exists())
        self.now += 3600
        self.assertEqual(self.sync()["status"], "refused")          # same signed answer: no retry
        self.assertEqual(len(self.svc.posts), 1)
        self.svc.codes = [200]
        self.now += 3600
        self.set_switch(at=self.now * 1000 - 1000)                   # a new signed answer
        self.assertEqual(self.sync()["status"], "sent")

    def test_a_network_failure_keeps_everything_and_retries(self):
        self.svc.codes = [0]
        self.code("keep me")
        self.queue([self.item(text="keep me too")])
        self.assertEqual(self.sync()["status"], "failed")
        self.assertEqual(len(_lines(self.dir / "share_queue.jsonl")), 1)
        self.now += 3600
        self.set_switch(at=self.now * 1000 - 1000)
        self.svc.codes = [200]
        self.assertEqual(self.sync()["status"], "sent")
        self.assertEqual(sorted(m["text"] for m in self.svc.messages()[-2:]), ["keep me", "keep me too"])
        self.assertFalse((self.dir / "share_queue.jsonl").exists())

    def test_a_server_error_other_than_403_is_a_retry_not_a_refusal(self):
        self.svc.codes = [500]
        self.code()
        self.assertEqual(self.sync()["status"], "failed")
        self.assertNotIn("refused_at", json.loads((self.dir / "message_share_state.json").read_text()))

    def shadow(self, picks=None, fail=False):
        fake = mock.Mock()
        if fail:
            fake.picks.side_effect = RuntimeError("x")
        else:
            fake.picks.return_value = picks
        return mock.patch.dict(sys.modules, {"picker_shadow": fake})

    def test_others_filled_at_send_time_for_code_and_chat_and_task_never_sent(self):
        t = self.code("fix the sort")
        chat = self.item(1, "hello there")
        chat["_task"] = 777
        plain = self.item(2, "no task here")
        self.queue([chat, plain])
        picks = {t: {"10p": "sonnet", "17p": "opus"}, 777: {"7p": "haiku", "17p": "opus", "10p": "sonnet"}}
        with self.shadow(picks):
            self.assertEqual(self.sync()["status"], "sent")
        got = {m["text"]: m for m in self.svc.messages()}
        self.assertEqual(got["fix the sort"]["others"], "10p:sonnet,17p:opus")
        self.assertEqual(got["hello there"]["others"], "7p:haiku,10p:sonnet")   # at most two, order 7p, 10p, 17p
        self.assertIsNone(got["no task here"]["others"])
        for m in got.values():
            self.assertNotIn("_task", m)
            self.assertNotIn("_row", m)

    def test_others_is_none_when_the_module_fails_or_is_missing_or_gives_junk(self):
        self.code("fix the sort")
        with self.shadow(fail=True):
            self.assertEqual(self.sync()["status"], "sent")
        self.assertIsNone(self.svc.messages()[0]["others"])
        self.assertIsNone(M._others({1: {"10p": "gpt"}}, 1))
        self.assertIsNone(M._others({1: "x"}, 1))
        self.assertIsNone(M._others({}, "abc"))
        with mock.patch.dict(sys.modules, {"picker_shadow": None}):      # import fails
            self.assertEqual(M._shadow_picks(self.dir), {})

    def test_queued_chat_items_are_rechecked_and_removed(self):
        self.queue([self.item(1, "hello there"), self.item(2, "secret thing"), self.item(3, "old", at=YES_AT - 50)])
        self.sync(sensitive_fn=lambda t: "secret" in t)
        self.assertEqual([m["text"] for m in self.svc.messages()], ["hello there"])
        self.assertFalse((self.dir / "share_queue.jsonl").exists())

    def test_gated_between_rounds(self):
        self.code()
        self.sync()
        self.assertEqual(self.sync()["status"], "gated")

    def test_tick_calls_it_and_never_raises(self):
        self.code()
        s = self.sl()
        with mock.patch("learning_switch.refresh"), mock.patch.object(M, "maybe_ask"):
            self.assertIn("sync", s.tick())
        self.assertEqual(len(self.svc.messages()), 1)
        with mock.patch.object(M, "sync", side_effect=RuntimeError("x")):
            self.assertIn("sync", s.tick())


class ChatQueue(Base):
    def queue_args(self, **kw):
        a = dict(data_dir=self.dir, now=NOW, text="how do I sort", computed="sonnet", shown="haiku", used="opus",
                 effort="high", category="coding", surface="web")
        a.update(kw)
        return a

    def test_queued_only_when_active_and_cut_to_2000(self):
        with mock.patch.object(M, "_is_friend", return_value=PROOF):
            self.assertTrue(M.queue_chat(**self.queue_args(text="x" * 5000)))
            row = json.loads(_lines(self.dir / "share_queue.jsonl")[0])
            self.assertEqual((len(row["text"]), row["source"], row["pick"], row["shown"], row["used"]),
                             (2000, "web", "sonnet", "haiku", "opus"))
            self.say("no")
            self.assertFalse(M.queue_chat(**self.queue_args()))
            self.say("yes")
            self.set_switch("off")
            self.assertFalse(M.queue_chat(**self.queue_args()))
        self.assertEqual(len(_lines(self.dir / "share_queue.jsonl")), 1)

    def test_task_is_kept_in_the_queue_item_only_when_given(self):
        with mock.patch.object(M, "_is_friend", return_value=PROOF):
            self.assertTrue(M.queue_chat(**self.queue_args(task=41)))
            self.assertTrue(M.queue_chat(**self.queue_args(text="other text")))
        rows = [json.loads(x) for x in _lines(self.dir / "share_queue.jsonl")]
        self.assertEqual([r.get("_task") for r in rows], [41, None])

    def test_owner_pc_queues_nothing(self):
        with mock.patch.object(M, "_is_friend", return_value=None):
            self.assertFalse(M.queue_chat(**self.queue_args()))
        self.assertFalse((self.dir / "share_queue.jsonl").exists())

    def test_never_raises(self):
        with mock.patch.object(M, "active", side_effect=RuntimeError("x")):
            self.assertFalse(M.queue_chat(**self.queue_args()))

    def test_chat_capture_calls_it_after_the_task_is_recorded(self):
        calls = []
        cfg = {"judge": {"enabled": True, "inr_per_usd": 88, "window_days": 14, "week_total_inr": [500, 250]}}
        b = {"surface": "desktop", "chat": "c" * 64, "turn": "t" * 64, "prompt": "Explain bubble sort for a beginner",
             "reply": "It swaps neighbours.", "context": "", "model": "opus", "effort": "high", "attachments": [],
             "unread_attachments": False, "shown": "haiku"}
        with mock.patch.object(M, "queue_chat", side_effect=lambda *a, **k: calls.append(a)):
            chat_capture.handle(b, self.dir, cfg, now=NOW, learn=self.learn, pick_fn=lambda r, c, t: "sonnet")
            self.assertEqual(len(calls), 1)
            d, now, text, computed, shown, used, effort, cat, surface, picked_by = calls[0]
            self.assertEqual((text, computed, shown, used, effort, surface),
                             ("Explain bubble sort for a beginner", "sonnet", "haiku", "opus", "high", "desktop"))
            b2 = {**b, "turn": "u" * 64, "prompt": "my card 4111 1111 1111 1111 pay", "chat": "d" * 64}
            chat_capture.handle(b2, self.dir, cfg, now=NOW, learn=self.learn, pick_fn=lambda r, c, t: "sonnet")
            self.assertEqual(len(calls), 1)                       # sensitive: returns before, nothing queued
        with mock.patch.object(M, "queue_chat", side_effect=RuntimeError("x")):
            out = chat_capture.handle({**b, "turn": "v" * 64, "chat": "e" * 64}, self.dir, cfg, now=NOW,
                                      learn=self.learn, pick_fn=lambda r, c, t: "sonnet")
        self.assertTrue(out["ok"])


class Forget(Base):
    def test_forget_stores_no_clears_the_queue_and_asks_the_service_to_delete(self):
        self.queue([self.item()])
        self.assertEqual(M.forget(self.sl()), "deleted")
        self.assertEqual(self.svc.posts[0][0], "/v1/messages/forget")
        self.assertEqual(self.svc.posts[0][1], {"proof": PROOF})
        self.assertEqual(M.consent(self.dir)["answer"], "no")
        self.assertFalse(M.active(self.dir, NOW))
        self.assertFalse((self.dir / "share_queue.jsonl").exists())

    def test_forget_stops_sharing_even_when_the_service_is_down(self):
        self.svc.codes = [0]
        self.assertEqual(M.forget(self.sl()), "not_reached")
        self.assertFalse(M.active(self.dir, NOW))

    def test_the_window_stop_and_start(self):
        out = []
        sl = self.sl()
        M.main([], input_fn=lambda p: "stop", out=out.append, sl=sl)
        self.assertTrue(any("deleted" in o for o in out))
        self.assertFalse(M.active(self.dir, NOW))
        self.assertEqual(M.consent(self.dir)["answer"], "no")
        out.clear()
        M.main([], input_fn=lambda p: "maybe", out=out.append, sl=sl)                 # anything else changes nothing
        self.assertEqual(M.consent(self.dir)["answer"], "no")
        self.assertTrue(any("stopped" in o for o in out))
        M.main([], input_fn=lambda p: "start", out=out.append, sl=sl)
        self.assertIsNone(M.consent(self.dir))
        self.assertFalse(M.active(self.dir, NOW), "starting again shows the window first, it does not send")

    def test_the_window_text_while_not_told_and_while_off(self):
        (self.dir / "message_share.json").unlink()
        out = []
        M.main([], input_fn=lambda p: "", out=out.append, sl=self.sl())
        said = " ".join(out)
        self.assertIn("You will see a notice first", said)
        self.assertIn("Type stop", said)
        self.assertNotIn("Type yes", said)
        self.assertIsNone(M.consent(self.dir))
        self.set_switch("off")
        out.clear()
        M.main([], input_fn=lambda p: "", out=out.append, sl=self.sl())
        self.assertTrue(any("Nobody is reading" in o for o in out))


def _lines(p):
    return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


if __name__ == "__main__":
    unittest.main()

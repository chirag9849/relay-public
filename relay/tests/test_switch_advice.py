"""In a long chat where Relay's pick is another model, the server says whether to switch, with the chat's
re-read counted (28 Nov 2026)."""
import unittest

import choices

OPTIONS = {m: {"conf": c, "effort": e} for m, c, e in
           (("haiku", 0.5, "low"), ("sonnet", 0.9, "medium"), ("opus", 0.97, "high"))}


def grid(rec, tokens, current, options=OPTIONS):
    req = {"text": "fix it", "chat_tokens": tokens, "current": current, "attachments": 0}
    return choices.build_grid(options, rec, "code", req, {}, 88.0, ratings={}), req


def advise(rec, tokens, current, options=OPTIONS):
    cells, req = grid(rec, tokens, current, options)
    return choices.switch_advice(cells, req, {}, 88.0)


class SwitchAdviceTests(unittest.TestCase):
    def test_nothing_in_a_short_chat_or_without_a_change_of_model(self):
        self.assertIsNone(advise("sonnet", 5_000, "opus"))
        self.assertIsNone(advise("sonnet", 150_000, "sonnet"))
        self.assertIsNone(advise("sonnet", 150_000, None))
        self.assertIsNone(choices.switch_advice([], {"chat_tokens": 150_000, "current": "opus"}, {}, 88.0))

    def test_cheaper_model_that_wins_the_re_read_back_says_yes(self):
        cells, req = grid("sonnet", 150_000, "opus")
        a = choices.switch_advice(cells, req, {}, 88.0)
        self.assertEqual((a["from"], a["to"]), ("opus", "sonnet"))
        rec = next(c for c in cells if c["rec"])
        stay = min(c["cost_inr"] for c in cells if c["model"] == "opus" and c["conf"] >= choices.CONF_OK)
        if rec["cost_inr"] <= stay or (a["payback"] is not None and a["payback"] <= 5):
            self.assertEqual(a["verdict"], "yes")
        else:
            self.assertEqual(a["verdict"], "stay")

    def test_stronger_model_whose_re_read_costs_extra_says_only_if_wanted(self):
        weak = {**OPTIONS, "sonnet": {"conf": 0.6, "effort": "medium"}}
        a = advise("opus", 150_000, "sonnet", weak)
        self.assertEqual(a["to"], "opus")
        self.assertEqual(a["verdict"], "stronger")

    def test_the_verdict_never_says_yes_when_staying_is_cheaper_and_it_never_pays_back(self):
        for current in ("haiku", "sonnet", "opus"):
            for rec in ("haiku", "sonnet", "opus"):
                cells, req = grid(rec, 150_000, current)
                a = choices.switch_advice(cells, req, {}, 88.0)
                if not a or a["verdict"] != "yes":
                    continue
                to = next(c for c in cells if c["rec"])
                sure = [c["cost_inr"] for c in cells if c["model"] == current and c["conf"] >= choices.CONF_OK]
                self.assertTrue((sure and to["cost_inr"] <= min(sure))
                                or (a["payback"] is not None and a["payback"] <= 5), (current, rec, a))

    def test_a_floored_pick_is_not_swapped_back_below_the_floor(self):
        # a long Code follow-up is never Haiku (router_v5 floor): the grid must keep the router's Sonnet although
        # the router's own confidence on it is low and Haiku looks surer
        low = {**OPTIONS, "haiku": {"conf": 0.92, "effort": "low"}, "sonnet": {"conf": 0.16, "effort": "medium"}}
        req = {"text": "does it work now?", "chat_tokens": 150_000, "current": "sonnet", "attachments": 0}
        cells = choices.build_grid(low, "sonnet", "code", req, {}, 88.0, ratings={}, keep_rec=True)
        self.assertEqual(next(c for c in cells if c["rec"])["model"], "sonnet")
        self.assertIsNone(choices.switch_advice(cells, req, {}, 88.0))
        req["current"] = "haiku"
        cells = choices.build_grid(low, "sonnet", "code", req, {}, 88.0, ratings={}, keep_rec=True)
        self.assertEqual(choices.switch_advice(cells, req, {}, 88.0)["to"], "sonnet")


if __name__ == "__main__":
    unittest.main()

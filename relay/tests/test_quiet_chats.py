"""Owner, 13 Dec 2026: "can you give an option for these things to have the choice to not show this again for this chat
... I'm getting spammed by it a lot". The messages that say a chat is long or ask about switching are shown in two
places that draw them, the claude.ai extension chip and the desktop chip. Both now offer "Don't show this again for
this chat". The extension's behaviour is in ext/test/scenarios.js (long_chat_quiet*, should_switch_quiet, run by
ext/test/run_dom_tests.py); the desktop chip's is test_deskhelper.py (Windows only). Here: the pieces both rely on,
read as text, plus the one fact that no message in the Claude Code terminal or mod needed it."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
LABEL = "Don't show this again for this chat"


class Extension(unittest.TestCase):
    def setUp(self):
        self.js = (HERE / "ext" / "content.js").read_text(encoding="utf-8")

    def test_the_two_messages_carry_the_choice_and_it_is_kept_as_a_hash(self):
        self.assertEqual(self.js.count("btn(\"%s\", hideForChat)" % LABEL), 2)
        self.assertIn("state.long && !state.busy && !state.quiet", self.js)
        self.assertIn("state.quiet ? '' : L.switchLine(", self.js)
        self.assertIn("store.set('relayQuiet', all)", self.js)
        self.assertIn("all[state.quietKey] = true", self.js)
        self.assertIn("var key = await sha256(id)", self.js)       # never the chat id itself

    def test_a_new_page_resets_it_and_the_scenarios_exist(self):
        self.assertIn("state.quiet = false; state.quietKey = null; state.convo = null", self.js)
        sc = (HERE / "ext" / "test" / "scenarios.js").read_text(encoding="utf-8")
        run = (HERE / "ext" / "test" / "run_dom_tests.py").read_text(encoding="utf-8")
        for name in ("long_chat_quiet", "long_chat_quiet_remembered", "long_chat_other_still_shows", "should_switch_quiet"):
            self.assertIn("S.%s = " % name, sc)
            self.assertIn('"%s"' % name, run)


class DeskHelper(unittest.TestCase):
    def setUp(self):
        self.ps = (HERE / "deskhelper" / "DeskHelper.ps1").read_text(encoding="utf-8")

    def test_the_warning_and_the_switch_line_carry_the_choice_and_only_a_hash_is_written(self):
        self.assertIn("name = 'Hide'; tag = 'quiet'", self.ps)
        self.assertIn("-not $quietChat", self.ps)
        self.assertEqual(self.ps.count("$quietBtn"), 3)       # defined once, used on the warning and on the switch line
        self.assertIn("[System.Security.Cryptography.SHA256]::Create()", self.ps)
        self.assertIn("elseif ($tag -eq 'quiet')", self.ps)
        self.assertIn("deskhelper_quiet.json", self.ps)
        self.assertIn("Select-Object -Last 500", self.ps)

    def test_a_windows_test_exists(self):
        t = (HERE / "deskhelper" / "test_deskhelper.py").read_text(encoding="utf-8")
        self.assertIn("test_long_chat_warning_can_be_hidden_for_this_chat", t)


class NothingElseAsksToStartANewChat(unittest.TestCase):
    """The Claude Code terminal line, the status line and the router mod never say 'start a new chat': the mod only
    restarts a chat by itself after a long break (cold.ts) and says so in one status line, and since 4 Dec 2026 it asks
    nothing in the chat. If one of them ever does, give it the same choice and update this test."""

    def test_no_new_chat_advice_outside_the_two_chips(self):
        pat = re.compile(r"fresh chat|new chat|start (?:a )?new|is long", re.I)
        for rel in ("terminal.py", "hooks/route_hook.py", "hooks/statusline.py", "mod/relay-router/hooks/register.ts",
                    "mod/relay-router/hooks/cache.ts", "mod/relay-router/hooks/cold.ts"):
            text = (HERE / rel).read_text(encoding="utf-8")
            lines = [l for l in text.splitlines() if pat.search(l) and not l.lstrip().startswith(("//", "#", "*", '"""'))]
            # comments and docstrings are free; a string shown to him is not
            shown = [l for l in lines if re.search(r"""['"`][^'"`]*(?:fresh chat|new chat|start (?:a )?new|is long)""", l, re.I)]
            self.assertEqual([l for l in shown if "for all new chats" not in l and "for this chat" not in l and "A new chat" not in l], [], rel)


if __name__ == "__main__":
    unittest.main()

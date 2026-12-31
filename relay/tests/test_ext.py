"""Brave extension: manifest, pinned id, zip contents and the pure helpers (no browser, no network).

The DOM scenarios run separately: python ext/test/run_dom_tests.py
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

RELAY = Path(__file__).resolve().parent.parent
EXT = RELAY / "ext"


def _load_build_zip():
    spec = importlib.util.spec_from_file_location("relay_ext_build_zip", EXT / "build_zip.py")
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True   # no ext/__pycache__: Chromium will not reload
    try:                                                             # an unpacked extension with one (4 Dec 2026)
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))

    def test_scope_is_claude_ai_and_local_server_only(self):
        m = self.manifest
        self.assertEqual(m["manifest_version"], 3)
        # 4 Dec 2026: alarms, scripting and claude.ai let it reload itself after an update and put the new chip into
        # claude.ai tabs that are already open. claude.ai was already reachable through the content script.
        self.assertEqual(m["host_permissions"], ["http://127.0.0.1:8765/*", "https://claude.ai/*", "https://chatgpt.com/*"])
        self.assertEqual([c["matches"] for c in m["content_scripts"]], [["https://claude.ai/*"], ["https://chatgpt.com/*"]])
        # 14 Dec 2026: sidePanel for the Relay Free Chat page (free models only); it adds no site access.
        self.assertEqual(m["permissions"], ["storage", "alarms", "scripting", "sidePanel"])
        self.assertEqual(m["side_panel"], {"default_path": "freechat.html"})

    def test_pinned_key_gives_the_configured_id(self):
        bz = _load_build_zip()
        cfg = json.loads((RELAY / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(bz.ext_id_from_key(self.manifest["key"]), cfg["extension"]["ext_id"])

    def test_every_listed_file_exists(self):
        files = [self.manifest["background"]["service_worker"], self.manifest["side_panel"]["default_path"],
                 "freechat.js", "freechat.css"]
        for cs in self.manifest["content_scripts"]:
            files += cs["js"] + cs["css"]
        for name in files:
            self.assertTrue((EXT / name).is_file(), name)

    def test_no_key_listeners_and_no_send(self):
        """Hard rule: nothing in the content script can touch Enter or press send."""
        import re
        src = (EXT / "content.js").read_text(encoding="utf-8")
        src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        src = re.sub(r"^\s*//.*$", "", src, flags=re.M)
        # J22: exactly one key listener, onMemoryKey on the window (Alt+M and the keys typed in the Relay Memory
        # panel); preventDefault only inside it, and it never reads or touches the message box.
        key_fn = re.search(r"\n  function onMemoryKey\(e\) \{\n.*?\n  \}\n", src, flags=re.S)
        self.assertIsNotNone(key_fn, "the one key listener")
        hook = "on(window, 'keydown', onMemoryKey, true)"
        self.assertEqual(src.count(hook), 1)
        for bad in ("composerEl", "readDraft", "SEL.composer", "setComposerText", "SEL.send"):
            self.assertNotIn(bad, key_fn.group(0), bad)
        rest = src.replace(key_fn.group(0), "\n").replace(hook, "")
        for bad in ("'keydown'", '"keydown"', "'keyup'", '"keyup"', "'keypress'", '"keypress"', "preventDefault", ".submit("):
            self.assertNotIn(bad, rest.replace("new KeyboardEvent('keydown'", ""), bad)
        self.assertNotIn("SEL.send)." + "click", src)
        self.assertNotIn("sk-ant", src)

    def test_no_dashes_or_control_characters_in_shipped_text(self):
        for name in ("manifest.json", "background.js", "content.js", "stopguard.js", "humanize.js", "humanize_prompt.txt", "chip.css", "logic.js", "README.md", "build_zip.py",
                     "freechat.html", "freechat.js", "freechat.css"):
            text = (EXT / name).read_text(encoding="utf-8")
            self.assertNotIn("—", text, name)
            self.assertNotIn("–", text, name)
            bad = [c for c in text if ord(c) < 32 and c not in "\n\r\t"]
            self.assertEqual(bad, [], name)


class ZipTests(unittest.TestCase):
    def test_zip_has_exactly_the_runtime_files_and_is_repeatable(self):
        bz = _load_build_zip()
        tmp = Path(tempfile.mkdtemp(prefix="relay-ext-zip-"))
        try:
            a = bz.build(tmp / "a" / "relay-brave.zip")
            b = bz.build(tmp / "b" / "relay-brave.zip")
            with zipfile.ZipFile(a) as zf:
                self.assertIsNone(zf.testzip())
                self.assertEqual(sorted(zf.namelist()), sorted(bz.FILES))
                for name in bz.FILES:
                    self.assertEqual(zf.read(name), (EXT / name).read_bytes(), name)
            self.assertEqual(a.read_bytes(), b.read_bytes())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class LogicTests(unittest.TestCase):
    """logic.js through node (a pure module)."""

    def run_node(self, expr: str):
        js = f"const L=require({json.dumps(str(EXT / 'logic.js'))});console.log(JSON.stringify({expr}))"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_parse_label(self):
        self.assertEqual(self.run_node("L.parseLabel('Model: Opus 5.5 High')"),
                         {"model": "opus", "effort": "high", "name": "Opus 5.5 High"})
        self.assertEqual(self.run_node("L.parseLabel('Model: Opus 5.6 High')"),
                         {"model": "opus", "effort": "high", "name": "Opus 5.6 High"})
        for row in ("Sonnet 5.5 Most efficient", "Sonnet 5.6 Most efficient"):
            self.assertTrue(self.run_node(f"L.modelRegex('sonnet').test('{row}')"), row)
        self.assertEqual(self.run_node("L.parseLabel('Model: Haiku 5.5')")["effort"], None)
        self.assertEqual(self.run_node("L.parseLabel('Model: Sonnet 5.5 Extra high')")["effort"], "xhigh")
        self.assertEqual(self.run_node("L.parseLabel('Model: Sonnet 5.5 Extra')")["effort"], "xhigh")
        self.assertEqual(self.run_node("L.parseLabel('Model: Opus 5.5 xhigh')")["effort"], "xhigh")
        self.assertIsNone(self.run_node("L.parseLabel('Model: Opus 5.5 Extra usage')")["effort"])

    def test_extra_effort_word_and_menu_item(self):
        self.assertEqual(self.run_node("L.LEVEL_WORDS.xhigh"), "extra")
        rx = "L.effortRegex('xhigh').test(%s)"
        for name in ("Extra", "Extra high", "extra-high", "xhigh", "X-High", "Extra Deeper reasoning"):
            self.assertTrue(self.run_node(rx % json.dumps(name)), name)
        for name in ("Extra usage", "Extra  Usage", "Extra credits", "Extras", "Effort Extra", "High", "Max"):
            self.assertFalse(self.run_node(rx % json.dumps(name)), name)
        self.assertFalse(self.run_node("L.effortRegex('high').test('Extra high')"))
        for word in ("xhigh", "extra", "Extra", "extra high", "Extra high"):
            plan = ("L.normalizePlan({rec:'haiku',options:{haiku:{effort:%s}},grid:[{model:'haiku',effort:%s,rec:true}]},'opus')"
                    % ((json.dumps(word),) * 2))
            self.assertEqual(self.run_node(plan + ".grid[0].effort"), "xhigh", word)
            self.assertEqual(self.run_node(plan + ".options.haiku.effort"), "xhigh", word)
        self.assertEqual(self.run_node("L.bestLine(L.normalizePlan({grid:[{model:'opus',effort:'xhigh',rec:true}]},'haiku'))"),
                         "Best pick: Opus, extra")

    def test_extra_high_is_never_written_for_a_person(self):
        for name in ("content.js", "chip.css", "manifest.json", "README.md", "policy.json", "engine.js"):
            self.assertNotRegex((EXT / name).read_text(encoding="utf-8").lower(), r"extra[\s-]+high", name)
        self.assertNotIn("'extra high'", (EXT / "logic.js").read_text(encoding="utf-8").lower())

    def test_the_box_check_stays_in_the_dom_run(self):
        spec = importlib.util.spec_from_file_location("relay_ext_dom_runner", EXT / "test" / "run_dom_tests.py")
        run = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run)
        for width in ("320", "375", "520", "521", "700", "1280"):
            for font in ("1", "1.3", "1.6"):
                self.assertIn(f"text_fits {width} x{font}", run.SCENARIOS)
        self.assertIn("server_effort_words", run.SCENARIOS)
        self.assertIsNone(self.run_node("L.parseLabel('something else')")["model"])
        self.assertIsNone(self.run_node("L.parseLabel(null)")["model"])

    def test_new_chat_paths(self):
        for p, want in (("/new", True), ("/", True), ("/project/abc", True), ("/projects/abc", True),
                        ("/chat/0a1b2c3d-1111-2222-3333-444455556666", False), ("/settings", False)):
            self.assertEqual(self.run_node(f"L.isFirstPath({json.dumps(p)})"), want, p)

    def test_auto_only_for_new_chat_and_85_percent(self):
        plan = "{rec:'sonnet',options:{sonnet:{conf:%s}}}"
        self.assertTrue(self.run_node(f"L.shouldAuto({plan % 0.85},'opus',true,false)"))
        self.assertFalse(self.run_node(f"L.shouldAuto({plan % 0.84},'opus',true,false)"))
        self.assertFalse(self.run_node(f"L.shouldAuto({plan % 0.99},'opus',false,false)"))
        self.assertFalse(self.run_node(f"L.shouldAuto({plan % 0.99},'opus',true,true)"))
        self.assertFalse(self.run_node(f"L.shouldAuto({plan % 0.99},'sonnet',true,false)"))

    def test_long_chat_estimate_and_garbage_plans(self):
        self.assertEqual(self.run_node("L.estimateTokens({chat_messages:[{content:[{text:'x'.repeat(400)}]}]})"), 100)
        self.assertEqual(self.run_node("L.estimateTokens(null)"), 0)
        self.assertFalse(self.run_node("L.normalizePlan('junk').ok"))
        self.assertIsNone(self.run_node("L.normalizePlan({rec:'gpt'}).rec"))

    def test_option_labels_and_usage_index(self):
        plan = ("{rec:'sonnet',options:{haiku:{effort:'low',idx:9,cost_text:'about Rs 0.05'},sonnet:{effort:'medium',idx:38,conf:0.91},"
                "opus:{idx:100,cost_inr:2.1}}}")
        n = f"L.normalizePlan({plan},'opus')"
        self.assertEqual(self.run_node(f"L.optionLabel({n},'haiku')"), "Haiku low 9")
        self.assertEqual(self.run_node(f"L.optionLabel({n},'sonnet')"), "Sonnet medium 38")
        self.assertEqual(self.run_node(f"L.optionLabel({n},'opus')"), "Opus 100")
        self.assertEqual(self.run_node(f"L.pickText({n})"), "Relay: Sonnet, medium effort, 91% sure, uses about 38% of an Opus reply")
        self.assertEqual(self.run_node("L.optionLabel(L.normalizePlan({rec:'sonnet',options:{sonnet:{conf:0.5,effort:'high'}}}),'sonnet')"), "Sonnet high")

    def test_rupee_prices_are_never_shown_per_model(self):
        plan = "{rec:'sonnet',options:{sonnet:{effort:'medium',conf:0.9,cost_text:'about Rs 0.40',cost_inr:0.4}}}"
        n = f"L.normalizePlan({plan},'opus')"
        self.assertNotIn("Rs", self.run_node(f"L.pickText({n})"))
        self.assertNotIn("Rs", self.run_node(f"L.optionLabel({n},'sonnet')"))
        cell = "{model:'sonnet',effort:'medium',conf:0.9,idx:38,cost_text:'about Rs 0.40',cost_inr:0.4}"
        self.assertEqual(self.run_node(f"L.cellLabel({cell})"), "Sonnet, medium, 90%, uses about 38% of an Opus reply")

    def test_heat_levels_fade_with_distance_from_the_pick(self):
        # Table as shown: columns haiku, sonnet, opus; rows low, medium, high, xhigh. Confidence and index do not count.
        cells = [f"{{model:'{m}',effort:'{e}',conf:0.5,idx:900{',rec:true' if (m, e) == ('sonnet', 'medium') else ''}}}"
                 for m in ("haiku", "sonnet", "opus") for e in ("low", "medium", "high", "xhigh")]
        h = self.run_node(f"L.heatLevels([{','.join(cells)}])")
        self.assertEqual(h["sonnet|medium"], 1)
        for near in ("sonnet|low", "sonnet|high", "haiku|medium", "opus|medium"):
            self.assertEqual(h[near], 0.75, near)
        for two in ("haiku|low", "opus|high", "sonnet|xhigh"):
            self.assertEqual(h[two], 0.5, two)
        self.assertEqual(h["opus|xhigh"], 0.25)
        far = self.run_node("L.heatLevels([{model:'haiku',effort:'low',rec:true},{model:'sonnet',effort:'medium'},"
                            "{model:'opus',effort:'high'},{model:'fable',effort:'xhigh'},{model:'fable',effort:'max'}])")
        self.assertEqual(far["fable|max"], 0)                               # capped at four steps
        self.assertEqual(set(self.run_node("Object.values(L.heatLevels([{model:'haiku',effort:'low'},{model:'opus',effort:'max'}]))")), {0})
        self.assertEqual([self.run_node(f"L.heatColor({t})") for t in (1, 0.75, 0.5, 0.25, 0)],
                         ["#1a63ee", "rgb(24, 84, 200)", "rgb(19, 63, 150)", "rgb(15, 43, 100)", "rgb(11, 25, 55)"])
        self.assertEqual(self.run_node("L.heatLevels([])"), {})

    def test_index_phrases(self):
        self.assertEqual(self.run_node("L.idxPhrase(38)"), "uses about 38% of an Opus reply")
        self.assertEqual(self.run_node("L.idxPhrase(100)"), "about the same as an Opus reply")
        self.assertEqual(self.run_node("L.idxPhrase(250)"), "uses about 250% of an Opus reply (more)")
        self.assertEqual(self.run_node("L.idxPhrase(null)"), "")

    def test_router_detail_has_no_month_figure_or_limit(self):
        haiku = ("L.routerLine(L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'haiku',called_api:true,inr:0.0152,"
                 "tokens_in_est:6286,tokens_out_est:40,month_inr:4.2,cap_inr:300}}).routerCost)")
        self.assertEqual(self.run_node(haiku), "Chosen by: Haiku 5.5, about 6286 tokens read (mostly stored already) and 40 written, Rs 0.015 for this call")
        rules = "L.routerLine(L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'rules',called_api:false,month_inr:4.2,cap_inr:300}}).routerCost)"
        self.assertEqual(self.run_node(rules), "Chosen by: simple rules, no cost")
        kept = ("L.routerLine(L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'haiku',called_api:true,cached:true,inr:0.0152,"
                "tokens_in_est:10,tokens_out_est:5}}).routerCost)")
        self.assertEqual(self.run_node(kept), "Chosen by: Haiku 5.5, about 10 tokens read (mostly stored already) and 5 written, "
                                              "answer kept from a minute ago, Rs 0 this time (it cost Rs 0.015)")
        plan = ("L.routerLine(L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'haiku',called_api:true,plan:true,"
                "tokens_in_est:10,tokens_out_est:5}}).routerCost)")
        self.assertEqual(self.run_node(plan), "Chosen by: Haiku 5.5, about 10 tokens read (mostly stored already) and 5 written, counts toward your Claude plan")
        self.assertEqual(self.run_node("L.routerLine(null)"), "")
        self.assertEqual(self.run_node("L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'v5_lr'}}).routerCost.name"), "Relay offline")

    def test_short_cost_line_base_and_ignored_score(self):
        plan = ("L.normalizePlan({rec:'sonnet',options:{sonnet:{}},score:{n:50,avg:46,saving_pct:54},base:{model:'opus',effort:'xhigh'},"
                "router_cost:{router:'haiku',short:'Relay cost: Rs 0.015 this message (Rs 61.4 total)'}})")
        self.assertEqual(self.run_node(plan + ".routerCost.short"), "Relay cost: Rs 0.015 this message (Rs 61.4 total)")
        self.assertEqual(self.run_node(plan + ".base"), "xhigh")
        self.assertTrue(self.run_node(f"!('score' in {plan}) && !('scoreLine' in L)"))
        bare = "L.normalizePlan({rec:'sonnet',options:{sonnet:{}},router_cost:{router:'rules'},base:{effort:'huge'}})"
        self.assertIsNone(self.run_node(bare + ".routerCost.short"))
        self.assertIsNone(self.run_node(bare + ".base"))
        self.assertEqual(self.run_node("L.indexLine('xhigh')"), "100 = Opus at extra effort, your usual. Lower costs less.")
        self.assertEqual(self.run_node("L.indexLine(null)"), "100 = Opus at your usual effort. Lower costs less.")

    def test_removed_words_are_not_in_the_chip_source(self):
        for name in ("content.js", "logic.js", "chip.css"):
            text = (EXT / name).read_text(encoding="utf-8").lower()
            for bad in ("used this month", "saving about", "rs 300", "relay: on the best pick"):
                self.assertNotIn(bad, text, name)

    def test_memory_rows_check_every_field(self):
        ans = ("{ok:true,clear_match:false,results:[{id:'a1',title:'<img src=x onerror=alert(1)>',label:'Claude.ai',"
               "when:'2026-12-04T10:00:00Z',snippet:'made up okapi text',marks:[[10,15]],url:'https://claude.ai/chat/a1',"
               "page_url:'http://127.0.0.1:8740/?chat=a1',resume_cmd:''},"
               "{id:5,title:7,url:'javascript:alert(1)',page_url:'https://evil.example/'},"
               "{id:'c3',title:'Code run',label:'Claude Code',when:'yesterday',snippet:3,marks:'x',url:'',"
               "page_url:'http://127.0.0.1:8741/?chat=c3',resume_cmd:'claude --resume c3'},null,'junk']}")
        rows = self.run_node(f"L.memoryRows({ans})")
        self.assertEqual(len(rows), 2)                     # the row with nowhere safe to go is left out
        self.assertEqual(rows[0]["title"], "<img src=x onerror=alert(1)>")   # text, drawn with textContent
        self.assertEqual(rows[0]["date"], "4 Dec 2026")
        self.assertEqual(rows[1]["snippet"], "")
        self.assertEqual(rows[1]["marks"], [])
        self.assertEqual(rows[1]["date"], "yesterday")
        self.assertEqual(self.run_node("L.memoryRows(null)"), [])
        self.assertEqual(self.run_node("L.memoryRows({results:'x'})"), [])

    def test_mark_parts_are_safe(self):
        self.assertEqual(self.run_node("L.markParts('find the okapi and the zebra',[[9,14],[23,28]])"),
                         [{"text": "find the ", "bold": False}, {"text": "okapi", "bold": True},
                          {"text": " and the ", "bold": False}, {"text": "zebra", "bold": True}])
        self.assertEqual(self.run_node("L.markParts('abcdef',[[1,4],[2,5]])"),
                         [{"text": "a", "bold": False}, {"text": "bcde", "bold": True}, {"text": "f", "bold": False}])
        self.assertEqual(self.run_node("L.markParts('abcdef',[[4,1],[3,99],[-5,1],['1',2],null])"),
                         [{"text": "a", "bold": True}, {"text": "bc", "bold": False}, {"text": "def", "bold": True}])
        self.assertEqual(self.run_node("L.markParts('no marks here',[])"), [{"text": "no marks here", "bold": False}])
        self.assertEqual(self.run_node("L.markParts(null,[[0,3]])"), [])

    def test_memory_open(self):
        self.assertEqual(self.run_node("L.memoryOpen({url:'https://claude.ai/chat/a1',page_url:'http://127.0.0.1:8740/?chat=a1'},false)"),
                         {"href": "https://claude.ai/chat/a1", "newTab": False})
        self.assertEqual(self.run_node("L.memoryOpen({url:'https://claude.ai/chat/a1'},true)"),
                         {"href": "https://claude.ai/chat/a1", "newTab": True})
        self.assertEqual(self.run_node("L.memoryOpen({url:'',page_url:'http://127.0.0.1:8740/?chat=c3'},false)"),
                         {"href": "http://127.0.0.1:8740/?chat=c3", "newTab": True})
        self.assertIsNone(self.run_node("L.memoryOpen({url:'https://evil.example/',page_url:'javascript:x'},false)"))
        self.assertIsNone(self.run_node("L.memoryOpen(null,false)"))

    def test_paused_plan_has_no_rec(self):
        r = self.run_node("L.normalizePlan({paused:true,rec:'sonnet',ask:false,options:{}})")
        self.assertTrue(r["paused"])
        self.assertIsNone(r["rec"])

    def test_secrets_are_noticed_and_contact_details_are_not(self):
        yes = ("password: hunter22", "Your PIN is 4821", "key sk-ant-api03-" + "a1B2" * 10, "AQ." + "Ab8R" * 12,
               "https://bob:pw12@" + "host.example/x", "4111 1111 1111 1111")
        no = ("the password is required", "token = getToken()", "write to me@example.com or 98765 43210", "4111 1111 1111 1112",
              "order 1234567890123456789")
        for text in yes:
            self.assertTrue(self.run_node(f"L.hasSecret({json.dumps(text)})"), text)
        for text in no:
            self.assertFalse(self.run_node(f"L.hasSecret({json.dumps(text)})"), text)
        # took 13 seconds before 28 Dec 2026 and froze the page
        self.assertLess(self.run_node("(function(){var t=Date.now();L.hasSecret('a'.repeat(100000));return Date.now()-t})()"), 2000)

if __name__ == "__main__":
    unittest.main()

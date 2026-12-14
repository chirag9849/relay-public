"""Test package setup: every test run gets its own empty data folder, so no test can read or
write the owner's real learning, memory or hook state (relay/data)."""
import atexit
import os
import shutil
import tempfile

_DATA = tempfile.mkdtemp(prefix="relay-test-data-")
os.environ["RELAY_DATA_DIR"] = _DATA
os.environ["RELAY_APP_SESSIONS"] = os.path.join(_DATA, "no-app-sessions")   # never the desktop app's real chat list
# No test may hold a real key: a failed assertion prints the value it got (29 Nov: a Gemini key was printed).
for _name in [n for n in os.environ if n.upper().endswith("_API_KEY")]:
    del os.environ[_name]
os.environ.pop("RELAY_OFFLOAD_PROXY_KEYS", None)   # a cloud chat's proxy switch never makes a test keyed
os.environ["RELAY_NO_KEYCHAIN"] = "1"           # no test reads a real macOS Keychain
os.environ["RELAY_NO_USER_ENV"] = "1"           # no test reads a real key from the Windows user environment
os.environ["CHATSEARCH_HOME"] = os.path.join(_DATA, "no-chatsearch")   # absent folder: nothing reaches the real Chat Search inbox
os.environ["RELAY_NO_POPUP"] = "1"              # ext_version.popup never shows a real message box
os.environ.setdefault("RELAY_NO_LEARNING", "1")
os.environ.setdefault("RELAY_NO_SHARED", "1")        # learning_switch.refresh never reaches the real service
os.environ.setdefault("RELAY_NO_SAVINGS_RUN", "1")   # sync_savings never replays the real transcripts
os.environ["RELAY_PICKER_CONFIG"] = "off"      # picker.setting(): the owner's config.json never fixes a picker in a test
atexit.register(shutil.rmtree, _DATA, True)

# GitHub's shared machines (CI set) are slower and noisier than a PC: a speed limit is widened there, never dropped
CI_SLOW = 3.0 if os.environ.get("CI") else 1.0


# ---- tests that need the owner's git-ignored relay/eval folder (his weights and real-prompt shots): they skip, never error
import unittest as _unittest
from pathlib import Path as _Path

_RELAY = _Path(__file__).resolve().parent.parent
EVAL_REASON = "needs relay/eval (owner's data, not in the repo)"
HAS_EVAL = ((_RELAY / "eval" / "router_v5_weights.json").exists() or (_RELAY / "router_v5_weights.json").exists())
needs_eval = _unittest.skipUnless(HAS_EVAL, EVAL_REASON)
needs_eval_files = _unittest.skipUnless((_RELAY / "eval" / "build_smart_prompt.py").exists(), EVAL_REASON)

"""Plan size for the free model offload: how much of the small work goes to the free models.

The aim (3 Dec 2026): when the Claude plan gets smaller (Max 5x, Pro), more of the small work can be directed to the
free models, to save as much as possible. On a smaller plan every Claude token counts for more, so the offload note
(offload.hint) is offered for a little more work, one step per plan.

The setting is `offload.plan` in config.json: "max20" (the default: exactly the behaviour before this setting
existed, this module then changes nothing), "max5" or "pro". TABLE below is the whole rule.

What a smaller plan never changes (the existing safety rules, all still in offload.py and offload_gate.py):
  - the privacy gate reads the whole task first, and sensitive text never goes to a free model;
  - risky work and level 3 work (how good it is decides) are never offered by this module;
  - offload stays off until it is switched on and a provider has a key;
  - only free models are used.
A smaller plan only adds the note for more kinds of message. It never removes a check and never narrows today's note.

The wider note needs a level reading (level.read) that the handoff hook already made for the message. Without one a
smaller plan behaves exactly as "max20". The hook has a reading only in an Opus chat whose Haiku read succeeded; it
has none in a Sonnet or Haiku chat, for a named model, a sensitive message, with no key, with the budget used up, on a
timeout, or with helpers.handoff off. The free local checks (local_risk) catch little on their own (0 of 7 plainly
risky messages in the check of 4 Dec 2026), so they are only a second check on top of a reading, never a stand-in.

The author's PC only (owners_copy). A friend copy and the public edition ignore the setting, whatever their config says
(current()), and build_pack.py leaves the key out of every pack's config.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLANS = ("max20", "max5", "pro")
DEFAULT = "max20"
OWNER_BUILD = False     # the public copy is published with this off (.publicreplace): the setting is then never read

# The one table. Each plan keeps what the plan above it has and adds one step.
#   kinds      task kinds (offload.task_kind) that get the offload note besides today's word list (offload._OFFLOADABLE_RE)
#   max_level  the highest level (level.py: 1 gets it done, 2 no mistake that matters, 3 how good it is decides) a
#              message of those kinds may have, by the hook's reading of it. No reading: nothing is added. 3 is never offered.
#   also       the words added to the note, so Claude knows what else it may hand over
TABLE = {
    "max20": {"kinds": (), "max_level": 0, "also": ""},
    "max5": {"kinds": ("explain_error", "rewrite"), "max_level": 1,
             "also": "explaining a pasted error message, and rewording, shortening or proofreading given text"},
    "pro": {"kinds": ("explain_error", "rewrite", "code"), "max_level": 2,
            "also": "explaining a pasted error message, rewording, shortening or proofreading given text, and a small "
                    "self-contained function, class, script, query or set of unit tests"},
}
NEVER_LEVEL = 3
ALSO_NOTE = "On this plan also hand over, under the same rules: {also}."


def valid(value) -> str:
    """The plan word, or the default for anything else."""
    return value if isinstance(value, str) and value in PLANS else DEFAULT


def owners_copy(folder=None) -> bool:
    """True on the author's own Relay folder: not a friend copy, not the public edition, not any pack. Every pack has
    pack_version.json (the public one edition.json too); that folder has neither. An installed friend pack is his only
    with admin mode on and the service's signed owner mark, checked with the key built into the pack (PACKED_POLICY), so
    no file a friend can edit switches it on. Any doubt is False."""
    try:
        if not OWNER_BUILD:
            return False
        import activation
        folder = Path(folder or ROOT)
        if activation.PACKED_POLICY is not None:
            if not (activation.default_data_dir(folder) / "admin.json").exists():
                return False            # every friend: no need to load admin.py for each message
            import admin
            return admin.mode_on(folder)
        if activation.is_friend_copy(folder):
            return False
        return not ((folder / activation.PACK_VERSION_NAME).exists() or (folder / activation.EDITION_NAME).exists())
    except Exception:
        return False


def current(cfg: dict | None = None, folder=None) -> str:
    """The plan in force: the setting on the owner's copy, "max20" everywhere else and on any error."""
    try:
        if cfg is None:
            import offload
            cfg = offload.load_config()
        plan = valid(((cfg or {}).get("offload") or {}).get("plan"))
        if plan == DEFAULT:
            return DEFAULT              # the default reads no file at all
        return plan if owners_copy(folder) else DEFAULT
    except Exception:
        return DEFAULT


def local_risk(text: str) -> bool:
    """The free checks, no model call: the router's risk class, high stakes, serious medical, "the best you can"
    wording. True means keep it on Claude. Any error is True. A second check only: False here does NOT mean the
    message is safe (these word rules miss most risky work), so allows() never relies on it without a reading."""
    try:
        import learning
        import level
        import router_v5_wire
        t = str(text or "")
        if level.BEST.search(t) or learning.looks_high_stakes(t) or learning.looks_serious_medical(t):
            return True
        return router_v5_wire.message_class(t, {"first": False, "surface": "code"}) == "risk"
    except Exception:
        return True


def allows(plan: str, kind: str, text: str, reading: dict | None = None, risk_check=None) -> bool:
    """May a message of this kind get the wider note on this plan? False on any doubt.

    `reading` is what level.read said about the message, when the hook asked (Opus chats only; no new call is made
    for this). It is required: no reading means no wider note, exactly as on "max20" (4 Dec 2026, fix m1 of the join
    check). level.read gives None, so no reading, for a named model, a sensitive message, no key, the budget used up
    and a timeout, and the hook asks nothing in a Sonnet or Haiku chat. With a reading: not risky, a whole-number
    level no higher than the plan's, and on top of it the free local checks must find nothing."""
    try:
        row = TABLE.get(plan)
        if not row or kind not in row["kinds"]:
            return False
        if not isinstance(reading, dict):
            return False                # no reading: behave as max20
        level, risky = reading.get("level"), reading.get("risky")
        if risky is not False or type(level) is not int:
            return False                # also any dict that is not a full reading
        if level < 1 or level >= NEVER_LEVEL or level > row["max_level"]:
            return False
        return not (risk_check or local_risk)(text)
    except Exception:
        return False


def extra_note(text: str, cfg: dict | None = None, reading: dict | None = None, folder=None, risk_check=None) -> str | None:
    """The sentence a smaller plan adds to the offload note for this message, or None (always None on max20 and
    outside the owner's copy). The caller still runs every check of offload.hint. Never raises."""
    try:
        plan = current(cfg, folder)
        if plan == DEFAULT:
            return None
        import offload
        kind = offload.task_kind(text)
        if not allows(plan, kind, text, reading, risk_check):
            return None
        return ALSO_NOTE.format(also=TABLE[plan]["also"])
    except Exception:
        return None


def status_words(cfg: dict | None = None, folder=None) -> str:
    """Words for the status line: "" on max20 (the line stays as it is), else the plan and what it adds."""
    plan = current(cfg, folder)
    if plan == DEFAULT:
        return ""
    return (f" Plan {plan}: the note is also offered for {', '.join(TABLE[plan]['kinds'])}"
            " (only in an Opus chat where the handoff hook has a level reading).")

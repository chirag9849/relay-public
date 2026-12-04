"""Check that splitting the handoff files lost nothing.

    python check_handoff.py OLD_RULES OLD_PROGRESS NEW_RULES NEW_PROGRESS LOG

Exit 0 only if
  * every rule number of the old rules file ("N. **..." at the start of a line) starts a
    line in the new rules file or the log, and
  * every quoted phrase of the old rules file (text inside double quotes, 12+ characters)
    appears in the new rules file or the log, and
  * every non-blank line of the old progress file appears as a line in the new progress
    file or the log.
All comparisons ignore differences in whitespace. Prints what is missing. Standard
library only."""
import re
import sys
from pathlib import Path

MIN_QUOTE = 12


def _norm(s: str) -> str:
    return " ".join(s.split())


def _read(p) -> str:
    return Path(p).read_text(encoding="utf-8")


def rule_numbers(text: str) -> list[int]:
    return sorted({int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+)\. \*\*", text)})


def line_numbers(text: str) -> set[int]:
    return {int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+)\. ", text)}


def quoted_phrases(text: str) -> list[str]:
    """Quotes are paired inside one blank-line-separated block, so a stray quote mark
    cannot shift the pairing in the rest of the file."""
    found: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        flat = _norm(block)
        for m in re.finditer(r'"([^"]+)"', flat):
            if len(m.group(1)) >= MIN_QUOTE:
                found.append(m.group(1))
    return found


def check(old_rules: str, old_progress: str, new_rules: str, new_progress: str,
          log: str) -> list[str]:
    """Return a list of problems (empty = nothing lost)."""
    problems: list[str] = []
    new_nums = line_numbers(new_rules) | line_numbers(log)
    for n in rule_numbers(old_rules):
        if n not in new_nums:
            problems.append(f"rule {n} is missing from the new rules file and the log")
    hay = _norm(new_rules + "\n" + log)
    for q in quoted_phrases(old_rules):
        if _norm(q) not in hay:
            problems.append(f"quote missing: {q[:80]}")
    have = {_norm(x) for x in (new_progress + "\n" + log).splitlines() if x.strip()}
    for line in old_progress.splitlines():
        if line.strip() and _norm(line) not in have:
            problems.append(f"progress line missing: {line.strip()[:80]}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        print(__doc__.split("\n\n")[0])
        return 2
    old_r, old_p, new_r, new_p, log = (_read(a) for a in argv)
    problems = check(old_r, old_p, new_r, new_p, log)
    for p in problems:
        print(p)
    if problems:
        print(f"FAIL: {len(problems)} problem(s)")
        return 1
    print(f"OK: {len(rule_numbers(old_r))} rules, {len(quoted_phrases(old_r))} quotes and "
          f"{len([x for x in old_p.splitlines() if x.strip()])} progress lines all present")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main(sys.argv[1:]))

"""Nightly improvement of router v5: retrain with the judged messages, adopt only if no worse. Local, no API call.

    python nightly_improve.py [--dry-run] [--if-new] [--final]

New training labels come from judge.training_labels (the auto-judge and his ratings), read from a throwaway copy of
data/learning.db. Left out: estimates and anything else that never ran (a declined switch), test and sensitive
tasks, and any auto-judge verdict of a kind not in LABEL_NOTES. So a new kind is not trained on until someone adds
it there. An outcome review (judge "outcome") says only how the model that ran did: just a clear "bad" on Haiku or
Sonnet for finished work teaches (judge.CLEAR_BAD, one model step up), never a "good" one. Scoring never uses these
labels: only the labelled prompts in eval/ that the auto-judge did not produce.

A nightly run retrains the model weights only. The thresholds and calibration (FROZEN) are copied from the live
file, in the adopted model and on both sides of the comparison. They need a manual retune after about 100 new
labels (judged_labels in the log): call build() in eval/router_v5_train.py with extra=read_labels(store) and keep
all it returns. Running that script as it is would drop the judged labels.

Two comparisons at risk "balanced", each for "rag" (what picks Code follow-ups live) and "lr" (its offline
fallback). The new model must have at least as many right picks and no more too-weak picks in all of them:
  held_out  the fixed third: the current recipe and the new one are each trained without it, then scored on it.
            (The shipped file itself saw that third, so it cannot be scored on it fairly.)
  all_rows  the file to be adopted against the live file on every labelled prompt. Both trained on these, so this
            is only a check on the actual file, not a measure of accuracy.
Effort is logged, not gated. An adopted model keeps the previous file beside it as <name>.bak-<time>. The hooks read
the new file on their next run; a running Relay server (the chips' picks) keeps the old one until it is restarted.
One line per run goes to data/improve_log.jsonl (counts only, no message text). --dry-run writes nothing.
Also run after each newly judged message (28 Nov 2026): judge.Retrainer in the server's judge thread starts
"--if-new" as a separate low-priority process, so no request waits. --if-new trains only when the labels changed
since the last logged run. data/improve.lock lets one run train at a time; a second one exits 3 and is tried again.
The owner's remote switch (learning_switch.py) off: nothing is trained. config learning.closed true (5 Dec 2026): nothing
is trained either, the live weights stay.
--final (13 Dec 2026, rule 236): the last retrain, run by hand once on his PC after eval/picker_final.py. It runs although
learning is closed or switched off, reads every label (judged, the final picker test's data/picker_final_labels.jsonl,
the text round's), and adopts only when the usual two gates pass AND the new model is better on messages it never
trained on (the sealed judged messages, else the held-out third). Otherwise the live weights stay. Rollback after an
adoption: copy the <name>.bak-<time> file back over the weights file and restart the server.
The last learning round (eval/text_learning.py) leaves data/text_learning_labels.jsonl (task id and label, no text): its
labels join the training rows for messages with no judged label (text_labels), through the same two gates.
Needs numpy, like the trainer. Owner only, not in the friend pack: it trains and gates on his own labelled real
prompts in eval/, which never leave his PC, so a friend's copy would have nothing to train on or to check a new
model against. Friends still learn from each judged message through learning.confidence.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
import judge  # noqa: E402
import learning  # noqa: E402
import learning_switch  # noqa: E402
import router_v5 as R5  # noqa: E402
import router_v5_lab as L  # noqa: E402
import router_v5_train as T  # noqa: E402

LOG_NAME = "improve_log.jsonl"
LOCK_NAME = "improve.lock"
MODES = ("rag", "lr")
RISK = "balanced"
FROZEN = ("levels", "calibration", "effort_calibration", "tuned_metrics")
# How the note of an "auto" verdict starts when its model really ran, or wrote an answer that was compared. Add a
# new kind only if the same holds: judge.training_labels reads any pass as "this model is enough".
LABEL_NOTES = ("judge rubric:", "judge pair:", "msg_stats rubric:", "msg_stats pair:")
NEVER_TRAIN = ("DELETE FROM outcomes WHERE verdict='declined' "
               "OR (judge='auto' AND NOT (" + " OR ".join(f"COALESCE(note, '') LIKE '{k}%'" for k in LABEL_NOTES) + ")) "
               "OR task_id IN (SELECT id FROM tasks WHERE sensitive=1 OR source LIKE '%-test')")


def read_labels(db_path, keep_sealed: bool = False, with_text: bool = False) -> list[dict]:
    """Judged messages as training rows. Works on a file copy: Learning() writes to the store it opens, and even a
    read-only SQLite connection creates -shm and -wal files beside it. Sealed messages (proof.py) are left out unless
    keep_sealed (proof_weekly.py, which scores them). with_text (the nightly run): the last learning round's labels
    (text_labels) are added for messages with no judged label."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "learning.db"
        shutil.copyfile(db_path, copy)             # a missing store raises FileNotFoundError here
        wal = Path(str(db_path) + "-wal")          # rows not yet merged into the main file
        if wal.is_file():
            shutil.copyfile(wal, str(copy) + "-wal")
        with contextlib.closing(sqlite3.connect(copy)) as con:
            con.execute(NEVER_TRAIN)
            con.commit()
        learn = learning.Learning(copy)
        rows = []
        for x in judge.training_labels(learn):
            text = x["prompt"] or ""                 # the first 300 characters: all the store keeps
            if not text.strip() or L.MODE_RE.search(text):
                continue
            earlier = learn._exec("SELECT 1 FROM tasks a JOIN tasks b ON a.session=b.session AND a.id<b.id "
                                  "WHERE b.id=? LIMIT 1", (x["task"],), fetch=True)
            first = not earlier
            rows.append({"id": x["task"], "text": text, "ideal": x["label"], "effort": None, "first": first,
                         "set": "judge", "ctx": {"first": first, "current": None if first else "sonnet"}})
        if with_text:                              # a judged label wins, then the final picker test's, then the text round's
            have = {r["id"] for r in rows}
            rows += text_labels(copy, have, Path(db_path).with_name(FINAL_LABELS_NAME), set_name="final")
            rows += text_labels(copy, {r["id"] for r in rows}, Path(db_path).with_name(TEXT_LABELS_NAME))
    rows = sorted(rows, key=lambda r: r["id"])
    if not keep_sealed:
        try:                                       # sealed messages (proof.py) stay out of training; a no-op unless
            import config_file                     # config has "proof": {"enabled": true}
            import proof
            rows = proof.training_rows(rows, config_file.load(ROOT, strict=False))
        except Exception:
            pass
    return rows


TEXT_LABELS_NAME = "text_learning_labels.jsonl"     # eval/text_learning.py's rows: task id and label, no text
FINAL_LABELS_NAME = "picker_final_labels.jsonl"     # eval/picker_final.py's rows (13 Dec 2026): task id and label, no text


def closed(cfg: dict | None = None) -> bool:
    """config learning.closed is true: nothing is trained, the live weights stay. A config that cannot be read counts
    as closed (nothing is adopted on a guess)."""
    if cfg is None:
        try:
            import config_file
            cfg = config_file.load(ROOT, strict=False)
        except Exception:
            return True
    return judge.learning_closed(cfg)


def text_labels(db_copy, have: set, path, set_name: str = "text") -> list[dict]:
    """The last learning round's labels (`path`: data/text_learning_labels.jsonl beside learning.db: {task, ideal, ...},
    no text) as training rows, for messages with no judged label (`have`: a judged label is evidence and wins). The text
    is the store's own first 300 characters, as for the judged rows; a sensitive, test or unknown task is left out.
    db_copy is read_labels' throwaway copy of the store."""
    path = Path(path)
    if not path.is_file():
        return []
    want = {}
    for line in judge._read_lines(path):
        try:
            tid, ideal = int(line.get("task")), str(line.get("ideal"))
        except (AttributeError, TypeError, ValueError):
            continue
        ideal = "opus" if ideal == "fable" else ideal       # router v5 knows three models
        if ideal in judge.FAMILIES and tid not in have:
            want[tid] = ideal
    if not want:
        return []
    rows = []
    with contextlib.closing(sqlite3.connect(db_copy)) as con:
        for tid, ideal in sorted(want.items()):
            got = con.execute("SELECT prompt_excerpt, session, sensitive, source FROM tasks WHERE id=?", (tid,)).fetchone()
            if not got or got[2] or str(got[3] or "").endswith("-test"):
                continue
            text = got[0] or ""
            if not text.strip() or L.MODE_RE.search(text):
                continue
            first = not con.execute("SELECT 1 FROM tasks WHERE session=? AND id<? LIMIT 1", (got[1], tid)).fetchone()
            rows.append({"id": tid, "text": text, "ideal": ideal, "effort": None, "first": first, "set": set_name,
                         "ctx": {"first": first, "current": None if first else "sonnet"}})
    return rows


def labels_sig(labels: list) -> str:
    """Which messages were learnt from, and as what. No message text."""
    return hashlib.sha256(json.dumps([[r["id"], r["ideal"]] for r in labels]).encode()).hexdigest()[:16]


def _last_sig(data_dir: Path) -> str | None:
    for line in reversed(judge._read_lines(data_dir / LOG_NAME)):
        if line.get("labels_sig"):
            return line["labels_sig"]
    return None


def only_one(data_dir: Path):
    """True for the one process that may train now. Windows releases the lock if that process dies."""
    return judge.only_one(data_dir, LOCK_NAME)


@contextlib.contextmanager
def _using(weights: dict):
    """Make router_v5.pick, the code that runs live, use these weights."""
    key = str(R5.WEIGHTS_PATH)
    had, old = key in R5._CACHE, R5._CACHE.get(key)
    R5._CACHE[key] = weights
    try:
        yield
    finally:
        if had:
            R5._CACHE[key] = old
        else:
            del R5._CACHE[key]


def score(weights: dict, rows: list, rag: dict) -> dict:
    """{mode: {n, right, weak, effort_right}} as counts. "rag" scores only rows with a saved Haiku answer."""
    out = {}
    with _using(weights):
        for mode in MODES:
            c = {"n": 0, "right": 0, "weak": 0, "effort_right": 0}
            for r in rows:
                ctx = {**r["ctx"], "risk": RISK}
                if mode == "rag":
                    ans = rag.get(r["key"]) or {}
                    if not ans.get("model"):
                        continue
                    ctx.update(haiku={"model": ans["model"], "effort": ans.get("effort")}, haiku_rag=True)
                p = R5.pick(r["text"], ctx)
                c["n"] += 1
                c["right"] += p["model"] == r["ideal"]
                c["weak"] += R5.RANK[p["model"]] < R5.RANK[r["ideal"]]
                c["effort_right"] += p["effort"] == r["effort"]
            out[mode] = c
    return out


def picks_right(weights: dict, rows: list) -> list[bool]:
    """Per row, whether router v5 with these weights picks the labelled model (its offline "lr" way: these rows have no
    saved Haiku answer)."""
    with _using(weights):
        return [R5.pick(r["text"], {**r["ctx"], "risk": RISK})["model"] == r["ideal"] for r in rows]


def better(new: dict, old: dict) -> bool:
    """No worse in every mode, and in at least one mode more right picks or fewer too-weak ones."""
    return no_worse(new, old) and any(new[m]["right"] > old[m]["right"] or new[m]["weak"] < old[m]["weak"]
                                      for m in MODES)


def no_worse(new: dict, old: dict) -> bool:
    return all(old[m]["n"] > 0 and new[m]["n"] == old[m]["n"] and new[m]["right"] >= old[m]["right"]
               and new[m]["weak"] <= old[m]["weak"] for m in MODES)


def retrain(live: dict, rows, haiku, rag, ragname, extra) -> dict:
    """New weights from `rows` and `extra`, with the live file's thresholds and calibration."""
    return {**T.build(rows, haiku, rag, ragname, extra=extra), **{k: live[k] for k in FROZEN}}


def run(weights_path, db_path, data_dir, dry_run: bool = False, base=None, haiku=None, rag=None,
        now: float | None = None, final: bool = False) -> dict:
    """One improvement run. base, haiku and rag default to the labelled prompts and saved answers in eval/.
    final (the last retrain, 13 Dec 2026): the two usual gates, and the new model must also be BETTER on messages it
    never trained on: the sealed judged messages (proof.sealed_gate: more of them right, beyond luck) when there are
    any, else the fixed held-out third (better())."""
    started = time.time()
    now = started if now is None else now
    weights_path, data_dir = Path(weights_path), Path(data_dir)
    current = json.loads(weights_path.read_text(encoding="utf-8"))
    labels = read_labels(db_path, with_text=True)
    used = {int(t): m for t, m in current.get("extra_labels", [])}
    row = {"ts": now, "result": "no_new_labels", "judged_labels": len(labels),
           "label_counts": dict(collections.Counter(r["ideal"] for r in labels)), "in_current_model": len(used),
           "labels_sig": labels_sig(labels)}
    if {r["id"]: r["ideal"] for r in labels} != used:
        base = L.load_rows() if base is None else base
        ragname = current["haiku_rag_file"]
        haiku = L.haiku_results() if haiku is None else haiku
        if rag is None:
            rag = json.loads((ROOT / "eval" / ragname).read_text(encoding="utf-8"))
        held = [r for r in base if r["heldout"]]
        rest = [r for r in base if not r["heldout"]]
        # a judged message that repeats a held-out prompt would leak the answer into the held-out score
        seen = {" ".join(r["text"][:300].split()) for r in held}
        new_extra = [r for r in labels if " ".join(r["text"].split()) not in seen]
        old_extra = [{**r, "ideal": used[r["id"]]} for r in new_extra if r["id"] in used]
        held_now = score(retrain(current, rest, haiku, rag, ragname, old_extra), held, rag)
        held_new = score(retrain(current, rest, haiku, rag, ragname, new_extra), held, rag)
        candidate = retrain(current, base, haiku, rag, ragname, labels)
        all_now, all_new = score(current, base, rag), score(candidate, base, rag)
        gates = {"held_out": no_worse(held_new, held_now), "all_rows": no_worse(all_new, all_now)}
        if final:
            trained = {r["id"] for r in labels}
            sealed = [r for r in read_labels(db_path, keep_sealed=True, with_text=True) if r["id"] not in trained]
            if sealed:
                import proof
                old_r, new_r = picks_right(current, sealed), picks_right(candidate, sealed)
                gates["sealed_better"] = proof.sealed_gate(new_r, old_r)
                row["sealed"] = {"n": len(sealed), "current": sum(old_r), "retrained": sum(new_r)}
            else:
                gates["held_out_better"] = better(held_new, held_now)
        adopt = all(gates.values())
        row.update(result="adopted" if adopt else "kept", gates=gates,
                   held_out={"current": held_now, "retrained": held_new},
                   all_rows={"current": all_now, "retrained": all_new})
        if adopt and not dry_run:
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
            backup = weights_path.with_name(f"{weights_path.name}.bak-{stamp}")
            shutil.copy2(weights_path, backup)
            tmp = weights_path.with_name(weights_path.name + ".tmp")
            tmp.write_text(json.dumps(candidate, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, weights_path)
            row.update(backup=backup.name, restart_server_for_chip_picks=True)
    row["seconds"] = round(time.time() - started, 1)
    if final:
        row["final"] = True
    if dry_run:
        row["dry_run"] = True
    else:
        _log(data_dir, row)
    return row


def _log(data_dir: Path, row: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    with open(data_dir / LOG_NAME, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Retrain router v5 on the judged messages; adopt only if no worse.")
    ap.add_argument("--dry-run", action="store_true", help="train and compare, change nothing (not even the log)")
    ap.add_argument("--if-new", action="store_true", help="train only when the judged labels changed")
    ap.add_argument("--final", action="store_true",
                    help="the last retrain, run by hand once: runs although learning is closed; adopts only if better "
                         "on messages it never trained on")
    a = ap.parse_args(argv)
    data_dir = Path(os.environ.get("RELAY_DATA_DIR") or ROOT / "data")
    import pause
    if pause.is_paused(data_dir=data_dir):
        print(json.dumps({"result": "paused"}))
        return 0
    if not a.final and not learning_switch.is_on(data_dir):
        print(json.dumps({"result": "learning_off"}))
        return 0
    if not a.final and closed():
        print(json.dumps({"result": "learning_closed"}))
        return 0
    try:
        with only_one(data_dir) as free:
            if not free:
                print(json.dumps({"result": "busy"}))
                return judge.TRAIN_BUSY
            if a.if_new and not a.final and labels_sig(read_labels(data_dir / "learning.db", with_text=True)) == _last_sig(data_dir):
                print(json.dumps({"result": "unchanged"}))
                return 0
            row = run(R5.WEIGHTS_PATH, data_dir / "learning.db", data_dir, dry_run=a.dry_run, final=a.final)
    except Exception as e:  # the type only: a message could carry text
        row = {"ts": time.time(), "result": "error", "error": type(e).__name__}
        if not a.dry_run:
            _log(data_dir, row)
        print(json.dumps(row))
        return 1
    print(json.dumps(row, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

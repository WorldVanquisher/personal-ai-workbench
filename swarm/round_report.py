#!/usr/bin/env python3
"""pai round report --short: the closing (or opening) report in at most 10 lines (NIGHT-20261130, cold start P12).

    pai round report [--short] [ROUND.json]

Read from files only (ROUND.json, queues, checkpoints, INTEGRATION.json, the round's decision sheets); no tmux, no
model. Manual §0 asks for at most 10 lines: done or not, can it be accepted, what the owner does next. The mastermind
pastes this output instead of writing its own summary. It never says "accepted": it lists what stands in the way.
"""
import glob
import json
import os

import decide
import round as rnd
import round_collect
import round_pause
import round_status as rs

LIMIT = 10
WIDTH = 200


def _clip(text):
    return text if len(text) <= WIDTH else text[:WIDTH - 1] + "…"


def _some(xs, n=6):
    xs = list(xs)
    return ", ".join(xs[:n]) + (" …(+%d)" % (len(xs) - n) if len(xs) > n else "")


def lane_row(r, ln):
    q = rs.queue_totals(ln.get("work_dir") or "", ln.get("queue")) or {}
    res = round_collect.collect_lane(r, ln, False)
    keys = ("done", "prototype", "blocked", "owner-only", "todo", "doing")
    total = sum(int(q.get(k) or 0) for k in keys)
    left = int(q.get("todo") or 0) + int(q.get("doing") or 0)
    return {"name": ln["name"], "queue": q, "total": total, "left": left, "cp": res.get("checkpoint"),
            "sums": res.get("sums"), "items": res.get("items"),
            "final": bool(res.get("checkpoint")) and res["checkpoint"].startswith(("cp-final", "final"))}


def lane_line(x):
    q = x["queue"]
    if not x["total"]:
        counts = "no queue"
    else:
        counts = "%d/%d done" % (int(q.get("done") or 0), x["total"])
        counts += "".join(", %d %s" % (q[k], k) for k in ("prototype", "blocked", "owner-only", "todo", "doing") if q.get(k))
    if not x["cp"]:
        return "%s: %s; no checkpoint" % (x["name"], counts)
    bad = "".join("; %s %s" % (k, x[k]) for k in ("sums", "items") if x[k] and not str(x[k]).startswith("ok"))
    return "%s: %s; %s%s" % (x["name"], counts, x["cp"], bad or " (seal ok)")


def integration(r):
    try:
        with open(os.path.join(r["state_dir"], "INTEGRATION.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def open_decisions(r):
    """([(id, owner-only category or None)], [sheet]) of the round folder's decision sheets."""
    out, sheets = [], []
    for p in sorted(glob.glob(os.path.join(glob.escape(r["state_dir"]), "*.md"))):
        if "decision" not in os.path.basename(p).lower():
            continue
        try:
            items = decide.open_items(p)
        except decide.DecideError:
            continue
        if items:
            sheets.append(p)
            out += [(d["id"], decide.owner_only(d)) for d in items]
    return out, sheets


def lines(r):
    """The report: at most LIMIT lines."""
    rows = [lane_row(r, ln) for ln in r["lanes"]]
    launched = [ln for ln in r["lanes"] if ln.get("events") or ln.get("headless")]
    started = launched or any(x["cp"] or (x["total"] and x["left"] < x["total"]) for x in rows)
    finished = bool(rows) and all(x["final"] and not x["left"] for x in rows)
    head = "%s %s (%s), base %s: %s" % (
        r["project"], r["round"], "%d lane(s)" % len(rows), (r.get("base_sha") or "?")[:12],
        "all lanes sealed final" if finished else "not finished" if started else "prepared, nothing started")
    out = [head]
    paused = round_pause.record(r)  # A18: second line, so the cut to LIMIT never drops it
    if paused:
        out.append("PAUSED since %s: nothing new is dispatched" % paused.get("paused_at"))
    if len(rows) <= 3:
        out += [lane_line(x) for x in rows]
    else:
        open_ = [x for x in rows if not (x["final"] and not x["left"] and str(x["sums"]).startswith("ok"))]
        out.append("lanes: %d sealed and complete; %d not: %s" % (len(rows) - len(open_), len(open_),
                                                                 _some(x["name"] for x in open_)))
        out += [lane_line(x) for x in open_[:2]]
    if not started:
        with_prompt = [ln for ln in r["lanes"] if ln.get("prompt_file")]
        for ln in with_prompt[:2]:
            out.append("prompt %s: %s  sha256 %s" % (ln["name"], ln["prompt_file"], (ln.get("prompt_sha256") or "?")[:16]))
        if len(with_prompt) > 2:
            out.append("prompts of %d more lane(s): see ROUND.json" % (len(with_prompt) - 2))
    else:
        d = integration(r)
        if not d:
            out.append("integration: not run (pai round integrate --plan --test --write)")
        else:
            t = d.get("test")
            out.append("integration: %d patch(es), %d conflict(s), tests %s%s%s" % (
                len(d.get("patches") or []), len(d.get("conflicts") or []),
                "exit %s (%s)" % (t.get("exit"), t.get("command") or "tools/verify.py") if t else "not run",
                ", %d proposal(s) not applied" % len(d["proposals_not_applied"]) if d.get("proposals_not_applied") else "",
                ", STALE" if d.get("stale") else ""))
    decisions, sheets = open_decisions(r)
    if decisions:
        mine = [i for i, what in decisions if what]
        out.append("open decisions: %s%s" % (_some(i for i, _ in decisions),
                                             "; only you can tick %s" % _some(mine) if mine else ""))
    todo = []
    if paused:
        todo.append("when you want it to go on: pai round resume --write")
    if not started and any(ln.get("prompt_file") for ln in r["lanes"]):
        todo.append("confirm the prompt text (pai round prompt render LANE --print)")
    if decisions:
        todo.append("answer in %s" % sheets[0] if len(sheets) == 1 else "answer the decision sheets in %s" % r["state_dir"])
    if finished:
        prs = [os.path.join(ln["handoff_dir"], x["cp"], "NEXT-PR.md") for ln, x in zip(r["lanes"], rows)]
        prs = [p for p in prs if os.path.isfile(p)]
        todo.append("review and commit (yours): %s" % (_some(prs, 2) if prs else r["trusted_root"]))
    elif started:
        todo.append("nothing to accept yet")
    out.append("you: %s" % ("; ".join(todo) if todo else "nothing"))
    return [_clip(x) for x in out[:LIMIT - 1] + out[-1:]] if len(out) > LIMIT else [_clip(x) for x in out]


def main(a, r, out):
    for line in lines(r):
        print(line, file=out)
    return 0

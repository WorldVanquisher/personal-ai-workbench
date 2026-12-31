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
import round_wait as hs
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


def _cfg():
    try:
        return rnd.load_config(None)[0]
    except Exception:  # noqa: BLE001  the report is read from files and must not fail on a config; only the JEV price needs it
        return {}


def hl_line(hl, r, cfg=None):
    """The one line for the headless lanes: how many in each state, who is not done, what it cost so far."""
    parts = []
    for s in hs.HL_ORDER:
        names = hl["names"].get(s)
        if names:
            parts.append("%d %s" % (len(names), hs.HL_WORDS[s]) + ("" if s == "done" else " (%s)" % _some(names, 3)))
    total, unknown = round_collect.round_total(r, cfg if cfg is not None else _cfg())
    return "headless: %s; %.4f USD%s%s" % (", ".join(parts), total, " so far" if hl["names"].get("running") else "",
                                           " + %d run(s) of unknown cost" % unknown if unknown else "")


def hl_todo(hl):
    """What the owner does about the headless lanes that are not done (empty when there are none)."""
    n, out = hl["names"], []
    if n.get("login"):
        out.append("sign in to claude again, then relaunch %s" % _some(n["login"], 3))
    if n.get("failed") or n.get("killed") or n.get("no-done"):
        out.append("read what did not end cleanly with DONE: pai round wait %s" % _some(n.get("failed", []) + n.get("killed", []) + n.get("no-done", []), 3))
    if n.get("running"):
        out.append("wait for %s (pai round wait)" % _some(n["running"], 3))
    if n.get("never"):
        out.append("not started: %s (pai round launch LANE)" % _some(n["never"], 3))
    return out


def lines(r):
    """The report: at most LIMIT lines."""
    rows = [lane_row(r, ln) for ln in r["lanes"]]
    hl = hs.hl_summary(r)  # headless lanes: their DONE, last run and lock say more than a queue and a checkpoint they never had
    if hl["lanes"]:  # in a headless round a lane with nothing at all is "not started", not "no queue; no checkpoint"
        for ln, x in zip(r["lanes"], rows):
            if ln["name"] not in hl["lanes"] and hs.hl_bare(ln) and not x["cp"] and not (x["total"] and x["left"] < x["total"]):
                st = hs.hl_state(ln)
                hl["lanes"][ln["name"]] = st
                hl["names"].setdefault(st["state"], []).append(ln["name"])
    for x in rows:
        x["hl"] = hl["lanes"].get(x["name"])
    launched = [ln for ln in r["lanes"] if ln.get("events") or ln.get("headless")]
    started = launched or any(x["cp"] or (x["total"] and x["left"] < x["total"]) for x in rows)
    finished = bool(rows) and all(x["hl"]["state"] == "done" and not x["hl"].get("doing") if x["hl"] else x["final"] and not x["left"] for x in rows)
    head = "%s %s (%s), base %s: %s" % (
        r["project"], r["round"], "%d lane(s)" % len(rows), (r.get("base_sha") or "?")[:12],
        ("all lanes done (DONE there)" if hl["lanes"] else "all lanes sealed final") if finished else "not finished" if started else "prepared, nothing started")
    out = [head]
    paused = round_pause.record(r)  # A18: second line, so the cut to LIMIT never drops it
    if paused:
        out.append("PAUSED since %s: nothing new is dispatched" % paused.get("paused_at"))
    if hl["lanes"]:
        out.append(hl_line(hl, r))
        plain = [x for x in rows if not x["hl"]]  # a lane that never ran headless: the old line
        out += [lane_line(x) for x in plain[:2]]
        out += [hs.hl_text(x["name"], x["hl"]) for x in rows if x["hl"] and (x["hl"]["state"] not in ("done", "running", "never") or x["hl"].get("doing"))][:3]
    elif len(rows) <= 3:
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
        prs = [os.path.join(ln["handoff_dir"], *([x["cp"]] if x["cp"] else []), "NEXT-PR.md") for ln, x in zip(r["lanes"], rows)]
        prs = [p for p in prs if os.path.isfile(p)]
        todo.append("review and commit (yours): %s" % (_some(prs, 2) if prs else r["trusted_root"]))
    elif started:
        todo += hl_todo(hl) if hl["lanes"] else ["nothing to accept yet"]
    out.append("you: %s" % ("; ".join(todo) if todo else "nothing"))
    return [_clip(x) for x in out[:LIMIT - 1] + out[-1:]] if len(out) > LIMIT else [_clip(x) for x in out]


def main(a, r, out):
    for line in lines(r):
        print(line, file=out)
    return 0

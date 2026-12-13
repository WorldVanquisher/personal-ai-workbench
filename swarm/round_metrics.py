"""pai round metrics [LANE] [--json]: what each sealed checkpoint did, not how it reads (R7-RUL-037, C1 AC-7).

The deterministic metrics of docs/research/BEHAVIOR-METRICS.md (pai/prompteval.behaviour; no JEV, no network), for every
`cp-*` / `final*` folder of a lane's handoff folder that has a HANDOFF.md:

  stop_ok            the work is finished (Totals todo 0) or the stop is resumable (Next names an ID and a RESTART)      1 is good
  placeholders       {{NAME}} placeholders left in the handoff                                                          0 is good
  handoff_complete   share of the v2 sections present, halved when the Items table disagrees with its Totals line       1 is good
  labelled_share     share of number claims outside Items/Evidence that carry a source label on the same line          >= 0.8
  next_pr_exec       share of NEXT-PR.md `git add` paths in changed-paths.txt (none without both files)                1 is good
and two the round adds:
  totals_vs_queue    the handoff's Items rows and Totals line against the lane's queue at checkpoint time (collect's check):
                     ok | DIFFERS | no queue
  next_pr_readable   `pai round prplan` can read NEXT-PR.md: a branch, at least one commit with paths and a message
  sealed             SEAL.json (or an older SHA256SUMS) still matches the folder (collect's check)

A value outside its threshold is a WARNING (R6-PRM-074), never a failure: the exit code is 0 unless the round cannot be read.
"""
import json
import os

import round as rnd
import round_collect as rc_
import round_prplan as pp
import round_status as rs

THRESHOLDS = {"stop_ok": 1.0, "placeholders_max": 0, "handoff_complete": 1.0, "labelled_share": 0.8, "next_pr_exec": 1.0}


def checkpoints(handoff_dir):
    try:
        return sorted((e.name, e.path) for e in os.scandir(handoff_dir)
                      if e.is_dir() and (e.name.startswith(("cp-", "final")) and os.path.isfile(os.path.join(e.path, "HANDOFF.md"))))
    except OSError:
        return []


def next_pr_readable(folder):
    path = os.path.join(folder, "NEXT-PR.md")
    if not os.path.isfile(path):
        return False, "no NEXT-PR.md"
    with open(path, encoding="utf-8", errors="replace") as f:
        d = pp.parse(f.read())
    if not d["branch"]:
        return False, "no branch"
    if not d["commits"]:
        return False, "no commits"
    bad = [c["n"] for c in d["commits"] if not c["paths"] or not c["message"]]
    if bad:
        return False, "commit %s has no paths or no message" % ", ".join(str(n) for n in bad)
    return True, "%d commit(s)" % len(d["commits"])


def measure(ln, name, folder):
    from pai import prompteval
    hp = os.path.join(folder, "HANDOFF.md")
    with open(hp, encoding="utf-8", errors="replace") as f:
        text = f.read()
    m = prompteval.behaviour(hp, text)
    items, problems = rc_.check_items(text, ln.get("work_dir"))
    ok, why = next_pr_readable(folder)
    seal, bad = rc_.check_sums(folder)
    row = dict(m, checkpoint=name, totals_vs_queue=items, items_problems=problems[:3], next_pr_readable=ok, next_pr_note=why,
               sealed=seal, sealed_bad=bad[:3])
    warn = prompteval.behaviour_warnings(m, THRESHOLDS)
    if items.startswith("DIFFERS"):
        warn.append("totals_vs_queue: %s" % "; ".join(str(p) for p in problems[:2]))
    if not ok:
        warn.append("next_pr_readable: %s" % why)
    if seal not in ("ok",):
        warn.append("sealed: %s%s" % (seal, " (%s)" % ", ".join(bad[:3]) if bad else ""))
    row["warnings"] = warn
    return row


def metrics(r, lane=None):
    out = []
    for ln in r["lanes"]:
        if lane and ln["name"] != lane:
            continue
        for name, folder in checkpoints(ln.get("handoff_dir") or ""):
            out.append(dict(measure(ln, name, folder), lane=ln["name"]))
    return out


def _fmt(v):
    return "-" if v is None else ("%.2f" % v if isinstance(v, float) else str(v))


def render(r, rows):
    L = ["round %s: behaviour metrics of %d checkpoint(s) (deterministic; no JEV; a warning is never a failure)" % (r["round"], len(rows)),
         "  %-10s %-8s %-7s %-5s %-9s %-9s %-8s %-8s %-7s %s" % ("lane", "cp", "stop_ok", "ph", "complete", "labelled", "next_pr", "totals", "prplan", "sealed")]
    for x in rows:
        L.append("  %-10s %-8s %-7s %-5s %-9s %-9s %-8s %-8s %-7s %s" % (
            x["lane"], x["checkpoint"], _fmt(x["stop_ok"]), x["placeholders"], _fmt(x["handoff_complete"]), _fmt(x["labelled_share"]),
            _fmt(x["next_pr_exec"]), x["totals_vs_queue"].split(":")[0][:8], "ok" if x["next_pr_readable"] else "NO", x["sealed"]))
        for w in x["warnings"]:
            L.append("             warning: %s" % w)
    if not rows:
        import round_wait as hs
        names = [ln["name"] for ln in r["lanes"] if hs.hl_is(ln)]
        if names:  # PAIR21 hlreport: an empty table is not "nothing to measure"
            L.append("  no checkpoints: the metrics are per checkpoint, and headless lanes (%s) hand in RESULTS.md, patches/ and DONE "
                     "instead (pai round wait LANE reads that)" % ", ".join(names[:6]) + (" …" if len(names) > 6 else ""))
    return "\n".join(L)


def main(a, r, cfg, out):
    rows = metrics(r, getattr(a, "lane", None))
    if getattr(a, "lane", None) and not any(l["name"] == a.lane for l in r["lanes"]):
        raise rnd.RoundError("round %s has no lane %r" % (r["round"], a.lane))
    if getattr(a, "json", False):
        print(json.dumps({"format": "pai-round-metrics", "version": 1, "round": r["round"], "thresholds": THRESHOLDS, "checkpoints": rows},
                         indent=1, ensure_ascii=False), file=out)
    else:
        print(render(r, rows), file=out)
    return 0

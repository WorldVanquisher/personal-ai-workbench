#!/usr/bin/env python3
"""Replay recorded `claude -p` results through PAI's own headless bookkeeping and print a score card.

    python3 -B tools/replay_results.py FIXTURE [--json] [--tolerance 1e-5]

FIXTURE is a .jsonl or .jsonl.gz file, one run per line, as described in
swarm/tests/fixtures/claude_results/README.md (`run`, `exit`, `last_event_type`, `results`: the result lines of
that run). Each run is written out as the stream claude would have printed, then read the way `pai round launch
--headless` reads it: round_headless.result_in (the result line), run_failed (the failure test) and record (the
cost of this run, with the earlier runs of the same session subtracted), against a throw-away ROUND.json in a
temporary folder. Nothing outside that folder is touched; no claude is started.

The card counts runs (with a result, without one, ok, failed and why), and checks the one thing that is easy to get
wrong: for a session that was resumed, the costs PAI recorded for its runs add up to the last total claude reported
for the session. Exit code 0 when every session adds up, 1 when one does not, 2 when FIXTURE cannot be read.
Run it again on a new export when the runner's record changes shape; a field that is missing shows up as a count,
not as a crash.
"""
import argparse
import collections
import gzip
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "swarm"))
import round as rnd  # noqa: E402
import round_headless as rh  # noqa: E402

LANE = "replay"


def load(path):
    opener = gzip.open if path.endswith(".gz") else open
    runs = []
    with opener(path, "rt", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if line.strip():
                try:
                    run = json.loads(line)
                except ValueError as e:
                    raise ValueError("%s line %d: %s" % (path, n, e))
                if not isinstance(run, dict) or not isinstance(run.get("results") or [], list) or not all(
                        isinstance(x, dict) for x in run.get("results") or []):
                    raise ValueError("%s line %d: not a run object (results must be a list of objects)" % (path, n))
                runs.append(run)
    return runs


def stdout_of(run):
    """The text claude printed: its result lines, as stream-json, or only the last event when it never got that far."""
    lines = []
    for x in run.get("results") or []:
        x = dict(x)
        if "session" in x:
            x["session_id"] = x.pop("session")
        lines.append(json.dumps(x))
    if not lines and run.get("last_event_type"):
        lines.append(json.dumps({"type": run["last_event_type"]}))
    return "\n".join(lines)


def replay(runs, folder):
    """One entry per run, in order: what PAI decided, then the lane summary and the round file's usage lines."""
    path = os.path.join(folder, "ROUND.json")
    rnd.write_atomic(path, rnd.dump_round({
        "format": rnd.FORMAT, "version": rnd.VERSION, "project": "replay", "round": "R0",
        "lanes": [{"name": LANE, "work_dir": os.path.join(folder, "work")}]}))
    r = rnd.load_round(path)
    out = []
    for run in runs:
        res = rh.result_in(stdout_of(run)) or {}
        code = run.get("exit")
        code = -9 if code is None else code  # no exit code recorded: killed
        failed = rh.run_failed(None, code, res)
        reported = rh.reported_cost(res)
        session = res.get("session_id")
        entry = {"exit": code, "failed": failed, "subtype": res.get("subtype"), "turns": res.get("num_turns")}
        cost, h = rh.record(r, LANE, entry, session, reported)
        out.append({"run": run.get("run"), "exit": code, "has_result": bool(res), "failed": failed,
                    "is_error": bool(res.get("is_error")), "subtype": res.get("subtype"), "session": session,
                    "reported": reported, "cost": cost, "n_results": len(run.get("results") or [])})
    return out, rnd.lane(rnd.load_round(path), LANE)["headless"]


def card(runs, tolerance=1e-5):
    int_lines = sum(isinstance(x.get("total_cost_usd"), int) and not isinstance(x.get("total_cost_usd"), bool)
                    for run in runs for x in run.get("results") or [])
    with tempfile.TemporaryDirectory(prefix="pai-replay-") as folder:
        done, h = replay(runs, folder)
    c = collections.Counter()
    for d in done:
        c["runs"] += 1
        c["with_result"] += d["has_result"]
        c["no_result"] += not d["has_result"]
        c["ok"] += not d["failed"]
        c["failed"] += d["failed"]
        c["failed_is_error"] += d["failed"] and d["is_error"]
        c["failed_exit_nonzero_with_result"] += d["failed"] and d["has_result"] and not d["is_error"]
        c["failed_no_result"] += d["failed"] and not d["has_result"]
        c["subtype_success_not_error"] += d["has_result"] and d["subtype"] == "success" and not d["is_error"]
        c["more_than_one_result_line"] += d["n_results"] > 1
        c["cost_unknown"] += d["cost"] is None
    by_session = collections.OrderedDict()
    for d in done:
        if d["session"]:
            by_session.setdefault(d["session"], []).append(d)
    resumed, mismatch = [], []
    for s, ds in by_session.items():
        if len(ds) < 2:
            continue
        known = [d["reported"] for d in ds if d["reported"] is not None]
        if not known:  # a session whose runs reported no cost: nothing to add up
            continue
        final = known[-1]
        total = sum(d["cost"] or 0 for d in ds)
        resumed.append(s)
        if abs(total - final) > tolerance:
            mismatch.append({"session": s, "recorded_sum": total, "last_reported_total": final, "runs": len(ds)})
    c["sessions"] = len(by_session)
    c["sessions_resumed"] = len(resumed)
    c["sessions_resumed_that_add_up"] = len(resumed) - len(mismatch)
    final_sum = sum([d["reported"] for d in ds if d["reported"] is not None][-1] for ds in by_session.values()
                    if any(d["reported"] is not None for d in ds))
    c["result_lines_with_an_int_cost"] = int_lines
    c = dict(c)
    for k in ("with_result", "no_result", "ok", "failed", "failed_is_error", "failed_exit_nonzero_with_result",
              "failed_no_result", "subtype_success_not_error", "more_than_one_result_line", "cost_unknown",
              "result_lines_with_an_int_cost"):
        c.setdefault(k, 0)
    return {"counts": c, "mismatch": mismatch, "recorded_usd": h["usd"], "sum_of_last_totals_usd": round(final_sum, 6),
            "unknown_cost_runs": h["unknown_cost_runs"]}


LABELS = [
    ("runs", "runs"),
    ("with_result", "  with a result line"), ("no_result", "  without one (killed or still running)"),
    ("ok", "ok by PAI's test (exit 0, a result, no is_error)"), ("failed", "failed by PAI's test"),
    ("failed_is_error", "  is_error true (rate limits come as subtype success)"),
    ("failed_exit_nonzero_with_result", "  has a result but claude did not exit 0"),
    ("failed_no_result", "  no result line"),
    ("subtype_success_not_error", "result subtype success and not is_error (any exit code)"),
    ("more_than_one_result_line", "runs with more than one result line (the last one counts)"),
    ("result_lines_with_an_int_cost", "result lines with an int total_cost_usd"),
    ("cost_unknown", "runs with no cost"),
    ("sessions", "sessions"), ("sessions_resumed", "  resumed (in more than one run)"),
    ("sessions_resumed_that_add_up", "  whose recorded costs add up to the last reported total"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("fixture")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--tolerance", type=float, default=1e-5, help="USD; PAI rounds each run's cost to 6 places")
    a = ap.parse_args(argv)
    try:
        runs = load(a.fixture)
    except (OSError, ValueError, EOFError) as e:
        print("replay_results: %s" % e, file=sys.stderr)
        return 2
    sc = card(runs, a.tolerance)
    if a.json:
        print(json.dumps(sc, indent=1, sort_keys=True))
    else:
        print("replay of %s" % os.path.basename(a.fixture))
        for k, label in LABELS:
            print("  %-70s %d" % (label, sc["counts"][k]))
        print("  %-70s %.6f" % ("USD PAI recorded for all runs", sc["recorded_usd"]))
        print("  %-70s %.6f" % ("USD sum of each session's last reported total", sc["sum_of_last_totals_usd"]))
        for m in sc["mismatch"]:
            print("  MISMATCH %(session)s: recorded %(recorded_sum).6f, claude's last total %(last_reported_total).6f "
                  "(%(runs)d runs)" % m)
    return 1 if sc["mismatch"] else 0


if __name__ == "__main__":
    sys.exit(main())

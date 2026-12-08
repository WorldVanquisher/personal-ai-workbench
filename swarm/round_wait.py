#!/usr/bin/env python3
"""pai round wait [LANE ...] [ROUND.json | --round-file F] [--timeout SECONDS]: wait for headless runs to end.

Reads only: it writes neither ROUND.json nor any lock or heartbeat file. A lane's run is going while its
<work_dir>/headless.beat.json says it has not ended and its launcher is alive, or, when the heartbeat cannot say, while
another process holds <work_dir>/headless.lock (probed with a shared, non-blocking flock that is let go at once; the file is
never created or written). It is over when the lock is free and the heartbeat has `ended_at` (or has no live launcher).

Without a lane name: every lane whose headless run is going now (none: nothing to wait for, exit 0). A lane that is named
and has no run going is reported at once, from its last recorded run.

Each lane gets the lines that end a foreground `pai round launch --headless` (ended, cost, reaped, partial) and whether its
handoff folder holds a DONE file. Exit code: 0 every run ended well; 1 a run failed, ended without a record, or its cost is
UNKNOWN; 2 the wait itself ran out (--timeout) or the command was wrong.
"""
import json
import os
import sys
import time

import round as rnd
import round_headless as rh

POLL = 0.5  # seconds between looks at the heartbeat files


def _pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


def _lock_held(ln):
    """True when another process holds the lane's headless lock. Never creates the file; a shared flock taken and let go."""
    import fcntl
    try:
        f = open(os.path.join(ln.get("work_dir") or "", "headless.lock"), "r")
    except OSError:
        return False
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def going(ln):
    """True while a headless run of the lane is going (see the module text)."""
    beat = rh._beat_of(ln)
    if beat and beat.get("ended_at") is None and _pid_alive(beat.get("launcher_pid")):
        return True
    return _lock_held(ln)


def live_output(ln):
    """The output file of the run the heartbeat says is going, or None (a beat that has ended is of an earlier run)."""
    beat = rh._beat_of(ln)
    return beat.get("output") if beat and beat.get("ended_at") is None else None


def split_targets(a, cfg):
    """(round file, [lane names]): an argument that ends in .json or is a folder with a ROUND.json is the round file."""
    lanes, explicit = [], a.round_file
    for t in a.targets or []:
        p = rnd.expand(t)
        if t.endswith(".json") or os.path.isfile(os.path.join(p, "ROUND.json")):
            if explicit:
                raise rnd.RoundError("two round files given (%s and %s)" % (explicit, t))
            explicit = t
        else:
            lanes.append(t)
    return rnd.find_round(explicit, cfg=cfg), lanes


def last_run(ln, output=None):
    """The newest `headless` event of the lane in ROUND.json (the one whose output is `output` when that is known)."""
    evs = [e for e in ln.get("events") or [] if isinstance(e, dict) and e.get("kind") == "headless"]
    if output:  # a run that was seen going and left no record (killed): not the record of an earlier run
        evs = [e for e in evs if e.get("output") == output]
    return evs[-1] if evs else None


def summary(r, ln, output=None):
    """(lines, ok) for a lane whose run has ended: read from ROUND.json, the same text a foreground launch ends with."""
    ev = last_run(ln, output)
    lines = ["lane %s" % ln["name"]]
    if ev is None:
        lines.append("  ended    no run is recorded in ROUND.json (the run was killed, or none was made)")
        ok = False
    else:
        h = ln.get("headless") or {}
        cost = ev.get("cost_usd")
        lines += rh.end_lines(ev, cost, h)
        ok = not ev.get("failed") and cost is not None
        if ev.get("failed"):
            lines.append("  NOT OK   read %s" % ev.get("output"))
        if cost is None:
            lines.append("  NOT OK   the cost of this run is UNKNOWN")
    done = os.path.isfile(os.path.join(ln.get("handoff_dir") or "", "DONE"))
    lines.append("  handoff  DONE %s (%s)" % ("present" if done else "not there", ln.get("handoff_dir")))
    return lines, ok


def main(a, cfg, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    if a.timeout is not None and (not 0 <= a.timeout < float("inf")):
        raise rnd.RoundError("--timeout %r: a number of seconds, 0 or more" % (a.timeout,))
    path, names = split_targets(a, cfg)
    r = rnd.load_round(path)
    by = {ln["name"]: ln for ln in r["lanes"]}
    for n in names:
        rnd.lane(r, n)  # unknown name: a RoundError that lists the lanes
    names = names or [n for n, ln in by.items() if going(ln)]
    if not names:
        log("pai round wait: no headless run is going")
        return 0
    deadline = None if a.timeout is None else time.time() + a.timeout
    outputs = {n: live_output(by[n]) for n in names}  # which run each lane was seen with
    pending, bad = list(dict.fromkeys(names)), False
    log("pai round wait %s%s" % (" ".join(pending), "" if deadline is None else "  (timeout %g s)" % a.timeout))
    while True:
        for n in list(pending):
            if going(by[n]):
                continue
            pending.remove(n)
            r2 = rnd.load_round(path)  # the run's record is written before it lets go of the lock
            by[n] = rnd.lane(r2, n)
            lines, ok = summary(r2, by[n], outputs[n])
            bad = bad or not ok
            for line in lines:
                log(line)
        if not pending:
            return 1 if bad else 0
        if deadline is not None and time.time() >= deadline:
            log("pai round wait: timeout; still going: %s" % ", ".join(pending))
            return 2
        for n in pending:  # the run may have started after the wait did: keep its output file for the summary
            outputs[n] = outputs[n] or live_output(by[n])
        time.sleep(POLL if deadline is None else max(0.0, min(POLL, deadline - time.time())))

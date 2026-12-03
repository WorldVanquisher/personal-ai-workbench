"""pai round pause / resume: finish what is running, open nothing new, and be able to pick the round up again (A18).

    pai round pause [ROUND.json] [--now] [--write]    preview, or pause
    pai round resume [ROUND.json] [--write]           preview, or resume

Preview unless --write. `pause --write` records the pause in ROUND.json (`pause`: paused, paused_at, mode, pending,
done, resume_plan, stopped) and logs one line. While it is recorded:
  - `launch --write` (also --headless), `inject` (not --dry-run, not --clear-draft), `next --send` and `new --write`
    into this round are refused; a send that was already waiting for its lane sends nothing. Previews and read-only
    commands work and say that the round is paused;
  - nothing is sent to a lane that is working: it finishes, seals and is collected as usual;
  - `status --watch`, the one repeating job PAI has, keeps refreshing while a lane is still working, then writes the
    notes once more and holds until the round is resumed. PAI installs no timer: anything of your own (cron, a service
    manager, a keep-awake) is yours to stop.
`--now` also runs `pai round stop` (swarm/round_stop.py, with all its checks) for every lane whose Claude is running.
It therefore ends only sealed, idle sessions: a working lane is never interrupted or killed; it is listed as NOT STOPPED.
`resume --write` ends the pause (the dispatch commands and the watch work again) and prints the recorded order with the
command for each lane as it is now. It starts and sends nothing by itself. Both commands can be repeated: pausing a
paused round or resuming a running one writes nothing.
"""
import fcntl

import round as rnd
import round_status as rs

WORKING = ("running", "queued", "blocked-on-dialog")
ORDER = ("accept", "wait", "send", "restart", "start")


def record(r):
    """The round's pause record while it is paused, else None."""
    p = r.get("pause")
    return p if isinstance(p, dict) and p.get("paused") else None


def current(r):
    """record() of ROUND.json as it is on disk now: `r` may have been read before the pause."""
    return record(rnd.load_round(r["_path"]) if r.get("_path") else r)


def why_refused(r, rec, what):
    return ("REFUSED: round %s is paused (since %s): %s opens new work. pai round resume --write ends the pause "
            "(pai round status shows it)" % (r.get("round"), rec.get("paused_at"), what))


def refuse(r, what):
    rec = current(r)
    if rec:
        raise rnd.RoundError(why_refused(r, rec, what))


def preview_note(r, what, log):
    """The line a preview or dry run adds while the round is paused."""
    rec = record(r)
    if rec:
        log("  paused   since %s: %s would be refused until pai round resume --write" % (rec.get("paused_at"), what))


# -- what the lanes are doing ------------------------------------------------------------------
def working(row):
    return row.get("state") in WORKING or bool(row.get("busy")) or bool((row.get("headless") or {}).get("running"))


def counts(row):
    q = row.get("queue") or {}
    return {k: q[k] for k in ("done", "prototype", "blocked", "owner-only", "doing", "todo") if k in q} or None


def facts(ln, row):
    import round_stop
    ok, _ = round_stop.sealed(ln)
    cp = (row.get("checkpoint") or {}).get("name")
    q = row.get("queue") or {}
    headless = bool(ln.get("headless")) or any(e.get("kind") == "headless-start" for e in ln.get("events") or [])
    started = bool(cp) or headless or any(e.get("kind") == "launch" for e in ln.get("events") or []) or \
        any(q.get(k) for k in ("done", "prototype", "doing", "blocked")) or bool(row.get("agent_pid"))
    return {"working": working(row), "sealed": ok, "checkpoint": cp, "started": bool(started), "headless": headless,
            "live": bool(row.get("agent_pid")), "done": not working(row) and ok and not q.get("doing")}


def _send_command(ln):
    import round_launch as rl
    if rl.latest_restart(ln)[0]:
        return "pai round next %s --send" % ln["name"]
    return "pai round inject %s --file FILE   (no RESTART.md: write the message yourself)" % ln["name"]


def _start_again(ln, row, f):
    """The commands that give a lane with earlier work its next message."""
    if f["live"] and row.get("fresh") and not f["checkpoint"]:  # on the start screen: it never got its prompt
        return ["pai round launch %s --paste-prompt --write" % ln["name"]]
    if f["live"]:
        return [_send_command(ln)]
    if f["headless"]:
        return ["pai round launch %s --headless --resume --max-budget-usd N --write   (N: the owner's number)" % ln["name"]]
    return ["pai round launch %s --write" % ln["name"], _send_command(ln)]


def _more(f, row):
    """Why a lane with a finished block still has work, or None: todo items, or (no queue) a checkpoint not named final."""
    q = row.get("queue")
    if q:
        return "%d item(s) still todo" % q["todo"] if q.get("todo") else None
    return None if f["checkpoint"].startswith(("final", "cp-final")) else "%s is not a final checkpoint" % f["checkpoint"]


def step(ln, row):
    """What resuming this lane takes, from its state now: {"lane", "action", "why", "commands"}."""
    f = facts(ln, row)
    name = ln["name"]
    if f["working"]:
        why = "Claude waits on a dialog (%s): only the owner answers it" % row.get("dialog") \
            if row.get("state") == "blocked-on-dialog" else "still working: let it finish, then collect"
        action, commands = "wait", ["pai round status", "pai round collect --write"]
    elif f["done"]:
        more = _more(f, row)
        action, why = "accept", "%s is sealed%s" % (f["checkpoint"], "; " + more if more else "")
        commands = ["pai round collect --accept --lane %s" % name] + (_start_again(ln, row, f) if more else [])
    elif f["started"]:
        action = "send" if f["live"] else "restart"
        why = "unfinished: %s" % ("no sealed checkpoint" if not f["sealed"] else "the queue has an item in progress")
        if row.get("state") == "owner-draft":
            why += "; the input box holds unsent text"
        commands = _start_again(ln, row, f)
    else:
        action, why, commands = "start", "never started", ["pai round launch %s --paste-prompt --write" % name]
    return {"lane": name, "action": action, "why": why, "commands": commands}


def pending_and_done(r, rows):
    pending, done = [], []
    for ln, row in zip(r["lanes"], rows):
        f = facts(ln, row)
        if f["working"]:
            state = "headless run" if (row.get("headless") or {}).get("running") else row.get("state")
            pending.append({"lane": ln["name"], "state": state, "queue": counts(row)})
        elif f["done"]:
            done.append({"lane": ln["name"], "checkpoint": f["checkpoint"], "queue": counts(row)})
    return pending, done


def resume_plan(r, rows):
    """The order to resume in: accept what is finished, wait for what still works, then continue and start lanes."""
    steps = [step(ln, row) for ln, row in zip(r["lanes"], rows)]
    steps.sort(key=lambda s: ORDER.index(s["action"]))  # stable: ROUND.json's order within a kind
    return [dict(s, order=i) for i, s in enumerate(steps, 1)]


def status_fields(r, rows):
    """The pause fields of `pai round status --json`: pending and done as the lanes are now, the order as recorded."""
    rec = record(r)
    if not rec:
        return {"paused": False, "paused_at": None, "pending": [], "done": [], "resume_plan": [], "pause": r.get("pause")}
    pending, done = pending_and_done(r, rows)
    return {"paused": True, "paused_at": rec.get("paused_at"), "pending": pending, "done": done,
            "resume_plan": rec.get("resume_plan") or [], "pause": rec}


def status_line(r, rows):
    """The line `pai round status` prints under the header while paused, or None."""
    rec = record(r)
    if not rec:
        return None
    names = [x["lane"] for x in pending_and_done(r, rows)[0]]
    return "  PAUSED since %s%s: %s; resume: pai round resume (preview), --write" % (
        rec.get("paused_at"), " (--now)" if rec.get("mode") == "now" else "",
        "still working: %s" % ", ".join(names) if names else "no lane is working")


# -- writing -----------------------------------------------------------------------------------
def _update(r, change):
    """Locked read-modify-write of ROUND.json (the pattern of round_launch.record_event). change(cur) returns False to
    leave the file alone."""
    path = r["_path"]
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = rnd.load_round(path)
        if change(cur) is not False:
            rnd.write_atomic(path, rnd.dump_round(cur))
    r.clear()
    r.update(rnd.load_round(path))


def _log_decision(r, decision, why, log):
    try:
        import round_board
        round_board.log_decision(r, decision, why)
        log("  logged   COORDINATOR-LOG.md")
    except Exception as e:  # noqa: BLE001  the record is written; a missing log line is reported, not fatal
        log("  not logged to COORDINATOR-LOG.md: %s" % e)


def _snapshot(r, rows):
    pending, done = pending_and_done(r, rows)
    return {"pending": pending, "done": done, "resume_plan": resume_plan(r, rows)}


def _names(xs):
    return ", ".join(x["lane"] for x in xs) or "none"


def stop_lanes(r, rows, write, wait, exit_wait, log):
    """`pai round stop` for every lane whose Claude runs. -> (names stopped, names not stopped)."""
    import round_stop
    stopped, kept = [], []
    for ln, row in zip(r["lanes"], rows):
        if (row.get("headless") or {}).get("running"):
            log("  NOT STOPPED: lane %s has a headless run going; it ends by itself (its budget cap or --timeout), or "
                "Ctrl-C the command that runs it" % ln["name"])
            kept.append(ln["name"])
        if not row.get("agent_pid"):
            continue
        try:
            code = round_stop.stop(r, ln, write, wait, exit_wait, log)
        except rnd.RoundError as e:
            log("  NOT STOPPED: lane %s: %s" % (ln["name"], e))
            code = 1
        (stopped if code == 0 else kept).append(ln["name"])
    return stopped, kept


def _summary(rec, rows, r, log):
    pending, done = pending_and_done(r, rows)
    log("summary: paused since %s. Nothing new is dispatched until pai round resume --write." % rec.get("paused_at"))
    log("  still working: %s%s" % (_names(pending), "; let them finish, then pai round collect --write" if pending else ""))
    left, over, open_ = [], [], []
    for ln, row in zip(r["lanes"], rows):
        f = facts(ln, row)
        if f["working"]:
            continue
        if not f["done"]:
            open_.append("%s (%s)" % (ln["name"], "unfinished" if f["started"] else "never started"))
        elif _more(f, row):
            left.append("%s (%s)" % (ln["name"], _more(f, row)))
        else:
            over.append(ln["name"])
    log("  finished and sealed: %s" % (", ".join(over) or "none"))
    log("  sealed a block, work left: %s" % (", ".join(left) or "none"))
    log("  not working, not sealed: %s" % (", ".join(open_) or "none"))
    log("  to resume (order recorded at the pause): %s" % ("; ".join("%d. %s %s" % (s["order"], s["action"], s["lane"]) for s in rec["resume_plan"])
                             or "no lanes"))
    log("  outside PAI: stop your own timers (cron, services, keep-awake); PAI installs none")


def pause(r, now=False, write=False, wait=10.0, exit_wait=30.0, log=print):
    if r.get("status", "open") != "open":
        raise rnd.RoundError("REFUSED: round %s is %s; only an open round is paused" % (r["round"], r.get("status")))
    log("pai round pause %s%s%s" % (r["round"], " --now" if now else "", "" if write else "  (preview: add --write)"))
    rows = rs.status(r)
    old = record(r)
    if old:
        log("  already paused since %s%s" % (old.get("paused_at"), "" if now else "; nothing to write"))
        if not now:
            _summary(old, rows, r, log)
            return 0
    snap = _snapshot(r, rows)
    if not old:
        log("  block    launch, inject, next --send and new --write for this round, from the moment this is written")
        log("  working  %s%s" % (_names(snap["pending"]), "" if now or not snap["pending"] else
                               " (nothing is sent to them; they finish and are collected)"))
        log("  finished %s" % _names(snap["done"]))
        log("  watch    pai round status --watch holds once no lane is working, until resume")
        for s in snap["resume_plan"]:
            log("  resume   %d. %s %s: %s" % (s["order"], s["action"], s["lane"], s["why"]))
    if not write:
        if now:
            return 1 if stop_lanes(r, rows, False, wait, exit_wait, log)[1] else 0
        return 0
    if not old:
        new = dict(snap, paused=True, paused_at=rnd.now(), mode="finish-block", stopped=[])
        wrote = []

        def first(cur):
            if record(cur):
                return False  # someone else paused it just now: one record
            cur["pause"] = new
            wrote.append(True)

        _update(r, first)  # written before anything is stopped: dispatch is blocked from here on
        if wrote:
            log("  paused   recorded in %s" % r["_path"])
            _log_decision(r, "pause round %s" % r["round"], "pai round pause%s; working: %s" % (
                " --now" if now else "", _names(snap["pending"])), log)
    code = 0
    if now:
        stopped, kept = stop_lanes(r, rows, True, wait, exit_wait, log)
        code = 1 if kept else 0
        if stopped:
            r.update(rnd.load_round(r["_path"]))
            rows = rs.status(r)
            after = _snapshot(r, rows)

            def stops(cur):
                rec = record(cur)
                if not rec:
                    return False
                cur["pause"] = dict(rec, **after, mode="now", stopped=(rec.get("stopped") or []) + stopped)

            _update(r, stops)
            if old:
                _log_decision(r, "pause --now: stopped lane(s) %s" % ", ".join(stopped), "round %s was already paused" % r["round"], log)
        else:
            rows = rs.status(r)
            if not old:
                _update(r, lambda cur: cur["pause"].update(mode="now") if record(cur) else False)
        if kept:
            log("  NOT STOPPED: session(s) still open: %s. pai round stop ends only a sealed, idle one and never interrupts "
                "a working lane; after it seals, pai round pause --now --write again" % ", ".join(kept))
    rec = record(r)
    if rec:
        _summary(rec, rows, r, log)
    return code


def resume(r, write=False, log=print):
    log("pai round resume %s%s" % (r["round"], "" if write else "  (preview: add --write)"))
    rec = record(r)
    if not rec:
        log("  not paused; nothing to resume")
        return 0
    rows = rs.status(r)
    now = {ln["name"]: step(ln, row) for ln, row in zip(r["lanes"], rows)}
    log("  paused   since %s (%s)" % (rec.get("paused_at"), rec.get("mode")))
    if write:
        done = []

        def end(cur):
            have = record(cur)
            if not have:
                return False
            cur["pause"] = dict(have, paused=False, resumed_at=rnd.now())
            done.append(True)

        _update(r, end)
        if done:
            log("  resumed  launch, inject, next --send and new --write work again; pai round status --watch refreshes "
                "again on its next tick")
            _log_decision(r, "resume round %s" % r["round"], "pai round resume; paused since %s" % rec.get("paused_at"), log)
    log("next, in the order recorded at the pause (commands as the lanes are now; none is run for you):")
    order = [s["lane"] for s in rec.get("resume_plan") or [] if s.get("lane") in now]
    order += [n for n in now if n not in order]
    for i, name in enumerate(order, 1):
        s = now[name]
        log("  %d. %s %s: %s" % (i, s["action"], name, s["why"]))
        for c in s["commands"]:
            log("       %s" % c)
    if rec.get("stopped"):
        log("  stopped by --now: %s" % ", ".join(rec["stopped"]))
    log("  outside PAI: turn your own timers back on")
    return 0


def main(a, r, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    if a.cmd == "pause":
        return pause(r, a.now, a.write, a.wait, a.exit_wait, log)
    return resume(r, a.write, log)

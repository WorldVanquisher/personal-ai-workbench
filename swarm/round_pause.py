"""pai round pause / resume: finish what is running, open nothing new, and be able to pick the round up again (A18).

    pai round pause [ROUND.json] [--now] [--no-stop-message] [--write]    preview, or pause
    pai round resume [ROUND.json] [--write]                               preview, or resume

Preview unless --write. `pause --write` records the pause in ROUND.json (`pause`: paused, paused_at, mode, pending,
done, resume_plan, stopped, stop_message) and logs one line. While it is recorded:
  - `launch --write` (also --headless), `inject` (not --dry-run, not --clear-draft), `next --send` and `new --write`
    into this round are refused. Previews and read-only commands work and say that the round is paused;
  - each lane that is working when the pause is written, with a Block still ahead of it or a message sent to it since
    its newest checkpoint, is sent STOP_TEXT once, through the same guarded paste as
    `pai round inject` (queued by a busy Claude): finish the current Block, seal, stop and wait. It is a request: nothing
    makes the worker obey it. A lane that cannot take it (a draft in the box, a dialog, a headless run) is recorded as
    such; the pause holds anyway and the exit code is 1. --no-stop-message sends nothing. A repeated pause sends nothing;
  - the lane is then collected as usual;
  - `status --watch`, the one repeating job PAI has, keeps refreshing while a lane is still working, then writes the
    notes once more and holds until the round is resumed. PAI installs no timer: anything of your own (cron, a service
    manager, a keep-awake) is yours to stop.
  - the budget line (`[budget] pause_at_usd`, round_collect.pause_if_over) writes the same pause with `reason` "budget" and
    `trigger` (total_usd, threshold_usd, unknown_cost_runs).
`--now` also runs `pai round stop` (swarm/round_stop.py, with all its checks) for every lane whose Claude is running,
except a lane with an item in progress in its queue. It therefore ends only sealed, idle sessions: a working lane is never interrupted or killed; it is listed as NOT STOPPED.
`resume --write` ends the pause (the dispatch commands and the watch work again) and prints the recorded order with the
command for each lane as it is now. When the round's spending is already over a `[budget] pause_at_usd` line that has not fired, resume (preview and
`--write`) says so: the next recorded run or write-mode `pai round budget` pauses the round again. It starts and sends nothing by itself. Both commands can be repeated: pausing a
paused round or resuming a running one writes nothing.

The dispatch lock (`ROUND.json.dispatch.lock`, flock, so a process that dies lets go of it) is held by every command
that opens new work from its last look at the pause until the session is started or Enter is pressed (a headless run:
until claude is started), and by pause and resume while they write. So nothing is started or sent after a pause is
written; a pause that finds a command holding it waits (--lock-wait, then an error naming the holder) and records that
lane. It covers `pai round` commands only, on one machine.
"""
import collections
import contextlib
import json
import os
import time

import round as rnd
import round_status as rs

WORKING = ("running", "queued", "blocked-on-dialog")
ORDER = ("accept", "wait", "send", "restart", "start")
LOCK_WAIT = 60.0  # seconds a command waits for the dispatch lock
LOCK_POLL = 0.05
STOP_KIND = "pause-stop"
STOP_TEXT = ("【PAI 停下指令】这一轮已暂停（pai round pause）。做完你手上正在做的这一个 Block，按本线 prompt 的停止步骤收尾："
             "封存这个 Block 的 checkpoint（pai handoff seal），写 RESTART.md，最终回复第一句写明停在哪个 checkpoint、下一个是哪个 ID。"
             "然后停下等待，不要开始下一个 Block。手上没有正在做的 Block 就直接停下。queue 里还有 todo 是正常的，不要因此写 final。")


# -- the dispatch lock -------------------------------------------------------------------------
def lock_path(r):
    return r["_path"] + ".dispatch.lock"


def _holder(path):
    """The note the holder of the lock wrote in it, or {}."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.loads(f.read())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _holder_text(d):
    if not d:
        return "another process (it left no note)"
    return "%s%s (pid %s, since %s)" % (d.get("what"), ", lane %s" % d["lane"] if d.get("lane") else "", d.get("pid"),
                                        d.get("since"))


@contextlib.contextmanager
def dispatch_lock(r, what, lane=None, timeout=None, refused="nothing was started or sent", waited_for=None):
    """Hold the round's dispatch lock. Yields a function that lets go early. Not re-entrant: a caller that holds it must
    not ask again. A round without a file (`_path`) has nothing to lock. `waited_for`, a list, gets the note of every
    holder seen while waiting."""
    if not r.get("_path"):
        yield lambda: None
        return
    import fcntl  # POSIX only, imported where it is used (as in round_launch), so importers of this module load on Windows
    path = lock_path(r)
    timeout = LOCK_WAIT if timeout is None else max(0.0, timeout)
    f = open(path, "a", encoding="utf-8")
    held = [False]

    def release():
        if held[0]:
            held[0] = False
            try:
                f.truncate(0)
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    try:
        deadline = time.time() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                d = _holder(path)
                if waited_for is not None and d and d not in waited_for:
                    waited_for.append(d)
                if time.time() >= deadline:
                    raise rnd.RoundError("REFUSED: %s: waited %gs for the round's dispatch lock (%s), held by %s; %s" % (
                        what, timeout, path, _holder_text(_holder(path)), refused))
                time.sleep(LOCK_POLL)
        held[0] = True
        f.truncate(0)
        f.write(json.dumps({"pid": os.getpid(), "what": what, "lane": lane, "since": rnd.now()}))
        f.flush()
        yield release
    finally:
        try:
            release()
        finally:
            f.close()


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


def nothing_left(ln, row):
    """A lane whose newest checkpoint is sealed with nothing after it: no item in progress, none todo (without a queue:
    a final checkpoint). Unless it was sent a message since (new_work_since_checkpoint), it has no next Block, so it is
    not asked to stop, even while its Claude still writes."""
    import round_stop
    if (row.get("queue") or {}).get("doing"):
        return False
    cp = (row.get("checkpoint") or {}).get("name")
    return bool(cp) and round_stop.sealed(ln)[0] and not _more({"checkpoint": cp}, row)


def new_work_since_checkpoint(ln):
    """Was this lane handed a message (`inject`, `next --send`) since its newest checkpoint was sealed? Rework sent
    after a final checkpoint is on record only here. A message from before the seal does not count."""
    cp = rs.latest_checkpoint(ln.get("handoff_dir") or "")
    if not cp:
        return False
    seal = os.path.join(cp["path"], "SEAL.json")
    try:
        with open(seal, encoding="utf-8") as f:
            at = json.load(f).get("sealed_at")
        at = str(at) if at else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(seal)))
    except (OSError, ValueError, AttributeError):
        return True  # when it cannot be told, asking is the harmless side
    return any(e.get("kind") in ("inject", "next") and e.get("state") in ("sent", "typed", "unknown")
               and str(e.get("at")) >= at for e in ln.get("events") or [])


def to_ask(ln, row):
    """Is this lane sent the stop request?"""
    return working(row) and (not nothing_left(ln, row) or new_work_since_checkpoint(ln))


def facts(ln, row):
    import round_stop
    ok, _ = round_stop.sealed(ln)
    cp = (row.get("checkpoint") or {}).get("name")
    q = row.get("queue") or {}
    headless = bool(ln.get("headless")) or any(e.get("kind") == "headless-start" for e in ln.get("events") or [])
    started = bool(cp) or headless or any(e.get("kind") == "launch" for e in ln.get("events") or []) or \
        any(q.get(k) for k in ("done", "prototype", "doing", "blocked")) or bool(row.get("agent_pid"))
    import round_wait  # a headless lane hands in with DONE after a clean run, not with a sealed checkpoint
    hs = round_wait.hl_state(ln) if headless else None
    handed_in = bool(hs) and hs["state"] == "done" and not q.get("doing")  # DONE with an item still `doing`: not finished
    return {"working": working(row), "sealed": ok, "checkpoint": cp, "started": bool(started), "headless": headless,
            "live": bool(row.get("agent_pid")), "handed_in": handed_in,
            "done_file": bool(hs) and hs["state"] == "done",
            "done": not working(row) and (handed_in or (ok and not q.get("doing")))}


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
        return ["pai round launch %s --headless --detach --write   (--max-budget-usd N unless round.toml has one; --resume goes on "
                "in the last session; pai round wait %s waits for it)" % (ln["name"], ln["name"])]
    return ["pai round launch %s --write" % ln["name"], _send_command(ln)]


def _more(f, row):
    """Why a lane with a finished block still has work, or None: todo items, or (no queue) a checkpoint not named final."""
    q = row.get("queue")
    if q:
        return "%d item(s) still todo" % q["todo"] if q.get("todo") else None
    return None if f["checkpoint"].startswith(("final", "cp-final")) else "%s is not a final checkpoint" % f["checkpoint"]


def step(ln, row, headless_round=False):
    """What resuming this lane takes, from its state now: {"lane", "action", "why", "commands"}. HEADLESS_ROUND: another lane
    of the round ran headless, so a lane that never started is started headless too (as `pai round launch` of a batch does)."""
    f = facts(ln, row)
    name = ln["name"]
    q_doing = (row.get("queue") or {}).get("doing") or 0
    if f["working"]:
        why = "Claude waits on a dialog (%s): only the owner answers it" % row.get("dialog") \
            if row.get("state") == "blocked-on-dialog" else "still working: let it finish, then collect"
        action, commands = "wait", ["pai round status", "pai round collect --write"]
    elif f["done"] and f["handed_in"]:
        action, why = "accept", "a headless run ended cleanly and DONE is there"
        commands = ["pai round collect --accept --lane %s" % name]
    elif f["done"]:
        more = _more(f, row)
        action, why = "accept", "%s is sealed%s" % (f["checkpoint"], "; " + more if more else "")
        commands = ["pai round collect --accept --lane %s" % name] + (_start_again(ln, row, f) if more else [])
    elif f["started"]:
        action = "send" if f["live"] else "restart"
        why = "unfinished: %s" % ("DONE is there, but the queue has %d item(s) still doing" % q_doing if f["done_file"]
                                  else "no sealed checkpoint" if not f["sealed"] else "the queue has an item in progress")
        if row.get("state") == "owner-draft":
            why += "; the input box holds unsent text"
        commands = _start_again(ln, row, f)
    else:
        action, why = "start", "never started"
        commands = ["pai round launch %s --headless --detach --write   (--max-budget-usd N unless round.toml has one; pai round wait %s "
                    "waits for it)" % (name, name)] if headless_round else ["pai round launch %s --paste-prompt --write" % name]
    return {"lane": name, "action": action, "why": why, "commands": commands}


# -- dispatches a pause had to wait for --------------------------------------------------------
def dispatch_events(r):
    """How often each dispatch is on record: {(lane, event as JSON): count}. A start or a send that reached its lane,
    or may have (state unknown)."""
    seen = collections.Counter()
    for ln in r["lanes"]:
        for e in ln.get("events") or []:
            kind, state = e.get("kind"), e.get("state")
            if kind == "headless-start" or (kind == "launch" and state == "started") or \
                    (kind in ("prompt", "inject", "next") and state in ("sent", "unknown")):
                seen[(ln["name"], json.dumps(e, sort_keys=True))] += 1
    return seen


def just_dispatched(before, after):
    """{lane: "sent" | "started"} for the dispatches recorded between two dispatch_events()."""
    out = {}
    for (name, text), n in after.items():
        if n > before.get((name, text), 0):
            e = json.loads(text)
            if e.get("kind") in ("prompt", "inject", "next"):
                out[name] = "sent"
            else:
                out.setdefault(name, "started")
    return out


def dispatched_by(r, holders):
    """The same for the commands a pause waited for, from their notes: a dispatch of their lane recorded since they took
    the lock. It covers one that had written its record before the pause began to wait."""
    out = {}
    for d in holders:
        for ln in r["lanes"]:
            if ln["name"] == d.get("lane"):
                recent = [e for e in ln.get("events") or [] if str(e.get("at")) >= str(d.get("since"))]
                out.update(just_dispatched(collections.Counter(), dispatch_events({"lanes": [dict(ln, events=recent)]})))
    return out


def mark_sent(r, rows, dispatched):
    """A lane that was handed a message while the pause waited counts as working, also when its screen does not show it
    yet."""
    return [dict(row, busy=True) if dispatched.get(ln["name"]) == "sent" and not working(row) else row
            for ln, row in zip(r["lanes"], rows)]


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
    import round_wait
    hl = round_wait.hl_any(r)
    steps = [step(ln, row, hl) for ln, row in zip(r["lanes"], rows)]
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


def order_text(plan):
    return "; ".join("%d. %s %s" % (s["order"], s["action"], s["lane"]) for s in plan or []) or "no lanes"


def reason_text(rec):
    """' (budget: 5.2000 USD, line 5 USD)' for a pause the budget line wrote, else ''."""
    t = rec.get("trigger") if rec.get("reason") == "budget" else None
    if not isinstance(t, dict):
        return ""
    return " (budget: %.4f USD, line %g USD)" % (t.get("total_usd") or 0, t.get("threshold_usd") or 0)


def status_lines(r, rows):
    """The lines `pai round status` prints under the header while paused, else none."""
    rec = record(r)
    if not rec:
        return []
    pending, done = pending_and_done(r, rows)
    names = [x["lane"] for x in pending]
    return ["  PAUSED since %s%s%s: %s; pai round resume previews, pai round resume --write ends the pause" % (
                rec.get("paused_at"), " (--now)" if rec.get("mode") == "now" else "", reason_text(rec),
                "still working: %s" % ", ".join(names) if names else "no lane is working"),
            "    finished: %s" % (", ".join("%s (%s)" % (x["lane"], x["checkpoint"]) for x in done) or "none"),
            "    resume order: %s (recorded at the pause)" % order_text(rec.get("resume_plan"))]


# -- writing -----------------------------------------------------------------------------------
def _update(r, change):
    """Locked read-modify-write of ROUND.json (the pattern of round_launch.record_event). change(cur) returns False to
    leave the file alone."""
    import fcntl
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


def _snapshot(r, rows, dispatched=None):
    pending, done = pending_and_done(r, rows)
    listed = {x["lane"] for x in pending}
    for ln, row in zip(r["lanes"], rows):  # started while the pause waited, and not yet seen working
        if ln["name"] in (dispatched or {}) and ln["name"] not in listed:
            pending.append({"lane": ln["name"], "state": "just started", "queue": counts(row)})
    done = [x for x in done if x["lane"] not in {p["lane"] for p in pending}]
    return {"pending": pending, "done": done, "resume_plan": resume_plan(r, rows)}


# -- the stop request --------------------------------------------------------------------------
def send_stop(r, ln, row, wait, log):
    """STOP_TEXT into one working lane, with the checks and records of `pai round inject`. -> the entry for the pause
    record: {"lane", "state": sent | not-sent | unknown, "detail", "queued", "at"}. Never raises for a failed send."""
    import hashlib
    import round_launch as rl
    entry = {"lane": ln["name"], "state": "not-sent", "queued": False}
    said = []

    def keep(line):
        said.append(line.strip())
        log(line)

    key = "%s:%s" % (STOP_KIND, hashlib.sha256(STOP_TEXT.encode("utf-8")).hexdigest()[:16])
    try:
        if (row.get("headless") or {}).get("running"):
            keep("  NOT SENT: a headless run takes no message; it goes on until it ends (its budget cap or --timeout)")
        else:
            tmux = rl.tmux_for()
            if not tmux.bin:
                raise rnd.RoundError("tmux is not installed")
            before = rl.load_records(ln)["entries"].get(key)
            code = rl.deliver(tmux, ln, STOP_TEXT, STOP_KIND, enter=True, wait=wait, log=keep, queue_ok=True, r=r,
                              again=True)  # `again`: an earlier pause of this round sent the same words
            after = rl.load_records(ln)["entries"].get(key)
            if code == 0:
                entry.update(state="sent", queued=row.get("state") in ("running", "queued") or bool(row.get("busy")))
            elif after != before and after and after.get("state") != "typed":
                entry["state"] = "unknown"
    except Exception as e:  # noqa: BLE001  the pause stands whatever happens to the message
        started = (rl.load_records(ln)["entries"].get(key) or {}).get("state") in ("sending", "typed")
        entry["state"] = "unknown" if started else "not-sent"
        keep("  NOT CONFIRMED: %s: %s" % (type(e).__name__, e))
    entry.update(detail=said[-1] if said else "", at=rnd.now())
    return entry


def _stop_lines(rec, log):
    sm = rec.get("stop_message")
    if not sm:
        return
    if not sm.get("requested"):
        log("  stop request: none (--no-stop-message); a working lane goes on as its prompt says")
        return
    lanes = sm.get("lanes") or []
    if not lanes:
        log("  stop request: no lane was working with a Block still ahead of it; nothing was sent")
    sent = [x["lane"] for x in lanes if x["state"] == "sent"]
    if sent:
        log("  stop request sent to %s: finish the current Block, seal, stop. A request: look at pai round status to see "
            "whether the lane does" % ", ".join(sent))
    for x in lanes:
        if x["state"] != "sent":
            log("  stop request %s to %s: %s" % ("NOT SENT" if x["state"] == "not-sent" else "NOT CONFIRMED",
                                                 x["lane"], x.get("detail")))


def _names(xs):
    return ", ".join(x["lane"] for x in xs) or "none"


UNSEALED = "  NOT STOPPED: the worker has not sealed a checkpoint"  # the line `pai round stop` prints (round_stop.py)


def _paused_say(log):
    """`pai round stop` tells to ask an unsealed lane to seal. Inside a pause that cannot be done: launch, inject and
    next --send are refused, so say what can (a18 review R8)."""
    def say(msg):
        if msg.startswith(UNSEALED):
            msg = (UNSEALED + ". While the round is paused a message to it is refused: pai round resume --write, ask it "
                   "to seal (pai handoff seal), then pause --now --write again; or stop it yourself")
        log(msg)
    return say


def stop_lanes(r, rows, write, wait, exit_wait, log, just=()):
    """`pai round stop` for every lane whose Claude runs. -> (names stopped, names not stopped). `just`: lanes that were
    handed a message while the pause waited; they are left open, their screen may not show the work yet."""
    import round_stop
    stopped, kept = [], []
    for ln, row in zip(r["lanes"], rows):
        if (row.get("headless") or {}).get("running"):
            log("  NOT STOPPED: lane %s has a headless run going; it ends by itself (its budget cap or --timeout), or "
                "Ctrl-C the command that runs it" % ln["name"])
            kept.append(ln["name"])
        if not row.get("agent_pid"):
            continue
        if ln["name"] in just:
            log("  NOT STOPPED: lane %s was handed a message as the pause was written" % ln["name"])
            kept.append(ln["name"])
            continue
        if (row.get("queue") or {}).get("doing"):  # round stop looks only at the newest seal, which may be older
            log("  NOT STOPPED: lane %s: an item is in progress in its queue; ending the session now would cut off a "
                "block no checkpoint covers" % ln["name"])
            kept.append(ln["name"])
            continue
        try:
            code = round_stop.stop(r, ln, write, wait, exit_wait, _paused_say(log))
        except rnd.RoundError as e:
            log("  NOT STOPPED: lane %s: %s" % (ln["name"], e))
            code = 1
        (stopped if code == 0 else kept).append(ln["name"])
    return stopped, kept


def _summary(rec, rows, r, log):
    pending, done = pending_and_done(r, rows)
    log("summary: paused since %s%s. Nothing new is dispatched until pai round resume --write." % (
        rec.get("paused_at"), reason_text(rec)))
    log("  still working: %s%s" % (_names(pending), "; let them finish, then pai round collect --write" if pending else ""))
    _stop_lines(rec, log)
    left, over, open_ = [], [], []
    for ln, row in zip(r["lanes"], rows):
        f = facts(ln, row)
        if f["working"]:
            continue
        if not f["done"]:
            open_.append("%s (%s)" % (ln["name"], "unfinished" if f["started"] else "never started"))
        elif not f["handed_in"] and _more(f, row):
            left.append("%s (%s)" % (ln["name"], _more(f, row)))
        else:
            over.append(ln["name"])
    log("  finished and sealed: %s" % (", ".join(over) or "none"))
    log("  sealed a block, work left: %s" % (", ".join(left) or "none"))
    log("  not working, not sealed: %s" % (", ".join(open_) or "none"))
    log("  to resume (order recorded at the pause): %s" % order_text(rec["resume_plan"]))
    log("  outside PAI: stop your own timers (cron, services, keep-awake); PAI installs none")


def _plan_lines(r, snap, rows, now, stop_message, write, log):
    log("  block    launch, inject, next --send and new --write for this round, from the moment this is written")
    log("  working  %s" % _names(snap["pending"]))
    asked = [ln["name"] for ln, row in zip(r["lanes"], rows)
             if to_ask(ln, row) and not (row.get("headless") or {}).get("running")]  # a headless run takes no message
    if not stop_message:
        log("  ask      nothing is sent to working lanes (--no-stop-message); they go on as their prompts say")
    elif not write:
        log("  ask      a stop request would be sent to: %s (finish the current Block, seal, stop)" % (", ".join(asked) or "none"))
    log("  finished %s" % _names(snap["done"]))
    log("  watch    pai round status --watch holds once no lane is working, until resume")
    for s in snap["resume_plan"]:
        log("  resume   %d. %s %s: %s" % (s["order"], s["action"], s["lane"], s["why"]))


def _write_pause(r, now, stop_message, wait, lock_wait, log, trigger=None):
    """Record the pause and send the stop requests, all under the dispatch lock. -> (wrote, rows, failed lane names,
    lanes handed a message while this command waited);
    wrote is False when someone else paused the round while this command waited.
    `trigger` (a budget pause, see round_collect.pause_if_over) is recorded as `pause.reason` and `pause.trigger`, and
    its threshold as `budget_pause` of ROUND.json, in the same write as the pause."""
    before = dispatch_events(rnd.load_round(r["_path"]))
    holders = []
    with dispatch_lock(r, "pai round pause --write", timeout=lock_wait, waited_for=holders,
                       refused="the pause was NOT recorded and nothing was written. Run it again when that command has "
                       "ended, or look at that process"):
        r.update(rnd.load_round(r["_path"]))  # after the lock: what the commands we waited for have done
        rows = rs.status(r)
        if record(r):
            log("  already paused since %s: another pause came first" % record(r).get("paused_at"))
            return False, rows, [], set()
        dispatched = dict(dispatched_by(r, holders), **just_dispatched(before, dispatch_events(r)))
        rows = mark_sent(r, rows, dispatched)
        snap = _snapshot(r, rows, dispatched)
        _plan_lines(r, snap, rows, now, stop_message, True, log)
        targets = [(ln["name"], row) for ln, row in zip(r["lanes"], rows) if to_ask(ln, row)] if stop_message else []
        # on record before anything is sent, so a command that dies half-way leaves each lane it owed a request listed
        owed = [{"lane": name, "state": "unknown", "queued": False, "at": None,
                 "detail": "the pause command ended before it recorded this lane's request"} for name, _ in targets]
        new = dict(snap, paused=True, paused_at=rnd.now(), mode="now" if now else "finish-block", stopped=[],
                   stop_message=dict({"requested": bool(stop_message), "lanes": owed},
                                     **({"text": STOP_TEXT} if stop_message else {})))

        if trigger:
            new.update(reason=trigger["reason"], trigger=dict(trigger))

        def first(cur):
            if record(cur):
                return False
            cur["pause"] = new
            if trigger:
                cur["budget_pause"] = {"threshold_usd": trigger["threshold_usd"], "total_usd": trigger["total_usd"],
                                       "at": new["paused_at"]}

        _update(r, first)  # written before anything is sent or stopped: dispatch is blocked from here on
        log("  paused   recorded in %s" % r["_path"])
        _log_decision(r, "pause round %s" % r["round"], "pai round pause%s%s; working: %s" % (
            " --now" if now else "",
            " (budget: %.4f USD reached the %g USD line)" % (trigger["total_usd"], trigger["threshold_usd"]) if trigger else "",
            _names(snap["pending"])), log)
        failed = []
        for name, row in targets:
            log("  stop request for lane %s:" % name)
            entry = send_stop(r, rnd.lane(r, name), row, wait, log)
            if entry["state"] != "sent":
                failed.append(name)

            def add(cur, entry=entry):
                rec = record(cur)
                if not rec:
                    return False
                sm = rec["stop_message"]
                cur["pause"] = dict(rec, stop_message=dict(
                    sm, lanes=[entry if x["lane"] == entry["lane"] else x for x in sm["lanes"]]))

            _update(r, add)
        if targets:
            told = record(r)["stop_message"]["lanes"]
            _log_decision(r, "pause round %s: stop request" % r["round"],
                          ", ".join("%s %s" % (x["lane"], x["state"]) for x in told), log)
        asked = {x["lane"] for x in record(r)["stop_message"]["lanes"] if x["state"] != "not-sent"} if targets else set()
    # --now leaves these open: their screen may not show the work, or the request, yet
    return True, rows, failed, {name for name, how in dispatched.items() if how == "sent"} | asked


def pause(r, now=False, write=False, wait=10.0, exit_wait=30.0, log=print, stop_message=True, lock_wait=None, trigger=None):
    if r.get("status", "open") != "open":
        raise rnd.RoundError("REFUSED: round %s is %s; only an open round is paused" % (r["round"], r.get("status")))
    log("pai round pause %s%s%s" % (r["round"], " --now" if now else "", "" if write else "  (preview: add --write)"))
    rows = rs.status(r)
    old = record(r)
    failed, just = [], set()
    if old:
        log("  already paused since %s%s" % (old.get("paused_at"), "" if now else "; nothing to write or send"))
        if not now:
            _summary(old, rows, r, log)
            return 0
    elif not write:
        _plan_lines(r, _snapshot(r, rows), rows, now, stop_message, False, log)
    if not write:
        if now:
            return 1 if stop_lanes(r, rows, False, wait, exit_wait, log)[1] else 0
        return 0
    if not old:
        wrote, rows, failed, just = _write_pause(r, now, stop_message, wait, lock_wait, log, trigger)
        if not wrote:
            old = record(r)
    code = 1 if failed else 0
    if now:
        stopped, kept = stop_lanes(r, rows, True, wait, exit_wait, log, just)
        code = 1 if kept or failed else 0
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
        if kept:
            log("  NOT STOPPED: session(s) still open: %s. pai round stop ends only a sealed, idle one and never interrupts "
                "a working lane; after it seals, with no item left in progress, pai round pause --now --write again"
                % ", ".join(kept))
    rec = record(r)
    if rec:
        _summary(rec, rows, r, log)
    return code


def over_unfired_line(r, cfg):
    """(total USD, line) when the round's recorded spending is already at `[budget] pause_at_usd` and that line has not
    fired (a manual pause was on when it was crossed): the next recorded run or write-mode `pai round budget` would
    pause the round again. None otherwise, also when the budget cannot be read: resume does not depend on it."""
    try:
        import round_collect
        line = round_collect.pause_line(cfg)[0]
        if line is None:
            return None
        fired = (r.get("budget_pause") or {}).get("threshold_usd")
        if isinstance(fired, (int, float)) and fired >= line:
            return None
        total = round_collect.round_total(r, cfg)[0]
    except Exception:  # noqa: BLE001
        return None
    return (total, line) if total >= line else None


def resume(r, write=False, log=print, lock_wait=None, cfg=None):
    log("pai round resume %s%s" % (r["round"], "" if write else "  (preview: add --write)"))
    rec = record(r)
    if not rec:
        log("  not paused; nothing to resume")
        return 0
    rows = rs.status(r)
    import round_wait
    hl = round_wait.hl_any(r)
    now = {ln["name"]: step(ln, row, hl) for ln, row in zip(r["lanes"], rows)}
    log("  paused   since %s (%s)" % (rec.get("paused_at"), rec.get("mode")))
    if write:
        done = []

        def end(cur):
            have = record(cur)
            if not have:
                return False
            cur["pause"] = dict(have, paused=False, resumed_at=rnd.now())
            done.append(True)

        with dispatch_lock(r, "pai round resume --write", timeout=lock_wait,
                           refused="the pause was NOT ended and nothing was written"):
            _update(r, end)
            rec = (r.get("pause") if done else None) or rec  # with the stop requests of a pause that was still sending
        if done:
            log("  resumed  launch, inject, next --send and new --write work again; pai round status --watch refreshes "
                "again on its next tick")
            _log_decision(r, "resume round %s" % r["round"], "pai round resume; paused since %s" % rec.get("paused_at"), log)
    over = over_unfired_line(r, cfg if cfg is not None else rnd.load_config(None)[0])
    if over:
        log("  budget   %.4f USD is already over the %g USD line ([budget] pause_at_usd), which has not fired: the next "
            "recorded headless run or `pai round budget` pauses the round again. Raise the line first to go on." % over)
    log("next, in the order recorded at the pause (commands as the lanes are now; none is run for you):")
    order = [s["lane"] for s in rec.get("resume_plan") or [] if s.get("lane") in now]
    order += [n for n in now if n not in order]
    for i, name in enumerate(order, 1):
        s = now[name]
        log("  %d. %s %s: %s" % (i, s["action"], name, s["why"]))
        for c in s["commands"]:
            log("       %s" % c)
    lanes = (rec.get("stop_message") or {}).get("lanes") or []
    told = [x["lane"] for x in lanes if x["state"] == "sent"]
    if told:
        log("  stop request had gone to: %s. Such a lane was asked to stop after its Block (also when the message is still "
            "queued); once it is idle, send it its next message" % ", ".join(told))
    unsure = [x["lane"] for x in lanes if x["state"] == "unknown"]
    if unsure:
        log("  stop request NOT CONFIRMED for: %s. It may or may not have arrived: look at the lane" % ", ".join(unsure))
    if rec.get("stopped"):
        log("  stopped by --now: %s" % ", ".join(rec["stopped"]))
    log("  outside PAI: turn your own timers back on")
    return 0


def main(a, r, out, cfg=None):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    if a.cmd == "pause":
        return pause(r, a.now, a.write, a.wait, a.exit_wait, log, stop_message=not a.no_stop_message,
                     lock_wait=a.lock_wait)
    return resume(r, a.write, log, lock_wait=a.lock_wait, cfg=cfg)

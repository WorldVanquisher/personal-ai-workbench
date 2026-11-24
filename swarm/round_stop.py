"""pai round stop LANE [--write]: end one lane's worker session cleanly (R7-RUL-026, F29).

Preview unless --write. The steps, each checked from the same data `pai round status` reads (tmux,
/proc and files; the screen is never parsed here):
  1. the lane's newest checkpoint is sealed: SEAL.json there still matches its HANDOFF.md, NEXT-PR.md
     and evidence (a lane that has not sealed is never stopped);
  2. Claude runs, is idle and the input box is empty (not working, no dialog, no owner draft);
  3. /exit goes in through the same guarded paste as `pai round inject` (bracketed, recorded, Enter
     only after checking again);
  4. wait until no Claude process runs under the pane (never kill it);
  5. close the tmux window, and log the stop (ROUND.json lane events, COORDINATOR-LOG.md).
A lane whose Claude already exited only has its window closed. Nothing is ever signalled or killed
while Claude runs; when it does not exit in time, the window stays and the command says so.
Compare `pai cleanup --stop-running`, which signals the process; this one asks Claude to leave.
"""
import time

import round as rnd
import round_collect as rc_
import round_launch as rl
import round_status as rs

EXIT_TEXT = "/exit"
POLL = 0.3


def sealed(ln):
    """(ok, why): the lane's newest checkpoint folder has a SEAL.json that still matches its files."""
    cp = rs.latest_checkpoint(ln.get("handoff_dir") or "")
    if not cp:
        return False, "no checkpoint folder in %s" % ln.get("handoff_dir")
    res, bad = rc_.check_seal(cp["path"])
    if res == "ok":
        return True, "%s sealed (SEAL.json matches)" % cp["name"]
    if res == "missing":
        return False, "%s has no SEAL.json (pai handoff seal has not run on it)" % cp["name"]
    return False, "%s: SEAL.json %s%s" % (cp["name"], res, " (%s)" % ", ".join(bad[:3]) if bad else "")


def stop(r, ln, write=False, wait=10.0, exit_wait=30.0, log=print, tmux=None):
    tmux = tmux or rl.tmux_for()
    if not tmux.bin:
        raise rnd.RoundError("tmux is not installed")
    log("pai round stop %s%s" % (ln["name"], "" if write else "  (preview: add --write)"))
    row, w = rl.lane_state(tmux, ln)
    if not w:
        log("  no tmux window %s: nothing to stop" % ln.get("tmux_target"))
        return 0
    ok, why = sealed(ln)
    log("  sealed   %s" % ("yes: " + why if ok else "NO: " + why))
    if not ok:
        log("  NOT STOPPED: the worker has not sealed a checkpoint; ask it to (pai handoff seal), or stop it yourself")
        return 1
    if row["changed"]:
        log("  note     the worktree has %s uncommitted change(s) (read-only for the worker: the mastermind collects them)" % row["changed"])
    if row["agent_pid"]:
        gok, final, gwhy = rl.gate(row)
        log("  Claude   pid %s, %s; input box %s" % (row["agent_pid"], row["state"], "empty" if gok else "not ready"))
        if not gok:
            log("  NOT STOPPED: %s" % gwhy)
            return 1
        log("  plan     send %s, wait for the process to exit (up to %ds), close window %s" % (EXIT_TEXT, exit_wait, row["window"]))
    else:
        log("  Claude   not running (%s)" % row["why"])
        log("  plan     close window %s" % row["window"])
    if not write:
        return 0
    if row["agent_pid"]:
        pid = row["agent_pid"]
        if rl.deliver(tmux, ln, EXIT_TEXT, "stop", enter=True, wait=wait, log=log, again=True, r=r) != 0:
            return 1
        deadline = time.time() + max(0.0, exit_wait)
        while True:
            row2, w2 = rl.lane_state(tmux, ln)
            if not w2 or row2["agent_pid"] != pid:
                break
            if time.time() >= deadline:
                log("  NOT CLOSED: Claude (pid %s) is still running %ds after /exit; the window stays. Look at it "
                    "(pai round status), or stop it yourself" % (pid, exit_wait))
                rl.record_event(r, ln["name"], {"kind": "stop", "state": "exit-timeout", "pid": pid})
                return 1
            time.sleep(POLL)
        log("  exited   Claude pid %s is gone" % pid)
        w = w2
    if w:
        p = tmux.run("kill-window", "-t", w["pane_id"])
        if p.returncode != 0:
            log("  NOT CLOSED: tmux could not close the window: %s" % p.stderr.strip())
            rl.record_event(r, ln["name"], {"kind": "stop", "state": "close-failed"})
            return 1
        log("  closed   window %s" % row["window"])
    rl.record_event(r, ln["name"], {"kind": "stop", "state": "closed", "pid": row["agent_pid"]})
    if r.get("_path"):
        try:
            import round_board
            round_board.log_decision(r, "stop lane %s" % ln["name"], "sealed (%s); /exit sent, process gone, window closed" % why)
            log("  logged   COORDINATOR-LOG.md")
        except Exception as e:  # noqa: BLE001  the stop is done; a missing log line is reported, not fatal
            log("  not logged to COORDINATOR-LOG.md: %s" % e)
    return 0


def main(a, r, cfg, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    return stop(r, rnd.lane(r, a.lane), a.write, a.wait, a.exit_wait, log)

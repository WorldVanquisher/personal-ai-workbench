"""pai round launch / next: start a lane's Claude Code session in tmux, and hand it text.

launch LANE [--write] [--paste-prompt]
  Opens the lane's tmux window (creating the round's session when needed) in the lane's
  worktree, running a login shell that starts
      claude --remote-control --name "<PROJECT> <ROUND> <LANE>"
  and keeps the login shell when Claude exits (so the window stays and `status` says exited).
  A window whose Claude is still running is never touched. A window left with only its shell
  is restarted in place (`respawn-pane`) only with --write.
  Model and effort (R7-RUL-028): `--model` and `--effort` come from the lane's `model` / `effort` in LANES.toml,
  else [routing.lanes.<lane>] or default_model / default_effort in round.toml; none set = claude's default.
  The values used go into ROUND.json (the lane's `events`, kind launch). Every lane also gets `--add-dir` for
  its handoff and work folders, with or without a LANES.toml (R7-RUL-029).
  Guard (R7-RUL-034): claude gets `--settings <work_dir>/guard-settings.json`, PreToolUse hooks (swarm/guard.py via
  swarm/round_guard.py) that block git/gh writes, writes outside the worktree (the lane's handoff and work folders and /tmp
  are allowed) and, when LANES.toml gives the lane a scope, writes outside it. `--no-guard` starts without. `pai round
  status` shows `guard on|off` from the running process (`old`: its settings file has hooks without onFailure block).
  The Claude Code version is asked through the same login shell (`SHELL -lc 'claude --version'`).
  Folder trust: when the dialog shows, launch reports it and stops. It never answers it.

  --paste-prompt (off by default) pastes the lane's rendered prompt once Claude's input box is
  idle, as one bracketed paste (swarm/panes.py), then presses Enter after checking again. The
  steps are recorded in <work_dir>/round-dispatch.json, as in dispatch.py:
      sending -> typed -> sent, or unknown
  Any record for the same text is final: sent, typed, sending or unknown is never pasted again
  (an unknown one needs a person to look at the lane). Nothing is pasted while the trust dialog
  is on screen, or while Claude is working; the keys could answer the dialog or land mid-task.

next LANE [--send [--enter]]
  A short resume message built from the lane's newest RESTART.md: where it is, its sha, the
  next ID it names. Printed; --send pastes it with the same checks and records (Enter only with
  --enter).
"""
import collections
import hashlib
import json
import os
import re
import shlex
import sys
import time

import panes
import round as rnd
import round_pause
import round_status as rs

READY_POLL = 0.2
START_SEEN = 10.0  # seconds a launch keeps the dispatch lock while its claude has not shown under the pane yet
ENTER_GAP = 0.5
UNGATED = ("stop", round_pause.STOP_KIND)  # not new work: /exit, and the pause's own request (sent under its lock)
ID_RE = re.compile(r"\b(R\d+[A-Za-z0-9]*-[A-Z]{2,5}-\d{3})\b")


def claude_program():
    return os.environ.get("PAI_ROUND_CLAUDE") or "claude"


def claude_version_gate(log, environ=None, shell=None):
    """True when `claude --version` names Claude Code 2.1.295 or newer (the guard hooks' onFailure block needs it; an older
    claude ignores it and runs a command whose hook timed out or crashed). Else logs `REFUSED: ...` and returns False:
    too old, or the version cannot be told. Asked in a preview as well, before anything is started. SHELL: the login shell
    that starts claude in a window (window_command), so the claude that is asked is the one that will run."""
    import pai_swarm
    why = pai_swarm.claude_version_problem(claude_program(), env=dict(os.environ if environ is None else environ), shell=shell)
    if why:
        log("  REFUSED: %s" % why)
        return False
    log("  claude   Claude Code %s or newer (`claude --version`)" % pai_swarm.MIN_CLAUDE_TEXT)
    return True


def login_shell():
    return os.environ.get("PAI_ROUND_SHELL") or os.environ.get("SHELL") or "/bin/bash"


EFFORTS = ("low", "medium", "high", "xhigh", "max")  # `claude --effort <level>` (claude 2.1.330 --help)
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}$")


def launch_settings(r, ln, cfg=None):
    """{"model", "effort", "model_source", "effort_source"} for a lane (R7-RUL-028, F17). Order: the lane's
    definition in LANES.toml (its own key, then [defaults]; ROUND.json lane `def`), [routing.lanes.<lane>] in
    round.toml, [routing] default_model / default_effort. A key nowhere set stays None: claude's own default."""
    out = {"model": None, "effort": None, "model_source": None, "effort_source": None}
    routing = (cfg or {}).get("routing") or {}
    by_lane = (routing.get("lanes") or {}).get(ln["name"]) or {}
    sources = (("LANES.toml", ln.get("def") or {}), ("round.toml [routing.lanes.%s]" % ln["name"], by_lane),
               ("round.toml [routing]", {"model": routing.get("default_model"), "effort": routing.get("default_effort")}))
    for key in ("model", "effort"):
        for src, d in sources:
            v = d.get(key) if isinstance(d, dict) else None
            if v:
                out[key], out[key + "_source"] = str(v), src
                break
    if out["model"] and not MODEL_RE.match(out["model"]):
        raise rnd.RoundError("model %r (%s) is not a model name claude accepts" % (out["model"], out["model_source"]))
    if out["effort"] and out["effort"] not in EFFORTS:
        raise rnd.RoundError("effort %r (%s): one of %s" % (out["effort"], out["effort_source"], ", ".join(EFFORTS)))
    return out


def window_command(ln, add_dirs=(), model=None, effort=None, settings=None):
    sh = login_shell()
    extra = "".join(" --add-dir %s" % shlex.quote(d) for d in add_dirs)  # R7-RUL-013 (A3 P13)
    extra += (" --model %s" % shlex.quote(model) if model else "") + (" --effort %s" % shlex.quote(effort) if effort else "")
    extra += " --settings %s" % shlex.quote(settings) if settings else ""  # R7-RUL-034: the guard hooks
    inner = "%s --remote-control --name %s%s; exec %s -l" % (
        shlex.quote(claude_program()), shlex.quote(ln["session_name"]), extra, shlex.quote(sh))
    return "%s -lc %s" % (shlex.quote(sh), shlex.quote(inner))


def tmux_for():
    import rc
    return rc.Tmux(os.environ.get("PAI_ROUND_TMUX_SOCKET") or None)


def lane_state(tmux, ln):
    procs = rs.processes()
    row = rs.lane_status(ln, tmux, procs)
    w = rs.window(tmux, ln["tmux_target"])
    return row, w


# -- records ---------------------------------------------------------------------------------
def record_path(ln):
    return os.path.join(ln["work_dir"], "round-dispatch.json")


def load_records(ln):
    try:
        with open(record_path(ln), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("entries"), dict) else {"entries": {}}
    except (OSError, ValueError):
        return {"entries": {}}


def save_record(ln, key, **entry):
    d = load_records(ln)
    if entry.get("state") is None:
        d["entries"].pop(key, None)
    else:
        d["entries"][key] = dict(d["entries"].get(key) or {}, **entry, at=rnd.now())
    rnd.write_atomic(record_path(ln), json.dumps(d, indent=1, sort_keys=True), 0o600)


def gate(row, queue_ok=False):
    """(ok, final, why): may text be pasted into this lane now? `final` means waiting will not help."""
    st = row["state"]
    if st == "no-window":
        return False, True, "the tmux window %s does not exist" % row.get("target")
    if st == "exited":
        return False, True, "no Claude runs in %s (%s)" % (row.get("window") or row.get("target"), row["why"])
    if st == "blocked-on-dialog":
        if row.get("dialog") == "trust":
            return False, True, ("the folder-trust dialog is on screen in %s. Answer it yourself; pai never does, and "
                                 "a paste would answer it" % (row.get("window") or row.get("target")))
        return False, True, "a Claude Code dialog (%s) is open in %s: keys would answer it. Answer it yourself first" % (
            row.get("dialog"), row.get("window") or row.get("target"))
    if st == "owner-draft":
        return False, True, ("the input box holds unsent text (%d characters), probably yours. pai never overwrites it "
                             "and never appends to it: send or clear it yourself" % row.get("draft_chars", 0))
    if not row.get("input"):
        return False, False, "Claude's input box is not on screen"
    if st in ("running", "queued"):
        return (True, False, "busy; Claude queues the message") if queue_ok else (
            False, False, "Claude is working (%s); add --queue-ok to let Claude queue it" % st)
    return True, False, "idle, input box empty"


def record_event(r, lane_name, event):
    """Append one event to the lane in ROUND.json (locked read-modify-write; last 200 kept)."""
    import fcntl
    path = r.get("_path")
    if not path:
        return
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = rnd.load_round(path)
        for ln in cur["lanes"]:
            if ln["name"] == lane_name:
                ln["events"] = (ln.get("events") or [])[-199:] + [dict(event, at=rnd.now())]
        rnd.write_atomic(path, rnd.dump_round(cur))


BRACKETING = ("claude", "node", "codex")  # programs that turn bracketed paste on (Claude Code runs as claude or node)


def pane_command(tmux, pane_id):
    p = tmux.run("display-message", "-p", "-t", pane_id, "#{pane_current_command}")
    return p.stdout.strip() if p.returncode == 0 else ""


def bracketing(tmux, pane_id, row, allow_unbracketed=False):
    """How a multi-line paste is let through: (allow_unbracketed for panes.paste, how) or (False, why).
    tmux 3.8 reports #{bracket_paste_flag}; it is then trusted as is. Older tmux (3.6 on Ubuntu and
    WSL) cannot tell, so it is inferred from the program: #{pane_current_command} is claude, node or
    codex, or the round status found the lane's Claude process in the pane's process tree (a lane
    started by pai round launch runs claude under a login shell, so the pane command reads bash).
    Any other program is refused unless --allow-unbracketed."""
    meta = panes.info(tmux, pane_id)
    if meta is None:
        return False, "the pane is gone"
    if meta["bracketed"] is True:
        return allow_unbracketed, "reported by tmux"
    if meta["bracketed"] is False:
        return (True, "--allow-unbracketed (tmux reports bracketed paste off)") if allow_unbracketed else (
            False, "tmux reports that the program in the pane did not ask for bracketed paste")
    cmd = pane_command(tmux, pane_id)
    if cmd in BRACKETING:
        return True, "inferred from the command name (pane_current_command=%s; this tmux cannot report it)" % cmd
    if row.get("agent_pid"):
        return True, "inferred from the command name (Claude process pid %s in the pane; pane_current_command=%s; " \
                     "this tmux cannot report it)" % (row["agent_pid"], cmd or "?")
    if allow_unbracketed:
        return True, "--allow-unbracketed (pane_current_command=%s; this tmux cannot report it)" % (cmd or "?")
    return False, ("this tmux cannot tell whether %s in the pane asked for bracketed paste (tmux 3.8 can) and it is "
                   "not claude, node or codex; add --allow-unbracketed to paste anyway" % (cmd or "the program"))


def _already(ln, key, kind, again, log):
    """True (and said) when this text is on record for this lane and --again was not given."""
    prev = load_records(ln)["entries"].get(key)
    if not prev or again:
        return False
    log("  NOT SENT: this %s was already %s at %s%s" % (kind, prev["state"], prev.get("at"),
        "; look at the lane (pai round status) and settle it by hand: an unknown paste is never repeated"
        if prev["state"] in ("unknown", "sending", "typed") else "; --again sends it once more"))
    return True


def deliver(tmux, ln, text, kind, enter=True, wait=60.0, log=print, queue_ok=False, dry_run=False, r=None, again=False,
            allow_unbracketed=False):
    """Paste `text` once into the lane's Claude, then (enter=True) press Enter after checking again.
    Returns 0 sent (or a clean dry run), 1 refused / needs a person. With `r`, a send that opens new work holds the
    round's dispatch lock from the last look at the pause and the lane until Enter (not while waiting for the lane)."""
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    key = "%s:%s" % (kind, sha[:16])
    if _already(ln, key, kind, again, log):
        return 1
    send = lambda row, w, why: _send(tmux, ln, text, kind, sha, key, row, w, why, enter, log, dry_run, r,  # noqa: E731
                                     allow_unbracketed)
    locked = bool(r) and not dry_run and kind not in UNGATED
    deadline = time.time() + max(0.0, wait)
    while True:
        row, w = lane_state(tmux, ln)
        ok, final, why = gate(row, queue_ok)
        if ok and not locked:
            return send(row, w, why)
        if ok:
            with round_pause.dispatch_lock(r, "sending a %s message" % kind, ln["name"]):
                rec = round_pause.current(r)  # A18: also a send that was already waiting when the round was paused
                if rec:
                    log("  NOT SENT: %s; nothing was pasted" % round_pause.why_refused(r, rec, "sending this %s" % kind))
                    return 1
                if _already(ln, key, kind, again, log):
                    return 1
                row, w = lane_state(tmux, ln)  # again: waiting for the lock takes time
                ok, final, why = gate(row, queue_ok)
                if ok:
                    return send(row, w, why)
        if final or time.time() >= deadline:
            log("  NOT SENT: %s; nothing was pasted" % why)
            return 1
        time.sleep(READY_POLL)


def _send(tmux, ln, text, kind, sha, key, row, w, why, enter, log, dry_run, r, allow_unbracketed):
    """deliver() once the lane is ready."""
    unbr, how = bracketing(tmux, w["pane_id"], row, allow_unbracketed)
    if not unbr and how != "reported by tmux":
        log("  NOT SENT: %s; nothing was pasted" % how)
        return 1
    if dry_run:
        log("  dry run: would paste %d characters (sha256 %s) into %s (%s, Claude pid %s; bracketed paste %s)%s; nothing was sent" % (
            len(text), sha[:12], row.get("window"), why, row["agent_pid"], how, " then press Enter" if enter else ""))
        return 0
    pid = row["agent_pid"]
    save_record(ln, key, state="sending", pid=pid, kind=kind)
    try:
        res = panes.paste(tmux, w["pane_id"], text, trust=lambda scr: rs.dialog(scr) is not None, enter=False,
                          allow_unbracketed=unbr)
    except panes.Refused as e:
        save_record(ln, key, state=None)  # Refused: nothing reached the pane
        log("  NOT SENT: %s" % e)
        return 1
    except Exception as e:  # noqa: BLE001  the paste may or may not have arrived
        save_record(ln, key, state="unknown", pid=pid, why="%s: %s" % (type(e).__name__, e))
        if r:
            record_event(r, ln["name"], {"kind": kind, "sha256": sha, "chars": len(text), "state": "unknown"})
        log("  UNKNOWN: the paste failed half-way (%s); it will not be repeated. Look at the lane." % e)
        return 1
    save_record(ln, key, state="typed", pid=pid, chars=res["pasted"], bracketed=res["bracketed"], bracketed_by=how)
    if not enter:
        if r:
            record_event(r, ln["name"], {"kind": kind, "sha256": sha, "chars": len(text), "state": "typed", "bracketed_by": how})
        log("  typed (%d characters, no Enter): press Enter in the lane yourself" % res["pasted"])
        return 0
    time.sleep(ENTER_GAP)
    row2, w2 = lane_state(tmux, ln)
    if row2.get("dialog") or row2["agent_pid"] != pid or not w2 or w2["pane_id"] != w["pane_id"]:
        save_record(ln, key, state="unknown", pid=pid, why="before Enter: state %s, pid %s" % (row2["state"], row2["agent_pid"]))
        if r:
            record_event(r, ln["name"], {"kind": kind, "sha256": sha, "chars": len(text), "state": "unknown"})
        log("  UNKNOWN: the lane changed after the paste (%s); Enter was NOT pressed and nothing will be resent"
            % row2["state"])
        return 1
    p = tmux.run("send-keys", "-t", w["pane_id"], "Enter")
    if p.returncode != 0:
        save_record(ln, key, state="unknown", pid=pid, why="send-keys Enter failed")
        log("  UNKNOWN: Enter could not be sent; nothing will be resent")
        return 1
    save_record(ln, key, state="sent", pid=pid)
    if r:
        record_event(r, ln["name"], {"kind": kind, "sha256": sha, "chars": len(text), "state": "sent", "pid": pid,
                                     "queued": row["state"] in ("running", "queued"), "bracketed_by": how})
    log("  sent (%d characters, sha256 %s, bracketed paste %s, then Enter%s)" % (
        res["pasted"], sha[:12], how, "; Claude queues it" if row["state"] in ("running", "queued") else ""))
    return 0


# -- launch ----------------------------------------------------------------------------------
def l2_gate(r, ln, log, allow_stale_l2=False):
    """(add_dirs, refused) for a lane with a LANES.toml definition (R7-RUL-013): its existing add_dirs, and whether
    its L2 has an error (missing, stale, dirty, ...) that refuses the start; a pre-R7 lane gets ([], False)."""
    if ln.get("def") is None:  # no LANES.toml for this round (R7-RUL-029, F10): the two folders a worker writes to
        dirs = [d for d in (ln.get("handoff_dir"), ln.get("work_dir")) if d]
        for d in dirs:
            if not os.path.isdir(d):
                log("  add-dir  %s does not exist; left out" % d)
        return [d for d in dirs if os.path.isdir(d)], False
    import lane_l2
    dirs = lane_l2.l2_add_dirs(r, ln["name"])
    for d in dirs:
        if not os.path.isdir(d):
            log("  add-dir  %s does not exist; left out" % d)
    errors = [p for p in lane_l2.check_l2(r, ln["name"]) if p["level"] == "error"]
    for p in errors:
        log("  %s L2 %s: %s" % ("ALLOWED " if allow_stale_l2 else "REFUSED:", p["code"], p["message"]))
    return [d for d in dirs if os.path.isdir(d)], bool(errors) and not allow_stale_l2


def add_round_docs(r, cfg, add_dirs, log, guard=True):
    """`add_dirs` plus, only when round.toml says `[run] add_round_docs = true` (a12 F2; off by default), the round's state
    folder (INTAKE.md, DECISIONS.md; also every lane's handoffs and the review notes) and the prompt library (the format
    files a worker prompt names). The guard's writable folders do not change."""
    on = ((cfg or {}).get("run") or {}).get("add_round_docs", False)
    if not isinstance(on, bool):
        raise rnd.RoundError("round.toml [run] add_round_docs must be true or false, not %r" % (on,))
    if not on:
        return add_dirs
    import round_prompt
    out = list(add_dirs)
    for d in (r.get("state_dir"), round_prompt.library_dir(r)):
        if d and os.path.isdir(d) and d not in out:
            out.append(d)
            log("  add-dir  %s (round.toml [run] add_round_docs)" % d)
    if not guard:
        log("  WARNING  the guard is off, so the lane can also write in the folders add_round_docs adds")
    return out


def launches(r, name):
    """The starts of this lane on record in ROUND.json as it is on disk now (a Counter: only the last events are kept,
    so how many there are says nothing)."""
    cur = rnd.load_round(r["_path"]) if r.get("_path") else r
    return collections.Counter({text: n for (lane, text), n in round_pause.dispatch_events(cur).items()
                                if lane == name and json.loads(text).get("kind") == "launch"})


def launch(r, ln, write, paste_prompt, wait, log=print, tmux=None, allow_unbracketed=False, allow_stale_l2=False, cfg=None,
           guard=True):
    if write:
        round_pause.refuse(r, "pai round launch --write")
    starts = launches(r, ln["name"]) if write else None  # before the first look at the pane
    tmux = tmux or tmux_for()
    if not tmux.bin:
        raise rnd.RoundError("tmux is not installed")
    if not os.path.isdir(ln["worktree"]):
        raise rnd.RoundError("the worktree %s is missing; pai round new %s %s --write creates it" % (
            ln["worktree"], r["project"], r["round"]))
    sess, _, win = ln["tmux_target"].partition(":")
    row, w = lane_state(tmux, ln)
    log("pai round launch %s%s" % (ln["name"], "" if write else "  (preview: add --write)"))
    round_pause.preview_note(r, "launch --write", log)
    add_dirs, l2_refused = l2_gate(r, ln, log, allow_stale_l2)
    add_dirs = add_round_docs(r, cfg, add_dirs, log, guard)
    st = launch_settings(r, ln, cfg)
    import round_guard
    gpath = round_guard.settings_path(ln) if guard else None
    cmd = window_command(ln, add_dirs, st["model"], st["effort"], gpath)
    log("  guard    %s" % ("%s (swarm/guard.py hooks: no git/gh writes, no writes outside the worktree except the handoff and work "
                           "folders%s)" % (gpath, ", none outside the lane's scope" if round_guard.scope_allow(ln) else "")
                           if guard else "OFF (--no-guard)"))
    log("  model    %s%s" % (st["model"] or "(claude's default)", " (%s)" % st["model_source"] if st["model"] else ""))
    log("  effort   %s%s" % (st["effort"] or "(claude's default)", " (%s)" % st["effort_source"] if st["effort"] else ""))
    log("  window   %s  in %s" % (ln["tmux_target"], ln["worktree"]))
    log("  command  %s" % cmd)
    if w and row["agent_pid"]:
        log("  already running: Claude pid %s (%s, state %s); nothing was started" % (row["agent_pid"], row["agent_name"], row["state"]))
        if row["state"] == "blocked-on-dialog":
            log("  %s: a dialog is waiting in %s; answer it yourself" % ("TRUST" if row.get("dialog") == "trust" else "DIALOG", row["window"]))
            return 1
        if paste_prompt and write:
            return paste_lane_prompt(tmux, ln, wait, log, allow_unbracketed, r=r)
        return 0
    if l2_refused:
        log("  nothing was started: `pai round l2 %s --write` regenerates the L2 (or add --allow-stale-l2)" % ln["name"])
        return 1
    if guard and not claude_version_gate(log, shell=login_shell()):
        return 1
    action = "respawn the shell-only window" if w else ("new window" if tmux.has_session(sess) else "new session")
    log("  action   %s" % action)
    if not write:
        if paste_prompt:
            log("  then     paste %s once Claude is idle (bracketed, recorded, never twice)" % (ln.get("prompt_file") or "(no prompt file)"))
        return 0
    with round_pause.dispatch_lock(r, "pai round launch --write", ln["name"]):
        round_pause.refuse(r, "pai round launch --write")  # again, now that no pause can land before the start
        if launches(r, ln["name"]) - starts:  # its claude may not show yet: respawning the pane would kill it
            log("  NOT STARTED: another launch of this lane started it while this command waited; look at pai round status")
            return 1
        row, w = lane_state(tmux, ln)
        if w and row["agent_pid"]:
            log("  already running: Claude pid %s appeared while this command waited; nothing was started" % row["agent_pid"])
            return 1
        if gpath:
            round_guard.write_settings(r, ln)  # the lane's own file in its work folder; nothing in the worktree or global settings
        if w:
            p = tmux.run("respawn-pane", "-k", "-t", w["pane_id"], "-c", ln["worktree"], cmd)
        elif tmux.has_session(sess):
            p = tmux.run("new-window", "-d", "-t", "=" + sess, "-n", win, "-c", ln["worktree"], cmd)
        else:
            p = tmux.run("new-session", "-d", "-s", sess, "-n", win, "-c", ln["worktree"], cmd)
        if p.returncode != 0:
            raise rnd.RoundError("tmux could not start the window: %s" % p.stderr.strip())
        log("  started  %s" % ln["tmux_target"])
        record_event(r, ln["name"], {"kind": "launch", "model": st["model"], "model_source": st["model_source"], "effort": st["effort"],
                                     "effort_source": st["effort_source"], "add_dirs": add_dirs, "guard": gpath, "state": "started"})
        seen_by = time.time() + START_SEEN  # the next launch of this lane must see this claude, not an empty shell
        while time.time() < seen_by and not lane_state(tmux, ln)[0]["agent_pid"]:
            time.sleep(READY_POLL)
    deadline = time.time() + min(max(wait, 0.0), 15.0)
    row, _ = lane_state(tmux, ln)  # at least one look after the start, also with --wait 0 (`row` was taken before it)
    while time.time() < deadline and row["state"] not in ("blocked-on-dialog", "idle", "running", "owner-draft", "queued"):
        time.sleep(READY_POLL)
        row, _ = lane_state(tmux, ln)
    log("  state    %s (%s)" % (row["state"], row["why"]))
    if row["state"] in ("exited", "no-window") and START_SEEN > 0:  # it had START_SEEN seconds to show: not a success
        log("  NOT RUNNING: claude is not running in %s (not signed in, or the command failed?). Attach with "
            "`tmux attach -t %s` to read why, then run this command again" % (row["window"] or ln["tmux_target"], sess))
        return 1
    if row["state"] == "blocked-on-dialog":
        log("  TRUST: answer the folder-trust dialog yourself in %s (tmux attach -t %s); pai never answers it. "
            "Then run pai round launch %s --paste-prompt --write if you want the prompt pasted."
            % (row["window"], sess, ln["name"]))
        return 1
    if paste_prompt:
        return paste_lane_prompt(tmux, ln, wait, log, allow_unbracketed, r=r)
    return 0


def paste_lane_prompt(tmux, ln, wait, log, allow_unbracketed=False, r=None):
    if not ln.get("prompt_file") or not os.path.isfile(ln["prompt_file"]):
        log("  NOT SENT: the lane has no rendered prompt file")
        return 1
    with open(ln["prompt_file"], encoding="utf-8") as f:
        text = f.read()
    if ln.get("prompt_sha256") and hashlib.sha256(text.encode("utf-8")).hexdigest() != ln["prompt_sha256"]:
        log("  NOT SENT: %s changed since pai round new rendered it (sha256 differs from ROUND.json)" % ln["prompt_file"])
        return 1
    return deliver(tmux, ln, text, "prompt", enter=True, wait=wait, log=log, allow_unbracketed=allow_unbracketed, r=r)


# -- next ------------------------------------------------------------------------------------
def latest_restart(ln):
    cp = rs.latest_checkpoint(ln.get("handoff_dir") or "")
    if cp and cp["restart"]:
        return cp["restart"], cp["name"]
    for p in (os.path.join(ln.get("work_dir") or "", "RESTART.md"),):
        if os.path.isfile(p):
            return p, None
    return None, None


def next_message(r, ln):
    path, cp = latest_restart(ln)
    if not path:
        raise rnd.RoundError("lane %s has no RESTART.md (looked in the newest cp-* of %s and in %s); a lane that has not started or "
                             "sealed nothing has nothing to resume from: pai round status shows where it is, pai round launch %s starts it" % (
                                 ln["name"], ln.get("handoff_dir"), ln.get("work_dir"), ln["name"]))
    with open(path, "rb") as f:
        data = f.read()
    text = data.decode("utf-8", "replace")
    m = re.search(r"(?:下一个|next)[^\n]{0,40}?" + ID_RE.pattern, text, re.I) or ID_RE.search(text)
    nid = m.group(1) if m else None
    queue = ln.get("queue") or os.path.join(ln.get("work_dir") or "", "queue")
    msg = "继续 %s %s 线%s：先完整读 %s（sha256 %s）%s，按里面的续跑开场白接着做%s。规则仍以本线最初的 prompt 为准。" % (
        r["round"], ln["name"], "（%s 之后）" % cp if cp else "", path, hashlib.sha256(data).hexdigest()[:12],
        "，再跑 pai queue status %s" % queue if os.path.isfile(queue) else "",
        "，下一个是 %s" % nid if nid else "")
    return msg, nid, path


def inject(r, ln, text, queue_ok=False, dry_run=False, again=False, enter=True, wait=10.0, log=print, tmux=None, kind="inject",
           allow_unbracketed=False):
    """pai round inject: one message into a lane, only when it is safe (see gate())."""
    if not text.strip():
        raise rnd.RoundError("nothing to inject: the text is empty")
    if not dry_run:
        round_pause.refuse(r, "sending a message to a lane")
    log("pai round inject %s: %d characters, sha256 %s%s" % (ln["name"], len(text), hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
                                                          " (dry run)" if dry_run else ""))
    round_pause.preview_note(r, "sending it", log)
    return deliver(tmux or tmux_for(), ln, text, kind, enter=enter, wait=wait, log=log, queue_ok=queue_ok,
                   dry_run=dry_run, r=r, again=again, allow_unbracketed=allow_unbracketed)


def clear_draft(r, ln, write=False, log=print, tmux=None, wait=3.0):
    """pai round inject LANE --clear-draft [--write]: remove the text left in a lane's input box (the mastermind's job, A16: the owner
    never clears it). Only when the lane is idle with unsent text and no dialog; one Ctrl-U (clears the line Claude's input box is on),
    then the box is read again and must be empty. Text of several lines may need a second run (reported, never looped)."""
    tmux = tmux or tmux_for()
    log("pai round inject %s --clear-draft%s" % (ln["name"], "" if write else "  (preview: add --write)"))
    row, w = lane_state(tmux, ln)
    if not w or not row.get("agent_pid"):
        log("  NOT CLEARED: no Claude runs in %s" % ln["tmux_target"])
        return 1
    if row["state"] != "owner-draft":
        log("  NOT CLEARED: the lane is %s, not holding unsent text (%s)" % (row["state"], row["why"]))
        return 1
    log("  draft    %d character(s) in the input box of %s (Claude pid %s)" % (row.get("draft_chars", 0), row["window"], row["agent_pid"]))
    if not write:
        return 0
    pid = row["agent_pid"]
    if tmux.run("send-keys", "-t", w["pane_id"], "C-u").returncode != 0:
        log("  NOT CLEARED: tmux send-keys failed")
        return 1
    deadline = time.time() + max(0.0, wait)
    while True:
        row2, _ = lane_state(tmux, ln)
        if row2["agent_pid"] == pid and row2["state"] != "owner-draft":
            break
        if time.time() >= deadline:
            log("  NOT CLEARED: %d character(s) are still in the box after Ctrl-U; run it again, or look at the lane" % row2.get("draft_chars", 0))
            record_event(r, ln["name"], {"kind": "clear-draft", "state": "unconfirmed", "pid": pid})
            return 1
        time.sleep(READY_POLL)
    record_event(r, ln["name"], {"kind": "clear-draft", "state": "cleared", "pid": pid, "chars": row.get("draft_chars", 0)})
    log("  cleared  the input box is empty (state %s)" % row2["state"])
    return 0


def main(a, r, cfg, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    ln = rnd.lane(r, a.lane)
    if a.cmd == "launch" and getattr(a, "headless", False):  # NIGHT-20261130 PFX-011
        import round_headless
        if a.timeout is None:
            a.timeout = round_headless.DEFAULT_TIMEOUT
        if getattr(a, "grace", None) is None:
            a.grace = round_headless.DEFAULT_GRACE
        return round_headless.launch(r, ln, a, cfg, log)
    if a.cmd == "launch":
        if getattr(a, "max_budget_usd", None) is not None or getattr(a, "resume", False) or getattr(a, "timeout", None) is not None \
                or getattr(a, "grace", None) is not None \
                or getattr(a, "stop_at_5h", None) is not None or getattr(a, "stop_at_week", None) is not None:
            raise rnd.RoundError("--max-budget-usd, --resume, --timeout, --grace, --stop-at-5h and --stop-at-week go with --headless; nothing was started")
        return launch(r, ln, a.write, a.paste_prompt, a.wait, log, allow_unbracketed=a.allow_unbracketed,
                      allow_stale_l2=getattr(a, "allow_stale_l2", False), cfg=cfg, guard=not getattr(a, "no_guard", False))
    if a.cmd == "inject" and getattr(a, "clear_draft", False):
        return clear_draft(r, ln, a.write, log)
    if a.cmd == "inject":
        if not a.file:
            raise rnd.RoundError("pai round inject: give --file F (the message), or --clear-draft")
        try:
            with open(a.file, encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise rnd.RoundError("cannot read %s: %s" % (a.file, e))
        return inject(r, ln, text, a.queue_ok, a.dry_run, a.again, not a.no_enter, a.wait, log,
                      allow_unbracketed=a.allow_unbracketed)
    msg, nid, path = next_message(r, ln)
    print(msg, file=out, flush=True)  # before the stderr line, also in a merged capture
    n = rs.notes_open(r).get(ln["name"], 0)
    if n:  # A7: said beside the message, never added to it: the mastermind reads the draft and sends it
        print("pai round next: %d open review note(s) for lane %s are not in this message: %s" % (
            n, ln["name"], rs.notes_command(r, ln["name"])), file=sys.stderr, flush=True)
    n = rs.notes_open(r).get("_round", 0)
    if n:
        print("pai round next: %d open note(s) on the whole round are not in this message: %s" % (
            n, rs.notes_command(r, "_round")), file=sys.stderr, flush=True)
    if not a.send:
        return 0
    return inject(r, ln, msg, a.queue_ok, False, False, not a.no_enter, 10.0, log, kind="next",
                  allow_unbracketed=a.allow_unbracketed)

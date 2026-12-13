"""pai round status: one line per lane, from tmux, /proc and files only (no model is asked).

For each lane of ROUND.json:
  session   the Claude Code session name the lane was started with (from the process's own
            command line, `--name ...`), checked against ROUND.json's session_name
  window    the tmux window (session:window), and whether it exists
  state     running | idle | blocked-on-dialog | owner-draft | queued | exited | no-window
              no-window     the tmux window is not there
              exited        the pane is dead, or no Claude process runs under the pane
              blocked-on-dialog  a Claude Code dialog holds the screen: the folder-trust dialog
                            (see TRUST below), "Teach auto mode about your environment?", a
                            permission prompt, or another "Enter to confirm" dialog; pai never answers it
              owner-draft   typed, unsent text in the input box (dim placeholder or suggestion
                            text does not count); pai never overwrites or appends to it
              queued        Claude shows "Press up to edit queued messages"
              running       Claude's footer says "esc to interrupt" (it is working)
              idle          Claude runs and its footer does not say so
  worktree  clean | N changed | missing
  checkpoint  the newest cp-* folder in the lane's handoff folder, and whether RESTART.md is there
  queue     the Totals of the lane's work queue (<work_dir>/queue), when there is one
  headless  for a lane with a headless run: runs, cost, last exit; while a run goes, its heartbeat (beat_view): how long
            it has run, how long is left of its --timeout, how long ago anything moved (the run's output and .err files,
            the handoff folder and what lies directly in it: not the worktree), and "QUIET N min" ("QUIET N s" under a minute) when that is
            `[headless] quiet_after_s` (default 900) or more. Read from <work_dir>/headless.beat.json, which the run
            writes; a record that is missing or unreadable is said so. Display only: nothing is killed or stopped

The trust dialog is recognised by its own wording (TRUST_MARKERS, every Claude Code version seen
so far) together with its "No, exit" option, and only while Claude's normal input footer is NOT
on screen: a prompt or transcript that merely quotes "Yes, I trust this folder" (a worker's own
instructions do) is not a trust dialog.
"""
import json
import os
import re
import shlex
import time

import gitprep

# Wording of Claude Code's first-use folder-trust dialog, lower case. Sources: swarm/agents.py
# (owner-observed on 2.1.323) and the dialog text quoted by the R6 owner ("Quick safety check",
# "Yes, I trust this folder"). Older builds asked "Do you trust the files in this folder?" with
# "Yes, proceed".
TRUST_MARKERS = ("quick safety check", "is this a project you created or one you trust",
                 "yes, i trust this folder", "do you trust the files in this folder", "yes, proceed")
TRUST_OPTIONS = ("no, exit",)
# Claude's normal input footer: while any of these is on the last lines, no dialog is up.
MAIN_UI = ("esc to interrupt", "? for shortcuts", "shift+tab to cycle", "auto mode on", "accept edits on",
           "bypass permissions on", "plan mode on")
RUNNING = ("esc to interrupt",)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[@-_]")
QUIET_AFTER_S = 900  # [headless] quiet_after_s in round.toml
BEAT_SCAN_MAX = 2000  # entries of the handoff folder looked at
CHECKPOINT_EVERY = 10  # the worker prompts seal a checkpoint about every 10 items
STATES = ("running", "idle", "blocked-on-dialog", "owner-draft", "queued", "exited", "no-window")


def flat(text):
    return " ".join(ANSI_RE.sub("", text or "").lower().split())


def lines_of(screen):
    return [l for l in ANSI_RE.sub("", screen or "").splitlines() if l.strip()]


def footer(screen, n=4):
    return flat("\n".join(lines_of(screen)[-n:]))


def trust_prompt(screen):
    """True when the visible screen shows Claude Code's folder-trust dialog."""
    tail = flat("\n".join(lines_of(screen)[-30:]))
    if not any(m in tail for m in TRUST_MARKERS) or not any(o in tail for o in TRUST_OPTIONS):
        return False
    return not any(m in footer(screen) for m in MAIN_UI)


DIALOG_MARKERS = (("teach auto mode about your environment", "teach-auto-mode"),
                  ("do you want to proceed", "permission"), ("do you want to make this edit", "permission"),
                  ("do you want to create", "permission"))
DIALOG_FOOTERS = ("enter to confirm", "esc to cancel", "esc to exit")
QUEUED = ("press up to edit queued messages",)
BORDER_RE = re.compile(r"^[\s\u2500-\u257f]*\u2500{20,}")
DIM_RE = re.compile(r"\x1b\[(?:[0-9;]*;)?2m")


def input_box(screen):
    """Claude's input box at the bottom of the screen: {"text", "dim", "placeholder"} or None
    when there is none (a dialog replaced it). `screen` may carry colours (capture-pane -e):
    dim text in the box is Claude's own placeholder or prompt suggestion, not something typed."""
    raw = (screen or "").split("\n")
    rows = [l for l in raw if l.strip()]
    tail = rows[-10:]
    for i in range(len(tail) - 1, -1, -1):
        plain = ANSI_RE.sub("", tail[i])
        if plain.lstrip().startswith("\u276f") and i > 0 and BORDER_RE.match(ANSI_RE.sub("", tail[i - 1])):
            parts = [tail[i]]
            for nxt in tail[i + 1:]:
                if BORDER_RE.match(ANSI_RE.sub("", nxt)):
                    break
                parts.append(nxt)
            first = ANSI_RE.sub("", parts[0]).lstrip()[1:]
            text = "\n".join([first] + [ANSI_RE.sub("", p) for p in parts[1:]]).replace("\u00a0", " ").strip()
            after = tail[i].split("\u276f", 1)[1] if "\u276f" in tail[i] else ""
            dim = bool(text) and bool(DIM_RE.search(after.split(text.split()[0])[0] if text.split() else after))
            placeholder = text.startswith('Try "')
            return {"text": text, "dim": dim, "placeholder": placeholder}
    return None


def draft(screen):
    """The owner's unsent text in the input box, or None (empty, placeholder, suggestion, no box)."""
    box = input_box(screen)
    if not box or not box["text"] or box["dim"] or box["placeholder"]:
        return None
    return box["text"]


def dialog(screen):
    """The kind of Claude Code dialog that holds the screen (trust, teach-auto-mode, permission,
    other), or None. A dialog replaces the input box, so text quoted in a transcript above an
    input box is never a dialog."""
    if trust_prompt(screen):
        return "trust"
    if input_box(screen) is not None:
        return None
    tail = flat("\n".join(lines_of(screen)[-25:]))
    for marker, kind in DIALOG_MARKERS:
        if marker in tail:
            return kind
    if any(m in footer(screen, 6) for m in DIALOG_FOOTERS) and not any(m in footer(screen) for m in MAIN_UI):
        return "other"
    return None


def classify(screen, pane_dead=False, agent=True):
    """(state, why) from the screen text (with or without colours) and process evidence.
    Order: exited, blocked-on-dialog, owner-draft, queued, running, idle."""
    if pane_dead:
        return "exited", "the pane's process has exited"
    if not agent:
        return "exited", "no Claude process under the pane (only its shell)"
    kind = dialog(screen)
    if kind:
        return "blocked-on-dialog", ("the folder-trust dialog is on screen; answer it yourself (pai never does)"
                                     if kind == "trust" else "a Claude Code dialog (%s) waits for an answer" % kind)
    text = draft(screen)
    if text:
        return "owner-draft", "unsent text in the input box (%d characters); pai never overwrites or appends to it" % len(text)
    if any(m in flat("\n".join(lines_of(screen)[-12:])) for m in QUEUED):
        return "queued", "messages are queued for Claude (Press up to edit queued messages)"
    if any(m in footer(screen) for m in RUNNING):
        return "running", "the footer says esc to interrupt"
    return "idle", "Claude runs; its footer does not say it is working"


def busy(screen):
    return any(m in footer(screen) for m in RUNNING)


# -- /proc -----------------------------------------------------------------------------------
def processes(proc="/proc"):
    """{pid: {"ppid", "comm", "argv", "cwd"}} for every process this user can read."""
    out = {}
    try:
        names = os.listdir(proc)
    except OSError:
        return out
    for n in names:
        if not n.isdigit():
            continue
        base = os.path.join(proc, n)
        try:
            with open(os.path.join(base, "stat"), encoding="utf-8", errors="replace") as f:
                stat = f.read()
            with open(os.path.join(base, "cmdline"), "rb") as f:
                argv = [x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x]
        except OSError:
            continue
        r = stat.rfind(")")
        comm = stat[stat.find("(") + 1:r]
        fields = stat[r + 2:].split()
        try:
            cwd = os.readlink(os.path.join(base, "cwd"))
        except OSError:
            cwd = None
        out[int(n)] = {"ppid": int(fields[1]) if len(fields) > 1 else 0, "comm": comm, "argv": argv, "cwd": cwd,
                       "start": int(fields[19]) if len(fields) > 19 and fields[19].isdigit() else None}
    return out


def descendants(procs, root):
    kids = {}
    for pid, p in procs.items():
        kids.setdefault(p["ppid"], []).append(pid)
    out, stack, seen = [], [root], set()
    while stack:
        pid = stack.pop()
        for k in kids.get(pid, []):
            if k not in seen:
                seen.add(k)
                out.append(k)
                stack.append(k)
    return sorted(out)


def is_claude(p):
    if p["comm"] == "claude":
        return True
    return any(os.path.basename(a) == "claude" for a in p["argv"][:2])


def session_name(argv):
    for i, x in enumerate(argv):
        if x in ("--name", "-n") and i + 1 < len(argv):
            return argv[i + 1]
        if x.startswith("--name="):
            return x[7:]
    return None


def busy_in(path, procs=None, proc="/proc", skip=()):
    """[(pid, short command)] of processes whose working folder is inside `path`."""
    procs = processes(proc) if procs is None else procs
    want = gitprep.canon(path)
    out = []
    for pid, p in sorted(procs.items()):
        if pid in skip or not p["cwd"]:
            continue
        c = p["cwd"].removesuffix(" (deleted)")
        if gitprep.under(c, want):
            out.append((pid, " ".join(p["argv"])[:40] or p["comm"]))
    return out


# -- tmux ------------------------------------------------------------------------------------
def claude_record(pid, claude_dir=None):
    """Claude Code's own session record for this process ($CLAUDE_CONFIG_DIR/sessions/<pid>.json,
    2.1.32x): status, version, name, Remote Control bridge. Only fields pai shows; the session
    and bridge ids themselves are not kept."""
    d = claude_dir or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    try:
        with open(os.path.join(d, "sessions", "%d.json" % pid), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or rec.get("pid") != pid:
        return None
    return {"status": rec.get("status"), "waiting_for": rec.get("waitingFor"), "version": rec.get("version"),
            "name": rec.get("name"), "rc": bool(rec.get("bridgeSessionId")), "updated_ms": rec.get("updatedAt")}


def screen_flags(screen):
    """Extra facts from the visible screen: fresh (the start screen, no prompt given yet) and
    update (Claude says an update waits for a restart)."""
    t = flat(screen)
    return {"fresh": "claude code v" in t and 'try "' in t and "esc to interrupt" not in t,
            "update": "restart to update" in t}


def window(tmux, target):
    """The pane of `session:window` (exact names): {"pane_id", "pane_pid", "pane_dead", ...} or None."""
    sess, _, win = target.partition(":")
    if not tmux.bin:
        return None
    p = tmux.run("list-panes", "-s", "-t", "=" + sess, "-F",
                 "#{window_name}\t#{window_index}\t#{pane_index}\t#{pane_id}\t#{pane_pid}\t#{pane_dead}\t#{pane_current_path}\t#{window_activity}")
    if p.returncode != 0:
        return None
    for line in p.stdout.splitlines():
        f = line.split("\t")
        if len(f) == 8 and f[0] == win and f[2] in ("0", "1"):
            # the window's name, as `pai round launch` prints it (R6-FIN-005, docs N7); the index is in f[1]
            return {"window": "%s:%s" % (sess, f[0]), "pane_id": f[3], "pane_pid": int(f[4]) if f[4].isdigit() else None,
                    "pane_dead": f[5] == "1", "path": f[6], "activity": int(f[7]) if f[7].isdigit() else None}
    return None


def capture(tmux, pane_id, colours=True):
    """The visible screen; with colours (-e) so dim placeholder text can be told from typed text."""
    p = tmux.run(*(["capture-pane", "-p", "-J"] + (["-e"] if colours else []) + ["-t", pane_id]))
    return p.stdout if p.returncode == 0 else ""


# -- files -----------------------------------------------------------------------------------
def latest_checkpoint(handoff_dir):
    """{"name", "path", "handoff", "restart", "sums"} of the newest cp-* folder, or None."""
    try:
        cps = [e for e in os.scandir(handoff_dir) if e.is_dir() and (e.name.startswith(("cp-", "final-")) or e.name == "final")]
    except OSError:
        return None
    if not cps:
        return None
    e = max(cps, key=lambda e: (e.stat().st_mtime, e.name))
    has = lambda n: os.path.isfile(os.path.join(e.path, n))  # noqa: E731
    restart = os.path.join(e.path, "RESTART.md") if has("RESTART.md") else None
    return {"name": e.name, "path": e.path, "handoff": has("HANDOFF.md"), "next_pr": has("NEXT-PR.md"),
            "restart": restart, "sums": has("SEAL.json") or has("SHA256SUMS")}


def queue_totals(work_dir, queue=None):
    path = queue or os.path.join(work_dir, "queue")  # ROUND.json's lane `queue` (pai round new), else the usual place
    if not os.path.isfile(path):
        return None
    try:
        from pai import workqueue
        doc = workqueue.load(path)
        evs, _ = workqueue.events(path)
        s = workqueue.summary(doc, workqueue.state(doc, evs), evs)
        last = max((i for i, e in enumerate(evs) if e.get("event") == "checkpoint"), default=-1)
        since = {e.get("id") for e in evs[last + 1:] if e.get("event") == "state" and e.get("state") in ("done", "prototype")}
        return dict(s["counts"], next=(s["next"] or {}).get("id"), since_checkpoint=len(since),
                    checkpointed=last >= 0, doing_ids=s["doing"], blocked_items=s["blocked"], owner_only_items=s["owner_only"])
    except Exception:  # noqa: BLE001  an unreadable queue is reported, not fatal
        return _queue_totals_fallback(path)


def _queue_totals_fallback(path):
    """Replay FILE.log directly (format pai-queue/1): last state event per id wins."""
    try:
        with open(path, encoding="utf-8") as f:
            q = json.load(f)
        ids = [it["id"] for it in q.get("items", [])]
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "unreadable queue"}
    last = {}
    try:
        with open(path + ".log", encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("event") == "state" and ev.get("id") in ids:
                    last[ev["id"]] = ev.get("state", "todo")
    except OSError:
        pass
    counts = {s: 0 for s in ("todo", "doing", "done", "prototype", "blocked", "owner-only")}
    for i in ids:
        counts[last.get(i, "todo")] = counts.get(last.get(i, "todo"), 0) + 1
    return counts


def totals_text(c):
    if not c:
        return "-"
    if "error" in c:
        return c["error"]
    return "done %d, prototype %d, blocked %d, owner-only %d, doing %d, todo %d" % tuple(
        c.get(k, 0) for k in ("done", "prototype", "blocked", "owner-only", "doing", "todo"))


# -- status ----------------------------------------------------------------------------------
def needs_owner(ln, kind, window):
    """What the owner has to look at when a dialog holds a lane's screen (R7-RUL-035): the exact command for the folder-trust
    dialog (`pai round answer`, the owner's own command: no mastermind or worker runs it), the window for any other dialog."""
    sess = (ln.get("tmux_target") or window or "").split(":")[0]
    attach = "tmux attach -t %s" % sess if sess else None
    if kind == "trust":
        return {"kind": "trust", "what": "the folder-trust dialog",
                "commands": ["pai round answer %s --trust yes --write" % ln["name"], "pai round answer %s --trust no --write   (declines: Claude exits)" % ln["name"]],
                "attach": attach}
    return {"kind": kind, "what": "a Claude Code dialog (%s): pai answers only the folder-trust dialog" % kind, "commands": [], "attach": attach}


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def quiet_after(cfg=None):
    """(seconds, None) from `[headless] quiet_after_s` of round.toml (cfg, else the default configuration file), or
    (900, why the setting is not used)."""
    if cfg is None:
        try:
            import round as rnd
            cfg = rnd.load_config()[0]
        except Exception as e:  # noqa: BLE001  a status must not fail on its configuration
            return QUIET_AFTER_S, "round.toml not read: %s" % e
    table = (cfg or {}).get("headless")
    if table is not None and not isinstance(table, dict):  # `headless = 5`: launch refuses it; a status must not crash on it
        return QUIET_AFTER_S, "[headless] in round.toml is not a table: %d used" % QUIET_AFTER_S
    v = (table or {}).get("quiet_after_s")
    if v is None:
        return QUIET_AFTER_S, None
    if not _num(v) or v <= 0:
        return QUIET_AFTER_S, "[headless] quiet_after_s %r is not a number of seconds above 0: %d used" % (v, QUIET_AFTER_S)
    return float(v), None


def newest_activity(paths, folder):
    """(mtime, name) of the newest of these files and of the folder with what lies directly in it, or (None, None).
    One level only: the lane's worktree is never walked."""
    best = (None, None)
    cands = [(p, os.path.basename(p)) for p in paths if p]
    try:
        with os.scandir(folder) as it:
            for i, e in enumerate(it):
                if i >= BEAT_SCAN_MAX:
                    break
                cands.append((e.path, e.name))
        cands.append((folder, os.path.basename(folder.rstrip(os.sep)) or folder))  # last: a file that moved with it is named
    except OSError:
        pass
    for path, name in cands:
        try:
            m = os.stat(path).st_mtime
        except OSError:
            continue
        if best[0] is None or m > best[0]:
            best = (m, name)
    return best


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # PermissionError: it exists
        return True
    return True


def beat_view(ln, now=None, quiet_s=QUIET_AFTER_S):
    """The heartbeat of the lane's running headless run, for pai round status (call it only while a run holds the lock):
    {"ok": True, ...} with elapsed_s, timeout_s, remaining_s (None without a timeout; negative past it), last_activity_s
    (seconds since anything moved, counted from the start when nothing has), last_activity_in (what moved) and quiet,
    or {"ok": False, "problem": why}. A record that says its run ended belongs to the run before: {"ok": True,
    "between": True}."""
    import round_headless
    now = time.time() if now is None else now
    path = round_headless.beat_path(ln)
    try:
        with open(path, encoding="utf-8") as f:
            b = json.load(f)
    except FileNotFoundError:
        return {"ok": False, "problem": "no heartbeat record (%s): a run started by another pai, or before heartbeats" % path}
    except (OSError, ValueError) as e:
        return {"ok": False, "problem": "heartbeat record %s cannot be read: %s" % (path, e)}
    if not isinstance(b, dict) or not _num(b.get("started_at")) or not (b.get("timeout_s") is None or _num(b.get("timeout_s"))):
        return {"ok": False, "problem": "heartbeat record %s has no usable start time or timeout" % path}
    if b.get("ended_at") is not None:
        return {"ok": True, "between": True}
    pid = b.get("launcher_pid")
    if _num(pid) and pid > 0 and not _pid_alive(int(pid)):  # a run whose launcher is gone while the lane's lock is held is another run's record
        return {"ok": False, "problem": "heartbeat record %s is of an earlier run (its launcher, pid %d, is gone)" % (path, pid)}
    started = float(b["started_at"])
    elapsed = max(0.0, now - started)
    timeout = float(b["timeout_s"]) if b.get("timeout_s") is not None else None
    mt, name = newest_activity([b.get("output") if isinstance(b.get("output"), str) else None,
                                b.get("err") if isinstance(b.get("err"), str) else None], ln.get("handoff_dir") or "")
    moved = mt is not None and mt > started
    last = max(0.0, now - (mt if moved else started))
    return {"ok": True, "run_id": b.get("run_id"), "elapsed_s": round(elapsed, 1), "timeout_s": timeout,
            "grace_s": b.get("grace_s") if _num(b.get("grace_s")) else None,
            "remaining_s": round(timeout - elapsed, 1) if timeout is not None else None,
            "last_activity_s": round(last, 1), "last_activity_in": name if moved else None,
            "quiet": last >= quiet_s, "quiet_after_s": quiet_s}


def _span(sec):
    sec = int(abs(sec))
    return "%dh%02dm" % (sec // 3600, sec % 3600 // 60) if sec >= 3600 else "%dm%02ds" % (sec // 60, sec % 60)


def beat_text(b):
    """One line for status: what beat_view found."""
    if not b.get("ok"):
        return "heartbeat unknown: %s" % b["problem"]
    if b.get("between"):
        return "heartbeat: the run is starting or ending (the record is of the run before)"
    t = "running %s" % _span(b["elapsed_s"])
    if b["remaining_s"] is None:
        t += ", no timeout"
    elif b["remaining_s"] >= 0:
        t += ", %s of --timeout left" % _span(b["remaining_s"])
    else:
        t += ", PAST --timeout by %s (ending: grace %s)" % (_span(b["remaining_s"]), "%gs" % b["grace_s"] if b["grace_s"] is not None else "?")
    t += "; last activity %s ago" % _span(b["last_activity_s"]) + (" (%s)" % b["last_activity_in"] if b["last_activity_in"] else " (none since the start)")
    if b["quiet"]:
        t += "; QUIET %d min" % (b["last_activity_s"] // 60) if b["last_activity_s"] >= 60 else "; QUIET %d s" % b["last_activity_s"]
    return t


def lane_status(ln, tmux, procs, quiet_s=QUIET_AFTER_S):
    row = {"lane": ln["name"], "target": ln.get("tmux_target"), "session_name": ln.get("session_name"),
           "window": None, "state": "no-window", "why": "no tmux window %s" % ln.get("tmux_target"),
           "agent_pid": None, "agent_name": None, "name_ok": None, "guard": "-", "needs_owner": None}
    w = window(tmux, ln["tmux_target"]) if ln.get("tmux_target") else None
    if w:
        row["window"] = w["window"]
        # the pane's own process too: `tmux new-window CMD` may exec CMD in place of the shell
        tree = [w["pane_pid"]] + descendants(procs, w["pane_pid"]) if w["pane_pid"] else []
        agents = [pid for pid in tree if pid in procs and is_claude(procs[pid])]
        if agents:
            row["agent_pid"] = agents[0]
            row["agent_name"] = session_name(procs[agents[0]]["argv"])
            row["name_ok"] = row["agent_name"] == ln.get("session_name") if row["agent_name"] else None
        screen = "" if w["pane_dead"] else capture(tmux, w["pane_id"])
        row["state"], row["why"] = classify(screen, w["pane_dead"], bool(agents))
        row["dialog"] = dialog(screen) if agents and not w["pane_dead"] else None
        row["busy"] = busy(screen) if agents else False
        row["draft_chars"] = len(draft(screen) or "") if agents else 0
        row["input"] = input_box(screen) is not None if agents else False
        row["needs_owner"] = needs_owner(ln, row["dialog"], w["window"]) if row.get("dialog") else None
        row.update(screen_flags(screen) if agents else {"fresh": False, "update": False})
        if row["state"] != "idle":
            row["fresh"] = False
        elif row["fresh"]:
            row["why"] = "the start screen: Claude runs but has had no prompt yet"
        row["quiet_seconds"] = max(0, int(time.time()) - w["activity"]) if w.get("activity") else None
        row["record"] = claude_record(agents[0]) if agents else None
        import round_guard  # R7-RUL-034
        row["guard"] = round_guard.guard_state(ln, procs[agents[0]]["argv"] if agents else None)
    wt = ln.get("worktree")
    if wt and os.path.isdir(wt):
        d = gitprep.dirty(wt)
        row["worktree"] = "clean" if not d else "%d changed" % len(d)
        row["changed"] = len(d)
    else:
        row["worktree"], row["changed"] = "missing", None
    cp = latest_checkpoint(ln.get("handoff_dir") or "")
    row["checkpoint"] = cp
    row["queue"] = queue_totals(ln.get("work_dir") or "", ln.get("queue"))
    if ln.get("headless") or os.path.isfile(os.path.join(ln.get("work_dir") or "", "headless.lock")):
        import round_headless  # NIGHT-20261130 PFX-011: a run without a window
        h = ln.get("headless") or {}
        row["headless"] = {"running": round_headless.running(ln), "runs": h.get("runs", 0), "usd": h.get("usd", 0.0),
                           "unknown_cost_runs": h.get("unknown_cost_runs", 0), "last_exit": h.get("last_exit")}
        row["headless"]["beat"] = beat_view(ln, quiet_s=quiet_s) if row["headless"]["running"] else None
        evs = [e for e in ln.get("events") or [] if isinstance(e, dict) and e.get("kind") in ("headless", "headless-start")]
        if evs and evs[-1].get("kind") == "headless" and isinstance(evs[-1].get("quota_exhausted"), dict):
            row["headless"]["quota_exhausted"] = evs[-1]["quota_exhausted"]  # PAIR26: the run's last event said no usage is left
    return row


def _scan_notes(r):
    """({lane: open notes}, None), or ({}, why the folder could not be read). The notes are looked for where they are
    written, the state folder (as `pai agents notes` does), not beside ROUND.json, which a copy or a moved vault changes."""
    path = r.get("_path")
    if not path:
        return {}, None
    try:
        import review_notes
        out = {}
        for n in review_notes.open_notes(r.get("state_dir") or os.path.dirname(path)):
            out[n["lane"]] = out.get(n["lane"], 0) + 1
        return out, None
    except Exception as e:  # noqa: BLE001  status must not break on notes, but it must not say "none" either
        return {}, "%s: %s" % (type(e).__name__, e)


def notes_open(r):
    """{lane: number of open review notes} (A7, docs/REVIEW-NOTES.md): the notes nobody has marked as used. {} without a
    state folder, and {} when it cannot be read: notes_problem(r) says which, and status prints it (pai-101 review R4)."""
    return _scan_notes(r)[0]


def notes_problem(r):
    """None, or why the review notes could not be read, so that "no open notes" is not shown for "could not look"."""
    return _scan_notes(r)[1]


def notes_command(r, lane):
    """The command that turns a lane's open notes into a draft: the round's folder, not its id, because
    `pai agents notes` takes a folder or a ROUND.json."""
    return "pai agents notes draft %s %s" % (shlex.quote(os.path.dirname(r["_path"])), lane)


def status(r, tmux=None, proc="/proc", cfg=None):
    if tmux is None:
        import rc
        tmux = rc.Tmux(os.environ.get("PAI_ROUND_TMUX_SOCKET") or None)
    procs = processes(proc)
    import lane_l2  # R7-RUL-012: the l2 column
    open_notes = notes_open(r)
    quiet_s, quiet_problem = quiet_after(cfg)
    return [dict(lane_status(ln, tmux, procs, quiet_s), quiet_problem=quiet_problem, notes_open=open_notes.get(ln["name"], 0), **lane_l2.status_of(r, ln))
            for ln in r["lanes"]]


def as_json(r, rows):
    import round_pause  # A18: paused, paused_at, pending, done, resume_plan
    import round_budget
    q = round_budget.quota_latest(r)
    return dict({"format": "pai-round-status", "version": 1, "round": r["round"], "project": r["project"],
                 "base_sha": r["base_sha"], "lanes": rows, "round_notes_open": notes_open(r).get("_round", 0),
                 "review_notes_error": notes_problem(r)},
                **dict(round_pause.status_fields(r, rows), **({"quota": round_budget.quota_json(q)} if q else {})))


def headless_flag(h):
    """The `headless: ...` words of a lane in status (also what `pai round web` shows): h is a lane row's `headless`."""
    return "headless: %s%d run(s), %.4f USD%s, last exit %s" % (
        "running now (guard on); " if h["running"] else "", h["runs"], h["usd"],
        " + %d of unknown cost" % h["unknown_cost_runs"] if h["unknown_cost_runs"] else "",
        h["last_exit"] if h["last_exit"] is not None else "-")


def render(r, rows):
    out = ["round %s (%s)  base %s  %d lane(s)" % (r["round"], r["project"], r["base_sha"][:12], len(rows))]
    import round_pause
    out += round_pause.status_lines(r, rows)
    import round_budget
    q = round_budget.quota_latest(r)
    if q:
        out.append(round_budget.quota_line(q))
    problem = notes_problem(r)
    if problem:
        out.append("  review notes cannot be read, so none are counted: %s" % problem)
    n = notes_open(r).get("_round", 0)
    if n:
        out.append("  %d open note(s) on the whole round: %s" % (n, notes_command(r, "_round")))
    for x in rows:
        cp = x["checkpoint"]
        out.append("  %-10s %-13s %-16s %-11s l2 %-7s guard %-3s cp %-8s queue %s" % (
            x["lane"], x["state"], x["window"] or x["target"] or "-", x["worktree"], x.get("l2", "-"), x.get("guard", "-"),
            (cp["name"] + ("+R" if cp["restart"] else "")) if cp else "-", totals_text(x["queue"])))
        for pr in [y for y in x.get("l2_problems") or [] if y["level"] == "error"][:2]:
            out.append("             L2 %s: %s" % (pr["code"], pr["message"]))
        flags = [f for f, on in (("fresh: no prompt yet", x.get("fresh")), ("update waiting", x.get("update")),
                                 ("RC on", (x.get("record") or {}).get("rc"))) if on]
        if x.get("record") and x["record"].get("status") and x["record"]["status"] != {"running": "busy"}.get(x["state"], x["state"]):
            flags.append("Claude's record: %s" % x["record"]["status"])
        if x.get("notes_open"):
            flags.append("%d open review note(s): %s" % (x["notes_open"], notes_command(r, x["lane"])))
        h = x.get("headless")
        if h:
            flags.append(headless_flag(h))
        q = x.get("queue") or {}
        if q.get("since_checkpoint", 0) >= CHECKPOINT_EVERY:
            flags.append("checkpoint overdue: %d item(s) finished since the %s" % (
                q["since_checkpoint"], "last checkpoint" if q.get("checkpointed") else "start (no checkpoint yet)"))
        if x.get("quiet_seconds") and x["quiet_seconds"] >= 1800:
            flags.append("no screen change for %d min" % (x["quiet_seconds"] // 60))
        if flags:
            out.append("             " + "; ".join(flags))
        if (h or {}).get("quota_exhausted"):
            out.append("             quota used up: " + round_budget.quota_exhausted_text(h["quota_exhausted"])[len("USED UP: "):])
        if (h or {}).get("beat"):
            out.append("             " + beat_text(h["beat"]))
        if h and h.get("running") and x.get("quiet_problem"):
            out.append("             " + x["quiet_problem"])
        if x["agent_name"] and x["name_ok"] is False:
            out.append("             session name %r, expected %r" % (x["agent_name"], x["session_name"]))
        if x["state"] == "blocked-on-dialog":
            n = x.get("needs_owner") or {}
            out.append("             NEEDS THE OWNER: %s in %s" % (n.get("what") or "a dialog", x["window"] or x["target"]))
            for c in n.get("commands") or []:
                out.append("               run: %s" % c)
            if n.get("attach"):
                out.append("               or answer it in the window: %s" % n["attach"])
        if x["state"] == "owner-draft":
            out.append("             DRAFT: unsent text in the input box; send or clear it yourself")
    return "\n".join(out)

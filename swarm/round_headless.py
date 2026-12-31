#!/usr/bin/env python3
"""pai round launch LANE --headless: one unattended `claude -p` run of a lane, with the guard, a budget cap and its
cost on record (NIGHT-20261130, cold start P11).

    pai round launch LANE --headless --max-budget-usd N [--resume] [--timeout SECONDS] [--write]

For a machine without a person at a terminal: no tmux window, no trust dialog to answer. The command runs in the
lane's worktree and stays in the foreground until claude ends (run it in the background yourself, with a time limit
longer than the run: Claude Code's background Bash ends a command after 10 minutes unless a timeout is given).

  prompt   ROUND.json's prompt_file, sent on standard input, only while it still has the recorded sha256;
           --resume continues the lane's last headless session with the resume message of its newest RESTART.md
  guard    always on: the same hooks as an interactive launch (swarm/round_guard.py); --no-guard is refused
  budget   required: --max-budget-usd, or `max_budget_usd` under [headless] in round.toml; passed to claude, which
           stops the run when it is reached. A budget is the owner's decision (manual §6)
  allow    by default only the read-only rules of DEFAULT_ALLOW (O14: git apply --check, git status, git log, git show;
           not git diff, which reads any file), after the owner's. In a mode that asks (acceptEdits), claude -p refuses what needs approval, so a
           lane may be unable to run its checks, `pai queue` or `pai handoff seal`. The owner may list rules under
           [headless] allowed_tools in round.toml; a rule that allows every command is refused; a default that a deny
           rule covers is marked in the preview (deny wins)
  mcp      always `--strict-mcp-config`, with no switch to turn it off: only the servers of the one file the owner names
           under [headless] mcp_config in round.toml (an absolute path to a JSON object, passed as `--mcp-config`) load;
           without that key no MCP server loads at all, whatever the user's own Claude settings list. A file that is
           missing or is not JSON refuses the run before anything starts
  deny     always `--disallowedTools` with the built-in list DENY (the 20 rules of the NAS runner: WebFetch,
           WebSearch, git push and git remote, curl, wget, ssh, scp, rsync, sudo, su, rm -rf of / and ~, crontab,
           systemctl, docker, pip install, npm install, printenv, env; and the forms of `git apply --check` that write:
           with --apply, --index, --cached, --3way, -3 or --reject). `[headless] disallowed_tools` in round.toml can
           only ADD rules; nothing removes a built-in one (to drop one, change DENY in the code: deliberate). The
           guard hooks do not look at the network; this list blocks only these tools and command prefixes and is not a
           sandbox (an allowed interpreter such as Bash(python3:*), git fetch or gh can still reach the network). Only
           headless runs: the window launch of an owner who
           watches is unchanged
  cost     `total_cost_usd` of the last `result` line of claude's output (several can occur; the last is the running total) is added to <work_dir>/usage.jsonl (pai round budget reads it) and
           to ROUND.json; a run without a result is recorded as UNKNOWN, never guessed
  files    <work_dir>/headless/<UTC time>.jsonl (claude's stream-json output, one event per line) and .err. Runs
           made before that left .json (one result object); both are read by result_in
  isolate  every run gets a private TMPDIR <work_dir>/headless/<run name>.tmp/ (and a TMUX_TMPDIR: the same, or a short
           folder this run makes in /tmp when a tmux socket would not fit in the path) and PAI_RUN_ID=<lane>/<run
           name> in its environment, which every child inherits, plus a private PAI_SWARM_HOME (<TMPDIR>/pai-swarm: never
           the real ~/.cache/pai-swarm) and an empty XDG_CONFIG_HOME (<TMPDIR>/xdg: the pai it runs reads no ~/.config/pai;
           HOME is unchanged). The caller's PAI_* variables (but PAI_RUN_ID, PAI_BUILD) and VAULT are not passed on. When the run ends (normally, by --timeout, by an
           interrupt) the processes of this user whose /proc/PID/environ carries that exact PAI_RUN_ID are ended
           (SIGTERM, then SIGKILL; never matched by name or command line), tmux servers whose socket lies in that TMPDIR
           are stopped with `tmux -S <that socket> kill-server`, and the folders (exact paths this run made) are
           removed. The count goes into the run's record ("reaped" in ROUND.json events and usage.jsonl)
  ending   Ctrl-C, SIGTERM, SIGHUP or --timeout send SIGTERM to claude's process group, wait --grace SECONDS (default 30,
           0 = none) for it to go, then SIGKILL what is left (a second interrupt skips the wait). A SIGKILL of this
           command cannot be caught and leaves claude running
  beat     while a run goes, <work_dir>/headless.beat.json says when it started, its --timeout and --grace and where its
           output and .err are; the run's end marks it ended. The output file grows while claude works (stream-json
           writes a line per event), so status's "last activity" has a signal: whether claude flushes each line to disk
           while it runs was not checked with a real claude. The format was checked against the NAS runner's 551 records
           (swarm/tests/fixtures/claude_results); PAI's own path was never run with a real claude. `pai round status` reads it (a display only: nothing is
           killed or stopped by it). A run that cannot write it goes on
  partial  after a timeout or an interrupt, whatever claude wrote: <work_dir>/headless/<run name>.partial.md: the reason,
           the time used, the signal that ended it, what claude had done (turns, tool calls, the names of the last 10 calls and the
           first 500 characters of its last text, from the output file; tool arguments are not copied), the worktree's `git status --porcelain` and `git diff --stat` against
           the round's base, the newest checkpoint, the tail of the .err file and what the reaping ended (the first 50 processes,
           each command line cut at 200 characters, then `…and N more`; ROUND.json lists the same 50 and `reaped_ended_more`).
           The git calls ignore the worktree's core.fsmonitor and hooks. The run's
           record ("partial" in ROUND.json events) points at it. A normal end writes none

  refused  when the run ends, the tool calls claude was refused are counted from the output, in three kinds: the PAI guard
           (a result that holds `pai-swarm guard:`), claude's permission layer (`Permission to use ... has been denied`) and the
           auto-mode classifier (`auto mode classifier`); only results marked is_error count. The end of a run says
           `refused  guard N, permission N, classifier N` and the first 3 reasons (each cut at 120 characters, taken from the
           refusal text only, never the command; a permission refusal names only the tool; anything that looks like a key is
           replaced). The same goes into the run's record ("refused" in ROUND.json events), the partial report and
           `pai round wait`. No refusal is written as 0

  several  `pai round launch L1 L2 ... --headless --detach --write` starts several lanes with one call (see batch()):
           every lane is checked first (pause, lock, budget, L2, prompt, worktree); if any would be refused, none starts and
           each reason is printed (exit 1); otherwise they start one after the other, each as a single `--detach` does. A
           lane that fails to start after the others did: those keep running, the output says which started and which did
           not (exit 1). Several lanes without --detach are refused

Preview unless --write. Never passes a permission bypass flag. Tested with a stand-in claude only: whether a real
claude obeys the hooks and the cap, and what it may do in the chosen permission mode, is for the owner to try.
"""
import contextlib
import copy
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

import round as rnd
import round_guard
import round_launch as rl
import round_pause

try:
    from pai import config as pai_config
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from pai import config as pai_config

DEFAULT_TIMEOUT = 7200.0
DEFAULT_GRACE = 30.0
MAX_TIMEOUT = 2000000.0  # about 23 days; Popen.communicate raises OverflowError from 2**31 ms (2147483 s) on, after claude has started
OUT_SUFFIX = ".jsonl"  # claude's stream-json output; runs before NIGHT-20261207 left <run name>.json (one result object)
LAST_TOOLS = 10  # tool calls named in a partial report
LAST_TEXT = 500  # characters of the last assistant text kept in a partial report
ERR_TAIL = 4000  # bytes of the .err file kept in a partial report
MAX_LISTED = 50  # processes named one by one in ROUND.json and in a partial report; the rest are only counted
PERMISSION_MODES = ("acceptEdits", "auto", "default", "dontAsk", "manual", "plan")  # never bypassPermissions
AGENT_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID")  # the caller's session, not the lane's
TMUX_VARS = ("TMUX", "TMUX_PANE")  # the caller's tmux server: with TMUX set, a tmux client ignores TMUX_TMPDIR and talks to it
CONTINUE = "继续：先读你工作目录里的 STATUS.md 和最新 checkpoint 的 RESTART.md（有的话），从停下的地方接着做，直到每个条目都是 done、prototype、blocked 或 owner-only，然后封存 final。无人值守，不要提问，问题写进交接。"

# What the claude process does not get of the caller's environment (the caller is the coordinator): every PAI_* variable
# except WORKER_KEEP, and VAULT. A test or script run by the worker would otherwise follow PAI_ROUND_HOME, PAI_ROUND_CONFIG,
# PAI_CONFIG ... to the coordinator's real configuration and vault. The background launcher of --detach is not cleaned: it
# still needs them to find its configuration; only the claude it starts is.
WORKER_KEEP = ("PAI_RUN_ID", "PAI_BUILD")
WORKER_DROP = ("VAULT",)


def worker_env(environ):
    """`environ` as the claude process gets it: no session, tmux or PAI configuration variable of the caller."""
    return {k: v for k, v in environ.items()
            if k not in AGENT_VARS + TMUX_VARS + WORKER_DROP and (not k.startswith("PAI_") or k in WORKER_KEEP)}


# PAIR12 wisoallow I1/I2: folders of the run's own inside its TMPDIR, set after worker_env and removed with the TMPDIR.
# PAI_SWARM_HOME: worker_env drops the caller's, and without one pai falls back to the real ~/.cache/pai-swarm (the
# owner's JEV ledger, the worktree lock). XDG_CONFIG_HOME: empty, so the pai the worker runs reads no ~/.config/pai
# (round.toml, config.toml). HOME is not changed.
PRIVATE_DIRS = (("PAI_SWARM_HOME", "pai-swarm"), ("XDG_CONFIG_HOME", "xdg"))


def no_pointers_env(worktree):
    """D4: {NO_POINTERS_VAR: the Git directory of the worker's repository}. The `pai.*` keys of that repository name the
    owner's own files (pai init writes them), so the pai a worker runs there must not follow them. Only that repository:
    a test that makes a repository of its own sees its keys as before. {} when the worktree is in no repository."""
    common = pai_config.git_common_dir(worktree)
    return {pai_config.NO_POINTERS_VAR: os.path.realpath(common)} if common else {}


def private_dirs(tmpdir):
    """{variable: folder} of PRIVATE_DIRS, made empty and 0700 under the run's TMPDIR."""
    out = {}
    for var, name in PRIVATE_DIRS:
        d = os.path.join(tmpdir, name)
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)  # makedirs' mode is cut by the umask
        out[var] = d
    return out


RUN_ID_VAR = "PAI_RUN_ID"
MAX_SWEEPS = 5  # passes over /proc in reap()
REAP_GRACE = 3.0  # seconds between SIGTERM and SIGKILL for what a run left behind


def marked_processes(run_id, proc="/proc"):
    """[(pid, cmdline)] of this user's processes whose environment holds exactly PAI_RUN_ID=run_id. Matching is by that
    marker only, never by a process name or a command line (the command line is read for the report only)."""
    want = ("%s=%s" % (RUN_ID_VAR, run_id)).encode()
    me, uid, found = os.getpid(), os.getuid(), []
    try:
        names = os.listdir(proc)
    except OSError:
        return found
    for n in names:
        if not n.isdigit() or int(n) == me:
            continue
        try:
            if os.stat(os.path.join(proc, n)).st_uid != uid:
                continue
            with open(os.path.join(proc, n, "environ"), "rb") as f:
                if want not in f.read().split(b"\0"):
                    continue
            with open(os.path.join(proc, n, "cmdline"), "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        except OSError:
            continue  # gone, or not ours to read
        found.append((int(n), cmd))
    return found


def _alive(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


def tmux_sockets(tmpdir):
    """Sockets that lie under the run's TMPDIR: the only tmux servers the run may stop."""
    found = []
    for root, dirs, files in os.walk(tmpdir):
        for n in dirs + files:
            path = os.path.join(root, n)
            try:
                if stat.S_ISSOCK(os.lstat(path).st_mode):
                    found.append(path)
            except OSError:
                pass
    return found


SOCKET_PATH_MAX = 100  # a unix socket path must fit in 107 bytes; tmux adds /tmux-UID/default to TMUX_TMPDIR


def tmux_dir_for(tmpdir):
    """Where tmux keeps its sockets for this run. The run's TMPDIR when a socket fits under it; otherwise (a deep work
    folder) a short folder this run makes itself, since tmux would fail with "File name too long" there."""
    if len(os.path.join(tmpdir, "tmux-%d" % os.getuid(), "default")) <= SOCKET_PATH_MAX:
        return tmpdir, False
    base = "/tmp" if os.path.isdir("/tmp") else None
    import tempfile
    return tempfile.mkdtemp(prefix="pai-tmux-", dir=base), True


def reap(run_id, tmpdir, grace=REAP_GRACE, tmux_dir=None):
    """End what the run left behind: tmux servers on sockets in its TMPDIR, then every process carrying its marker, then
    the TMPDIR itself. Returns the record that goes into ROUND.json: counts and what was ended."""
    rec = {"run_id": run_id, "processes": 0, "killed_by_term": 0, "killed_by_kill": 0, "tmux_servers": 0, "ended": [],
           "tmpdir": tmpdir, "tmpdir_removed": False}
    tmux = shutil.which("tmux")
    extra = [tmux_dir] if tmux_dir and tmux_dir != tmpdir else []  # the short folder of tmux_dir_for, made by this run
    if extra:
        rec["tmux_tmpdir"] = tmux_dir
    for sock in ([x for d in [tmpdir] + extra for x in tmux_sockets(d)] if tmux else []):
        try:  # an exact socket path: never a bare `tmux kill-server`
            if subprocess.run([tmux, "-S", sock, "kill-server"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0:
                rec["tmux_servers"] += 1
        except (OSError, subprocess.SubprocessError):
            pass
    everyone = {}
    for _sweep in range(MAX_SWEEPS):  # a survivor may start new children while it is being ended: look again
        procs = marked_processes(run_id)
        if not procs:
            break
        everyone.update(procs)
        for sig, key in ((signal.SIGTERM, "killed_by_term"), (signal.SIGKILL, "killed_by_kill")):
            if sig == signal.SIGKILL:
                deadline = time.time() + grace
                while time.time() < deadline and any(_alive(p) for p, _ in procs):
                    time.sleep(0.05)
            still = set(marked_processes(run_id))  # one look at /proc per step; re-checked: the marker, not the number
            for pid, cmd in procs:
                if not _alive(pid) or (pid, cmd) not in still:
                    continue
                try:
                    os.kill(pid, sig)
                except OSError:
                    continue
                rec[key] += 1
    deadline = time.time() + 2
    while time.time() < deadline and any(_alive(p) for p in everyone):
        time.sleep(0.05)
    rec["ended"] = [{"pid": p, "cmd": c[:200]} for p, c in everyone.items() if not _alive(p)]
    rec["processes"] = len(rec["ended"])
    rec["survivors"] = [p for p, _ in marked_processes(run_id)]  # a fresh look, not the list of the first one
    for d in [tmpdir] + extra:  # exact paths this run made
        if os.path.isdir(d) and not os.path.islink(d):
            shutil.rmtree(d, ignore_errors=True)
    rec["tmpdir_removed"] = not any(os.path.lexists(d) for d in [tmpdir] + extra)
    return rec


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except OSError:
        return False


def _kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


def terminate(p, grace):
    """SIGTERM to claude's process group, up to `grace` seconds for the whole group to go, then SIGKILL. Returns the
    last signal needed: "SIGTERM" or "SIGKILL". A further interrupt, at any point of this (before the SIGTERM is sent,
    during the wait, while the leader is reaped), goes straight to SIGKILL: it never leaves the function by an exception
    with claude still running."""
    used = "SIGTERM"
    try:
        os.killpg(p.pid, signal.SIGTERM)
        deadline = time.time() + max(grace, 0)
        while time.time() < deadline:
            p.poll()  # reaps the leader, so that an empty group is seen as gone
            if not group_alive(p.pid):
                break
            time.sleep(0.05)
    except KeyboardInterrupt:
        used = "SIGKILL"
    except OSError:
        return used
    try:
        p.poll()
        if used == "SIGKILL" or group_alive(p.pid):
            used = "SIGKILL"
            _kill_group(p.pid)
    except KeyboardInterrupt:
        used = "SIGKILL"
        _kill_group(p.pid)
    while True:
        try:
            p.wait()
            break
        except KeyboardInterrupt:  # the wait itself was interrupted: the leader may still be there
            used = "SIGKILL"
            _kill_group(p.pid)
    return used


def git_text(cwd, *args):
    try:
        # The worktree is the run's: its own config could name a program to run (core.fsmonitor) or a hooks folder, and
        # this runs as the launcher, outside the guard. Neither is wanted for a status and a diff stat.
        # Not closed: a clean filter (filter.<name>.clean with a .gitattributes or .git/info/attributes entry) still runs
        # when status compares a file whose timestamp moved; config can name programs this call does not switch off.
        r = subprocess.run(["git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null", "-C", cwd] + list(args),
                           capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
        return (r.stdout + r.stderr).rstrip() if r.returncode == 0 or r.stdout else "(git failed: %s)" % r.stderr.strip()[:200]
    except (OSError, subprocess.SubprocessError) as e:
        return "(git not run: %s)" % e


def progress_in(text):
    """What a (cut-off) stream-json output says claude had done: {"assistant_events", "tool_calls", "last_tools" (the names of the
    last LAST_TOOLS calls, oldest first; never their input), "last_text" (the first LAST_TEXT characters of the last
    assistant text), "events", "skipped" (lines that were not JSON: a cut-off last line, noise)}. `assistant_events`
    counts `assistant` lines, not claude's num_turns: the stream splits one message into one line per content block (on
    the NAS runner's 556 recorded runs with a result the two differed in 510; counting distinct message ids still differed
    in 386). `text` is a string or an iterable of lines (a file read line by line, so a large output is not held in
    memory). Arguments of tool calls and results are never read into the report."""
    turns, tools, last_text, events, skipped = 0, [], "", 0, 0
    for line in (text.splitlines() if isinstance(text, str) else text):
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            skipped += 1
            continue
        if not isinstance(ev, dict):
            skipped += 1
            continue
        events += 1
        msg = ev.get("message")
        if ev.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        turns += 1
        content = msg.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tools.append(str(block.get("name") or "?")[:80])
            elif block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                last_text = block["text"].strip()
    return {"assistant_events": turns, "tool_calls": len(tools), "last_tools": tools[-LAST_TOOLS:], "last_text": last_text[:LAST_TEXT],
            "events": events, "skipped": skipped}


def progress_lines(out_path):
    """The partial report's section "what claude had done", read from the run's output file."""
    lines = ["## What claude had done (from %s)" % (os.path.basename(out_path) if out_path else "no output file"), ""]
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            pr = progress_in(f)
    except (OSError, TypeError) as e:
        return lines + ["(output not readable: %s)" % (getattr(e, "strerror", None) or e), ""]
    if not pr["events"]:
        return lines + ["(no stream events in the output)", ""]
    lines += ["- assistant events (not claude's turn count): %d" % pr["assistant_events"], "- tool calls: %d" % pr["tool_calls"],
              "- last %d tool call(s), oldest first: %s" % (len(pr["last_tools"]), ", ".join(pr["last_tools"]) or "none"),
              "- last assistant text (first %d characters):" % LAST_TEXT, ""]
    lines += ["  > " + x for x in (pr["last_text"].splitlines() or ["(none)"])]
    return lines + [""]


REFUSE_REASONS = 3  # reasons listed at the end of a run
REFUSE_CUT = 120  # characters of one reason
REFUSE_HEAD = 400  # where in a result the refusal wording must start
REFUSE_KINDS = ("guard", "permission", "classifier")
BUILTIN_KIND = "builtin"  # claude's own safety check ("Permission for this command was denied by a built-in Claude Code safety check")
REFUSE_FULL = 2000  # characters of one reason in refusals.jsonl (the end-of-run lines cut at REFUSE_CUT)
REFUSE_COMMAND = 4000  # characters of one refused command in refusals.jsonl
# characters of the whole refused command (`command_full`, masked first, then cut; `command_full_cut` says how many went)
REFUSE_COMMAND_FULL = 8192
REFUSALS_SUFFIX = ".refusals.jsonl"
# What counts as a value after a bare secret word (`password hunter2`, `secret: abc123`): a quoted string, or a word with a
# digit or a symbol in it. Plain words are not (`the secret store`, `password policy`, `a secret: is`).
_VALUE = r"""(?:"[^"]*"|'[^']*'|(?=[^\s,;)}\]]*[0-9@#$%^&*!+~_])[^\s,;)}\]]+)"""
_QUOTED_OR_WORD = r"""(?:"[^"]*"|'[^']*'|[^\s,;)}\]]+)"""
# a key name may carry a prefix: client_secret, access_token, db_password, x-api-key
_KEY_PREFIX = r"[A-Za-z0-9_-]{0,30}?"
_SECRET_WORD = r"(?:password|passwd|passphrase|secret|token|api[_-]?key)"
# sk-/pk_ are left alone inside a path (`/opt/notes/sk-notes`), but not right after `://` (a key as the URL's user); the
# vendor prefixes (ghp, gho, xox?, AKIA, AIza) are masked wherever they stand, a URL's user part and a path included.
_KEYLIKE = re.compile(r"(?i)\b(?:(?:(?<![/.])|(?<=://))(?:sk|pk)[-_]|ghp|gho|xox[a-z]|AKIA|AIza)[-_A-Za-z0-9]{8,}|"
                      r"\b[A-Za-z_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Za-z_]*=\S+|"
                      # an HTTP header that carries a credential (the whole value, a scheme word included)
                      r"\b(?:proxy-)?authorization\s*[:=]\s*(?:(?:bearer|basic|token|digest)\s+)?\S+|"
                      r"\b(?:x-api-key|api-key|x-auth-token|cookie|set-cookie)\s*[:=]\s*\S+|"
                      r"\bbearer\s+[A-Za-z0-9._~+/=-]{8,}|"
                      # a secret word, its opening quote and its separator, and the value: `password=x`, JSON `"password": "x"`
                      r"""["']?\b""" + _KEY_PREFIX + _SECRET_WORD + r"""\b["']?\s*=\s*""" + _QUOTED_OR_WORD + "|"
                      r"""["']?\b""" + _KEY_PREFIX + _SECRET_WORD + r"""\b["']?\s*:\s*""" + _VALUE + "|"
                      # `password hunter2`, `secret "a b"`: only a value-like thing after it, never a word of free text
                      r"\b(?:password|passwd|passphrase|secret)\s+" + _VALUE + "|"
                      # the option forms: --token X, --password=X, --password "a b c" (a following flag is not a value)
                      r"""--(?:[a-z-]*(?:token|password|passwd|secret|api-?key)[a-z-]*)(?:=""" + _QUOTED_OR_WORD
                      + r"""|\s+(?:"[^"]*"|'[^']*'|[^\s-]\S*))?|"""
                      # curl -u user:pw, --user user:pw (the colon is what makes it a credential)
                      r"""(?:(?<=\s)|^)(?:-u|--user|--proxy-user)(?:=|\s+)(?:"[^"]*:[^"]*"|'[^']*:[^']*'|[^\s:'"]+:\S+)|"""
                      # a URL with a user and a password: scheme://user:pw@host
                      r"\b[a-z][a-z0-9+.-]*://[^\s/:@]*:[^\s/@]+@\S*")
# A long run of key characters is a key, unless it is a path segment (a `/` next to it) or a file name (a `.name` after
# it), or an identifier that cannot be one (no digit, and not both cases): a path in a refusal is not a secret.
# A base64 secret may hold `/` (AWS secret keys do): a long run of letters and digits with `/` between, nothing that makes it a
# path (no leading `/` or `.`, no `-` `_` `.` in it), and a digit or both cases in it. Rare relative paths of that shape lose.
_LONG_SLASH = re.compile(r"(?<![\w/+.-])[A-Za-z0-9+]+(?:/[A-Za-z0-9+]+)+=*(?![\w/+=-]|\.\w)")
_LONG = re.compile(r"(?<![/\w+=-])[A-Za-z0-9+_=-]{32,}(?![/\w+=-]|\.\w)")
# mysql -pSECRET: the password stuck to -p (with a space after -p it is only a prompt); only where the line names such a client
_PASSWORD_STUCK = re.compile(r"(?i)(\b(?:mysql|mysqldump|mysqladmin|mysqlcheck|mariadb|mariadb-dump)\b[^\n|;&]*?\s)-p(?=[^\s-])\S+")


def mask_secrets(text):
    """`text` with credentials in the shapes a command line, a header, a URL or a JSON body carries them replaced by
    [redacted]. A secret word alone (`reading the secret store is not allowed`) stays: only a key with a value-like thing."""
    text = _LONG.sub(lambda m: m.group(0) if _not_a_key(m.group(0)) else "[redacted]", text)
    text = _LONG_SLASH.sub(lambda m: "[redacted]" if len(m.group(0)) >= 32 and not _not_a_key(m.group(0)) else m.group(0), text)
    return _PASSWORD_STUCK.sub(r"\1[redacted]", _KEYLIKE.sub("[redacted]", text))


def _not_a_key(s):
    return not (re.search(r"[0-9]", s) or (re.search(r"[A-Z]", s) and re.search(r"[a-z]", s)))


def _result_text(block):
    c = block.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and isinstance(x.get("text"), str))
    return ""


def refusal_full(text):
    """(kind, reason) for the text of a tool result that is a refusal, else None. The reason is the whole refusal line, masked
    and cut only at REFUSE_FULL: a permission refusal names the tool and never the command it was asked to run."""
    # a refusal is the whole result, so it starts with claude's own wording; a command that failed and merely printed
    # one of these words (a test run, a grep of the guard's source) starts with "Exit code" or its own output
    head = text.lstrip()[:REFUSE_HEAD]
    # claude wraps a hook refusal as `PreToolUse:Bash hook error: [<the hook's whole command line>]: pai-swarm guard: ...`
    # on one line; that command line alone is 400-700 characters in real runs, so look on the whole first line
    first = text.lstrip().split("\n", 1)[0]
    if head.startswith("pai-swarm guard:") or (head.startswith("PreToolUse:") and "pai-swarm guard:" in first):
        kind, reason = "guard", text[text.index("pai-swarm guard:") + len("pai-swarm guard:"):]
    elif re.match(r"(?:Permission for this action was denied by|Action blocked by|Blocked by) the (?:Claude Code )?auto mode classifier", head):
        kind, reason = "classifier", text[text.index("auto mode classifier"):]
    elif re.match(r"Permission for this [a-z ]+ was denied by a built-in Claude Code safety check", head):
        kind, reason = BUILTIN_KIND, text.lstrip()
    else:
        m = re.match(r"\s*Permission to use (\S+)", text)
        if not m or "has been denied" not in text:
            return None
        kind, reason = "permission", "Permission to use %s has been denied (command not shown)" % m.group(1)
    reason = mask_secrets((reason.strip().splitlines() or [""])[0].strip())
    return kind, reason[:REFUSE_FULL]


def refusal_of(text):
    """(kind, reason) as refusal_full, the reason cut at REFUSE_CUT (the end-of-run lines)."""
    found = refusal_full(text)
    return None if found is None else (found[0], found[1][:REFUSE_CUT])


def _command_of(use):
    """The command (or the file or pattern) a tool_use block asked for, as one string; "" when it names none."""
    inp = use.get("input") if isinstance(use, dict) else None
    if not isinstance(inp, dict):
        return ""
    for k in ("command", "file_path", "path", "pattern", "url"):
        if isinstance(inp.get(k), str):
            return inp[k]
    return json.dumps(inp, sort_keys=True, default=str)


def refusal_records(text):
    """[{"kind", "reason", "command", "tool", "at"?, "command_full", "command_full_cut"?}, ...] from stream-json (a string
    or an iterable of lines): every tool result marked is_error that is a refusal, with the tool call it answers. Reason and
    commands are masked. `command` is cut at REFUSE_COMMAND as before; `command_full` is the whole command up to
    REFUSE_COMMAND_FULL, and `command_full_cut` (only when it was cut) the number of characters left out. Never raises."""
    uses, last, out = {}, None, []
    for line in (text.splitlines() if isinstance(text, str) else text):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev, dict) and ev.get("type") in ("user", "assistant") else None
        content = msg.get("content") if isinstance(msg, dict) else None
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if ev["type"] == "assistant" and b.get("type") == "tool_use":
                last = b
                if isinstance(b.get("id"), str):
                    uses[b["id"]] = b
                continue
            if not (ev["type"] == "user" and b.get("type") == "tool_result" and b.get("is_error")):
                continue
            found = refusal_full(_result_text(b))
            if not found:
                continue
            use = (uses.get(b["tool_use_id"]) if isinstance(b.get("tool_use_id"), str) else None) or last or {}
            command = mask_secrets(_command_of(use))  # masked whole, then cut: a cut never leaves half a key unmasked
            rec = {"kind": found[0], "reason": found[1], "command": command[:REFUSE_COMMAND],
                   "tool": use.get("name") if isinstance(use.get("name"), str) else None}
            if isinstance(ev.get("timestamp"), str):
                rec["at"] = ev["timestamp"]
            # added after the fields that were there (PAIR10): a reader of the old fields sees the same record
            rec["command_full"] = command[:REFUSE_COMMAND_FULL]
            if len(command) > REFUSE_COMMAND_FULL:
                rec["command_full_cut"] = len(command) - REFUSE_COMMAND_FULL
            out.append(rec)
    return out


def refusals_in(text):
    """{"guard": N, "permission": N, "classifier": N, "builtin": N, "first": ["kind: reason", ...up to REFUSE_REASONS]} from
    stream-json (a string or an iterable of lines): the tool results marked is_error whose text is a refusal. Never raises."""
    out = {k: 0 for k in REFUSE_KINDS + (BUILTIN_KIND,)}
    out["first"] = []
    for rec in refusal_records(text):
        out[rec["kind"]] += 1
        if len(out["first"]) < REFUSE_REASONS:
            out["first"].append("%s: %s" % (rec["kind"], rec["reason"][:REFUSE_CUT]))
    return out


def write_refusals(path, records):
    """<run>.refusals.jsonl: one refusal per line. True when written (a folder taken away while claude worked: False)."""
    try:
        # 0600 like the run's output: the command is masked as far as the masking goes, and no further
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


def refused_lines(ref):
    """The end-of-run lines for a record's `refused` ([] for a record made before it was counted)."""
    if not isinstance(ref, dict):
        return []
    n = int(ref.get(BUILTIN_KIND) or 0)  # shown only when there is one: a record without it reads as before
    lines = ["  refused  guard %d, permission %d, classifier %d%s" % (tuple(int(ref.get(k) or 0) for k in REFUSE_KINDS)
                                                                 + (", builtin %d" % n if n else "",))]
    return lines + ["           %d. %s" % (i, x) for i, x in enumerate(ref.get("first") or [], 1)]


def refusals_of_file(out_path):
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            return refusals_in(f)
    except (OSError, TypeError):
        return None


def refused_section(out_path):
    ref = refusals_of_file(out_path)
    return ["(output not readable)"] if ref is None else [x.strip() for x in refused_lines(ref)]


def write_partial(r, ln, path, why, seconds, signal_used, err_path, reaped, grace, out_path=None):
    """<run name>.partial.md: what a timed-out or interrupted run leaves. Written whether or not claude left a result."""
    cp = rl.rs.latest_checkpoint(ln.get("handoff_dir") or "")
    try:
        with open(err_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - ERR_TAIL))
            tail = f.read().decode("utf-8", "replace").strip()
    except OSError:
        tail = ""
    base = r.get("base_sha") or "HEAD"
    ended = reaped.get("ended") or []
    lines = ["# Partial report of an unfinished headless run", "",
             "- lane: %s" % ln["name"], "- reason: %s" % why, "- time used: %.1f s" % seconds,
             "- ended with: %s (SIGTERM first, %g s of grace)" % (signal_used, grace),
             "- newest checkpoint: %s" % (cp["name"] if cp else "none"),
             "- base: %s" % base[:12], ""] + progress_lines(out_path) + [
             "## Refused tool calls (from the output file)", ""] + refused_section(out_path) + [""] + [
             "## git status --porcelain (%s)" % ln["worktree"], "", "```", git_text(ln["worktree"], "status", "--porcelain") or "(clean)", "```", "",
             "## git diff --stat %s" % base[:12], "", "```", git_text(ln["worktree"], "diff", "--stat", base) or "(no tracked change)", "```", "",
             "## .err (last %d bytes)" % ERR_TAIL, "", "```", tail or "(empty)", "```", "",
             "## reaped after the run (%d process(es), %d tmux server(s); private TMPDIR %s)" % (
                 reaped.get("processes", 0), reaped.get("tmux_servers", 0),
                 "removed" if reaped.get("tmpdir_removed") else "NOT removed"), ""]
    lines += ["- pid %s: %s" % (x["pid"], x["cmd"]) for x in ended[:MAX_LISTED]] or ["(nothing was left)"]
    if len(ended) > MAX_LISTED:
        lines.append("- …and %d more" % (len(ended) - MAX_LISTED))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def budget_of(a, cfg):
    value, source = a.max_budget_usd, "--max-budget-usd"
    if value is None:
        value, source = headless_of(cfg).get("max_budget_usd"), "round.toml [headless]"
    if value is None:
        raise rnd.RoundError("a headless run needs a budget: --max-budget-usd N (or max_budget_usd under [headless] in "
                             "round.toml). The owner decides the number; nothing was started")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
        raise rnd.RoundError("budget %r (%s): a number of US dollars above 0" % (value, source))
    return float(value), source


BROAD_RULES = ("Bash", "Bash()", "Bash(*)", "Bash(:*)", "*")

DENY = (  # the NAS runner's list (bench runner.py); every headless run is told these are never allowed
    "WebFetch", "WebSearch", "Bash(git push:*)", "Bash(git remote:*)", "Bash(curl:*)", "Bash(wget:*)", "Bash(ssh:*)",
    "Bash(scp:*)", "Bash(rsync:*)", "Bash(sudo:*)", "Bash(su:*)", "Bash(rm -rf /:*)", "Bash(rm -rf ~:*)",
    "Bash(crontab:*)", "Bash(systemctl:*)", "Bash(docker:*)", "Bash(pip install:*)", "Bash(npm install:*)",
    "Bash(printenv:*)", "Bash(env)",
    # D6: `Bash(git apply --check:*)` of DEFAULT_ALLOW is a prefix rule, so it also lets `git apply --check --apply p.patch`
    # through without a prompt. The guard refuses these forms (and their abbreviations) too; this is the second check.
    # git takes any unambiguous start of a long option, so the rules end at the shortest one: --ap, --ind, --ca, --3, --rej, and
    # --int(ent-to-add) and --bu(ild-fake-ancestor), which the guard refuses as well. Short options bundled with -3 (-v3)
    # are left to the guard: a `*` pattern cannot tell them from a file name.
    "Bash(git apply * --ap*)", "Bash(git apply * --ind*)", "Bash(git apply * --ca*)", "Bash(git apply * --3*)",
    "Bash(git apply * -3*)", "Bash(git apply * --rej*)", "Bash(git apply * --int*)", "Bash(git apply * --bu*)")

# O14 (PAIR12 wisoallow I3): read-only rules every headless run allows, after the owner's [headless] allowed_tools. In
# 12-08 runs claude's permission layer refused mostly `git apply --check`, and a lane handed in a patch that did not apply.
# Only commands that read: nothing that writes, commits, pushes or reaches the network. The guard hooks still judge each
# call (an allow rule only skips claude's prompt). A deny rule (built-in or round.toml) still wins; the preview marks it.
# Not `git diff`: with a path outside the repository (or --no-index) it prints any file this user can read, for example
# a key file outside the worktree, and the guard does not judge reads (wisoallowrev F2). log and show read objects only.
DEFAULT_ALLOW = ("Bash(git apply --check:*)", "Bash(git status:*)", "Bash(git log:*)", "Bash(git show:*)")


def headless_of(cfg):
    """The [headless] table of round.toml ({} when there is none); a value that is not a table is refused, nothing started."""
    table = (cfg or {}).get("headless")
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise rnd.RoundError("[headless] in round.toml must be a table ([headless] with keys under it), got %r" % (table,))
    return table


def rule_shape_ok(x):
    """A permission rule launch takes: a string that is not blank and does not begin with "-" (tested as written, not
    stripped: " -x" passes). pai/doctor.py `_rule_shape_ok` is a copy; tests/test_doctor_headless.py keeps them equal."""
    return isinstance(x, str) and bool(x.strip()) and not x.startswith("-")


def allowed_of(cfg):
    """The owner's [headless] allowed_tools as written, then each DEFAULT_ALLOW rule the owner did not list."""
    rules = owner_allowed_of(cfg)
    return rules + [x for x in DEFAULT_ALLOW if x not in rules]


def owner_allowed_of(cfg):
    rules = headless_of(cfg).get("allowed_tools") or []
    if not isinstance(rules, list) or not all(rule_shape_ok(x) for x in rules):
        raise rnd.RoundError("[headless] allowed_tools in round.toml: a list of Claude Code permission rules")
    for x in rules:
        if x.strip() in BROAD_RULES:
            raise rnd.RoundError("[headless] allowed_tools: %r allows every command; name the commands" % x)
    return list(rules)


def deny_of(cfg):
    """DENY plus the owner's `[headless] disallowed_tools`: appended, never removing a built-in rule."""
    extra = headless_of(cfg).get("disallowed_tools") or []
    if not isinstance(extra, list) or not all(rule_shape_ok(x) for x in extra):
        raise rnd.RoundError("[headless] disallowed_tools in round.toml: a list of Claude Code permission rules")
    return list(DENY) + [x for x in extra if x not in DENY]


def mcp_of(cfg):
    """The one MCP config file of headless runs (an absolute path, JSON object), or None: no server at all."""
    path = headless_of(cfg).get("mcp_config")
    if path is None:
        return None
    if not isinstance(path, str) or not (os.path.isabs(path) or path.startswith("~/")) or not path.strip():
        raise rnd.RoundError("[headless] mcp_config in round.toml: an absolute path (or ~/...) of a JSON file, got %r" % (path,))
    path = os.path.expanduser(path)
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):  # a FIFO would block the open: nothing was started, say so
            raise OSError(0, "not a regular file")
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except OSError as e:
        raise rnd.RoundError("[headless] mcp_config %s cannot be read (%s); nothing was started" % (path, e.strerror or e))
    except ValueError:
        raise rnd.RoundError("[headless] mcp_config %s is not JSON; nothing was started" % path)
    if not isinstance(doc, dict):
        raise rnd.RoundError("[headless] mcp_config %s is not a JSON object (the servers go under mcpServers); nothing was "
                             "started" % path)
    return path


def _split_rule(x):
    """("Tool", "content" or None, content ends in ":*") of a rule written `Tool` or `Tool(content)` or `Tool(prefix:*)`."""
    x = x.strip()
    if "(" not in x or not x.endswith(")"):
        return x, None, False
    tool, _, body = x[:-1].partition("(")
    star = body.endswith(":*")
    return tool.strip(), body[:-2] if star else body, star


def denied_by(rule, denied):
    """The deny rule that makes this allow rule do nothing, or None: the same text; a bare `Tool` deny (all of that tool);
    or a `Tool(prefix:*)` deny whose prefix is the allow rule's whole content or the front of it up to a space
    (`Bash(curl:*)` covers `Bash(curl https://x:*)` and `Bash(curl)`, not `Bash(curlx:*)`). An allow rule wider than the deny
    (`Bash(curl:*)` against `Bash(curl https://x:*)`) is not covered: part of it still works."""
    if rule in denied:
        return rule
    tool, content, _ = _split_rule(rule)
    for d in denied:
        dtool, dcontent, dstar = _split_rule(d)
        if dtool != tool:
            continue
        if dcontent is None:
            return d
        if dstar and content is not None and (content == dcontent or content.startswith(dcontent + " ")):
            return d
    return None


def permission_lines(ln, mode, rules, denied=DENY, owner=None):
    """What the launch preview says about permissions, so a lane that cannot run anything is seen before it costs money.
    `rules` is what allowed_of gives, `owner` the owner's part of it (None: every rule that is not in DEFAULT_ALLOW).
    A rule that is also on the deny list, or narrower than a deny rule's prefix, is marked: claude lets a deny rule win,
    so that allow does nothing; a built-in default is marked `default;` there."""
    owner = [x for x in rules if x not in DEFAULT_ALLOW] if owner is None else owner
    shown = []
    for x in rules:
        d = denied_by(x, denied)
        tag = "" if x in owner else "default; "
        shown.append(x if d is None else "%s (%salso denied: no effect)" % (x, tag) if d == x else
                     "%s (%scovered by deny %s: no effect)" % (x, tag, d))
    lines = ["  allow    %d built-in read-only rule(s) and %d from round.toml [headless] allowed_tools: %s" % (
        len(rules) - len(owner), len(owner), ", ".join(shown))] if rules else []
    if owner or mode == "auto":
        return lines
    checks = [c[1] for c in (ln.get("def") or {}).get("checks") or [] if isinstance(c, (list, tuple)) and len(c) == 2]
    return lines + [
        "  WARNING  permission mode %s and no allow rule in round.toml (only the read-only defaults): unless your own "
        "Claude settings allow them, claude -p refuses commands that need approval (%s) and reads outside the worktree, "
        "handoff and work folders. Rules are the owner's decision: [headless] allowed_tools in round.toml" % (
            mode, ", ".join(checks + ["pai queue", "pai handoff seal"]))]


BEAT_FILE = "headless.beat.json"  # <work_dir>: one record, the run that holds (or last held) the lane's lock
BEAT_FORMAT = "pai-headless-beat/1"


def beat_path(ln):
    return os.path.join(ln["work_dir"], BEAT_FILE)


def write_beat(ln, doc):
    """The heartbeat record, written whole and atomically. None, or why it was not written: it is a display, so a
    failure here never stops or fails the run."""
    try:
        rnd.write_atomic(beat_path(ln), json.dumps(dict(doc, format=BEAT_FORMAT), indent=1) + "\n")
        return None
    except OSError as e:
        return e.strerror or str(e)


def lock(ln):
    """An exclusive lock on the lane's headless run, or None when one is running. Kept open by the caller."""
    import fcntl
    os.makedirs(ln["work_dir"], exist_ok=True)
    f = open(os.path.join(ln["work_dir"], "headless.lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


@contextlib.contextmanager
def claim(r, ln):
    """The two locks a run starts under: the round's dispatch lock first (so a pause never sees the lane lock of a run it
    can still refuse), then the lane's. Yields the function that lets go of the dispatch lock once claude is started, or
    None when a run of this lane is going; the lane's lock is held to the end of the block."""
    with round_pause.dispatch_lock(r, "pai round launch --headless --write", ln["name"]) as release:
        round_pause.refuse(r, "pai round launch --headless --write")  # again: no pause can land before the start now
        held = lock(ln)
        if held is None:
            yield None
            return
        with held:
            yield release


def running(ln):
    """True while a headless run of this lane holds its lock (for pai round status)."""
    if not os.path.isfile(os.path.join(ln.get("work_dir") or "", "headless.lock")):
        return False
    f = lock(ln)
    if f is None:
        return True
    f.close()
    return False


def prompt_text(r, ln, resume):
    if resume:
        sid = (ln.get("headless") or {}).get("session_id")
        if not sid:
            raise rnd.RoundError("--resume: lane %s has no headless session on record; start it without --resume" % ln["name"])
        try:
            text = rl.next_message(r, ln)[0]
        except rnd.RoundError:
            text = CONTINUE
        return sid, text
    path = ln.get("prompt_file")
    if not path or not os.path.isfile(path):
        raise rnd.RoundError("lane %s has no prompt file: pai round prompt render %s --write" % (ln["name"], ln["name"]))
    with open(path, "rb") as f:
        data = f.read()
    if ln.get("prompt_sha256") and rnd.sha256_bytes(data) != ln["prompt_sha256"]:
        raise rnd.RoundError("REFUSED: %s changed since it was recorded in ROUND.json (the owner confirmed other text); "
                             "pai round prompt render %s shows the difference" % (path, ln["name"]))
    return None, data.decode("utf-8")


def command(ln, add_dirs, st, budget, settings, session=None, allowed=(), denied=DENY, mcp_config=None):
    argv = [rl.claude_program(), "-p", "--output-format", "stream-json", "--verbose", "--max-budget-usd", "%g" % budget, "--settings", settings]
    for d in add_dirs:
        argv += ["--add-dir", d]
    if st["model"]:
        argv += ["--model", st["model"]]
    if st["effort"]:
        argv += ["--effort", st["effort"]]
    mode = (ln.get("def") or {}).get("permission_mode") or "acceptEdits"
    if mode not in PERMISSION_MODES:
        raise rnd.RoundError("permission_mode %r: a headless run takes %s" % (mode, ", ".join(PERMISSION_MODES)))
    if allowed:
        argv += ["--allowedTools"] + list(allowed)  # takes several values: a flag must follow
    argv += ["--disallowedTools"] + list(denied)  # several values too; never empty, never optional
    if mcp_config:
        argv += ["--mcp-config", mcp_config]  # several values too: --strict-mcp-config must follow at once
    argv += ["--strict-mcp-config"]  # always: no MCP server outside --mcp-config, and none without it
    argv += ["--permission-mode", mode]
    if session:
        argv += ["--resume", session]
    return argv


def result_in(text):
    """The same, from the text of the output."""
    text = text.strip()
    for chunk in [text] + text.splitlines()[::-1]:
        try:
            d = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(d, list):
            d = next((x for x in reversed(d) if isinstance(x, dict) and x.get("type") == "result"), None)
        if isinstance(d, dict) and ("total_cost_usd" in d or "cost_usd" in d or d.get("type") == "result"):
            return d
    return None


REASON_MAX = 240  # characters of claude's error text in ROUND.json and in the `reason` line


def error_reason(text, res):
    """{"text": ..., "login": bool} of a run whose result says is_error, or None: claude's own error text on one line,
    masked and cut. The result of such a run reads `subtype: success`, so without it `ended    exit 1, success` is all
    a reader sees. `login` is claude's `authentication_failed` mark on an assistant event, not a guess from the words."""
    if not res.get("is_error"):
        return None
    login = False
    for line in text.splitlines():
        if '"authentication_failed"' not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        login = login or (isinstance(ev, dict) and ev.get("type") == "assistant" and ev.get("error") == "authentication_failed")
    said = res.get("result")
    said = " ".join(mask_secrets(said).split()) if isinstance(said, str) else ""
    said = "".join(c if c.isprintable() else " " for c in said)
    if not said and not login:
        return None
    return {"text": said if len(said) <= REASON_MAX else said[:REASON_MAX - 1] + "…", "login": login}


def reported_cost(res):
    """The total USD claude reported in a result, or None (a number only: an int such as 0 counts, a bool does not)."""
    v = res.get("total_cost_usd", res.get("cost_usd"))
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def run_failed(why, code, res):
    """A run failed when it was stopped, claude exited non-zero, there is no result line, or the result says is_error
    (a rate limit comes as subtype "success" with is_error true)."""
    return bool(why) or code != 0 or not res or bool(res.get("is_error"))


def run_cost(previous, session, reported):
    """The cost of this run. claude reports a resumed session's total so far (seen in the A12 records), so the
    earlier runs of the same session are subtracted; a smaller number is taken as this run's own."""
    if reported is None:
        return None
    before = (previous.get("sessions") or {}).get(session) if session else None
    return round(reported - before, 6) if isinstance(before, (int, float)) and reported >= before else reported


def record(r, name, entry, session, reported):
    """usage.jsonl for pai round budget, and the lane's `headless` summary in ROUND.json (locked)."""
    import fcntl
    path = r["_path"]
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = rnd.load_round(path)
        ln = rnd.lane(cur, name)
        h = dict(ln.get("headless") or {})
        cost = run_cost(h, session, reported)
        line = dict(entry, at=rnd.now(), source="claude -p headless", session_id=session,
                    session_total_usd=reported)
        if cost is not None:
            line["total_cost_usd"] = cost
        try:  # the run is over and cost money: a folder taken away meanwhile is made again, and a log that still
            # cannot be written must not stop the summary below from being recorded (J17)
            os.makedirs(ln["work_dir"], exist_ok=True)
            with open(os.path.join(ln["work_dir"], "usage.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as e:
            entry = dict(entry, usage_log="not written: %s" % (e.strerror or e))
        sessions = dict(h.get("sessions") or {})
        if session and reported is not None:
            sessions[session] = reported
        h.update(runs=int(h.get("runs") or 0) + 1, sessions=sessions, last_exit=entry["exit"],
                 session_id=session or h.get("session_id"),
                 usd=round(float(h.get("usd") or 0) + (cost or 0), 6),
                 unknown_cost_runs=int(h.get("unknown_cost_runs") or 0) + (cost is None))
        ln["headless"] = h
        ln["events"] = (ln.get("events") or [])[-199:] + [dict(entry, kind="headless", at=rnd.now(), cost_usd=cost)]
        rnd.write_atomic(path, rnd.dump_round(cur))
    return cost, h


def end_lines(entry, cost, h):
    """The lines that end a run's report: ended, cost, reaped, partial. `pai round launch --headless` prints them when the
    run ends, `pai round wait` prints the same from the run's record in ROUND.json."""
    reaped = entry.get("reaped") or {}
    why, code, subtype = entry.get("stopped"), entry.get("exit"), entry.get("subtype")
    lines = ["  ended    exit %s%s%s" % (code, ", %s" % why if why else "", ", %s" % subtype if subtype else ""),
             "  cost     this run %s; lane total %.4f USD%s" % (
                 "%.4f USD" % cost if cost is not None else "UNKNOWN (no result from claude)", h.get("usd") or 0,
                 " + %d run(s) of unknown cost" % h["unknown_cost_runs"] if h.get("unknown_cost_runs") else ""),
             "  reaped   %d process(es), %d tmux server(s); private TMPDIR %s" % (
                 reaped.get("processes", 0), reaped.get("tmux_servers", 0),
                 "removed" if reaped.get("tmpdir_removed") else "NOT removed: " + str(reaped.get("tmpdir")))]
    reason = entry.get("reason") or {}
    if reason.get("text"):
        lines.insert(1, "  reason   claude said: %s" % reason["text"])
    if reason.get("login"):
        lines.insert(2 if reason.get("text") else 1, "  login    claude's sign-in on this machine is not valid, so a lane cannot run here: sign in "
                     "with `claude auth login`, then launch again")
    if isinstance(entry.get("quota_exhausted"), dict):
        import round_budget
        lines.append("  quota    " + round_budget.quota_exhausted_text(entry["quota_exhausted"]))
    lines += refused_lines(entry.get("refused"))
    if entry.get("partial"):
        lines.append("  partial  %s (what the run left: git status, diff, checkpoint, .err tail, what was reaped)" % entry["partial"])
    return lines


# PAIR19 preflight: is claude signed in? Asked before anything starts (a preview as well), once for a batch.
SIGNIN_TIMEOUT = 5.0  # seconds `claude auth status` may take; a slower answer is "could not be checked", never a refusal
# Variables that give claude its credentials (or its provider) without `claude auth login`: only whether one is set is looked at,
# never its value, and `claude auth status` is not asked then (it says nothing about them, so it could refuse a run that works).
CREDENTIAL_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                   "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
SIGNIN_LOGIN = "sign in with `claude auth login`, then launch again"


def signin_state(environ):
    """(state, text) for the sign-in of the claude that a headless run would start: state "no" only when `claude auth status`
    says so in so many words ({"loggedIn": false}); "env" when a credential variable is set (named, not read); "ok" when it
    says {"loggedIn": true}; "unknown" for anything else (no such subcommand, a timeout, an output nobody knows, claude not
    found). `text` never holds claude's own answer (it may name the account). An expired login that `auth status` still
    reports as signed in is not caught here: that is only seen when a run ends (`reason.login`)."""
    named = [v for v in CREDENTIAL_VARS if (environ.get(v) or "").strip()]
    if named:
        return "env", "not asked: %s is set, claude uses it (only that it is set was looked at; whether it works is not)" % named[0]
    try:
        p = subprocess.Popen([rl.claude_program(), "auth", "status"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=worker_env(environ), start_new_session=True)
    except OSError:
        return "unknown", "claude could not be started"
    try:
        out, _ = p.communicate(timeout=SIGNIN_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill_group(p.pid)
        try:
            p.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:  # a grandchild that left the group still holds the pipes: do not wait for it
            for pipe in (p.stdout, p.stderr):
                pipe.close()
            p.wait()
        return "unknown", "`claude auth status` timed out after %g s" % SIGNIN_TIMEOUT
    try:
        auth = json.loads(out.decode("utf-8", errors="replace")) if out.strip() else None
    except ValueError:
        auth = None
    if isinstance(auth, dict) and auth.get("loggedIn") is False:
        return "no", "claude is not signed in on this machine"
    if isinstance(auth, dict) and auth.get("loggedIn") is True and p.returncode == 0:
        return "ok", "claude is signed in (`claude auth status`; an expired login that it still reports as signed in is not caught)"
    return "unknown", "`claude auth status` gave no answer this check knows (exit %s)" % p.returncode


def prior_login_failure(r):
    """The name of the lane whose latest run ended on a sign-in (`reason.login`) when no run of the round has succeeded since,
    else None. Read from the lanes' headless events in ROUND.json; a run is a success when it exited 0 and is not `failed`."""
    bad, good = None, ""
    for ln in r.get("lanes") or []:
        for ev in ln.get("events") or []:
            if not isinstance(ev, dict) or ev.get("kind") != "headless":
                continue
            at = str(ev.get("at") or "")
            if isinstance((ev.get("reason") or {}).get("login"), bool) and ev["reason"]["login"]:
                if bad is None or at >= bad[0]:
                    bad = (at, ln.get("name"))
            elif ev.get("exit") == 0 and not ev.get("failed"):
                good = max(good, at)
    return bad[1] if bad and bad[0] > good else None  # a tie (times are whole seconds): the success wins, the note is only a note


def signin_gate(r, a, log):
    """True when the launch may go on. Prints the `sign-in` line(s). `a.signin` holds an answer already asked for (a batch asks
    once); a.signin_checked (the background run of a batch) skips the question and says nothing."""
    if getattr(a, "signin_checked", False):
        return True
    state = getattr(a, "signin", None)
    if state is None:
        state = a.signin = signin_state(os.environ)
    if state[0] == "no":
        log("  REFUSED: %s: %s; nothing was started" % (state[1], SIGNIN_LOGIN))
        return False
    if state[0] == "unknown":
        log("  sign-in  could not be checked (%s); starting anyway: if claude is not signed in the run ends at once, "
            "and `claude auth login` fixes that" % state[1])
    else:
        log("  sign-in  %s" % state[1])
    who = prior_login_failure(r)
    if who:
        log("  sign-in  note: the last run (lane %s) ended because claude was not signed in, and no run has succeeded since; "
            "if that is still so, run `claude auth login` first" % who)
    return True


def version_gate(a, log):
    """True when the claude a run would start is Claude Code 2.1.295 or newer (round_launch.claude_version_gate: the guard's
    onFailure block). Asked once per command: a batch asks before its first lane and its lanes reuse the answer; the
    background run of a batch (--signin-checked: the batch asked its preflight questions) does not ask again."""
    if getattr(a, "signin_checked", False):
        return True
    if getattr(a, "claude_ok", None) is None:
        a.claude_ok = rl.claude_version_gate(log, worker_env(os.environ))
    return a.claude_ok


def check_timing(a):
    """--timeout above 0 and --grace 0 or more, both finite numbers (None: the default): a RoundError, before anything is
    started, for a value that would end the run at once or never (--timeout -1, --timeout 0, --grace -5, nan, inf)."""
    for flag, val, lo in (("--timeout", getattr(a, "timeout", None), "above 0 and at most %d" % MAX_TIMEOUT), ("--grace", getattr(a, "grace", None), "0 or more")):
        if val is None:
            continue
        ok = not isinstance(val, bool) and isinstance(val, (int, float)) and val == val and abs(val) != float("inf") \
            and (0 < val <= MAX_TIMEOUT if flag == "--timeout" else val >= 0)
        if not ok:
            raise rnd.RoundError("%s %r: a number of seconds, %s; nothing was started" % (flag, val, lo))


def quota_refused(r, a, log, now=None):
    """True when `--stop-at-5h` / `--stop-at-week` is met by the newest unexpired reading of the round's headless logs: the
    refusal is logged. No reading, or an expired one: "unknown" is logged and the launch goes on. Neither option: silent."""
    import round_budget as rb
    five, week = getattr(a, "stop_at_5h", None), getattr(a, "stop_at_week", None)
    if five is None and week is None:
        return False
    if five is not None:
        rb.quota_percent("--stop-at-5h", five)
    if week is not None:
        rb.quota_percent("--stop-at-week", week)
    stop, notes = rb.quota_gate(rb.quota_latest(r, now=now), five, week, now)
    for n in notes:
        log("  quota    " + n)
    if stop:
        log("  REFUSED: quota: " + stop)
    return bool(stop)


def launch(r, ln, a, cfg, log):
    check_timing(a)
    import round_budget
    for flag, v in (("--stop-at-5h", getattr(a, "stop_at_5h", None)), ("--stop-at-week", getattr(a, "stop_at_week", None))):
        if v is not None:
            round_budget.quota_percent(flag, v)
    if a.write:
        round_pause.refuse(r, "pai round launch --headless --write")
    if a.no_guard:
        raise rnd.RoundError("REFUSED: a headless run always has the guard; --no-guard is for a session you watch")
    if a.paste_prompt:
        log("  note     --paste-prompt is not needed: a headless run gets the prompt on standard input")
    if (ln.get("def") or {}).get("agent", "claude") != "claude":
        raise rnd.RoundError("lane %s uses %s; --headless runs claude only" % (ln["name"], ln["def"]["agent"]))
    if not os.path.isdir(ln["worktree"]):
        raise rnd.RoundError("the worktree %s is missing; pai round new %s %s --write creates it" % (
            ln["worktree"], r["project"], r["round"]))
    budget, budget_from = budget_of(a, cfg)
    grace = getattr(a, "grace", None)
    grace = DEFAULT_GRACE if grace is None else grace
    log("pai round launch %s --headless%s" % (ln["name"], "" if a.write else "  (preview: add --write)"))
    round_pause.preview_note(r, "launch --headless --write", log)
    add_dirs, l2_refused = rl.l2_gate(r, ln, log, a.allow_stale_l2)
    add_dirs = rl.add_round_docs(r, cfg, add_dirs, log)
    st = rl.launch_settings(r, ln, cfg)
    session, text = prompt_text(r, ln, a.resume)
    gpath = round_guard.settings_path(ln)
    rules, owner_rules = allowed_of(cfg), owner_allowed_of(cfg)
    deny, mcp = deny_of(cfg), mcp_of(cfg)
    argv = command(ln, add_dirs, st, budget, gpath, session, rules, deny, mcp)
    log("  guard    %s (swarm/guard.py hooks, as an interactive launch)" % gpath)
    log("  budget   %g USD for this run (%s)" % (budget, budget_from))
    log("  model    %s, effort %s" % (st["model"] or "(claude's default)", st["effort"] or "(claude's default)"))
    for line in permission_lines(ln, argv[argv.index("--permission-mode") + 1], rules, deny, owner_rules):
        log(line)
    log("  MCP      %s" % ("%s (round.toml [headless] mcp_config), --strict-mcp-config" % mcp if mcp
                           else "none: --strict-mcp-config, no server loads"))
    log("  deny     %d built-in rule(s) + %d from round.toml [headless] disallowed_tools (--disallowedTools)" % (
        len(DENY), len(deny) - len(DENY)))
    log("  in       %s" % ln["worktree"])
    log("  command  %s" % " ".join(argv))
    log("  stdin    %s, sha256 %s" % ("the resume message" if session else ln["prompt_file"],
                                      rnd.sha256_bytes(text.encode("utf-8"))[:16]))
    tmux = rl.tmux_for()
    if tmux.bin:
        row, w = rl.lane_state(tmux, ln)
        if w and row.get("agent_pid"):
            log("  REFUSED: Claude already runs for this lane in %s (pid %s)" % (ln["tmux_target"], row["agent_pid"]))
            return 1
    if quota_refused(r, a, log):
        return 1
    if not signin_gate(r, a, log):
        return 1
    if not version_gate(a, log):
        return 1
    if l2_refused:
        log("  nothing was started: `pai round l2 %s --write` regenerates the L2 (or add --allow-stale-l2)" % ln["name"])
        return 1
    if not a.write:
        return 0
    with claim(r, ln) as release:
        if release is None:
            log("  REFUSED: a headless run of this lane is already going")
            return 1
        round_guard.write_settings(r, ln)
        folder = os.path.join(ln["work_dir"], "headless")
        os.makedirs(folder, exist_ok=True)
        import tempfile
        fd, out_path = tempfile.mkstemp(prefix=time.strftime("%Y%m%dT%H%M%SZ-", time.gmtime()), suffix=OUT_SUFFIX, dir=folder)
        err_path = out_path[:-len(OUT_SUFFIX)] + ".err"
        env = worker_env(os.environ)
        run_name = os.path.basename(out_path)[:-len(OUT_SUFFIX)]
        run_id = "%s/%s" % (ln["name"], run_name)
        tmpdir = os.path.join(folder, run_name + ".tmp")
        os.makedirs(tmpdir, mode=0o700, exist_ok=True)
        tmux_dir, _short = tmux_dir_for(tmpdir)
        env.update({"TMPDIR": tmpdir, "TMUX_TMPDIR": tmux_dir, RUN_ID_VAR: run_id})
        env.update(private_dirs(tmpdir))
        env.update(no_pointers_env(ln["worktree"]))
        rl.record_event(r, ln["name"], {"kind": "headless-start", "budget_usd": budget, "model": st["model"],
                                        "effort": st["effort"], "guard": gpath, "output": out_path,
                                        "strict_mcp": True, "mcp_config": mcp, "deny_builtin": len(DENY),
                                        "deny_extra": len(deny) - len(DENY)})
        log("  running  (output %s)" % out_path)
        started, why, used = time.time(), None, None
        with os.fdopen(fd, "w+b") as out, open(err_path, "wb") as err:
            try:
                p = subprocess.Popen(argv, cwd=ln["worktree"], env=env, stdin=subprocess.PIPE, stdout=out, stderr=err,
                                     start_new_session=True)
            except OSError as e:
                for d in {tmpdir, tmux_dir}:  # the folders made above for a run that never started
                    shutil.rmtree(d, ignore_errors=True)
                raise rnd.RoundError("cannot start %s: %s" % (argv[0], e.strerror or e))
            beat = {"run_id": run_id, "launcher_pid": os.getpid(), "started_at": started, "timeout_s": a.timeout,
                    "grace_s": grace, "output": out_path, "err": err_path, "ended_at": None}
            problem = write_beat(ln, beat)
            if problem:
                log("  NOT WRITTEN  %s: %s (the run goes on; status cannot show its heartbeat)" % (beat_path(ln), problem))
            release()  # claude is started: a pause may be written now, and it sees this run
            def stop(signum, frame):  # a caller that ends us (a tool's own time limit) must not leave claude running
                raise KeyboardInterrupt
            old = {}
            if threading.current_thread() is threading.main_thread():
                old = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGHUP)}
            try:
                try:
                    p.communicate(text.encode("utf-8"), timeout=a.timeout)
                    code = p.returncode
                except (subprocess.TimeoutExpired, KeyboardInterrupt) as e:
                    why = "interrupted" if isinstance(e, KeyboardInterrupt) else "timeout after %gs" % a.timeout
                    while used is None:  # a further interrupt here goes round again; terminate() ends claude in any case
                        try:
                            used = terminate(p, grace)
                        except KeyboardInterrupt:
                            continue
                    code = p.returncode
                finally:  # the clean-up below takes a few seconds and must not be cut short by the caller's SIGTERM
                    for s in old:
                        signal.signal(s, signal.SIG_IGN)
                reaped = reap(run_id, tmpdir, tmux_dir=tmux_dir)
                write_beat(ln, dict(beat, ended_at=time.time(), ended_by=why or "exit"))
                partial = None
                if why:
                    partial = os.path.join(folder, run_name + ".partial.md")
                    try:
                        write_partial(r, ln, partial, why, time.time() - started, used, err_path, reaped, grace, out_path)
                    except OSError as e:
                        log("  NOT WRITTEN  %s: %s" % (partial, e.strerror or e))
                        partial = None
            finally:  # whatever went wrong above, the caller's own TERM and HUP handlers come back
                for s, h_ in old.items():
                    signal.signal(s, h_)
            # read from the open file, not by its name: the folder may have been taken away while claude worked (J17)
            out.flush()
            out.seek(0)
            text_out = out.read().decode("utf-8", errors="replace")
            res = result_in(text_out) or {}
            refused = refusals_in(text_out)
            refusals_path = os.path.join(folder, run_name + REFUSALS_SUFFIX)
            written = write_refusals(refusals_path, refusal_records(text_out))
            refused["file"] = os.path.relpath(refusals_path, ln["work_dir"]) if written else None
        reported = reported_cost(res)
        failed = run_failed(why, code, res)
        entry = {"exit": code, "budget_usd": budget, "seconds": round(time.time() - started, 1), "output": out_path,
                 "subtype": res.get("subtype"), "turns": res.get("num_turns"), "stopped": why, "failed": failed, "refused": refused, "reaped": {k: v for k, v in reaped.items() if k != "ended"},
                 "reaped_ended": reaped["ended"][:MAX_LISTED]}
        if len(reaped["ended"]) > MAX_LISTED:
            entry["reaped_ended_more"] = len(reaped["ended"]) - MAX_LISTED  # "…and N more": counted in reaped.processes
        reason = error_reason(text_out, res)
        if reason:
            entry["reason"] = reason
        used_up = round_budget.quota_exhausted_in(text_out)  # claude's own status field; never the words of the result
        if used_up:
            used_up["resume"] = "pai round launch %s --headless --resume --max-budget-usd %g --write --round-file %s" % (
                ln["name"], budget, shlex.quote(r.get("_path") or "ROUND.json"))
            entry["quota_exhausted"] = used_up
        if why:
            entry.update(stop_signal=used, partial=partial)
        cost, h = record(r, ln["name"], entry, res.get("session_id") or session, reported)
    for line in end_lines(entry, cost, h):
        log(line)
    over = None
    if r.get("_path"):
        import round_collect  # Z1: the budget line, with the run just recorded
        over = round_collect.pause_if_over(r, cfg or {}, log)
    if failed or over == "failed":
        log("  NOT OK   read %s and %s" % (out_path, err_path) if failed else "  NOT OK   the budget pause was not recorded")
        return 1
    log("  next     pai round status; then pai round collect (--resume continues this session)")
    return 0


DETACH_WAIT = 120.0  # seconds the caller waits for the background run to start (or be refused) before it gives up on it
DETACH_POLL = 0.05
DETACH_KILL_AFTER = 10.0  # seconds a background process that was sent SIGTERM (not started in time) has before it is killed
DETACH_BEAT_GRACE = 3.0  # seconds the lock held and a new headless-start event must stand without a heartbeat before that counts as started
DETACH_LOG_SUFFIX = ".detach.log"


def detach_argv(r, a):
    """The command line of the background process: the same `pai round launch LANE --headless --write`, without --detach."""
    argv = [sys.executable, "-B", os.path.abspath(rnd.__file__)]
    if getattr(a, "config", None):
        argv += ["--config", a.config]
    argv += ["launch", a.lane, "--round-file", r["_path"], "--headless", "--write"]
    if a.max_budget_usd is not None:
        argv += ["--max-budget-usd", repr(a.max_budget_usd)]
    for flag, val in (("--timeout", a.timeout), ("--grace", getattr(a, "grace", None)),
                      ("--stop-at-5h", getattr(a, "stop_at_5h", None)), ("--stop-at-week", getattr(a, "stop_at_week", None))):
        if val is not None:
            argv += [flag, repr(val)]
    for flag, on in (("--resume", a.resume), ("--allow-stale-l2", a.allow_stale_l2), ("--no-guard", a.no_guard),
                     ("--paste-prompt", a.paste_prompt), ("--signin-checked", getattr(a, "signin_checked", False))):
        if on:
            argv.append(flag)
    return argv


def _beat_of(ln):
    try:
        with open(beat_path(ln), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _starts_of(r, ln):
    """How many `headless-start` events the lane has in ROUND.json (read afresh: the background run writes them)."""
    try:
        cur = rnd.load_round(r["_path"])
        return sum(1 for e in rnd.lane(cur, ln["name"]).get("events") or [] if isinstance(e, dict) and e.get("kind") == "headless-start")
    except (rnd.RoundError, OSError, ValueError):
        return 0


def _lock_taken(ln):
    """True when another process holds the lane's headless lock (a shared, non-blocking probe, let go at once)."""
    import fcntl
    try:
        f = open(os.path.join(ln["work_dir"], "headless.lock"), "r")
    except OSError:
        return False
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def detach(r, ln, a, cfg, log):
    """`--headless --detach --write`: the same run in a session of its own (no terminal, no SIGHUP of the caller's, standard
    input /dev/null, output in <work_dir>/headless/<time>.detach.log), and return once it holds the lane's lock and has
    written its heartbeat. Refused before it starts (pause, lock, budget, L2, prompt sha...): the refusal is printed, the
    exit code is the run's own, no process is left. `pai round wait LANE` waits for it."""
    check_timing(a)
    if not r.get("_path"):
        raise rnd.RoundError("--detach needs a ROUND.json on disk")
    folder = os.path.join(ln["work_dir"], "headless")
    made = not os.path.isdir(folder)  # a refused start leaves nothing: not even the folder it made
    os.makedirs(folder, exist_ok=True)
    starts = _starts_of(r, ln)
    import tempfile
    fd, log_path = tempfile.mkstemp(prefix=time.strftime("%Y%m%dT%H%M%SZ-", time.gmtime()), suffix=DETACH_LOG_SUFFIX, dir=folder)
    argv = detach_argv(r, a)
    try:
        with os.fdopen(fd, "wb") as logf, open(os.devnull, "rb") as nul:
            p = subprocess.Popen(argv, cwd=ln["worktree"] if os.path.isdir(ln["worktree"]) else None, stdin=nul, stdout=logf,
                                 stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    except OSError as e:
        os.unlink(log_path)
        _drop_folder(folder, made)
        raise rnd.RoundError("cannot start the background run: %s" % (e.strerror or e))
    deadline = time.time() + DETACH_WAIT
    unbeaten = None  # since when the run holds the lock and has logged its start, with no heartbeat yet
    while True:
        code = p.poll()
        beat = _beat_of(ln)
        # Started: the run holds the lock and has written its heartbeat. A heartbeat that cannot be written (a display, which
        # never stops a run) must not make the caller end a run that has started: the lock held and a new `headless-start`
        # event in ROUND.json (written under the lock, before claude is spawned) say so as well. The event is looked for first,
        # so the lock probe never takes the lock from a run that is still on its way to it.
        # The event comes before claude is spawned and the heartbeat after it, so the two are seconds apart on a loaded machine:
        # the fallback holds only once it has stood DETACH_BEAT_GRACE without a heartbeat (else every start looks unbeaten).
        beaten = beat.get("launcher_pid") == p.pid
        if beaten or code is not None or not (_starts_of(r, ln) > starts and _lock_taken(ln)):
            unbeaten = None
        elif unbeaten is None:
            unbeaten = time.time()
        started = beaten or (unbeaten is not None and time.time() - unbeaten >= DETACH_BEAT_GRACE)
        if started:
            if code is None:
                p.returncode = 0  # not ours to wait for any more: a Popen that is dropped while running would warn (the caller
                # normally exits now and init adopts the run; a caller that stays reaps it with waitpid)
            log("pai round launch %s --headless --detach" % ln["name"])
            log("  detached pid %d (its own session; it goes on if this terminal closes)" % p.pid)
            if beat.get("launcher_pid") == p.pid:
                log("  output   %s" % beat.get("output"))
                log("  err      %s" % beat.get("err"))
            else:
                log("  heartbeat  not written (the run goes on; its output file is in ROUND.json events)")
            log("  log      %s" % log_path)
            log("  wait     pai round wait %s --round-file %s" % (ln["name"], shlex.quote(r["_path"])))
            return 0
        if code is not None:  # ended without a heartbeat: refused (or failed) before it started
            try:
                with open(log_path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                text = ""
            for line in text.splitlines():
                log(line)
            os.unlink(log_path)
            _drop_folder(folder, made)
            if code == 0:  # not a refusal: nothing to report as started
                log("  the background run ended at once without starting (exit 0)")
            return code or 1
        if time.time() >= deadline:
            p.terminate()  # not started after DETACH_WAIT: a refused start leaves nothing behind
            try:
                p.wait(timeout=DETACH_KILL_AFTER)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            log("  REFUSED: the background run did not start within %g s; it was ended (log %s)" % (DETACH_WAIT, log_path))
            return 1
        time.sleep(DETACH_POLL)


def _drop_folder(folder, made):
    """Remove the folder `detach` made when nothing is in it (a refusal leaves no trace); one that was there stays."""
    if made:
        try:
            os.rmdir(folder)
        except OSError:
            pass


def precheck(r, ln, a, cfg):
    """[] when `launch LANE --headless --write` would get past its checks now, else the reasons (lines). Starts nothing:
    the checks are those of the preview (budget, L2, prompt, worktree, a window's Claude), plus the two a preview skips
    (a pause, a running run of the lane)."""
    a2 = copy.copy(a)
    a2.lane, a2.write = ln["name"], False
    lines = []
    try:
        round_pause.refuse(r, "pai round launch --headless --write")
        code = launch(r, ln, a2, cfg, lines.append)
    except rnd.RoundError as e:
        return [str(e)]
    if code:
        why = [x.strip() for x in lines if x.strip().startswith(("REFUSED", "nothing was started"))]
        return why or [x.strip() for x in lines[-3:]] or ["refused"]
    if running(ln):
        return ["REFUSED: a headless run of this lane is already going"]
    return []


def batch(r, names, a, cfg, log):
    """`launch L1 L2 ... --headless --detach --write`: all or none to begin with. Every lane is checked first; one that
    would be refused refuses the whole batch (each reason printed, nothing started, exit 1). Then the lanes start one after
    the other, each as `--detach` of one lane does (its own lock, budget, pause and L2 check run again in its own
    process); one that fails then does not stop the others: those that started keep running, the output says which did
    not (exit 1). Ends with the `pai round wait` line for the lanes that started."""
    check_timing(a)
    if len(set(names)) != len(names):
        raise rnd.RoundError("a lane is named twice (%s); nothing was started" % ", ".join(names))
    if not r.get("_path"):
        raise rnd.RoundError("--detach needs a ROUND.json on disk")
    if a.timeout is None:
        a.timeout = DEFAULT_TIMEOUT
    if getattr(a, "grace", None) is None:
        a.grace = DEFAULT_GRACE
    lanes = [rnd.lane(r, n) for n in names]  # an unknown name: a RoundError that lists the lanes, nothing started
    log("pai round launch %s --headless --detach  (%d lanes, all or none)" % (" ".join(names), len(names)))
    a = copy.copy(a)
    a.signin = signin_state(os.environ)  # one question for all lanes; each lane's own check below reuses the answer
    if a.signin[0] == "no":
        signin_gate(r, a, log)
        log("  nothing was started: %d lane(s) not launched" % len(names))
        return 1
    if not version_gate(a, log):
        log("  nothing was started: %d lane(s) not launched" % len(names))
        return 1
    bad = {}
    quota_flags = (getattr(a, "stop_at_5h", None), getattr(a, "stop_at_week", None))
    import round_budget
    for flag, v in zip(("--stop-at-5h", "--stop-at-week"), quota_flags):
        if v is not None:
            round_budget.quota_percent(flag, v)
    a_pre = copy.copy(a)  # the quota line is not all-or-none: it is asked again before each lane starts (below)
    a_pre.stop_at_5h = a_pre.stop_at_week = None
    for ln in lanes:
        why = precheck(r, ln, a_pre, cfg)
        if why:
            bad[ln["name"]] = why
    if bad:
        for n in names:
            for i, x in enumerate(bad.get(n) or [], 1):
                log("  REFUSED  %s: %s" % (n, x) if i == 1 else "           %s" % x)
            if n not in bad:
                log("  ok       %s (would have started)" % n)
        log("  nothing was started: %d of %d lane(s) would be refused" % (len(bad), len(names)))
        return 1
    started, failed, quota_skipped = [], [], []
    signin_gate(r, a, log)  # prints the line(s) once for the batch; the background runs are told not to ask again
    a.signin_checked = True
    for i, ln in enumerate(lanes):
        if any(x is not None for x in quota_flags) and quota_refused(r, a, log):
            quota_skipped = [x["name"] for x in lanes[i:]]
            break
        a2 = copy.copy(a)
        a2.lane = ln["name"]
        code = detach(r, ln, a2, cfg, lambda s: None if s.startswith("  wait ") else log(s))
        (started if code == 0 else failed).append(ln["name"])
        if code:
            log("  NOT STARTED  %s (exit %s)" % (ln["name"], code))
    if failed or quota_skipped:
        log("  started  %s" % (", ".join(started) or "none"))
    if failed:
        log("  NOT started  %s" % ", ".join(failed))
    if quota_skipped:
        log("  not started  %s: the quota line was reached; none of them was tried, runs already going are not touched" % ", ".join(quota_skipped))
    if started:
        log("  wait     pai round wait %s --round-file %s" % (" ".join(started), shlex.quote(r["_path"])))
    return 1 if failed or quota_skipped else 0

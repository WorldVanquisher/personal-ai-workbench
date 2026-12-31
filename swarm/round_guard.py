#!/usr/bin/env python3
"""The guard for `pai round launch` lanes (R7-RUL-034, F5): swarm/guard.py's PreToolUse hooks, wired to one lane.

`pai round launch --write` writes <work_dir>/guard-settings.json and starts claude with `--settings` that file. Nothing is
written to the worktree, to the repository or to anyone's global settings. The file holds
  - permissions.deny for git/gh writes and .git (the same list pai-swarm workers get),
  - PreToolUse hooks for Bash and Edit/Write/MultiEdit/NotebookEdit that run this file, which runs swarm/guard.py:
    git/gh writes and anything touching .git are blocked; writes outside the worktree are blocked, except in the lane's
    own handoff and work folders (a worker must write its handoff and queue there) and scratch space; and, when the lane
    definition has a scope, writes inside the worktree outside scope.write + scope.append_only are blocked.
    and deletes and kills follow the lane policy (swarm/guard.py check_destructive): only literal paths inside the worktree, the
    lane's own folders or a private TMPDIR inside them (the shared /tmp can be written to, not deleted from); no pkill/killall/kill $(...);
    tmux kill-server/kill-session only with -S and a socket inside the lane.
Fail closed: a bug here blocks the call (exit 2, the reason goes to the model).

    python3 round_guard.py bash|edit --root WORKTREE [--extra DIR ...] [--allow PATH ...]     the hook (stdin: Claude's JSON)

Limits: the hook sees tool calls, not what a script does inside; the PATH shim of pai-swarm is not installed. A real agent run
is the mastermind's check (R7-RUL-034 is marked owner-only for that).
"""
import json
import os
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

SETTINGS_NAME = "guard-settings.json"
GIT_DENY_FALLBACK = ["Bash(git %s *)" % s for s in ("add", "commit", "push", "pull", "fetch", "reset", "checkout", "switch",
                     "restore", "merge", "rebase", "stash", "rm", "mv", "tag", "branch", "clean", "cherry-pick", "revert", "am",
                     "apply", "config", "remote", "worktree", "update-ref", "gc", "submodule", "init", "clone")] + \
    ["Bash(gh *)", "Edit(./.git/**)", "Write(./.git/**)"]
# A hook that times out or crashes blocks the call (Claude Code 2.1.295+); the same as pai_swarm.GUARD_HOOK_FIELDS.
HOOK_FAILURE_FALLBACK = {"timeout": 120, "onFailure": "block"}


def settings_path(ln):
    return os.path.join(ln["work_dir"], SETTINGS_NAME) if ln.get("work_dir") else None


def scope_allow(ln):
    sc = (ln.get("def") or {}).get("scope") or {}
    return [p for p in (sc.get("write") or []) + (sc.get("append_only") or []) if isinstance(p, str)]


def extra_dirs(r, ln):
    """The folders outside the worktree a worker writes to: its handoff and work folders."""
    return [d for d in (ln.get("handoff_dir"), ln.get("work_dir")) if d]


def build_settings(r, ln, python=None):
    py = shlex.quote(python or sys.executable) + " -B"
    me = shlex.quote(os.path.abspath(__file__))
    tail = " --root %s" % shlex.quote(ln["worktree"])
    tail += "".join(" --extra %s" % shlex.quote(d) for d in extra_dirs(r, ln))
    tail += "".join(" --allow %s" % shlex.quote(a) for a in scope_allow(ln))
    try:
        import pai_swarm
        deny = list(pai_swarm.GIT_DENY)
        fields = dict(pai_swarm.GUARD_HOOK_FIELDS)
    except Exception:  # noqa: BLE001  pai_swarm is large; a fixed copy of the list is the same rule
        deny = list(GIT_DENY_FALLBACK)
        fields = dict(HOOK_FAILURE_FALLBACK)
    return {"permissions": {"deny": deny},
            "env": {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
            "hooks": {"PreToolUse": [
                {"matcher": "Bash", "hooks": [dict({"type": "command", "command": "%s %s bash%s" % (py, me, tail)}, **fields)]},
                {"matcher": "Edit|Write|MultiEdit|NotebookEdit",
                 "hooks": [dict({"type": "command", "command": "%s %s edit%s" % (py, me, tail)}, **fields)]}]}}


def render_settings(r, ln, python=None):
    return json.dumps(build_settings(r, ln, python), indent=1, sort_keys=True) + "\n"


def write_settings(r, ln, python=None):
    """Write <work_dir>/guard-settings.json (mode 0600, atomic) and return its path."""
    import round as rnd
    path = settings_path(ln)
    if not path:
        raise rnd.RoundError("lane %s has no work_dir: nowhere to put its guard settings" % ln["name"])
    rnd.write_atomic(path, render_settings(r, ln, python), 0o600)
    return path


def guard_state(ln, agent_argv):
    """For `pai round status`: on | old | off | - from the running claude's own command line (`--settings <this lane's file>`).
    old (PAIR48 P48A-004): the file's guard hooks lack "onFailure": "block" (written by pai 1.1.2 or older), so a hook that
    times out or crashes lets the call run; a new launch of the lane writes them anew. An unreadable file stays on."""
    if agent_argv is None:
        return "-"
    path = settings_path(ln)
    for i, a in enumerate(agent_argv):
        if a == "--settings" and i + 1 < len(agent_argv) and path and os.path.realpath(agent_argv[i + 1]) == os.path.realpath(path):
            try:
                with open(path, encoding="utf-8") as f:
                    hooks = [h for g in json.load(f)["hooks"]["PreToolUse"] for h in g["hooks"]]
            except (OSError, ValueError, KeyError, TypeError):
                return "on"
            return "on" if all(isinstance(h, dict) and h.get("onFailure") == "block" for h in hooks) else "old"
    return "off"


# -- the hook ---------------------------------------------------------------------------------
def hook(argv):
    import guard
    extra, rest, i = [], [], 0
    while i < len(argv):
        if argv[i] == "--extra" and i + 1 < len(argv):
            extra.append(argv[i + 1])
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    original = guard.check_edit_path

    def check_edit_path(file_path, root, allowed, cwd):
        if file_path:
            p = file_path if os.path.isabs(file_path) else os.path.join(cwd or root, file_path)
            real = guard._real(p)
            if any(guard._under(real, guard._real(d)) for d in extra):
                return None  # the lane's own handoff and work folders
        return original(file_path, root, allowed, cwd)
    guard.check_edit_path = check_edit_path  # check_write_targets and hook_main look it up here
    try:
        if not rest or rest[0] not in ("bash", "edit"):
            guard.block("round_guard: first argument must be bash or edit")
        # the lane policy for deleting and killing (guard.check_destructive): literal paths inside the worktree, the lane's
        # own folders or a private TMPDIR; no pkill/killall; tmux kill-* only with -S inside the lane
        lane_args = ["--strict-destructive"] + [x for d in extra for x in ("--lane-dir", d)]
        guard.hook_main(rest[0], rest[1:] + lane_args)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001  fail closed
        guard.block("round_guard failed (%s: %s); blocked" % (type(e).__name__, e))


if __name__ == "__main__":
    hook(sys.argv[1:])

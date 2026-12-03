"""Token usage of a lane's Claude Code sessions, read from Claude's own conversation files (R7-RUL-038, C1 AC-8).

A Remote Control session reports no cost_usd, so `pai round budget` could say nothing about it. Claude Code keeps every
conversation as JSONL under <claude home>/projects/<the worktree path with every character outside A-Za-z0-9 turned into
"-">/ (CLAUDE_CONFIG_DIR, else ~/.claude); sub-agent files are in sub-folders of the session. Each `assistant` line has
`message.id` and `message.usage` {input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}. A
streamed message appears on several lines with growing counts: it is counted once, with the largest count of each field.

The result goes into the lane's `usage` in ROUND.json: {"tokens": {...}, "usd": "UNKNOWN", "source": ..., "at": ...}. Money is
never guessed from tokens (no price table is kept here): it stays UNKNOWN unless usage.jsonl has a cost_usd. Reads only
Claude's files; nothing is sent anywhere.
"""
import json
import os
import re

FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def claude_home():
    return os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join("~", ".claude"))


def project_dir(worktree, home=None):
    return os.path.join(home or claude_home(), "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(worktree)))


def _files(folder):
    for base, _, names in os.walk(folder):
        for n in sorted(names):
            if n.endswith(".jsonl"):
                yield os.path.join(base, n)


def lane_tokens(worktree, home=None):
    """{"input", "output", "cache_creation", "cache_read", "messages", "sessions", "models", "folder", "found"}; zeros and
    found False when Claude has no conversation folder for the worktree."""
    folder = project_dir(worktree, home)
    out = {"input": 0, "output": 0, "cache_creation": 0, "cache_read": 0, "messages": 0, "sessions": 0, "models": {}, "folder": folder,
           "found": os.path.isdir(folder)}
    if not out["found"]:
        return out
    best, sessions = {}, set()
    for path in _files(folder):
        sid = None
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(d, dict) or d.get("type") != "assistant":
                        continue
                    m = d.get("message") or {}
                    u = m.get("usage")
                    if not isinstance(u, dict):
                        continue
                    sid = d.get("sessionId") or os.path.basename(path)
                    key = m.get("id") or "%s:%s" % (path, d.get("uuid") or id(d))
                    cur = best.setdefault(key, {f_: 0 for f_ in FIELDS})
                    cur["model"] = m.get("model") or cur.get("model")
                    for f_ in FIELDS:
                        v = u.get(f_)
                        if isinstance(v, int) and v > cur[f_]:
                            cur[f_] = v
        except OSError:
            continue
        if sid:
            sessions.add(sid)
    for v in best.values():
        out["input"] += v["input_tokens"]
        out["output"] += v["output_tokens"]
        out["cache_creation"] += v["cache_creation_input_tokens"]
        out["cache_read"] += v["cache_read_input_tokens"]
        out["messages"] += 1
        if v.get("model"):
            out["models"][v["model"]] = out["models"].get(v["model"], 0) + v["input_tokens"] + v["output_tokens"]
    out["sessions"] = len(sessions)
    return out


def usage_record(tokens, usd, at):
    """The lane's `usage` field in ROUND.json."""
    return {"tokens": {k: tokens[k] for k in ("input", "output", "cache_creation", "cache_read", "messages", "sessions")},
            "models": tokens["models"], "usd": usd if usd else "UNKNOWN",
            "source": "claude conversation files: %s" % tokens["folder"] if tokens["found"] else "no conversation folder for this worktree: %s" % tokens["folder"],
            "at": at}


def save(r, lane_name, rec):
    """Locked read-modify-write of one lane's `usage` in ROUND.json (the same pattern as round_launch.record_event)."""
    import fcntl
    import round as rnd
    path = r.get("_path")
    if not path:
        return False
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        cur = rnd.load_round(path)
        for ln in cur["lanes"]:
            if ln["name"] == lane_name:
                ln["usage"] = rec
        rnd.write_atomic(path, rnd.dump_round(cur))
    return True

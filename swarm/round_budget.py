"""Token usage of a lane's Claude Code sessions, read from Claude's own conversation files (R7-RUL-038, C1 AC-8).

A Remote Control session reports no cost_usd, so `pai round budget` could say nothing about it. Claude Code keeps every
conversation as JSONL under <claude home>/projects/<the worktree path with every character outside A-Za-z0-9 turned into
"-">/ (CLAUDE_CONFIG_DIR, else ~/.claude); sub-agent files are in sub-folders of the session. Each `assistant` line has
`message.id` and `message.usage` {input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}. A
streamed message appears on several lines with growing counts: it is counted once, with the largest count of each field.

The result goes into the lane's `usage` in ROUND.json: {"tokens": {...}, "usd": "UNKNOWN", "source": ..., "at": ...}. Money is
never guessed from tokens (no price table is kept here): it stays UNKNOWN unless usage.jsonl has a cost_usd. Reads only
Claude's files; nothing is sent anywhere.

The second half of the file (quota_*) reads the 5-hour and weekly usage claude reports in its headless logs (PAIR26 quota).
"""
import json
import math
import os
import re
import time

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
import math
import os
import re
import time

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

# -- the 5-hour and weekly usage claude reports (PAIR26 quota) ---------------------------------------------
# How much of claude's 5-hour and weekly usage limit is used, read from the headless logs of a round (PAIR26 quota).
# 
# claude -p reports it itself, in `rate_limit_event` lines of its stream-json output:
# rate_limit_info.unifiedWindows.five_hour / seven_day {utilization: 0.32 = 32%, resetsAt: Unix seconds, status}, and
# rate_limit_info.status ("allowed", "allowed_warning" in the real logs). Nothing is asked of any server and no credential is
# read: only the files <work_dir>/headless/*.jsonl that `pai round launch --headless` already wrote.
# 
# What is read is claude's figure for the whole ACCOUNT. It is not what this round, or this lane, used: every other session of the
# same account counts in it. The events carry no time of their own, so a reading is dated by the last write of the log it came
# from (an upper bound of when claude said it: a run that went on after the event makes the reading look younger than it is).
# 
# A reading that cannot be trusted is "unknown", never a guess: a window needs a number (not a bool, finite) from 0 to 1 as
# `utilization` and a sane Unix time as `resetsAt`, else that window is unknown; an event with neither window usable is skipped.
# A window whose reset time has passed is `expired`: it is shown as such and never used to refuse a launch.

FIVE, WEEK = "five_hour", "seven_day"
WORDS = {FIVE: "5 h", WEEK: "week"}
OK_STATUS = ("allowed", "allowed_warning")  # claude's own words; anything else string-valued is "no more usage now"
MIN_TIME, MAX_TIME = 10 ** 9, 4 * 10 ** 9  # a Unix time of 2001 to 2096; outside it the number is not a time
STAMP = "%Y-%m-%d %H:%M UTC"


def _quota_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _quota_reset(v):
    return v if _quota_num(v) and MIN_TIME <= v <= MAX_TIME else None


def _quota_window(w, now):
    if not isinstance(w, dict):
        return None
    used, reset = w.get("utilization"), _quota_reset(w.get("resetsAt"))
    if not _quota_num(used) or not 0 <= used <= 1 or reset is None:
        return None
    return {"used": used, "resets_at": int(reset), "status": w.get("status") if isinstance(w.get("status"), str) else None,
            "expired": reset <= now}


def quota_event(ev, now):
    """{"five_hour": window or None, "seven_day": window or None} of one decoded event; window = {used (0..1), resets_at,
    status, expired}. Anything that is not such an event gives two Nones."""
    out = {FIVE: None, WEEK: None}
    info = ev.get("rate_limit_info") if isinstance(ev, dict) and ev.get("type") == "rate_limit_event" else None
    wins = info.get("unifiedWindows") if isinstance(info, dict) else None
    if isinstance(wins, dict):
        for k in out:
            out[k] = _quota_window(wins.get(k), now)
    return out


def _quota_events(path):
    """The decoded `rate_limit_event` lines of a file, in order (cheap text test first; a bad line is skipped)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "rate_limit_event" not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") == "rate_limit_event":
                    yield d
    except OSError:
        return


def _quota_logs(r, lane=None):
    """[(mtime, name, lane, path)] of the lanes' headless outputs, newest first."""
    found = []
    for ln in r.get("lanes") or []:
        if lane and ln.get("name") != lane:
            continue
        folder = os.path.join(ln.get("work_dir") or "", "headless")
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            if n.endswith(".jsonl"):
                p = os.path.join(folder, n)
                try:
                    found.append((os.stat(p).st_mtime, n, ln.get("name"), p))
                except OSError:
                    continue
    return sorted(found, reverse=True)


def quota_latest(r, lane=None, now=None):
    """The newest usable reading of the round (or of one lane), or None. {"lane", "at" (the log's last write, Unix seconds),
    "output", "status" (the event's own), "windows": {"five_hour": window or None, "seven_day": ...}}. The log written last that
    holds a usable event wins; inside it the last such event."""
    now = time.time() if now is None else now
    for mtime, _n, name, path in _quota_logs(r, lane):
        best = None
        for ev in _quota_events(path):
            wins = quota_event(ev, now)
            if any(wins.values()):
                best = (ev, wins)
        if best:
            st = (best[0].get("rate_limit_info") or {}).get("status")
            return {"lane": name, "at": int(mtime), "output": path, "status": st if isinstance(st, str) else None, "windows": best[1]}
    return None


def quota_exhausted_in(text):
    """None, or {"window", "status", "resets_at"} when the LAST rate_limit_event of a run's output says no usage is left: its
    status (or a window's) is a string other than allowed / allowed_warning. Only that field counts, never the words of a
    result. A run whose last event is fine, or has no status, is not exhausted."""
    last = None
    for line in text.splitlines():
        if "rate_limit_event" not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("type") == "rate_limit_event" and isinstance(d.get("rate_limit_info"), dict):
            last = d["rate_limit_info"]
    if last is None:
        return None
    wins = last.get("unifiedWindows") if isinstance(last.get("unifiedWindows"), dict) else {}

    def bad(s):
        return isinstance(s, str) and s not in OK_STATUS
    kind = last.get("rateLimitType") if isinstance(last.get("rateLimitType"), str) else None
    cand = [k for k in (kind, FIVE, WEEK) if k]
    for k in cand:
        w = wins.get(k) if isinstance(wins.get(k), dict) else {}
        st = w.get("status") if bad(w.get("status")) else (last.get("status") if k == kind and bad(last.get("status")) else None)
        if st:
            reset = _quota_reset(w.get("resetsAt"))
            if reset is None and k == kind:
                reset = _quota_reset(last.get("resetsAt"))
            return {"window": k, "status": st, "resets_at": int(reset) if reset is not None else None}
    if bad(last.get("status")):  # the event's own status, with no window to say which
        reset = _quota_reset(last.get("resetsAt"))
        return {"window": kind, "status": last["status"], "resets_at": int(reset) if reset is not None else None}
    return None


def quota_stamp(t):
    return time.strftime(STAMP, time.gmtime(t))


def quota_pct(used):
    return "%g%%" % round(used * 100, 1)


def _quota_one(name, w, now):
    if not w:
        return "%s unknown" % name
    if w["expired"]:
        return "%s %s (reset passed at %s: expired, not the current value)" % (name, quota_pct(w["used"]), quota_stamp(w["resets_at"]))
    return "%s %s (resets %s)" % (name, quota_pct(w["used"]), quota_stamp(w["resets_at"]))


def quota_line(q, now=None):
    """The one line status, budget and wait add."""
    now = time.time() if now is None else now
    return "  quota    %s, %s; read %s from lane %s; claude's figure for the whole account, not this round's use" % (
        _quota_one(WORDS[FIVE], q["windows"][FIVE], now), _quota_one(WORDS[WEEK], q["windows"][WEEK], now), quota_stamp(q["at"]), q["lane"])


def quota_json(q, now=None):
    now = time.time() if now is None else now

    def win(w):
        return {"used_percent": round(w["used"] * 100, 1), "resets_at": w["resets_at"], "expired": w["expired"]} if w else None
    return {"scope": "account", "lane": q["lane"], "read_at": q["at"], "output": q["output"], "status": q["status"],
            FIVE: win(q["windows"][FIVE]), WEEK: win(q["windows"][WEEK])}


def quota_percent(flag, v):
    if not _quota_num(v) or not 0 < v <= 100:
        raise __import__("round").RoundError("%s %r: a percent above 0 and up to 100" % (flag, v))
    return v


def quota_gate(q, five, week, now=None):
    """(refusal or None, notes): `--stop-at-5h FIVE` / `--stop-at-week WEEK` (percent or None) against the reading q. Reached
    (used >= the percent, rounded to 1e-6) in a window that has not expired refuses; no reading, an unknown window or an
    expired one lets the launch through and says "unknown"."""
    now = time.time() if now is None else now
    stop, notes = None, []
    for flag, key, limit in (("--stop-at-5h", FIVE, five), ("--stop-at-week", WEEK, week)):
        if limit is None:
            continue
        w = q["windows"][key] if q else None
        if w and not w["expired"]:
            if round(w["used"] * 100, 6) >= limit:
                stop = stop or ("%s %s used reaches %s %g%%; read %s from lane %s (claude's figure for the whole account, not this "
                                "round's use); resets %s" % (WORDS[key], quota_pct(w["used"]), flag, limit, quota_stamp(q["at"]), q["lane"],
                                                             quota_stamp(w["resets_at"])))
            continue
        why = ("the last reading is expired (its window reset at %s)" % quota_stamp(w["resets_at"])) if w else (
            "no usable reading yet" if not q else "no usable value in the last reading")
        notes.append("%s %g%%: usage unknown, %s; not blocking" % (flag, limit, why))
    return stop, notes


def quota_exhausted_text(x, now=None):
    """The words for a run that ended with no usage left: x is the record {"window", "status", "resets_at", "resume"}."""
    now = time.time() if now is None else now
    when = "resets %s%s" % (quota_stamp(x["resets_at"]), " (that time has passed)" if x["resets_at"] <= now else "") \
        if x.get("resets_at") else "reset time not reported"
    return "USED UP: claude reported status %s for %s; %s; continue with: %s" % (
        x.get("status"), x.get("window") or "its limit", when, x.get("resume") or "-")

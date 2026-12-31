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

--refusals: after each lane's summary, every refusal of that run (number, kind guard / permission / classifier / builtin, the
whole reason, the refused command: its first line and its number of lines, at most 300 characters), read from the run's
<run>.refusals.jsonl, or from the output file when that is gone. Without it the output is as before. A command with a
here-document also shows every line that runs outside the body (each cut at 300 characters) and, in place of each body,
`(here-document: N lines not shown; --full shows them)`. --full: the whole command, every line uncut (implies --refusals).

When a lane's DONE is there, its handoff folder is checked: patches/N.patch and commit-messages/N.txt pair up, and every
patches/, commit-messages/ and proposals/ file that NEXT-PR.md or RESULTS.md names is there. A gap is one line,
`handoff  INCOMPLETE: commit-messages/1.txt missing (named in NEXT-PR.md)`; it changes the exit code (to 1) only with
--strict-handoff. A name ends at full-width punctuation, curly quotes, dashes and · too, and at Han right after its
extension.
commit-messages/N.txt also pairs with proposals/N.patch or proposals/N-*.patch. In a review lane (REVIEW.md is there)
an unpaired patch or message, and a proposals/*.patch with no .md and no commit message, are `handoff  note:` lines,
never INCOMPLETE.
"""
import json
import os
import re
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


SHOW_COMMAND = 300  # characters of a refused command in --refusals
LISTED_GAPS = 10
_NAMED = re.compile(r"(?:^|(?<=/))(?:patches|commit-messages|proposals)/[^/\s]")
# a name that goes on with `<` is a placeholder (`proposals/AGENTS-<topic>.patch`): not a name; the whole token is skipped
# full-width punctuation (（）、。，；：「」『』《》！？【】 and the rest of the CJK symbols and full-width forms blocks) and the
# curly quotes “”‘’, the dashes ‐–—― and the middle dot · end a name as ASCII punctuation does:
# `commit-messages/1.txt（标题` names commit-messages/1.txt, `patches/1.patch——说明` names patches/1.patch
_FULL_WIDTH = "\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65\u2018-\u201f\u2010-\u2015\u00b7"
_TOKENS = re.compile(r"[^\s*`'\"()\[\]<>,;|" + _FULL_WIDTH + "]+")
# Han or Hangul right after an extension, with no further dot: prose, not the name (`patches/1.patch里`)
_CJK_AFTER_EXT = re.compile(r"^(.*\.[A-Za-z0-9]+)[\u2e80-\u9fff\uac00-\ud7af\U00020000-\U0002fa1f][^./]*$")
_PLACEHOLDER = re.compile(r"^(?:N+|n|X+|x+|\d*\.\.\.|…)$")


def _read_records(ln, ev):
    """The refusals of a run: from its refusals.jsonl, else from its output file; None when neither can be read."""
    ref = ev.get("refused") if isinstance(ev, dict) else None
    rel = ref.get("file") if isinstance(ref, dict) else None
    if rel and ln.get("work_dir"):
        try:
            with open(os.path.join(ln["work_dir"], rel), encoding="utf-8") as f:
                recs = [json.loads(x) for x in f if x.strip()]
            return [x for x in recs if isinstance(x, dict)]
        except (OSError, ValueError):
            pass
    try:
        with open(ev.get("output"), encoding="utf-8", errors="replace") as f:
            return rh.refusal_records(f)
    except (OSError, TypeError):
        return None


def _cut(line):
    line = line.strip()
    return line[:SHOW_COMMAND - 1] + "…" if len(line) > SHOW_COMMAND else line


def command_line(cmd):
    """`first line  (N lines)` of a refused command, at most SHOW_COMMAND characters."""
    lines = (cmd or "").splitlines() or [""]
    return _cut(lines[0]) + ("  (%d lines)" % len(lines) if len(lines) > 1 else "")


# `<<EOF`, `cat<<EOF`, `<<-EOF`, `<< 'EOF'`, `<<"EOF"`, `<<\EOF`; not `<<<` (a here-string) and not `1<<2` (a shift)
_HEREDOC = re.compile(r"""(?<![<\d])<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|\\?([A-Za-z0-9_.-]+))""")


def command_parts(cmd):
    """[("line", text) | ("body", number of lines), ...]: a command split into the lines the shell runs and the bodies of its
    here-documents (the end line of a body is left out). A body is only one when its end line is there: a `<<` that is not
    a here-document (in quotes, in a comment) must never hide the lines that run, so without an end line all is shown."""
    lines, out, i = (cmd or "").splitlines(), [], 0
    while i < len(lines):
        out.append(("line", lines[i]))
        i += 1
        for m in _HEREDOC.finditer(out[-1][1]):  # several on one line: their bodies follow one another
            tabs, word = m.group(1) == "-", m.group(2) or m.group(3) or m.group(4)
            end = next((j for j in range(i, len(lines)) if (lines[j].lstrip("\t") if tabs else lines[j]) == word), None)
            if end is None:
                break
            out.append(("body", end - i))
            i = end + 1
    return out


def command_block(tool, cmd, full=False, cut=0):
    """The lines that show a refused command under its reason. A single line, or several with no here-document:
    `       Bash: first line  (N lines)` as before. With a here-document: that line, then every other line that runs, and
    `(here-document: N lines not shown; --full shows them)` in place of each body. full: every line, none cut."""
    head = "       %s: " % (tool or "command")
    pad = " " * len(head)
    lines = (cmd or "").splitlines() or [""]
    if full:
        out = [head + lines[0].rstrip()] + [(pad + x).rstrip() for x in lines[1:]]
    else:
        parts, out = command_parts(cmd), [head + command_line(cmd)]
        if any(kind == "body" for kind, _ in parts):
            for kind, x in parts[1:]:
                out.append(pad + ("(here-document: %d line%s not shown; --full shows them)" % (x, "" if x == 1 else "s")
                                  if kind == "body" else _cut(x)))
    if cut and (full or len(lines) > 1):  # a single-line command reads as before (R2), cut or not
        out.append(pad + "(%d more characters were cut when the refusal was recorded)" % cut)
    return out


def refusal_lines(ln, ev, full=False):
    """The --refusals block of one lane: every refusal of the run, numbered. The command is `command_full` when the record
    has it (made since PAIR10), else `command` (an older record: cut at 4000 characters when it was written)."""
    recs = _read_records(ln, ev) if ev is not None else []
    if recs is None:
        return ["  refusals (the refusals file and the output are not readable)"]
    lines = ["  refusals %d" % len(recs)] if recs else ["  refusals none"]
    for i, rec in enumerate(recs, 1):
        lines.append("    %d. [%s] %s" % (i, rec.get("kind"), rec.get("reason")))
        cmd = rec.get("command_full") if isinstance(rec.get("command_full"), str) else rec.get("command")
        if cmd and isinstance(cmd, str):
            cut = rec.get("command_full_cut") if "command_full" in rec else 0
            lines += command_block(rec.get("tool"), cmd, full,
                                   cut if isinstance(cut, int) and not isinstance(cut, bool) and cut > 0 else 0)
    return lines


def handoff_gaps(handoff_dir):
    """["commit-messages/1.txt missing (named in NEXT-PR.md)", ...]: what the handoff folder lacks. [] when it is whole."""
    return handoff_check(handoff_dir)[0]


def handoff_check(handoff_dir):
    """(gaps, hints). gaps: what the handoff folder lacks ([] when it is whole). hints: what is worth a look but is not a gap.

    commit-messages/N.txt pairs with patches/N.patch or with proposals/N.patch or proposals/N-*.patch (also N_*, N.*).
    A review lane (REVIEW.md is there) keeps its patches in proposals/: there an unpaired patch or message, and a
    proposals/*.patch with neither a .md beside it nor a commit message, are hints. Files that NEXT-PR.md or RESULTS.md
    name are gaps in every lane."""
    gaps, hints, seen = [], [], set()
    review = os.path.isfile(os.path.join(handoff_dir, "REVIEW.md"))

    def there(rel):
        return os.path.exists(os.path.join(handoff_dir, rel))

    def need(rel, why):
        if rel not in seen and not there(rel):
            gaps.append("%s missing (%s)" % (rel, why))
        seen.add(rel)

    def listing(sub, pat):
        try:
            return sorted(m.group(1) for x in os.listdir(os.path.join(handoff_dir, sub)) for m in [re.fullmatch(pat, x)] if m)
        except FileNotFoundError:
            return []
        except OSError as e:  # there but cannot be read: the pairs were not checked, which is not "complete"
            gaps.append("%s/ cannot be read (%s)" % (sub, e.strerror or e))
            return []

    patches, msgs = listing("patches", r"(\d+)\.patch"), listing("commit-messages", r"(.+)\.txt")
    props = listing("proposals", r"(.+)\.patch")
    for n in patches:
        if review:
            if not there("commit-messages/%s.txt" % n):
                hints.append("commit-messages/%s.txt missing (patches/%s.patch is there)" % (n, n))
        else:
            need("commit-messages/%s.txt" % n, "patches/%s.patch is there" % n)
    for n in msgs:
        if there("patches/%s.patch" % n) or any(p == n or re.match(re.escape(n) + r"[-_.]", p) for p in props):
            continue
        if n.isdigit() and not review:
            need("patches/%s.patch" % n, "commit-messages/%s.txt is there" % n)
        else:
            hints.append("commit-messages/%s.txt has no patch (no patches/%s.patch, no proposals/%s.patch or %s-*.patch)"
                         % (n, n, n, n))
    for p in props if review else ():
        num = re.match(r"(\d+)[-_.]", p)
        if there("proposals/%s.md" % p) or there("commit-messages/%s.txt" % p) or (num and there("commit-messages/%s.txt" % num.group(1))):
            continue
        hints.append("proposals/%s.patch has no proposals/%s.md and no commit-messages/%s.txt%s"
                     % (p, p, p, " or %s.txt" % num.group(1) if num else ""))
    for doc in ("NEXT-PR.md", "RESULTS.md"):
        try:
            with open(os.path.join(handoff_dir, doc), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except FileNotFoundError:
            continue
        except OSError as e:
            gaps.append("%s cannot be read (%s)" % (doc, e.strerror or e))
            continue
        for t in _TOKENS.finditer(text):
            tok = t.group(0)
            m = _NAMED.search(tok)
            after = text[t.end():t.end() + 3]
            # `<topic>`, `N-*.patch`, `fix*.patch`: a pattern; `*patches/7.patch*.` (emphasis, then a full stop) is a name
            if not m or after[:1] == "<" or re.match(r"\*(?:[A-Za-z0-9_-]|\.[A-Za-z0-9])", after):
                continue  # (`**patches/1.patch**`, markdown bold, is still a name)
            if tok[:m.start()] not in ("", "./", "$HANDOFF/", "${HANDOFF}/", handoff_dir.rstrip("/") + "/"):
                continue  # a path of some other folder
            rel = _CJK_AFTER_EXT.sub(r"\1", tok[m.start():].rstrip(".:!?"))
            stem = os.path.splitext(rel.rsplit("/", 1)[-1])[0]
            if not rel.rsplit("/", 1)[-1] or any(c in rel for c in "*{}$?…") or _PLACEHOLDER.match(stem) or ".." in rel:
                continue
            need(rel, "named in %s" % doc)
    return gaps, hints


def full_summary(r, ln, output=None, refusals=False, full=False):
    """(lines, ok, incomplete) for a lane whose run has ended: read from ROUND.json, the same text a foreground launch ends with."""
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
    gaps, hints = handoff_check(ln["handoff_dir"]) if done else ([], [])
    for word, items in (("INCOMPLETE", gaps), ("note", hints)):  # a note never makes the handoff incomplete
        for g in items[:LISTED_GAPS]:
            lines.append("  handoff  %s: %s" % (word, g))
        if len(items) > LISTED_GAPS:
            lines.append("  handoff  %s: ...and %d more" % (word, len(items) - LISTED_GAPS))
    if refusals:
        lines += refusal_lines(ln, ev, full)
    return lines, ok, bool(gaps)


def summary(r, ln, output=None):
    """(lines, ok): full_summary without the --refusals block and the incomplete flag."""
    return full_summary(r, ln, output)[:2]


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
            full = bool(getattr(a, "full", False))  # --full lists the refusals too, each command whole
            lines, ok, gap = full_summary(r2, by[n], outputs[n], full or bool(getattr(a, "refusals", False)), full)
            bad = bad or not ok or (gap and getattr(a, "strict_handoff", False))
            for line in lines:
                log(line)
        if not pending:
            import round_budget  # PAIR26: claude's own usage figure, once, after the lanes' summaries
            q = round_budget.quota_latest(rnd.load_round(path))
            if q:
                log(round_budget.quota_line(q))
            return 1 if bad else 0
        if deadline is not None and time.time() >= deadline:
            log("pai round wait: timeout; still going: %s" % ", ".join(pending))
            return 2
        for n in pending:  # the run may have started after the wait did: keep its output file for the summary
            outputs[n] = outputs[n] or live_output(by[n])
        time.sleep(POLL if deadline is None else max(0.0, min(POLL, deadline - time.time())))


# -- where a headless lane stands (PAIR21 hlreport): one judgment for report, brief, budget, close, metrics ----------
# A lane that ran with `pai round launch --headless` has no window and no checkpoint, and its queue is not ticked item by item:
# it hands in RESULTS.md, patches/ and DONE. hl_state puts together what round_headless.running (the lane's lock),
# last_run (the newest `headless` record in ROUND.json) and the DONE file already say. Its "state" is one of
#   running   a run holds the lane's lock now
#   done      the last run ended with exit 0 (or none is recorded) and the handoff folder has DONE
#   no-done   the last run ended with exit 0 and there is no DONE
#   failed    the last run ended with a non-zero exit (or claude said it failed)
#   login     as failed, and claude said the sign-in is no longer valid
#   killed    a run was started and left no end record
#   never     nothing started, nothing handed in
STARTED = ("headless", "headless-start")


def hl_is(ln):
    """True for a lane that ran, is running, or was started headless (the same test as `pai round status`)."""
    if ln.get("headless") or os.path.isfile(os.path.join(ln.get("work_dir") or "", "headless.lock")):
        return True
    return any(isinstance(e, dict) and e.get("kind") in STARTED for e in ln.get("events") or [])


def hl_bare(ln):
    """A lane that nothing was launched for (no event, no headless record): in a round that ran headless it is a lane
    that has not started, or that someone handed in by hand, and its hl_state is read from DONE like the others."""
    return not ln.get("events") and not ln.get("headless")


def hl_any(r):
    return any(hl_is(ln) for ln in r["lanes"])


def _doing(ln):
    """How many items of the lane's queue are still `doing` (0 when there is no queue or it cannot be read)."""
    try:
        import round_status
        q = round_status.queue_totals(ln.get("work_dir") or "", ln.get("queue")) or {}
        return int(q.get("doing") or 0)
    except Exception:  # noqa: BLE001  a queue that cannot be read must not break a status line
        return 0


def hl_state(ln):
    evs = [e for e in ln.get("events") or [] if isinstance(e, dict)]
    ev = last_run(ln)
    started = sum(1 for e in evs if e.get("kind") == "headless-start")
    # killed = the newest run left a start and no end. Counting starts against ends would call a lane "killed" for ever
    # once one run was killed, however many runs ended well after it (each launch writes its own start).
    kinds = [e.get("kind") for e in evs if e.get("kind") in STARTED]
    open_start = bool(kinds) and kinds[-1] == "headless-start"
    done = os.path.isfile(os.path.join(ln.get("handoff_dir") or "", "DONE"))
    reason = (ev or {}).get("reason") or {}
    out = {"done": done, "last": ev, "exit": (ev or {}).get("exit"), "cost_usd": (ev or {}).get("cost_usd"),
           "login": bool(reason.get("login")), "reason": reason.get("text")}
    if rh.running(ln):
        s = "running"
    elif ev is None and not started:
        s = "done" if done else "never"
    elif ev is None or open_start:
        s = "killed"
    elif ev.get("exit") not in (0, None) or ev.get("failed"):
        s = "login" if out["login"] else "failed"
    else:
        s = "done" if done else "no-done"
    out["state"] = s
    out["doing"] = _doing(ln) if s == "done" else 0  # DONE is there, but the queue still has items in progress
    out["unknown_cost"] = bool(ev) and ev.get("cost_usd") is None
    return out


HL_ORDER = ("done", "no-done", "failed", "login", "killed", "running", "never")
HL_WORDS = {"done": "done", "no-done": "ended without DONE", "failed": "failed", "login": "sign-in expired", "killed": "killed",
         "running": "running", "never": "not started"}


def hl_summary(r):
    """{"lanes": {name: hl_state dict}, "count": {state: n}, "names": {state: [lane...]}} of the headless lanes of the round."""
    lanes, count, names = {}, {}, {}
    for ln in r["lanes"]:
        if hl_is(ln):
            st = hl_state(ln)
            lanes[ln["name"]] = st
            count[st["state"]] = count.get(st["state"], 0) + 1
            names.setdefault(st["state"], []).append(ln["name"])
    return {"lanes": lanes, "count": count, "names": names}


def doing_text(st):
    """', but N item(s) in its queue are still marked doing' for a lane that has DONE and unfinished items, else ''."""
    n = st.get("doing") or 0
    return ", but %d item(s) in its queue are still marked doing" % n if n else ""


def hl_text(name, st):
    """One lane in a few English words: `okdone: headless done (exit 0, DONE)`."""
    s = st["state"]
    cost = "" if st["cost_usd"] is None else ", %.4f USD" % st["cost_usd"]
    if s == "running":
        return "%s: headless run going now" % name
    if s == "never":
        return "%s: not started" % name
    if s == "killed":
        return "%s: a headless run was started and has no end record (killed)" % name
    if s == "login":
        return "%s: headless exit %s, sign-in expired%s; %s" % (name, st["exit"], " (%s)" % st["reason"] if st["reason"] else "",
                                                              "DONE there" if st["done"] else "no DONE")
    if s == "failed":
        return "%s: headless exit %s%s, %s" % (name, st["exit"], cost, "DONE there" if st["done"] else "no DONE")
    if s == "no-done":
        return "%s: headless exit 0%s, no DONE" % (name, cost)
    return "%s: headless done (exit %s%s, DONE)%s" % (name, st["exit"] if st["exit"] is not None else "-", cost, doing_text(st))

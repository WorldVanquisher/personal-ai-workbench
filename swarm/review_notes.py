"""Developer notes on handoffs and the boss view of a round (R7-INB-026/027, docs/REVIEW-NOTES.md).

    boss(round_rec, pending)      one row per lane: done? can I accept it? what do I do?  (derived, never stored)
    notes(state_dir, dir=None)    the notes written so far, newest last
    write_note(state_dir, dir, expect_sha, text, ...)    one new Markdown file; the sealed handoff is never touched

A note is `<round folder>/_notes/<lane>/<checkpoint>/<UTC stamp>-<n>.md`: front matter (format pai-review-note/1) and
free text, written once with O_EXCL and fsync, never edited. The `_` folder is invisible to the lane scans (they accept
names that start with a letter or digit). A note carries the sealed_sha256 of the handoff it was written against and is
refused when the handoff is not that one any more. Standard library only.
"""
import os
import re
import time

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
REF = re.compile(r"[A-Za-z0-9._/-]{0,64}\Z")
SHA = re.compile(r"[0-9a-f]{12,64}\Z")
MAX_TEXT = 4000
FORMAT = "pai-review-note/1"
AUTHORS = ("owner", "mastermind")
TOTALS = re.compile(r"^Totals:.*?\bdone (\d+)\b.*?\((\d+) items?\)", re.M)
TODO = re.compile(r"\b(todo|doing|blocked|owner-only|prototype) (\d+)")


class NoteError(Exception):
    def __init__(self, status, msg):
        Exception.__init__(self, msg)
        self.status = status


def _handoff():
    import agents_inbox
    return agents_inbox._handoff()


def split_dir(d):
    """(lane, checkpoint) of "lane/cp-X"; NoteError 400 otherwise."""
    h = _handoff()
    parts = str(d or "").split("/")
    if len(parts) != 2 or not NAME.match(parts[0]) or not h.CHECKPOINT.fullmatch(parts[1]):
        raise NoteError(400, "dir is <lane>/<checkpoint> of this round, like inbox/cp-B")
    return parts[0], parts[1]


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _front(text):
    fm = {}
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end > 0:
            for line in text[4:end].split("\n"):
                k, _, v = line.partition(":")
                if k and _:
                    fm[k.strip()] = v.split(" #")[0].strip()
            return fm, text[end + 5:].lstrip("\n")
    return fm, text


def _checkpoints(state_dir, lane):
    """[(checkpoint, dir)] of the lane's sealed checkpoints, oldest seal first."""
    h = _handoff()
    ld = os.path.join(state_dir, lane)
    out = []
    if NAME.match(lane) and os.path.isdir(ld) and not os.path.islink(ld):
        for cp in os.listdir(ld):
            cd = os.path.join(ld, cp)
            seal = os.path.join(cd, "SEAL.json")
            if h.CHECKPOINT.fullmatch(cp) and os.path.isfile(seal):
                out.append((os.path.getmtime(seal), cp, cd))
    return [(cp, cd) for _, cp, cd in sorted(out)]


# -- notes ------------------------------------------------------------------------------------
def notes(state_dir, d=None):
    """[{id, lane, checkpoint, target, target_ref, target_sha256, author, at, via, current, text}]; a bad file is skipped."""
    root = os.path.join(state_dir, "_notes")
    pairs = []
    if d:
        pairs.append(split_dir(d))
    elif os.path.isdir(root) and not os.path.islink(root):
        for lane in sorted(os.listdir(root)):
            for cp in sorted(os.listdir(os.path.join(root, lane))) if os.path.isdir(os.path.join(root, lane)) else []:
                pairs.append((lane, cp))
    h = _handoff()
    out = []
    for lane, cp in pairs:
        nd = os.path.join(root, lane, cp)
        if not (NAME.match(lane) and h.CHECKPOINT.fullmatch(cp)) or not os.path.isdir(nd) or os.path.islink(nd):
            continue
        sha = None
        cd = os.path.join(state_dir, lane, cp)
        if os.path.isfile(os.path.join(cd, "SEAL.json")):
            sha = h.sealed_state(cd).get("handoff_sha256")
        for fn in sorted(os.listdir(nd)):
            p = os.path.join(nd, fn)
            if not fn.endswith(".md") or os.path.islink(p):
                continue
            fm, body = _front(_read(p))
            if fm.get("format") != FORMAT:
                continue
            out.append({"id": "%s/%s/%s" % (lane, cp, fn[:-3]), "lane": lane, "checkpoint": cp, "target": fm.get("target"),
                        "target_ref": fm.get("target_ref") or "", "target_sha256": fm.get("target_sha256"),
                        "author": fm.get("author"), "at": fm.get("at"), "via": fm.get("via"),
                        "current": bool(sha and fm.get("target_sha256") == sha), "text": body.strip()})
    return sorted(out, key=lambda n: (n["at"] or "", n["id"]))


def write_note(state_dir, d, expect_sha, text, author="owner", via="web", target_ref="", now=None):
    """Write one note on the sealed handoff `d` (lane/cp). Refused (nothing written) unless EXPECT_SHA is the start of the
    handoff's sealed body sha256. Returns {state: "written", id, path, target_sha256}."""
    lane, cp = split_dir(d)
    if author not in AUTHORS or via not in ("web", "file"):
        raise NoteError(400, "author is owner or mastermind; via is web or file")
    if not REF.match(target_ref or ""):
        raise NoteError(400, "target_ref is an item or proposal id, at most 64 characters")
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        raise NoteError(400, "write something: a note cannot be empty")
    if len(text) > MAX_TEXT or "\0" in text:
        raise NoteError(400, "a note is at most %d characters of text" % MAX_TEXT)
    if not SHA.match(expect_sha or ""):
        raise NoteError(400, "expect_sha is the 12+ hex digits of the handoff's sealed sha256 the page showed")
    cd = os.path.join(state_dir, lane, cp)
    if os.path.islink(os.path.join(state_dir, lane)) or not os.path.isfile(os.path.join(cd, "SEAL.json")):
        raise NoteError(404, "%s/%s is not a sealed checkpoint of this round" % (lane, cp))
    sha = _handoff().sealed_state(cd).get("handoff_sha256")
    if not sha or not sha.startswith(expect_sha):
        raise NoteError(409, "MISMATCH: %s/%s was sealed again since the page loaded (now %s, the page showed %s); "
                             "reload and read it again" % (lane, cp, (sha or "?")[:12], expect_sha[:12]))
    nd = os.path.join(state_dir, "_notes", lane, cp)
    if os.path.islink(os.path.join(state_dir, "_notes")):
        raise NoteError(400, "_notes is a link; refusing")
    os.makedirs(nd, exist_ok=True)
    t = now or time.gmtime()
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", t)
    head = "---\nformat: %s\nround: %s\nlane: %s\ncheckpoint: %s\ntarget: handoff\ntarget_ref: %s\ntarget_sha256: %s\n" \
           "author: %s\nat: %s\nvia: %s\n---\n\n" % (FORMAT, os.path.basename(os.path.abspath(state_dir)), lane, cp,
                                                       target_ref or "", sha, author, at, via)
    data = (head + text + "\n").encode("utf-8")
    stamp = time.strftime("%Y%m%dT%H%M%SZ", t)
    for n in range(1, 100):
        path = os.path.join(nd, "%s-%d.md" % (stamp, n))
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return {"state": "written", "id": "%s/%s/%s-%d" % (lane, cp, stamp, n), "path": path, "target_sha256": sha}
    raise NoteError(409, "too many notes in one second; try again")


# -- the boss view ----------------------------------------------------------------------------
def _totals(text):
    m = TOTALS.search(text)
    if not m:
        return None
    line = m.group(0)
    open_ = sum(int(n) for k, n in TODO.findall(line))
    return {"done": int(m.group(1)), "total": int(m.group(2)), "open": open_}


def boss(r, pending=None):
    """{format, version, round, lanes: [{lane, goal, state, checkpoint, items, accept, todo, notes}], pending}.
    Everything is read from the round's folders each time; a lane that cannot be read says `unknown` and why."""
    h = _handoff()
    sd = r["state_dir"]
    pending = pending or []
    names = [ln.get("name") for ln in r.get("lanes") or [] if ln.get("name")]
    if not names and os.path.isdir(sd):
        names = [n for n in sorted(os.listdir(sd)) if NAME.match(n) and os.path.isdir(os.path.join(sd, n))
                 and _checkpoints(sd, n)]
    all_notes = notes(sd)
    lanes = []
    for name in names:
        ln = next((x for x in r.get("lanes") or [] if x.get("name") == name), {})
        df = ln.get("def") or {}
        row = {"lane": name, "goal": df.get("goal") or "", "state": "no handoff yet", "checkpoint": None, "items": None,
               "accept": {"state": "not yet", "reason": "the lane has not sealed a handoff"}, "todo": [],
               "notes": sum(1 for n in all_notes if n["lane"] == name)}
        try:
            cps = _checkpoints(sd, name)
            if cps:
                cp, cd = cps[-1]
                st = h.sealed_state(cd)
                row["checkpoint"] = cp
                row["items"] = _totals(_read(os.path.join(cd, "HANDOFF.md")))
                it = row["items"]
                finished = cp == "cp-final" or bool(it and it["open"] == 0 and it["total"])
                if st["problems"]:
                    row["accept"] = {"state": "not yet", "reason": "the sealed handoff has a problem: %s" % st["problems"][0]}
                elif st["status"] == "rejected":
                    row["accept"] = {"state": "not yet", "reason": "you rejected %s" % cp}
                elif st["approved"]:
                    row["accept"] = {"state": "already accepted", "reason": "%s was approved" % cp}
                else:
                    row["accept"] = {"state": "yes", "reason": "%s is sealed and its checks are on record%s" % (
                        cp, "" if finished else "; the lane has more to do after it")}
                row["state"] = "done" if finished else "working"
        except (OSError, ValueError, KeyError) as e:
            row.update(state="unknown", accept={"state": "unknown", "reason": "could not read %s: %s" % (name, e)})
        prefix = df.get("prefix") or ""
        for p in pending:
            mine = ((p["kind"] == "handoff" and str(p.get("dir") or "").split("/")[0] == name)
                    or (p["kind"] == "proposal" and p.get("lane") == name)
                    or (p["kind"] == "decision" and prefix and prefix in str((p.get("fields") or {}).get("blocks") or "")))
            if mine:
                what = {"handoff": "approve or reject the handoff %s" % (p.get("dir") or ""),
                        "proposal": "decide the AGENTS proposal %s" % p.get("id"),
                        "decision": "answer %s: %s" % (p.get("id"), p.get("title") or "")}[p["kind"]]
                row["todo"].append({"kind": p["kind"], "id": p.get("id"), "text": what, "dir": p.get("dir"),
                                    "sha": p.get("sha")})
        if row["todo"] and row["state"] != "unknown":
            row["state"] = "waiting for you"
        lanes.append(row)
    return {"format": "pai-round-boss", "version": 1, "round": r.get("round"), "lanes": lanes, "pending": len(pending)}

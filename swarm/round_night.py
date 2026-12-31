#!/usr/bin/env python3
"""pai round night: every round of a night in one read-only summary (PAIR27-20261213).

    pai round night [ROUND ...] [--since YYYY-MM-DD] [--vault DIR] [--json]

Without ROUND it takes the rounds under <vault>/Agent Inbox whose date is --since or later (default: yesterday and
today, local time). A ROUND is a round name, a state folder or a ROUND.json path; named rounds ignore --since.
It prints Markdown (the same text is fine on a terminal and pasted into Obsidian): one table per project with a row
per lane (state, the review lane's state, the line of its REVIEW.md that states the verdict, patches, cost), then what
is not finished, then totals. It reads files only: no vault write, no tmux, no model. The state of a lane is
round_wait.hl_state, the cost is round_collect.lane_usage / round_total: there is no second copy of either.
The verdict of a review is quoted as written; nothing is counted or summed up from it.
A round that cannot be read is one line in the output and exit 1; the other rounds are shown as usual.
"""
import datetime
import json
import os
import re
import sys

import round as rnd
import round_collect
import round_wait as hs

NO_VERDICT = "没找到结论行 (no conclusion line found)"
NO_REVIEW = "no REVIEW.md"
MAX_REVIEW = 200000  # bytes read of a REVIEW.md: the verdict is in its first lines
_ANY_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_WORD = r"(?:结论|conclusion|verdict)"
_HEAD_WORD = re.compile(r"^\s{0,3}#{1,6}\s*[*_`]*" + _WORD + r"(?!\w)", re.I)
_SAYS = re.compile(r"结论|\bverdict\b|\bconclusion\b", re.I)
_COUNT_BEFORE = re.compile(r"(\d+)\s*(?:个|条)?\s*(blocker|major)", re.I)
_COUNT_AFTER = re.compile(r"(blocker|major)s?\s*[:：=]?\s*(\d+)", re.I)
# "blocker / major / minor: 0 / 1 / 3" (a list of names, then a list of counts in the same order)
_COUNT_LIST = re.compile(r"((?:blocker|major|minor|nit)s?(?:\s*[/／·、,，]\s*(?:blocker|major|minor|nit)s?)+)\s*(?:各|共)?\s*[:：=]?\s*"
                         r"(\d+(?:\s*[/／·、]\s*\d+)+)", re.I)


def _alone(line):
    """True when the line is only the word (a heading or a bold label): `## 结论`, `**结论**`, `结论：`."""
    return re.sub(r"[#*_`:：>\s-]", "", line).lower() in ("结论", "conclusion", "verdict")


def _first_under(lines, i):
    """The first non-blank line after lines[i], before the next heading (None when there is none)."""
    for nxt in lines[i + 1:]:
        if _ANY_HEADING.match(nxt):
            return None
        if nxt.strip():
            return nxt.rstrip()
    return None


def conclusion_line(text):
    """The first line of a REVIEW.md that states the verdict, as written (trailing space cut), or None.
    A `结论` / Conclusion / Verdict heading (or a line that is only that word, as a bold label) points at the first line
    under it; a heading that carries the verdict itself (`## 结论（可以合）`) is the line; with no such heading, the first
    line that has the word. A label that stands alone is never the answer."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if _ANY_HEADING.match(line):
            if _HEAD_WORD.match(line):
                if not _alone(line):
                    return line.rstrip()
                got = _first_under(lines, i)
                if got is not None:
                    return got
        elif _alone(line):
            got = _first_under(lines, i)
            if got is not None:
                return got
    for line in lines:
        if not _ANY_HEADING.match(line) and _SAYS.search(line) and not _alone(line):
            return line.rstrip()
    return None


def has_blocker_or_major(line):
    """True when the verdict line names a blocker or a major with a count above 0 ("blocker 0, major 1", "1 个 major").
    A line without such a count is not flagged: nothing is guessed from the words."""
    if not line:
        return False
    for m in _COUNT_LIST.finditer(line):
        names = re.findall(r"blocker|major|minor|nit", m.group(1), re.I)
        nums = re.findall(r"\d+", m.group(2))
        if any(n.lower() in ("blocker", "major") and int(c) > 0 for n, c in zip(names, nums)):
            return True
    return any(int(m.group(1)) > 0 for m in _COUNT_BEFORE.finditer(line)) or \
        any(int(m.group(2)) > 0 for m in _COUNT_AFTER.finditer(line))


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _count(folder, sub):
    """Number of *.patch files in folder/sub (0 when the folder is not there)."""
    p = os.path.join(folder or "", sub)
    try:
        return sum(1 for n in os.listdir(p) if n.endswith(".patch") and os.path.isfile(os.path.join(p, n)))
    except FileNotFoundError:
        return 0


def read_review(handoff):
    """(text or None, problem or None) of <handoff>/REVIEW.md."""
    p = os.path.join(handoff or "", "REVIEW.md")
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read(MAX_REVIEW), None
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, "cannot read %s: %s" % (p, e.strerror or e)


def review_target(ln, names):
    """The lane a review lane reviews: `def.review_of.lane` (LANES.toml `review = true`), else the lane <name minus rev>."""
    of = (ln.get("def") or {}).get("review_of")
    if isinstance(of, dict) and of.get("lane") in names:
        return of["lane"]
    n = ln.get("name") or ""
    if n.endswith("rev") and n[:-3] in names and n[:-3] != n:
        return n[:-3]
    return None


def _is_review(ln):
    return bool((ln.get("def") or {}).get("review_of")) or (ln.get("name") or "").endswith("rev")


def lane_cost(r, ln, price):
    u = round_collect.lane_usage(r, ln, price)
    unknown = int((ln.get("headless") or {}).get("unknown_cost_runs") or 0)
    return u["usd"], unknown


def lane_facts(r, ln, price, problems):
    """State, cost, patches of one lane; whatever cannot be read is a line in `problems` and a blank here."""
    name = ln.get("name") or "?"
    st = hs.hl_state(ln)
    try:
        usd, unknown = lane_cost(r, ln, price)
    except (OSError, ValueError, KeyError, TypeError) as e:
        problems.append("%s: cost not read: %s" % (name, e))
        usd, unknown = 0.0, 0
    try:
        patches, proposals = _count(ln.get("handoff_dir"), "patches"), _count(ln.get("handoff_dir"), "proposals")
    except OSError as e:
        problems.append("%s: cannot list the handoff: %s" % (name, e.strerror or e))
        patches = proposals = 0
    return {"name": name, "state": st["state"], "doing": st.get("doing", 0), "usd": usd, "unknown": unknown, "patches": patches, "proposals": proposals}


def round_rows(r, cfg):
    """(rows, unfinished lines, problems, lane count, usd, unknown runs) of one round."""
    price = float((cfg.get("budget") or {}).get("jev_usd_per_mtok", 0.042))
    lanes = [ln for ln in r["lanes"] if isinstance(ln, dict) and ln.get("name")]
    names = {ln["name"] for ln in lanes}
    problems, facts = [], {}
    for ln in lanes:
        try:
            facts[ln["name"]] = lane_facts(r, ln, price, problems)
        except (OSError, ValueError, KeyError, TypeError) as e:
            problems.append("%s: cannot be read: %s" % (ln["name"], e))
            facts[ln["name"]] = {"name": ln["name"], "state": "?", "doing": 0, "usd": 0.0, "unknown": 0, "patches": 0, "proposals": 0}
    reviewer = {}  # lane -> its review lane
    for ln in lanes:
        t = review_target(ln, names)
        if t:
            reviewer.setdefault(t, ln)
    in_row = {x["name"] for x in reviewer.values()}
    rows, unfinished = [], []
    for ln in lanes:
        if ln["name"] in in_row:
            continue
        f = facts[ln["name"]]
        rv = reviewer.get(ln["name"])
        own = rv or (ln if _is_review(ln) else None)  # a review lane with no lane to review shows its own verdict
        text, prob = (None, None)
        if own is not None:
            text, prob = read_review(own.get("handoff_dir"))
            if prob:
                problems.append("%s: %s" % (own["name"], prob))
        line = conclusion_line(text) if text is not None else None
        if own is None:
            verdict = None
        elif prob:
            verdict = "cannot read REVIEW.md"
        elif text is None:
            verdict = NO_REVIEW
        else:
            verdict = line if line is not None else NO_VERDICT
        row = {"round": r.get("round"), "lane": f["name"], "state": f["state"], "review_lane": rv["name"] if rv else None,
               "review_state": facts[rv["name"]]["state"] if rv else None, "review_conclusion": verdict,
               "patches": f["patches"], "proposals": f["proposals"],
               "review_proposals": facts[rv["name"]]["proposals"] if rv else 0,
               "usd": f["usd"], "unknown_cost_runs": f["unknown"], "review_usd": facts[rv["name"]]["usd"] if rv else 0.0}
        rows.append(row)
        for x in ([f] + ([facts[rv["name"]]] if rv else [])):
            if x["state"] != "done":
                unfinished.append("%s (%s): %s" % (x["name"], r.get("round"), hs.HL_WORDS.get(x["state"], x["state"])))
        if f["state"] == "done" and f["doing"]:
            unfinished.append("%s (%s): DONE is there%s" % (f["name"], r.get("round"), hs.doing_text({"doing": f["doing"]})))
        if f["state"] == "done" and rv is None and not _is_review(ln):
            unfinished.append("%s (%s): done, no review lane" % (f["name"], r.get("round")))
        elif f["state"] == "done" and rv is not None and facts[rv["name"]]["state"] == "done" and text is None:
            unfinished.append("%s (%s): its review lane %s is done and has no REVIEW.md" % (f["name"], r.get("round"), rv["name"]))
        if has_blocker_or_major(line):
            unfinished.append("%s (%s): the review says: %s" % (f["name"], r.get("round"), line.strip()))
    usd, unknown = round_collect.round_total(r, cfg)
    return rows, unfinished, problems, len(lanes), usd, unknown


def _date_of(r_or_none, name, path):
    """Local date of a round: `created` (UTC) when it reads, else the -YYYYMMDD of its name, else the file's time."""
    c = (r_or_none or {}).get("created")
    if isinstance(c, str):
        try:
            d = datetime.datetime.fromisoformat(c.replace("Z", "+00:00"))
            return (d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)).astimezone().date()
        except ValueError:
            pass
    m = re.search(r"-(\d{4})(\d{2})(\d{2})$", name)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    try:
        return datetime.date.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return None


def _load_quiet(path):
    """(round or None, problem or None)"""
    try:
        return rnd.load_round(path), None
    except rnd.RoundError as e:
        return None, str(e)


def named_path(t, vault):
    """The ROUND.json of a named round: a ROUND.json path, a state folder, or a round name under <vault>/Agent Inbox
    (a bare name is looked for in the vault first)."""
    if t.endswith(".json"):
        return rnd.expand(t)
    if vault and os.sep not in t and os.path.isdir(os.path.join(vault, rnd.INBOX, t)):
        return os.path.join(vault, rnd.INBOX, t, "ROUND.json")
    if os.path.isdir(rnd.expand(t)) or not vault or os.sep in t:
        return os.path.join(rnd.expand(t), "ROUND.json")
    return os.path.join(vault, rnd.INBOX, t, "ROUND.json")  # not there: the error names this path


def find_rounds(a, vault, today):
    """[(name, path, round or None, problem or None)] in the order of the night (oldest first); a problem is a round
    that could not be read."""
    out = []
    if a.rounds:
        seen = set()
        for t in a.rounds:
            p = named_path(t, vault)
            if p in seen:  # the same round named twice is one round
                continue
            seen.add(p)
            name = os.path.basename(os.path.dirname(p)) or p
            r, prob = _load_quiet(p)
            out.append((name, p, r, prob))
        return out
    if a.since:
        try:
            since = datetime.date.fromisoformat(a.since)
        except ValueError:
            raise rnd.RoundError("--since %r: a date as YYYY-MM-DD" % a.since)
    else:
        since = today - datetime.timedelta(days=1)
    inbox = os.path.join(vault, rnd.INBOX)
    try:
        names = sorted(os.listdir(inbox))
    except OSError as e:
        raise rnd.RoundError("cannot list %s: %s" % (inbox, e.strerror or e))
    found = []
    for n in names:
        p = os.path.join(inbox, n, "ROUND.json")
        if not os.path.isfile(p):
            continue
        r, prob = _load_quiet(p)
        d = _date_of(r, n, p)
        if d is not None and d >= since:
            found.append((r["created"] if r and isinstance(r.get("created"), str) else "", n, p, r, prob))
    found.sort(key=lambda x: (x[0], x[1]))
    return [(n, p, r, prob) for _, n, p, r, prob in found]


def summarize(rounds, cfg):
    """The whole summary as data."""
    res = {"rounds": [], "unfinished": [], "problems": [], "totals": {}}
    lanes_n, usd_all, unknown_all, seen = 0, 0.0, 0, 0
    for name, path, r, prob in rounds:
        if r is None:
            res["problems"].append("round %s: cannot read: %s" % (name, prob))
            continue
        try:
            rows, unfinished, problems, n, usd, unknown = round_rows(r, cfg)
        except (OSError, ValueError, KeyError, TypeError, rnd.RoundError) as e:
            res["problems"].append("round %s: cannot read: %s" % (name, e))
            continue
        seen += 1
        lanes_n += n
        usd_all += usd
        unknown_all += unknown
        res["rounds"].append({"round": r.get("round") or name, "project": r.get("project") or "?", "rows": rows,
                              "created": r.get("created")})
        res["unfinished"] += unfinished
        res["problems"] += ["round %s: %s" % (name, x) for x in problems]
    res["totals"] = {"rounds": seen, "lanes": lanes_n, "known_usd": round(usd_all, 4), "unknown_cost_runs": unknown_all}
    return res


def _usd(row, key="usd"):
    return "%.4f" % row[key]


def _patches(row):
    parts = []
    if row["patches"]:
        parts.append("patches %d" % row["patches"])
    if row["proposals"]:
        parts.append("proposals %d" % row["proposals"])
    if row["review_proposals"]:
        parts.append("review proposals %d" % row["review_proposals"])
    return "; ".join(parts) or "none"


def render(res, since_text):
    out = ["# Night summary (%s)" % since_text, ""]
    projects = []
    for rd in res["rounds"]:
        if rd["project"] not in projects:
            projects.append(rd["project"])
    if not res["rounds"]:
        out += ["no round found in the window.", ""]
    for proj in sorted(projects):
        out += ["## %s" % proj, "", "| Round | Lane | State | Review lane | Review conclusion | Patches | Cost (USD) |",
                "|---|---|---|---|---|---|---|"]
        for rd in res["rounds"]:
            if rd["project"] != proj:
                continue
            for x in rd["rows"]:
                rl = "-" if not x["review_lane"] else "%s: %s" % (x["review_lane"], hs.HL_WORDS.get(x["review_state"], x["review_state"]))
                cost = _usd(x) + (" + %d run(s) of unknown cost" % x["unknown_cost_runs"] if x["unknown_cost_runs"] else "")
                if x["review_lane"]:
                    cost += " (review %s)" % _usd(x, "review_usd")
                out.append("| %s |" % " | ".join(_cell(c) for c in (
                    x["round"], x["lane"], hs.HL_WORDS.get(x["state"], x["state"]), rl, x["review_conclusion"] or "-",
                    _patches(x), cost)))
        out.append("")
    out += ["## Not finished", ""]
    out += ["- %s" % x for x in res["unfinished"]] or ["- nothing"]
    if res["problems"]:
        out += ["", "## Could not be read", ""] + ["- %s" % x for x in res["problems"]]
    t = res["totals"]
    out += ["", "## Totals", "", "- rounds: %d" % t["rounds"], "- lanes: %d" % t["lanes"],
            "- known cost: %.4f USD" % t["known_usd"], "- runs of unknown cost: %d" % t["unknown_cost_runs"]]
    return "\n".join(out) + "\n"


def main(a, cfg, out, today=None):
    today = today or datetime.date.today()
    try:
        vault, _ = rnd.resolve_vault(getattr(a, "vault", None), cfg)
    except rnd.RoundError:
        # only rounds named by path need no vault
        if not a.rounds or any(not (t.endswith(".json") or os.path.isdir(rnd.expand(t))) for t in a.rounds):
            raise
        vault = None
    rounds = find_rounds(a, vault, today)
    res = summarize(rounds, cfg)
    since = a.since or (today - datetime.timedelta(days=1)).isoformat()
    window = "rounds named: %s" % ", ".join(a.rounds) if a.rounds else "since %s" % since
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False), file=out)
    else:
        out.write(render(res, window))
    return 1 if res["problems"] else 0

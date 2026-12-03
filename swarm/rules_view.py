"""pai rules show / GET /api/rules/effective: the rules a worker really sees (R7P-DES-007/009, R7-RUL-015..018).

Interface: Agent Inbox/R7-prep/design/B3-RULES-VIEW.md. One function, three exits: `effective_rules` (this module's
`pai rules show`, the page's /api/rules/effective in rules_web.py, Obsidian later).

    loaded_files(worktree, agent, settings)       which instruction files the agent loads at start, and how
    extract_rules(path, text, layer, origin_map)  list items, paragraphs and table rows, each with a stable id
    find_conflicts(rules, practice, split)        permission words, split-plan conflicts, listed rule-practice sources
    effective_rules(worktree, agent, ...)         everything above plus staleness, budget and launch, as pai-rules-view/1

    pai rules show [--worktree PATH] [--agent claude|codex] [--round ROUND.json] [--json]

Reads only. What is loaded is judged by the documented rules (A2 C7, X1-X4); every file row says whether that is a real
run (reported-by-mastermind, Claude Code 2.1.330) or docs only. Codex reading of AGENTS.override.md is not verified.
"""
import datetime
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import agents_plan  # noqa: E402

FORMAT, VERSION = "pai-rules-view", 1
ROLE = {"AGENTS.md": "L0", "CLAUDE.md": "L0", ".claude/CLAUDE.md": "L0", "CLAUDE.local.md": "L2",
        "AGENTS.override.md": "L2"}
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
CODEX_LIMIT = 32 * 1024
TIERS = ("claude-md-or-agents-md", "claude-md-and-agents-md", "claude-md", "managed-only")  # A2 C7: /config Project instructions
RULE_SET = {"claude": "claude-code memory docs 2026-11-23 + real run 2.1.330 (CLAUDE.md / CLAUDE.local.md direct)",
            "codex": "codex AGENTS.md docs 2026-11-23 (not verified by a real run)"}
EV_REAL = "docs + real run (reported-by-mastermind, 2.1.330)"
EV_DOCS = "docs; real run pending"
EV_CODEX = "docs only (未实测)"
EV_GUESS = "推断"
IMPORT_LINE_RE = re.compile(r"^@(\S+)\s*$")
LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
HEAD_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
BEGIN_RE = re.compile(r"<!--\s*pai:managed:begin\s+(\S+)")
END_RE = re.compile(r"<!--\s*pai:managed:end\s*-->")
COPY_BEGIN_RE = re.compile(r"<!--\s*pai:l0-copy:begin\s+file=(\S+)")
COPY_END_RE = re.compile(r"<!--\s*pai:l0-copy:end\s*-->")
SEP_ROW_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
LINK_RE = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)|`([\w./-]+\.md)`")
SETEXT_RE = re.compile(r"^\s{0,3}(=+|-{2,})\s*$")
PLACEHOLDER_TEXT_RE = re.compile(r"^\(.*\)$")
OVERRIDES_HEADING = "owner overrides for this round"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _norm(text):
    return " ".join((text or "").split())


# -- loader -----------------------------------------------------------------------------------
def _import_targets(wt, rel, text):
    """[(target relative to the worktree, "file:line")] for `@path` lines (outside code fences), relative to the file."""
    out, fence = [], False
    for n, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if FENCE_RE.match(line):
            fence = not fence
            continue
        m = None if fence else IMPORT_LINE_RE.match(line.strip())
        if m:
            p = os.path.normpath(os.path.join(os.path.dirname(rel), os.path.expanduser(m.group(1))))
            if not p.startswith("..") and not os.path.isabs(p):
                out.append((p.replace(os.sep, "/"), "%s:%d" % (rel, n)))
    return out


def _entry_text(wt, f):
    if f.get("form") in ("symlink", "symlink-as-text"):
        p = os.path.join(wt, f["path"])
        try:
            return _read(p).decode("utf-8", "replace") if os.path.isfile(p) else ""
        except OSError:
            return ""
    try:
        return _read(os.path.join(wt, f["path"])).decode("utf-8", "replace")
    except OSError:
        return ""


def loaded_files(worktree, agent="claude", settings=None):
    """[{path, role, loaded, how, via?, why?, sha256, bytes, evidence}] in load order, then the files that are not loaded.
    how: direct | import | fallback | link | on-demand | embedded-copy. Claude's `settings["project_instructions"]` is one of
    TIERS (default claude-md-or-agents-md)."""
    tier = (settings or {}).get("project_instructions") or TIERS[0]
    if tier not in TIERS:
        raise ValueError("project_instructions %r: one of %s" % (tier, ", ".join(TIERS)))
    det = agents_plan.detect(worktree)
    by = {f["path"]: f for f in det["files"]}
    out, seen = [], {}

    def row(path, loaded, how=None, via=None, why=None, evidence=None, role="-"):
        f = by.get(path)
        r = {"path": path, "role": ROLE.get(path) if role == "-" else role, "loaded": loaded, "how": how,
             "sha256": (f or {}).get("sha256"), "bytes": (f or {}).get("bytes"), "evidence": evidence or EV_DOCS}
        if via:
            r["via"] = via
        if why:
            r["why"] = why
        if f and f.get("form") in ("symlink", "symlink-as-text"):
            r["form"] = f["form"]
            r["target"] = f.get("target")
        seen[path] = r
        out.append(r)
        return r

    def follow(path, depth=0):
        """imports of a loaded file (Claude: `@path`, up to 5 hops)."""
        f = by.get(path)
        text = _entry_text(worktree, f) if f else _safe_text(worktree, path)
        for tgt, via in _import_targets(worktree, path, text):
            if tgt in seen and seen[tgt]["loaded"]:
                continue
            exists = os.path.isfile(os.path.join(worktree, tgt))
            if not exists:
                continue
            if tgt not in by:
                data = _read(os.path.join(worktree, tgt))
                by[tgt] = {"path": tgt, "sha256": _sha(data), "bytes": len(data)}
            seen.pop(tgt, None)
            out[:] = [r for r in out if r["path"] != tgt]
            row(tgt, True, "import", via=via, evidence=EV_DOCS,
                role=ROLE.get(tgt) or ("L1" if tgt.startswith("docs/contracts/") else None))
            if depth < 4:
                follow(tgt, depth + 1)

    if agent == "claude":
        if tier != "managed-only":
            for n in CLAUDE_FILES:
                f = by.get(n)
                if not f:
                    continue
                if f.get("form") == "symlink-as-text":
                    row(n, True, "direct", why="a checkout with core.symlinks=false: the file holds the link text, not the target",
                        evidence=EV_DOCS)
                elif f.get("form") == "symlink":
                    row(n, True, "link", why="symbolic link to %s" % f.get("target"), evidence=EV_DOCS)
                    tgt = os.path.normpath(os.path.join(os.path.dirname(n), f.get("target") or "")).replace(os.sep, "/")
                    if tgt in by and tgt not in seen:
                        row(tgt, True, "link", via="%s (symbolic link)" % n, evidence=EV_DOCS)
                else:
                    row(n, True, "direct", evidence=EV_REAL if n in ("CLAUDE.md", "CLAUDE.local.md") else EV_DOCS)
                    follow(n)
            if "AGENTS.md" in by and "AGENTS.md" not in seen:
                blockers = [n for n in CLAUDE_FILES if n in by]
                if tier == "claude-md-and-agents-md":
                    row("AGENTS.md", True, "direct", evidence=EV_DOCS)
                    follow("AGENTS.md")
                elif tier == "claude-md-or-agents-md" and not blockers:
                    row("AGENTS.md", True, "fallback", evidence=EV_REAL)
                    follow("AGENTS.md")
        if "AGENTS.md" in by and "AGENTS.md" not in seen:
            if tier == "managed-only":
                why = "Project instructions is managed-only: no project file is read"
            elif tier == "claude-md":
                why = "Project instructions is claude-md: AGENTS.md is read only through an @import"
            else:
                why = "CLAUDE.md, .claude/CLAUDE.md or CLAUDE.local.md exists, so the AGENTS.md fallback is off: import it with @AGENTS.md"
            row("AGENTS.md", False, None, why=why, evidence="docs (A2 C7); real run: CLAUDE.local.md case")
        for n in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"):
            if n in by and n not in seen:
                row(n, False, None, why="Project instructions is managed-only", evidence=EV_DOCS)
        if "AGENTS.override.md" in by:
            row("AGENTS.override.md", False, None, why="Claude Code does not read it", evidence="docs")
    else:  # codex
        ov, ag = by.get("AGENTS.override.md"), by.get("AGENTS.md")
        if ov:
            row("AGENTS.override.md", True, "direct", evidence=EV_CODEX)
            embedded = COPY_BEGIN_RE.search(_entry_text(worktree, ov) or "")
            if ag:
                row("AGENTS.md", False if embedded else False, "embedded-copy" if embedded else None,
                    why=("replaced by AGENTS.override.md, which embeds a copy of it" if embedded else
                         "AGENTS.override.md takes its place for Codex and holds no copy of it: the repository rules are not loaded"),
                    evidence=EV_CODEX)
        elif ag:
            row("AGENTS.md", True, "direct", evidence=EV_CODEX)
        for n in CLAUDE_FILES:
            if n in by:
                row(n, False, None, why="Codex does not read it", evidence="docs")
    # contracts: loaded only when the worker opens them
    cdir = os.path.join(worktree, "docs", "contracts")
    if os.path.isdir(cdir) and not os.path.islink(cdir):
        agents_text = _safe_text(worktree, "AGENTS.md")
        for name in sorted(os.listdir(cdir)):
            rel = "docs/contracts/" + name
            if not name.endswith(".md") or rel in seen:
                continue
            data = _read(os.path.join(cdir, name))
            by[rel] = {"path": rel, "sha256": _sha(data), "bytes": len(data)}
            ln = _link_line(agents_text, rel)
            row(rel, False, "on-demand", why=("linked from AGENTS.md:%d; the worker opens it before touching the paths it covers" % ln
                                              if ln else "in docs/contracts/; nothing in AGENTS.md links to it"),
                evidence=EV_GUESS, role="L1")
    return out


def _safe_text(wt, rel):
    p = os.path.join(wt, rel)
    try:
        return _read(p).decode("utf-8", "replace") if os.path.isfile(p) else ""
    except OSError:
        return ""


def _link_line(text, rel):
    base = os.path.basename(rel)
    for n, line in enumerate((text or "").split("\n"), 1):
        for m in LINK_RE.finditer(line):
            tgt = m.group(1) or m.group(2)
            if tgt and (tgt == rel or tgt.endswith("/" + base) or tgt == base):
                return n
    return None


def _warnings(wt, agent, files, tier=TIERS[0]):
    out = []
    by = {f["path"]: f for f in files}
    if agent == "claude" and "AGENTS.md" in by and not by["AGENTS.md"]["loaded"] and tier != "managed-only":
        out.append({"code": "l0-not-loaded", "message": "AGENTS.md exists but Claude Code does not load it here: %s"
                    % (by["AGENTS.md"].get("why") or "no import")})
    for f in files:
        if f.get("form") == "symlink":
            out.append({"code": "symlink-entry", "message": "%s is a symbolic link to %s: it is read through the link, "
                        "pai never writes through it" % (f["path"], f.get("target"))})
        elif f.get("form") == "symlink-as-text":
            out.append({"code": "symlink-as-text", "message": "%s is a symbolic link stored as text (core.symlinks=false): the agent "
                        "reads the link text, not the target" % f["path"]})
    ag, cl = by.get("AGENTS.md"), by.get("CLAUDE.md")
    if ag and cl and cl.get("form") not in ("symlink",) and cl.get("sha256") and ag.get("sha256") and agent == "claude":
        text = _safe_text(wt, "CLAUDE.md")
        if not _import_targets(wt, "CLAUDE.md", text) and cl["sha256"] != ag["sha256"]:
            out.append({"code": "claude-codex-differ", "message": "CLAUDE.md and AGENTS.md differ and CLAUDE.md does not import it: "
                        "Claude and Codex read different L0 text"})
    if agent == "codex":
        total = sum(f["bytes"] or 0 for f in files if f["loaded"])
        if total > CODEX_LIMIT:
            out.append({"code": "over-codex-budget", "message": "the files Codex loads add up to %d bytes; it reads %d "
                        "(project_doc_max_bytes, docs)" % (total, CODEX_LIMIT)})
    return out


# -- rules ------------------------------------------------------------------------------------
def _origin_at(path, lines, origin_map):
    """For every line index (0-based): (origin, generator, copy_file, override)."""
    marks = [None] * len(lines)
    state = None
    for i, line in enumerate(lines):
        m = BEGIN_RE.search(line)
        c = COPY_BEGIN_RE.search(line)
        if m:
            state = ("generated", m.group(1), None)
        elif c:
            state = ("embedded-copy", None, c.group(1))
        elif (END_RE.search(line) or COPY_END_RE.search(line)):
            state = None
        marks[i] = state
    for om in origin_map or ():  # explicit ranges win: {"start": line, "end": line, "origin": ..., "generator": ..., "def": ...}
        for ln in range(om.get("start", 0), om.get("end", 0) + 1):
            if 1 <= ln <= len(lines):
                marks[ln - 1] = (om.get("origin", "manual"), om.get("generator"), om.get("copy_of"))
    return marks


def extract_rules(path, text, layer, origin_map=()):
    """Rules of one file: every list item (with its continuation lines), paragraph and table row; headings are not rules
    but become `section`. id = "r-" + sha256(path + newline + normalised text)[:8]: moving a rule keeps its id.
    origin comes from the managed markers (generated, embedded-copy), from the "Owner overrides" section
    (owner-override) or `origin_map`; else manual. -> [{id, layer, origin, section, text, source{file, line, end_line,
    generator?}, applies, flags, copy_of?}]"""
    lines = (text or "").replace("\r\n", "\n").lstrip("﻿").split("\n")
    if lines and lines[0].strip() == "---":  # YAML front matter is metadata, not rules (its lines stay numbered)
        for k in range(1, len(lines)):
            if lines[k].strip() in ("---", "..."):
                lines[:k + 1] = [""] * (k + 1)
                break
    marks = _origin_at(path, lines, origin_map)
    file_sha = _sha((text or "").replace("\r\n", "\n").encode("utf-8"))
    rules, counts = [], {}
    section, fence = "", False
    i, n = 0, len(lines)

    def emit(start, end, body):
        t = _norm(body)
        if not t or PLACEHOLDER_TEXT_RE.match(t) or t.startswith("<!--") or IMPORT_LINE_RE.match(t):
            return
        mk = marks[start]
        origin, gen, copy = (mk or ("manual", None, None))
        if origin == "generated" and section.strip().lower() == OVERRIDES_HEADING:
            origin = "owner-override"
        h = _sha((path + "\n" + t).encode("utf-8"))[:8]
        counts[h] = counts.get(h, 0) + 1
        rid = "r-" + h + ("" if counts[h] == 1 else "-%d" % counts[h])
        src = {"file": path, "line": start + 1, "end_line": end + 1, "file_sha256": file_sha}
        if gen:
            src["generator"] = gen
        rule = {"id": rid, "layer": layer, "origin": origin, "section": section, "text": t, "source": src,
                "applies": "always", "flags": []}
        if origin == "embedded-copy":
            rule["copy_of"] = {"file": copy}
        rules.append(rule)

    while i < n:
        line = lines[i]
        if FENCE_RE.match(line):
            fence = not fence
            i += 1
            continue
        if fence or not line.strip():
            i += 1
            continue
        s = line.strip()
        if s.startswith("<!--"):
            while i < n and "-->" not in lines[i]:
                i += 1
            i += 1
            continue
        h = HEAD_RE.match(line)
        if h:
            section = h.group(2)
            i += 1
            continue
        if i + 1 < n and SETEXT_RE.match(lines[i + 1]) and not LIST_RE.match(line) and not s.startswith("|"):
            section = s  # "Title" underlined with === or ---
            i += 2
            continue
        if IMPORT_LINE_RE.match(s):
            i += 1
            continue
        lm = LIST_RE.match(line)
        if lm:
            start, indent, body = i, len(lm.group(1)), [lm.group(3)]
            j = i + 1
            while j < n and lines[j].strip() and not LIST_RE.match(lines[j]) and not HEAD_RE.match(lines[j]) \
                    and not FENCE_RE.match(lines[j]) and (len(lines[j]) - len(lines[j].lstrip())) > indent:
                body.append(lines[j].strip())
                j += 1
            emit(start, j - 1, " ".join(body))
            i = j
            continue
        if s.startswith("|"):
            j = i
            rows = []
            while j < n and lines[j].strip().startswith("|"):
                rows.append(j)
                j += 1
            has_sep = any(SEP_ROW_RE.match(lines[r]) for r in rows)
            for r in rows:
                if SEP_ROW_RE.match(lines[r]):
                    continue
                if has_sep and r == rows[0]:
                    continue  # the header row
                cells = [c.strip() for c in lines[r].strip().strip("|").split("|")]
                emit(r, r, " | ".join(c for c in cells if c))
            i = j
            continue
        j = i
        body = []
        while j < n and lines[j].strip() and not LIST_RE.match(lines[j]) and not HEAD_RE.match(lines[j]) \
                and not lines[j].strip().startswith(("|", "<!--")) and not FENCE_RE.match(lines[j]):
            body.append(lines[j].strip())
            j += 1
        emit(i, max(j - 1, i), " ".join(body))
        i = max(j, i + 1)
    return rules


# -- conflicts --------------------------------------------------------------------------------
def find_conflicts(rules, practice=(), split=None):
    """[{id, kind, rules, with, note, evidence, decision, state}]. kinds: permission (agentsmd's PERMISSIVE/NEGATION
    words: the rule asks for what the template keeps with the owner), rule-rule / rule-code from a split plan's
    segments[].conflicts (matched to rules by the destination file and heading), rule-practice from `practice` (the
    caller lists the sources: [{"rule": id or text, "with": "handoff:...", "note": ..., "evidence": ...}]: listed, never judged)."""
    import agentsmd
    out = []

    def add(kind, ids, with_, note, evidence, decision=None):
        out.append({"id": "c-%d" % (len(out) + 1), "kind": kind, "rules": ids, "with": with_, "note": note,
                    "evidence": evidence, "decision": decision, "state": "open"})
    for r in rules:
        m = agentsmd.PERMISSIVE_RE.search(r["text"])
        if m and not agentsmd.NEGATION_RE.search(r["text"]):
            add("permission", [r["id"]], "template:owner-reserved",
                "it asks the agent to %s; the template keeps that with the owner" % m.group(1).lower(),
                "agentsmd.conflicts word check (a heuristic, read it)")
    for g in (split or {}).get("segments") or []:
        for c in g.get("conflicts") or []:
            dest = (g.get("dest") or {}).get("file")
            ids = [r["id"] for r in rules if r["source"]["file"] == dest and
                   (not g.get("heading") or _norm(g["heading"]).lower() in (_norm(r["section"]).lower(), _norm(r["text"]).lower()))]
            add(c.get("kind", "rule-rule"), ids, c.get("with", ""),
                (c.get("note") or "") + (" (split segment %s)" % g.get("id") if g.get("id") else ""),
                "split plan (%s)" % ((split or {}).get("source") or {}).get("path", "AGENTS-SPLIT.json"), c.get("decision"))
    for p in practice or ():
        key = p.get("rule") or ""
        ids = [r["id"] for r in rules if r["id"] == key or (key and _norm(key) == r["text"])]
        add("rule-practice", ids or ([key] if key.startswith("r-") else []), p.get("with", ""), p.get("note", ""),
            p.get("evidence") or "listed by the caller (source only)", p.get("decision"))
    for c in out:
        for r in rules:
            if r["id"] in c["rules"] and "conflict" not in r["flags"]:
                r["flags"].append("conflict")
    return out


# -- effective --------------------------------------------------------------------------------
def _lane_of(round_rec, worktree):
    wt = os.path.realpath(worktree)
    for ln in (round_rec or {}).get("lanes") or []:
        if ln.get("worktree") and os.path.realpath(ln["worktree"]) == wt:
            return ln
    return None


def _staleness(round_rec, ln, wt):
    import lane_l2
    rec = lane_l2.read_record(ln)
    if not rec:
        return {"l2_generated": None, "l0_sha256_at_l2": None, "l0_sha256_now": None, "def_sha256_at_l2": None,
                "def_sha256_now": None, "stale": False, "reason": "no L2 record in the lane's work folder"}
    l0 = rec.get("l0") or {}
    now0 = None
    if l0.get("path"):
        p = os.path.join(wt, l0["path"])
        now0 = _sha(_read(p)) if os.path.isfile(p) else None
    try:
        _, dnow, _ = lane_l2.current_def(round_rec, ln)
    except Exception:  # noqa: BLE001  a broken LANES.toml must not blank the page
        dnow = None
    stale = bool(l0.get("path") and now0 != l0.get("sha256")) or (dnow is not None and dnow != rec.get("def_sha256"))
    return {"l2_generated": rec.get("generated"), "l0_sha256_at_l2": l0.get("sha256"), "l0_sha256_now": now0,
            "def_sha256_at_l2": rec.get("def_sha256"), "def_sha256_now": dnow, "stale": stale}


def _applies_from_split(split, rel):
    for d in (split or {}).get("dests") or []:
        if d.get("file") == rel and d.get("paths"):
            return "paths: " + ", ".join(d["paths"])
    return None


def effective_rules(worktree, agent="claude", round_rec=None, split=None, settings=None):
    wt = os.path.realpath(worktree)
    tier = (settings or {}).get("project_instructions") or TIERS[0]
    files = loaded_files(wt, agent, settings)
    warn = _warnings(wt, agent, files, tier)
    ln = _lane_of(round_rec, wt)
    if split is None:
        try:
            import lane_l2
            split = lane_l2.repo_split(wt)
        except Exception:  # noqa: BLE001
            split = None
    rules, done = [], set()
    for f in files:
        if f["path"] in done:
            continue
        use = f["loaded"] or f["how"] in ("on-demand",)
        if not use:
            continue
        if f.get("form") in ("symlink", "symlink-as-text"):
            continue  # a link's target is its own row; link text is not a rule
        done.add(f["path"])
        layer = f["role"] or ("L1" if f["path"].startswith("docs/contracts/") else "L0")
        text = _safe_text(wt, f["path"])
        rs = extract_rules(f["path"], text, layer)
        for r in rs:
            if r["origin"] == "embedded-copy":
                r["layer"] = "L0"
            elif f["how"] == "import" and f["role"] is None and r["origin"] == "manual":
                r["origin"] = "imported"
            if f["how"] == "on-demand":
                r["applies"] = _applies_from_split(split, f["path"]) or "on-demand"
            if layer == "L2" and r["origin"] == "manual":
                r["origin"] = "manual"
        rules += rs
    if ln:
        d = ln.get("def") or {}
        for r in rules:  # point generated rules at the part of LANES.toml they come from
            if r["layer"] == "L2" and r["origin"] == "owner-override":
                for k, o in enumerate(d.get("overrides") or []):
                    if _norm(o) == r["text"]:
                        r["source"]["def"] = "LANES.toml#lanes.%s.overrides[%d]" % (ln["name"], k)
            elif r["layer"] == "L2" and r["origin"] == "generated":
                r["source"]["def"] = "LANES.toml#lanes.%s" % ln["name"]
    conflicts = find_conflicts(rules, split=split)
    # a managed section stays "generated" for the page; the other layers are counted as they are
    counts = {"L0": 0, "L1": 0, "L2": 0}
    for r in rules:
        counts[r["layer"]] = counts.get(r["layer"], 0) + 1
    counts["conflicts"] = len(conflicts)
    loaded_bytes = sum(f["bytes"] or 0 for f in files if f["loaded"])
    trunc, run = None, 0
    if agent == "codex":
        for f in files:
            if f["loaded"]:
                run += f["bytes"] or 0
                if run > CODEX_LIMIT and trunc is None:
                    trunc = f["path"]
    launch, stale = None, None
    if ln:
        import lane_l2
        d = ln.get("def") or {}
        launch = {"permission_mode": d.get("permission_mode"), "add_dirs": lane_l2.l2_add_dirs(round_rec, ln["name"]),
                  "model": d.get("model"), "effort": d.get("effort")}
        stale = _staleness(round_rec, ln, wt)
    doc = {"format": FORMAT, "version": VERSION,
           "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "worktree": wt, "branch": (ln or {}).get("branch"), "round": (round_rec or {}).get("round"),
           "lane": (ln or {}).get("name"), "agent": agent,
           "loader": {"rule_set": RULE_SET.get(agent, RULE_SET["claude"]), "project_instructions": tier if agent == "claude" else None,
                      "files": files, "warnings": warn},
           "rules": rules, "conflicts": conflicts, "staleness": stale,
           "budget": {"loaded_bytes": loaded_bytes, "codex_limit": CODEX_LIMIT, "codex_truncated_after": trunc},
           "launch": launch, "proposals": {"open": 0, "href": None}, "counts": counts}
    return doc


# -- pai rules show ---------------------------------------------------------------------------
def render(doc):
    L = ["rules in %s  (agent %s%s%s)" % (doc["worktree"], doc["agent"], ", lane " + doc["lane"] if doc.get("lane") else "",
                                         ", round " + doc["round"] if doc.get("round") else ""),
         "rule set: %s" % doc["loader"]["rule_set"], "", "files:"]
    for f in doc["loader"]["files"]:
        L.append("  %-26s %-3s %-9s %-14s %s%s" % (f["path"], f["role"] or "-", "loaded" if f["loaded"] else "not loaded",
                 f["how"] or "-", f["evidence"], "  (%s)" % (f.get("via") or f.get("why")) if f.get("via") or f.get("why") else ""))
    for w in doc["loader"]["warnings"]:
        L.append("  WARNING %s: %s" % (w["code"], w["message"]))
    st = doc.get("staleness")
    if st and st.get("stale"):
        L.append("  STALE: L0 or the lane definition changed since the L2 was written: pai round l2 %s --write" % doc.get("lane"))
    L += ["", "rules (%s):" % ", ".join("%s %d" % (k, v) for k, v in doc["counts"].items())]
    sec = None
    for r in doc["rules"]:
        if (r["layer"], r["source"]["file"], r["section"]) != sec:
            sec = (r["layer"], r["source"]["file"], r["section"])
            L.append("  [%s] %s  # %s" % sec)
        L.append("    %s %s:%d %s%s %s" % (r["id"], r["source"]["file"], r["source"]["line"], r["origin"],
                                           " CONFLICT" if "conflict" in r["flags"] else "",
                                           r["text"][:110] + ("…" if len(r["text"]) > 110 else "")))
    for c in doc["conflicts"]:
        L.append("conflict %s [%s] %s with %s: %s" % (c["id"], c["kind"], ",".join(c["rules"]) or "-", c["with"], c["note"]))
    b = doc["budget"]
    L.append("budget: %d bytes loaded%s" % (b["loaded_bytes"], "; Codex stops after %s" % b["codex_truncated_after"]
                                            if b["codex_truncated_after"] else ""))
    if doc.get("launch"):
        L.append("launch: permission_mode %s, add-dir %s" % (doc["launch"]["permission_mode"], ", ".join(doc["launch"]["add_dirs"])))
    return "\n".join(L)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="pai rules", description="the rules a worker really sees: L0 + L1 + L2, each with its source")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="print the effective rules of a worktree (the page's /api/rules/effective, same function)")
    s.add_argument("--worktree", default=os.getcwd(), help="a worktree or main checkout (default: the current folder)")
    s.add_argument("--agent", choices=("claude", "codex"), default=None)
    s.add_argument("--round", help="a ROUND.json (or its folder): adds lane, staleness and launch for the lane at --worktree")
    s.add_argument("--project-instructions", choices=TIERS, help="Claude's /config Project instructions (default %s)" % TIERS[0])
    s.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rec = None
    try:
        if a.round:
            import round as rnd
            rec = rnd.load_round(rnd.find_round(a.round))
        agent = a.agent or ((_lane_of(rec, a.worktree) or {}).get("def") or {}).get("agent") or "claude"
        doc = effective_rules(a.worktree, agent, round_rec=rec,
                              settings={"project_instructions": a.project_instructions} if a.project_instructions else None)
    except Exception as e:  # noqa: BLE001  a refusal, not a traceback
        print("pai rules: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(doc, indent=1, ensure_ascii=False) if a.json else render(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())

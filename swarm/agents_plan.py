"""pai agents plan: detect the instruction-file entry and check / render a `pai-agents-split/1` plan
(format: docs/AGENTS-PLAN.md, schema: docs/agents-split.schema.json; R7-AGT, from the R7P-DES-009 day-0 prototype).

    python -B agents_plan.py [plan] [REPO] [--out PLAN.json]  a plan split by heading (R7-AGT-001)
    python -B agents_plan.py detect REPO [--json]          entry files: form, lines, who reads what
    python -B agents_plan.py check PLAN.json SOURCE        coverage, sha256, destinations, budget, lint
    python -B agents_plan.py render PLAN.json SOURCE OUT   write the destination files + line map (verbatim segments)
    python -B agents_plan.py view PLAN.json                the Markdown view for Obsidian (generated, never state)

Standard library only. Reads files; `render` writes only under OUT. Nothing here edits a repository.
"""
import calendar
import collections
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time

FORMAT, VERSION = "pai-agents-split", 1
LAYERS = ("constitution", "contract", "lane", "delete")
KINDS = ("rule", "heading", "blank", "outdated", "status-report", "duplicate", "conflict", "environment")
TRANSFORMS = ("verbatim", "edited", "summarized", "link-only")
ENTRY_NAMES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.override.md")
LOCAL_PATH_RE = re.compile(r"(?:/home/|/Users/|/root/|/srv/|[A-Za-z]:\\\\Users\\\\|~/)[^\s`'\")\]]*")
ROUND_ID_RE = re.compile(r"\bR\d+-[A-Z]{2,5}-\d{3}\b|\bround \d+\b", re.I)
IMPORT_RE = re.compile(r"^@(\S+)\s*$")
CODEX_MAX = 32 * 1024


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lines_of(text):
    t = text.replace("\r\n", "\n")
    if t.endswith("\n"):
        t = t[:-1]
    return t.split("\n")


def seg_text(src_lines, a, b):
    return "\n".join(src_lines[a - 1:b])


# -- detect -----------------------------------------------------------------------------------
def git_mode(repo, rel):
    try:
        out = subprocess.run(["git", "-C", repo, "ls-files", "-s", "--", rel], capture_output=True, text=True,
                             timeout=20).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    return out[0] if out else None


def imports(text):
    out, fence = [], False
    for line in lines_of(text):
        if line.strip().startswith("```"):
            fence = not fence
            continue
        m = None if fence else IMPORT_RE.match(line.strip())
        if m:
            out.append(m.group(1))
    return out


def detect(repo):
    files = []
    for rel in ENTRY_NAMES:
        p = os.path.join(repo, rel)
        if not os.path.lexists(p):
            continue
        e = {"path": rel, "git_mode": git_mode(repo, rel)}
        e["tracked"] = e["git_mode"] is not None
        if os.path.islink(p):
            e.update(form="symlink", target=os.readlink(p))
        else:
            with open(p, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-8", errors="replace")
            imp = imports(text)
            body = [l for l in lines_of(text) if l.strip() and not IMPORT_RE.match(l.strip())]
            if e["git_mode"] == "120000":
                e.update(form="symlink-as-text", target=text.strip())  # core.symlinks=false checkout
            else:
                e.update(form="import" if imp and not body else ("file+import" if imp else "file"), imports=imp)
            e.update(lines=len(lines_of(text)) if text else 0, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                     eol="crlf" if b"\r\n" in raw else "lf", bom=raw.startswith(b"\xef\xbb\xbf"))
        files.append(e)
    return {"files": files, "readers": readers({f["path"]: f for f in files})}


def readers(by):
    """Who reads what at the worktree root, by the documented rules (A2 C7, X1-X3). Not a real run."""
    claude_blockers = [n for n in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md") if n in by]
    claude = [n for n in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md") if n in by]
    via = []
    for n in claude:
        if by[n].get("form") in ("symlink",):
            via.append(by[n].get("target"))
        via += by[n].get("imports") or []
    if not claude_blockers and "AGENTS.md" in by:
        claude.append("AGENTS.md")
    bad = [n for n in claude if by[n].get("form") == "symlink-as-text"]
    codex = ["AGENTS.override.md"] if "AGENTS.override.md" in by else (["AGENTS.md"] if "AGENTS.md" in by else [])
    return {"claude-code": {"reads": claude, "via_import_or_link": sorted(set(v for v in via if v)),
                            "broken": bad, "evidence": "docs: code.claude.com/docs/en/memory (not a real run)"},
            "codex": {"reads": codex, "evidence": "docs: learn.chatgpt.com/docs/agent-configuration/agents-md (not a real run)"}}


# -- check ------------------------------------------------------------------------------------
def check(plan, source_text):
    """[(level, message)], level in ERROR | WARN."""
    out = []
    E = lambda m: out.append(("ERROR", m))  # noqa: E731
    W = lambda m: out.append(("WARN", m))  # noqa: E731
    if plan.get("format") != FORMAT or plan.get("version") != VERSION:
        E("not a %s/%d plan" % (FORMAT, VERSION))
        return out
    src = lines_of(source_text)
    s = plan.get("source") or {}
    if s.get("sha256") != sha(source_text.replace("\r\n", "\n")):
        E("source.sha256 does not match the source file: the plan was made for other bytes")
    if s.get("lines") != len(src):
        E("source.lines is %s, the file has %d" % (s.get("lines"), len(src)))
    segs = plan.get("segments") or []
    seen, nxt = set(), 1
    for g in sorted(segs, key=lambda g: g["lines"][0]):
        a, b = g["lines"]
        if g["id"] in seen:
            E("segment id %s repeated" % g["id"])
        seen.add(g["id"])
        if a != nxt:
            E("%s: lines %d-%d; expected to start at %d (%s)" % (g["id"], a, b, nxt, "gap" if a > nxt else "overlap"))
        nxt = b + 1
        if g.get("layer") not in LAYERS:
            E("%s: layer %r not one of %s" % (g["id"], g.get("layer"), ", ".join(LAYERS)))
        if g.get("kind") and g["kind"] not in KINDS:
            E("%s: kind %r not one of %s" % (g["id"], g["kind"], ", ".join(KINDS)))
        if g.get("sha256") and g["sha256"] != sha(seg_text(src, a, b)):
            E("%s: sha256 differs from lines %d-%d of the source" % (g["id"], a, b))
        if g.get("layer") == "delete":
            if not g.get("reason"):
                E("%s: a deleted segment needs a reason" % g["id"])
        elif not (g.get("dest") or {}).get("file"):
            E("%s: layer %s needs dest.file" % (g["id"], g.get("layer")))
        if g.get("transform", "verbatim") not in TRANSFORMS:
            E("%s: transform %r" % (g["id"], g.get("transform")))
        if g.get("transform") in ("edited", "summarized") and not g.get("new_text"):
            E("%s: transform %s needs new_text (the reviewer must see the exact words)" % (g["id"], g["transform"]))
        for c in g.get("conflicts") or []:
            if c.get("kind") not in ("rule-rule", "rule-code", "rule-practice"):
                E("%s: conflict kind %r" % (g["id"], c.get("kind")))
            if not c.get("decision"):
                W("%s: conflict with %s has no decision id: it will be copied as is" % (g["id"], c.get("with")))
        if g.get("layer") == "constitution":
            # lint what lands in the constitution: the reviewed new_text of an edited segment, not the old lines
            t = g.get("new_text") or "" if g.get("transform") in ("edited", "summarized") else \
                ("" if g.get("transform") == "link-only" else seg_text(src, a, b))
            if LOCAL_PATH_RE.search(t):
                E("%s: a local machine path goes into the constitution: %s" % (g["id"], LOCAL_PATH_RE.search(t).group(0)))
            if ROUND_ID_RE.search(t):
                W("%s: a round or item id goes into the constitution (%s): dated text belongs in L2 or nowhere"
                  % (g["id"], ROUND_ID_RE.search(t).group(0)))
    if nxt != len(src) + 1:
        E("segments end at line %d; the source has %d lines" % (nxt - 1, len(src)))
    # destinations
    dests = {d["file"]: d for d in plan.get("dests") or []}
    used = {}
    for g in segs:
        f = (g.get("dest") or {}).get("file")
        if f:
            used.setdefault(f, []).append(g["id"])
            if f not in dests and not f.startswith("@L2"):
                E("%s: dest %s is not listed in dests" % (g["id"], f))
        for c in g.get("copies") or []:     # rev N1: heading copies and N2 inserts also fill a destination
            used.setdefault(c.get("file"), []).append(g["id"])
    for ins in plan.get("inserts") or []:
        used.setdefault(ins.get("file"), []).append(ins.get("id"))
    const = [d for d in dests.values() if d.get("layer") == "constitution"]
    if len(const) != 1:
        E("exactly one constitution destination expected, found %d" % len(const))
    for f, d in dests.items():
        if f not in used:
            W("dest %s receives no segment" % f)
        if d.get("layer") == "contract" and not d.get("referenced_from"):
            E("contract %s is not referenced from the constitution (referenced_from)" % f)
    # budget (N10: with budget.exception the size is INFO, not WARN)
    b = plan.get("budget") or {}
    cl = sum(g["lines"][1] - g["lines"][0] + 1 for g in segs if g.get("layer") == "constitution")
    cb = len("\n".join(seg_text(src, *g["lines"]) for g in segs if g.get("layer") == "constitution").encode("utf-8"))
    exc = b.get("exception")
    note = ""
    if exc:
        note = " [exception: %s; %s]" % (exc.get("reason"), "decision %s" % exc["decision"] if exc.get("decision") else "no decision yet")
    over = []
    if cl > (b.get("constitution_max_lines") or 250):
        over.append("constitution is %d lines (target %d)" % (cl, b.get("constitution_max_lines") or 250))
    if cb > (b.get("codex_max_bytes") or CODEX_MAX):
        over.append("constitution is %d bytes: over Codex's %d byte limit before any nested file or L2" % (cb, CODEX_MAX))
    for m in over:
        out.append(("INFO", m + note) if exc else ("WARN", m))
    if not any(e[0] == "ERROR" for e in out):
        _heading_order(plan, source_text, W)
        _outputs_sizes(plan, source_text, W)
    return out


def _heading_order(plan, source_text, W):
    """N5: a `kind: heading` segment must sort before the rule segments of its own block (the segments up to the
    next heading segment) in their destination; `order: 0` otherwise puts it silently at the top of the file."""
    segs = sorted(plan.get("segments") or [], key=lambda g: g["lines"][0])
    try:
        _, ranges = render(plan, source_text)
    except (KeyError, TypeError, ValueError):
        return
    pos = {}
    for i, r in enumerate(ranges):
        if r.get("segment") and r.get("transform") != "copy":
            pos[r["segment"]] = (r["dest"], i)
    for i, g in enumerate(segs):
        if g.get("kind") != "heading" or g["id"] not in pos:
            continue
        block = []
        for h in segs[i + 1:]:
            if h.get("kind") == "heading":
                break
            block.append(h)
        mine = [pos[h["id"]][1] for h in block if h["id"] in pos and pos[h["id"]][0] == pos[g["id"]][0] and h.get("kind") == "rule"]
        if mine and pos[g["id"]][1] > min(mine):
            W("%s: heading sorts after rule segment(s) of its own block in %s (order key): move it up, or give it the order of its block"
              % (g["id"], pos[g["id"]][0]))


def _outputs_sizes(plan, source_text, W):
    """N11: `outputs.constitution`, when present, must say what render computes."""
    rec = (plan.get("outputs") or {}).get("constitution")
    if not rec:
        return
    try:
        now = sizes(plan, source_text)
    except (KeyError, TypeError, ValueError):
        return
    for k in ("source_lines", "rendered_lines", "rendered_bytes"):
        if k in rec and rec[k] != now[k]:
            W("outputs.constitution.%s is %s, render computes %s: run --render again" % (k, rec[k], now[k]))


# -- schema -----------------------------------------------------------------------------------
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "agents-split.schema.json")
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def schema_problems(obj, schema=None, root=None, where="$"):
    """The JSON Schema subset docs/agents-split.schema.json uses (type, const, enum, required, properties,
    additionalProperties, items, prefixItems, min/maxItems, pattern, minimum/maximum, $ref to #/$defs, allOf).
    Returns ["$.path: message", ...]; [] means valid. Standard library only (no jsonschema package)."""
    if schema is None:
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            schema = json.load(f)
    root = root if root is not None else schema
    out = []
    if "$ref" in schema:
        ref = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            ref = ref[part]
        out += schema_problems(obj, ref, root, where)
    for sub in schema.get("allOf") or []:
        out += schema_problems(obj, sub, root, where)
    t = schema.get("type")
    if t is not None and not any(_is(obj, x) for x in (t if isinstance(t, list) else [t])):
        return out + ["%s: expected %s, got %s" % (where, t, type(obj).__name__)]
    if "const" in schema and obj != schema["const"]:
        out.append("%s: must be %r" % (where, schema["const"]))
    if "enum" in schema and obj not in schema["enum"]:
        out.append("%s: %r not one of %s" % (where, obj, schema["enum"]))
    if isinstance(obj, str) and "pattern" in schema and not re.search(schema["pattern"], obj):
        out.append("%s: %r does not match %s" % (where, obj, schema["pattern"]))
    if _is(obj, "number"):
        if "minimum" in schema and obj < schema["minimum"]:
            out.append("%s: below %s" % (where, schema["minimum"]))
        if "maximum" in schema and obj > schema["maximum"]:
            out.append("%s: above %s" % (where, schema["maximum"]))
    if isinstance(obj, dict):
        for k in schema.get("required") or []:
            if k not in obj:
                out.append("%s: missing %s" % (where, k))
        props = schema.get("properties") or {}
        for k, v in obj.items():
            if k in props:
                out += schema_problems(v, props[k], root, "%s.%s" % (where, k))
            elif schema.get("additionalProperties") is False:
                out.append("%s: unknown field %s" % (where, k))
            elif isinstance(schema.get("additionalProperties"), dict):
                out += schema_problems(v, schema["additionalProperties"], root, "%s.%s" % (where, k))
    if isinstance(obj, list):
        if len(obj) < schema.get("minItems", 0) or len(obj) > schema.get("maxItems", len(obj)):
            out.append("%s: %d item(s)" % (where, len(obj)))
        pre = schema.get("prefixItems") or []
        for i, v in enumerate(obj):
            if i < len(pre):
                out += schema_problems(v, pre[i], root, "%s[%d]" % (where, i))
            elif "items" in schema:
                out += schema_problems(v, schema["items"], root, "%s[%d]" % (where, i))
    return out


# -- render -----------------------------------------------------------------------------------
def _link_text(d, form, columns):
    if form in ("table", "table-row"):
        cells = (d.get("link") or {}).get("cells") or {}
        return "| %s |" % " | ".join(cells.get(c, "") for c in columns) if columns else \
            "| [`%s`](%s) | %s |" % (os.path.basename(d["file"]), d["file"], ", ".join("`%s`" % p for p in d.get("paths") or []))
    return "- %s: read `%s` before changing %s." % (
        d.get("title", d["file"]), d["file"], ", ".join("`%s`" % p for p in d.get("paths") or []) or "that area")


def render(plan, source_text):
    """({file: text}, line_map): the destination files of a plan.

    Per destination, its pieces are sorted by `order` (a sort key, default 0; ties keep source order): segments
    (verbatim, edited/summarized -> new_text, link-only -> nothing), heading `copies`, `inserts` (no source line)
    and the contracts `index`. A piece with `after: S###|I###` goes right after that piece instead. Without an
    `index`, each contract's pointer is a bullet appended under its `referenced_from` heading (day-0 behaviour)."""
    src = lines_of(source_text)
    pieces = []          # (file, key, tiebreak, id, after, lines, transform, src_range)
    for g in plan.get("segments") or []:
        if g.get("layer") == "delete":
            continue
        d = g.get("dest") or {}
        if g.get("transform") == "link-only":
            new = []
        elif g.get("transform") in ("edited", "summarized"):
            new = lines_of(g["new_text"])
        else:
            new = src[g["lines"][0] - 1:g["lines"][1]]
        pieces.append((d["file"], d.get("order", 0), g["lines"][0], g["id"], d.get("after"), new,
                       g.get("transform", "verbatim"), g["lines"]))
        for i, c in enumerate(g.get("copies") or []):
            pieces.append((c["file"], c.get("order", 0), g["lines"][0], "%s.c%d" % (g["id"], i + 1), c.get("after"),
                           lines_of(c["new_text"]), "copy", g["lines"]))
    for ins in plan.get("inserts") or []:
        pieces.append((ins["file"], ins.get("order", 0), 0, ins["id"], ins.get("after"), lines_of(ins["text"]),
                       "insert", None))
    idx = plan.get("index")
    contracts = [d for d in plan.get("dests") or [] if d.get("layer") == "contract" and d.get("referenced_from")]
    if idx:
        form = idx.get("form", "bullet")
        cols = idx.get("columns") or []
        body = ([idx["anchor"], ""] if idx.get("anchor") else [])
        if form == "table":
            heads = cols or ["Contract", "Read before changing"]
            body += ["| %s |" % " | ".join(heads), "|%s" % ("---|" * len(heads))]
        body += [_link_text(d, form, cols) for d in sorted(contracts, key=lambda d: (d.get("link") or {}).get("order", 0))]
        if idx.get("catch_all"):
            body.append(idx["catch_all"])
        pieces.append((idx["file"], idx.get("order", 0), 0, "index", idx.get("after"), body,
                       "generated-link", None))
    files, lmap = {}, []
    for f in sorted(set(p[0] for p in pieces)):
        mine = [p for p in pieces if p[0] == f]
        seq = sorted([p for p in mine if not p[4]], key=lambda p: (p[1], p[2]))
        pending = [p for p in mine if p[4]]
        while pending:
            placed = False
            for p in list(pending):
                ids = [q[3] for q in seq]
                if p[4] in ids:
                    seq.insert(ids.index(p[4]) + 1, p)
                    pending.remove(p)
                    placed = True
            if not placed:          # `after` names a piece of another destination: keep it, at the end
                seq += pending
                break
        body = files.setdefault(f, [])
        for p in seq:
            start = len(body) + 1
            body.extend(p[5])
            lmap.append({"segment": p[3] if p[3] != "index" else None, "src": p[7], "dest": f,
                         "dest_lines": [start, len(body)] if p[5] else None, "transform": p[6]})
    if not idx:
        headed = set()
        for d in contracts:
            if d["file"] in files:
                cf, _, head = d["referenced_from"].partition(":")
                if head and (cf, head) not in headed:
                    headed.add((cf, head))
                    first = len(files.setdefault(cf, [])) + 1   # the heading and its blank line belong to this row
                    files[cf].extend([head, ""])
                else:
                    first = None
                files.setdefault(cf, []).append(_link_text(d, "bullet", []))
                lmap.append({"segment": None, "src": None, "dest": cf, "dest_lines": [first or len(files[cf]), len(files[cf])],
                             "transform": "generated-link", "for": d["file"]})
    return {f: "\n".join(v) + "\n" for f, v in files.items()}, lmap


VIEW_MARK = "Generated from AGENTS-SPLIT.json by `pai agents plan --view`"
VIEW_NAME = "AGENTS-SPLIT.view.md"


def _cell(t):
    return str(t).replace("|", "\\|").replace("\n", " ")


def view(plan, source_text=None):
    """The Markdown page for Obsidian (R7-AGT-005): one row per segment, then the destinations and a summary.
    Generated from the plan, never state (A-2): the JSON is edited, this page is rewritten. With SOURCE_TEXT the
    summary also reports the constitution's two sizes (N11)."""
    out = ["# AGENTS.md split plan (%s)" % plan["source"]["path"], "",
           "%s; edit the JSON, not this page." % VIEW_MARK, "",
           "| Segment | Lines | Layer | Destination | Transform | Reason | Conflicts |", "|---|---|---|---|---|---|---|"]
    for g in plan["segments"]:
        out.append("| %s | %d-%d | %s | %s | %s | %s | %s |" % (
            g["id"], g["lines"][0], g["lines"][1], g["layer"] + ("/" + g["kind"] if g.get("kind") else ""),
            _cell((g.get("dest") or {}).get("file", "-")), g.get("transform", "verbatim"), _cell(g.get("reason", "")),
            _cell("; ".join("%s %s (%s)" % (c["kind"], c["with"], c.get("decision") or "no decision") for c in g.get("conflicts") or [])
                  or "-")))
    out += ["", "## Destinations", "", "| File | Layer | Title | Paths | Triggers |", "|---|---|---|---|---|"]
    for d in plan.get("dests") or []:
        out.append("| %s | %s | %s | %s | %s |" % (_cell(d["file"]), d["layer"], _cell(d.get("title", "-")),
                                                  _cell(", ".join("`%s`" % x for x in d.get("paths") or []) or "-"),
                                                  _cell("; ".join(d.get("triggers") or []) or "-")))
    n = collections.Counter(g["layer"] for g in plan["segments"])
    conflicts = [(g["id"], c) for g in plan["segments"] for c in g.get("conflicts") or []]
    out += ["", "## Summary", "", "- segments: %d (%s)" % (len(plan["segments"]), ", ".join("%s %d" % (k, n[k]) for k in LAYERS if n[k]) or "none"),
            "- conflicts: %d, without a decision: %d" % (len(conflicts), sum(1 for _, c in conflicts if not c.get("decision")))]
    if source_text is not None:
        try:
            sz = sizes(plan, source_text)
            out.append("- constitution %s: %d line(s) from the source, %d line(s) / %d bytes rendered (target %s)"
                       % (sz["file"], sz["source_lines"], sz["rendered_lines"], sz["rendered_bytes"],
                          (plan.get("budget") or {}).get("constitution_max_lines") or 250))
        except (KeyError, TypeError, ValueError):
            pass
    exc = (plan.get("budget") or {}).get("exception")
    if exc:
        out.append("- budget exception: %s (%s)" % (_cell(exc.get("reason")), exc.get("decision") or "no decision yet"))
    return "\n".join(out) + "\n"


def write_view(plan, out, source_text=None):
    """Write the view to OUT (a file, or a folder: OUT/AGENTS-SPLIT.view.md); atomic. A file that exists and was not
    written by this command is left alone (ValueError): a vault page a person wrote is never replaced."""
    path = os.path.join(out, VIEW_NAME) if os.path.isdir(out) or out.endswith(os.sep) else out
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            if VIEW_MARK not in f.read():
                raise ValueError("%s exists and was not generated by --view; not replaced" % path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(view(plan, source_text))
    os.replace(tmp, path)
    return path


# -- plan: heading-based segmentation (R7-AGT-001) ---------------------------------------------
ATX_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
# A block label at column 0 that ends with a colon ("Review Today (private workbench):"), the way long
# AGENTS.md files often head a feature block without Markdown heading syntax. Not a list item, not a sentence.
LABEL_RE = re.compile(r"^([A-Za-z0-9][^:`|]{1,118}[^\s.:]):$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
BY_HEADING = "按标题，待人改"   # the default reason: chosen by heading level only, a person edits it


def headings(src_lines):
    """[(line, level, text)]: ATX headings (level 1-6) and column-0 block labels (level 7), outside code fences."""
    out, fence = [], None
    for n, line in enumerate(src_lines, 1):
        m = FENCE_RE.match(line)
        if m:
            fence = None if fence == m.group(1) else (fence or m.group(1))
            continue
        if fence:
            continue
        m = ATX_RE.match(line)
        if m:
            out.append((n, len(m.group(1)), m.group(2).strip()))
            continue
        m = LABEL_RE.match(line)
        if m and n > 1 and not src_lines[n - 2].strip():   # a label starts a block: blank line above it
            out.append((n, 7, m.group(1).strip()))
    return out


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:48].rstrip("-") or "section")


def default_layer(level):
    """The default before any person looks: title and top sections are constitution, deeper ones are contract
    candidates. 1-2 -> constitution; 3-6 and block labels -> contract."""
    return "constitution" if level <= 2 else "contract"


# -- stale text: status reports and outdated text (R7-AGT-002) ---------------------------------
# Only candidates: every hit is layer delete with reason "候选，待人改：<依据>" and evidence 推断; a person decides.
DATE_RE = re.compile(r"\b(20\d\d)[-/.](0[1-9]|1[0-2])[-/.](0[1-9]|[12]\d|3[01])\b|(20\d\d)年(\d{1,2})月(\d{1,2})日")
DONE_RE = re.compile(r"\b(delivered|done|completed|finished|shipped|merged|released|closed)\b|已完成|已交付|已合并|已发布|已关闭|✅|✔|\[x\]",
                     re.I)
STATUS_HEAD_RE = re.compile(r"\b(status|progress|changelog|change log|recent changes|completed work|round summary|"
                            r"what'?s done|where we are|current state)\b|进度|状态|已完成|完成情况|本轮|变更记录|更新记录", re.I)
OUTDATED_RE = re.compile(r"\b(deprecated|obsolete|no longer|superseded|outdated)\b|已废弃|已弃用|不再使用|已过期|已被取代|过时", re.I)
ASOF_RE = re.compile(r"\b(as of|currently|at present)\b|截至|目前|当前", re.I)
STALE_DAYS = 90
CANDIDATE = "候选，待人改"


def _date_of(m):
    g = m.groups()
    y, mo, d = (g[0], g[1], g[2]) if g[0] else (g[3], g[4], g[5])
    try:
        return calendar.timegm((int(y), int(mo), int(d), 0, 0, 0))
    except (ValueError, OverflowError):
        return None


def classify_stale(chain, body, now_ts):
    """(kind, reason) when the segment looks like a status report or outdated text, else None.

    CHAIN: the heading texts in force (outermost first); BODY: the segment's non-blank text lines.
    status-report: dated / round-id / delivered-done lines are (a) at least one under a status-like heading, or
    (b) at least two and 40% of the lines. outdated: the heading says deprecated / obsolete, or half the lines
    say so, or a line with "as of / currently / 截至 / 目前" carries a date older than STALE_DAYS days."""
    if not body:
        return None
    ev = [l for l in body if DATE_RE.search(l) or ROUND_ID_RE.search(l) or DONE_RE.search(l)]
    head = next((h for h in reversed(chain) if STATUS_HEAD_RE.search(h)), None)
    if ev and head:
        return "status-report", "%s：在状态类标题“%s”下，%d/%d 行带日期、轮次编号或 done/已完成（%s）" % (
            CANDIDATE, head, len(ev), len(body), ev[0].strip()[:60])
    if len(ev) >= 2 and len(ev) / len(body) >= 0.4:
        return "status-report", "%s：%d/%d 行带日期、轮次编号或 done/已完成（%s）" % (CANDIDATE, len(ev), len(body), ev[0].strip()[:60])
    if chain and OUTDATED_RE.search(chain[-1]):
        return "outdated", "%s：标题自称已过时“%s”" % (CANDIDATE, chain[-1])
    old = [l for l in body if OUTDATED_RE.search(l)]
    if len(old) >= 2 and len(old) * 2 >= len(body):
        return "outdated", "%s：%d/%d 行写明已废弃/不再使用/superseded（%s）" % (CANDIDATE, len(old), len(body), old[0].strip()[:60])
    for l in body:
        m = DATE_RE.search(l)
        if m and ASOF_RE.search(l):
            t = _date_of(m)
            if t is not None and now_ts - t > STALE_DAYS * 86400:
                return "outdated", "%s：“%s”带 %s，距今超过 %d 天" % (CANDIDATE, ASOF_RE.search(l).group(0), m.group(0), STALE_DAYS)
    return None


# -- contract candidates: heading -> code paths (R7-AGT-003) -------------------------------------
# Heuristic, never a decision: dests[].paths gets globs, dests[].triggers[0] says "候选，待人改" and why.
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "__pycache__", ".venv", "venv", ".mypy_cache",
             ".pytest_cache", "target", ".next", "docs/contracts"}
STOP = {"the", "and", "for", "with", "rules", "rule", "notes", "note", "guide", "overview", "usage", "general", "about",
        "how", "use", "when", "what", "this", "that", "from", "into", "your", "our", "all", "any", "new", "old",
        "file", "files", "code", "work", "working", "project", "common", "other", "misc", "section", "contract",
        "contracts", "agents", "agent", "main", "test", "tests", "testing", "build", "docs", "doc"}
MAX_PATHS = 6
MAX_FILES = 20000
TICK_RE = re.compile(r"`([^`\n]{2,120})`")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")
ROUTE_RE = re.compile(r"^/[A-Za-z0-9_{}:.\-/]*[A-Za-z][A-Za-z0-9_{}:.\-/]*$")


def repo_files(repo):
    """Tracked files of REPO (git ls-files), else a capped walk; repository-relative, '/'-separated, skipping
    build / vendor folders."""
    try:
        p = subprocess.run(["git", "-C", repo, "ls-files", "-z"], capture_output=True, timeout=30)
        names = [n for n in p.stdout.decode("utf-8", "replace").split("\0") if n] if p.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        names = []
    if not names:
        for root, dirs, files in os.walk(repo):
            rel = os.path.relpath(root, repo).replace(os.sep, "/")
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and (rel == "." or "%s/%s" % (rel, d) not in SKIP_DIRS)]
            for f in files:
                names.append(f if rel == "." else "%s/%s" % (rel, f))
            if len(names) > MAX_FILES:
                break
    return sorted(n for n in names if not any(n == d or n.startswith(d + "/") or ("/" + d + "/") in "/" + n
                                              for d in SKIP_DIRS))[:MAX_FILES]


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _words(heading):
    return [w for w in re.split(r"[^A-Za-z0-9]+", heading.lower()) if len(w) >= 3 and w not in STOP]


def contract_candidates(files, heading, texts):
    """(paths, triggers, why) for one contract: GLOBS of repository code it probably governs, and free-text
    triggers. Evidence, strongest first: (1) a path the text names in backticks that exists (`src/api/`,
    `swarm/x.py`); (2) a directory whose name is a word of the heading; (3) a file whose stem is a word of the
    heading, or two adjacent words joined (`agents plan` -> agents_plan.py). Tests and docs match last.
    Triggers: backticked env vars and routes from the text, plus the heading as the feature name."""
    fileset, dirs = set(files), {}
    for f in files:
        parts = f.split("/")
        for i in range(1, len(parts)):
            dirs.setdefault("/".join(parts[:i]), parts[i - 1])
    found, why = [], []

    def add(glob, reason):
        if glob not in found:
            found.append(glob)
            why.append("%s: %s" % (glob, reason))

    ticks = []
    for t in texts:
        ticks += TICK_RE.findall(t)
    for tk in ticks:
        tk = tk.strip()
        if " " in tk or tk.startswith(("-", "$", "http")) or "://" in tk:
            continue
        c = tk[2:] if tk.startswith("./") else tk
        if not c or c.startswith("/") or ".." in c:
            continue
        if c in fileset:
            add(c, "named in the text")
        elif c.rstrip("/") in dirs:
            add(c.rstrip("/") + "/**", "directory named in the text")
        elif any(ch in c for ch in "*?") and any(fnmatch.fnmatch(f, c) for f in files):
            add(c, "glob named in the text")
    ws = _words(heading)
    raw = [w for w in re.split(r"[^A-Za-z0-9]+", heading.lower()) if len(w) >= 3]   # stop words still join: "agents plan"
    names = set(ws) | {a + b for a, b in zip(raw, raw[1:])}
    for d in sorted(dirs, key=lambda d: (d.count("/"), d)):
        if _norm(dirs[d]) in names or (len(dirs[d]) > 3 and _norm(dirs[d]).rstrip("s") in names):
            if not any(d.startswith(g[:-3] + "/") for g in found if g.endswith("/**")):
                add(d + "/**", "directory name matches the heading")
    by_stem = {}
    for f in files:
        by_stem.setdefault(_norm(os.path.splitext(os.path.basename(f))[0]), []).append(f)
    for n in sorted(names):
        for f in sorted(by_stem.get(n, []), key=lambda f: (f.startswith(("tests/", "test/", "docs/")) or "/tests/" in f, f)):
            if not any(f.startswith(g[:-3] + "/") for g in found if g.endswith("/**")):
                add(f, "file name matches the heading")
    trig = [heading] if heading else []
    for tk in ticks:
        tk = tk.strip()
        if (ENV_RE.match(tk) or ROUTE_RE.match(tk)) and tk not in trig and tk not in fileset:
            trig.append(tk)
    return found[:MAX_PATHS], trig[:8], why[:MAX_PATHS]


def _drop_empty_status_heads(segs):
    """A heading-only segment of a status-like heading whose sub-segments were all marked delete is deleted with them
    (else a dangling "Status" heading stays in the constitution)."""
    for i, g in enumerate(segs):
        if g["kind"] != "heading" or g["layer"] == "delete" or not STATUS_HEAD_RE.search(g.get("heading") or ""):
            continue
        sub = []
        for h in segs[i + 1:]:
            if h["_level"] <= g["_level"]:
                break
            sub.append(h)
        if sub and all(h["layer"] == "delete" for h in sub):
            g.update(layer="delete", kind="status-report", evidence="推断 (heading of a deleted status block)",
                     reason="%s：状态类标题“%s”下的内容都是删除候选" % (CANDIDATE, g["heading"]))
            g.pop("dest", None)


def plan(repo, source="AGENTS.md", now=None, generated_by="pai agents plan"):
    """A `pai-agents-split/1` plan for REPO/SOURCE, split at every heading. Each segment runs from its heading
    to the line before the next heading; lines before the first heading are their own segment. Every layer is
    a default from the heading level, with reason "按标题，待人改"; a top-level segment that holds a local
    machine path defaults to delete/environment instead. The result passes `check` (0 errors)."""
    path = os.path.join(repo, source)
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    src = lines_of(text) if text else []
    now = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    hs = headings(src)
    starts = [h[0] for h in hs]
    if not starts or starts[0] != 1:
        starts = [1] + starts
    info = {h[0]: h for h in hs}
    segs, dests = [], [{"file": source, "layer": "constitution", "title": "Constitution", "new": False}]
    contracts, ctexts = {}, {}
    current = None   # the heading in force (for a preamble: none)
    stack = []       # [(level, text)] headings in force, for classify_stale
    try:
        now_ts = calendar.timegm(time.strptime(now, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:      # a caller's own time string: the age rule then uses the clock
        now_ts = time.time()
    for i, a in enumerate(starts):
        if not src:
            break
        b = (starts[i + 1] - 1) if i + 1 < len(starts) else len(src)
        h = info.get(a)
        if h:
            current = h
            while stack and stack[-1][0] >= h[1]:
                stack.pop()
            stack.append((h[1], h[2]))
        level = h[1] if h else 1
        layer = default_layer(level)
        body = [l for l in src[a:b] if l.strip()] if h else [l for l in src[a - 1:b] if l.strip()]
        kind = "rule" if body else ("heading" if h else "blank")
        g = {"id": "S%03d" % (len(segs) + 1), "lines": [a, b], "heading": current[2] if current else None,
             "sha256": sha(seg_text(src, a, b)), "layer": layer, "kind": kind, "transform": "verbatim",
             "reason": "%s (%s → %s)" % (BY_HEADING, ("H%d" % level) if level <= 6 else "block label", layer),
             "evidence": "推断 (heading level only)"}
        lp = LOCAL_PATH_RE.search(seg_text(src, a, b)) if layer == "constitution" else None
        stale = classify_stale([t for _, t in stack], body, now_ts)
        if stale:   # R7-AGT-002: a status report or outdated text is a delete candidate, whatever its level
            g.update(layer="delete", kind=stale[0], reason=stale[1], evidence="推断 (dates / round ids / done markers, headings)")
        elif lp:   # a local path may never reach the constitution (check rule 6): default to delete, a person decides
            g.update(layer="delete", kind="environment",
                     reason="%s: holds a local machine path (%s); not constitution text" % (BY_HEADING, lp.group(0)))
        elif layer == "constitution":
            g["dest"] = {"file": source, "order": len(segs) + 1}
        else:
            f = "docs/contracts/%s.md" % slug(current[2])
            g["dest"] = {"file": f, "order": len(segs) + 1}
            if f not in contracts:
                contracts[f] = {"file": f, "layer": "contract", "title": current[2], "paths": [],
                                "referenced_from": "%s:## Contracts" % source, "new": True}
                dests.append(contracts[f])
            ctexts.setdefault(f, []).append(seg_text(src, a, b))
        g["_level"] = level
        segs.append(g)
    _drop_empty_status_heads(segs)
    if contracts:   # R7-AGT-003: path and trigger candidates for each contract, from the repository's own names
        files = [f for f in repo_files(repo) if f != source]
        for f, d in contracts.items():
            if not any(g.get("dest", {}).get("file") == f for g in segs):
                continue   # every segment of it became a delete candidate
            paths, trig, why = contract_candidates(files, d["title"], ctexts.get(f, []))
            d["paths"] = paths
            d["triggers"] = ["%s：%s" % (CANDIDATE, "路径按标题和正文里的名字匹配（%s）" % "；".join(why) if why
                                         else "没有找到匹配的目录或文件，paths 留空")] + trig

    for g in segs:
        g.pop("_level", None)
    if not src:
        segs = []
    return {"format": FORMAT, "version": VERSION, "generated_by": generated_by, "created": now,
            "source": {"path": source, "sha256": sha(text.replace("\r\n", "\n")), "lines": len(src),
                       "bytes": len(text.encode("utf-8"))},
            "entry": detect(repo), "budget": {"constitution_max_lines": 250, "codex_max_bytes": CODEX_MAX},
            "segments": segs, "dests": dests, "decisions": [], "outputs": {"patch": None, "line_map": None}}


def skeleton_plan(repo, source="AGENTS.md", now="1970-01-01T00:00:00Z"):
    """Day-0 name kept for callers (R7P-DES-009): now the heading-based plan (R7-AGT-001)."""
    return plan(repo, source, now=now, generated_by="pai agents plan")


def whole_file_plan(repo, source="AGENTS.md", now="1970-01-01T00:00:00Z"):
    """The day-0 stub: the whole file as one constitution segment (passes `check`)."""
    p = plan(repo, source, now=now)
    n = p["source"]["lines"]
    with open(os.path.join(repo, source), encoding="utf-8", errors="replace") as f:
        src = lines_of(f.read())
    p["segments"] = [{"id": "S001", "lines": [1, n], "layer": "constitution", "kind": "rule",
                      "dest": {"file": source, "order": 1}, "transform": "verbatim",
                      "sha256": sha(seg_text(src, 1, n)), "reason": "not classified yet (stub)"}]
    p["dests"] = p["dests"][:1]
    return p


# -- line map, sizes, rendered check, routing, refs (R7-AGT-004) ------------------------------------
def line_map(plan, ranges, per_line=False):
    """The `pai-agents-line-map/1` document (N12): one range row per segment, copy, insert or generated link in
    output order; with PER_LINE also `lines`: [source line, dest file, dest line] for every verbatim line.
    Derived by render, never part of a plan."""
    doc = {"format": "pai-agents-line-map", "version": 1,
           "source": {"path": (plan.get("source") or {}).get("path"), "sha256": (plan.get("source") or {}).get("sha256")},
           "ranges": ranges}
    if per_line:
        rows = []
        for r in ranges:
            if r.get("transform") == "verbatim" and r.get("src") and r.get("dest_lines"):
                a, b = r["src"]
                d = r["dest_lines"][0]
                rows += [[a + i, r["dest"], d + i] for i in range(b - a + 1)]
        doc["lines"] = sorted(rows)
    return doc


def sizes(plan, source_text, files=None):
    """N11: the constitution twice: `source_lines` (lines that come from the source) and the rendered file's
    `rendered_lines` / `rendered_bytes` (headers, links and tables included)."""
    src = lines_of(source_text)
    const = next((d["file"] for d in plan.get("dests") or [] if d.get("layer") == "constitution"), None)
    if files is None:
        files, _ = render(plan, source_text)
    kept = sum(g["lines"][1] - g["lines"][0] + 1 for g in plan.get("segments") or []
               if g.get("layer") == "constitution" and g.get("transform", "verbatim") == "verbatim" and g["lines"][1] <= len(src))
    text = files.get(const, "")
    return {"file": const, "source_lines": kept, "rendered_lines": len(text.splitlines()),
            "rendered_bytes": len(text.encode("utf-8"))}


def _nonempty(lines):
    return [l.rstrip() for l in lines if l.strip()]


def _allowlist(plan):
    a = plan.get("rendered_allowlist") or {}
    return {k: [x.rstrip() for x in a.get(k) or []] for k in ("old", "new", "merged")}


def check_rendered(plan, source_text, out_dir):
    """[(level, message)]: N7, after FLH scripts/ci/agents_split_check.py @ integ/v1.2.0 fabe146 (standard
    library, one owner). The non-empty lines (trailing whitespace removed) of the plan's destination files found
    under OUT_DIR must equal, as a multiset, the source's non-empty lines, except for what the plan itself
    changes: lines of delete / edited / summarized / link-only segments may be missing; edited text, copies,
    inserts and generated links may appear; plus `rendered_allowlist` (old: one occurrence may be missing;
    new: may occur any number of times, must not occur in the source; merged: an exact duplicate kept fewer
    times, at least once). Errors name the file and line where the text was found."""
    out = []
    E = lambda m: out.append(("ERROR", m))  # noqa: E731
    src = lines_of(source_text)
    files, ranges = render(plan, source_text)
    old = collections.Counter(_nonempty(src))
    removed, added = collections.Counter(), collections.Counter()
    for g in plan.get("segments") or []:
        if g.get("layer") == "delete" or g.get("transform") in ("edited", "summarized", "link-only"):
            removed.update(_nonempty(src[g["lines"][0] - 1:g["lines"][1]]))
    for r in ranges:
        if r.get("transform") != "verbatim" and r.get("dest_lines"):
            a, b = r["dest_lines"]
            added.update(_nonempty(files[r["dest"]].split("\n")[a - 1:b]))
    expected = old - removed + added
    got, where = collections.Counter(), collections.defaultdict(list)
    dests = sorted(set(list(files)))
    for f in dests:
        rel = os.path.join("l2", f[4:] + ".md") if f.startswith("@L2:") else f
        p = os.path.join(out_dir, rel)
        if not os.path.isfile(p):
            E("destination %s is not under %s (rendered with another plan, or not rendered yet)" % (rel, out_dir))
            continue
        with open(p, encoding="utf-8") as fh:
            for n, line in enumerate(fh.read().replace("\r\n", "\n").split("\n"), 1):
                if line.strip():
                    got[line.rstrip()] += 1
                    where[line.rstrip()].append("%s:%d" % (rel, n))
    al = _allowlist(plan)
    olds = collections.Counter(al["old"])
    for t, k in olds.items():
        if old[t] < k:
            E("rendered_allowlist.old: %r does not occur in the source" % t)
    for t in al["new"]:
        if old[t]:
            E("rendered_allowlist.new: %r occurs in the source, so it could hide a moved rule line" % t)
    for t in al["merged"]:
        if old[t] < 2:
            E("rendered_allowlist.merged: %r is not an exact duplicate in the source" % t)
    for t in sorted(set(expected) | set(got)):
        if t in al["new"]:
            continue
        want, have = max(expected[t] - olds[t], 0), got[t]
        ok = (1 <= have <= old[t]) if t in al["merged"] else have == want
        if not ok:
            at = " at " + ", ".join(where[t][:4]) if where.get(t) else ""
            E("%s (expected %d, found %d)%s: %s" % ("missing" if have < want else "extra", want, have, at, t[:100]))
    return out


# -- N15: routing -------------------------------------------------------------------------------
def glob_re(g):
    """Repository glob -> regex: `**` crosses '/', `*` and `?` do not; a trailing '/' means everything below it."""
    if g.endswith("/"):
        g += "**"
    i, out = 0, ""
    while i < len(g):
        if g.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif g.startswith("**", i):
            out += ".*"
            i += 2
        elif g[i] == "*":
            out += "[^/]*"
            i += 1
        elif g[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(g[i])
            i += 1
    return re.compile("^" + out + "$")


def routing(plan, paths):
    """([(level, message)], summary): N15. For each changed path, the contracts whose `paths` globs match it.
    WARN: a path that no contract governs; a contract that governs none of the paths (or has no paths at all)."""
    contracts = [d for d in plan.get("dests") or [] if d.get("layer") == "contract"]
    pats = {d["file"]: [glob_re(g) for g in d.get("paths") or []] for d in contracts}
    hits = {d["file"]: [] for d in contracts}
    orphans = []
    for p in paths:
        p = p.strip()
        p = p[2:] if p.startswith("./") else p
        mine = [f for f, rs in pats.items() if any(r.match(p) for r in rs)]
        for f in mine:
            hits[f].append(p)
        if not mine:
            orphans.append(p)
    out = [("WARN", "path %s belongs to no contract" % p) for p in orphans]
    for d in contracts:
        if not d.get("paths"):
            out.append(("WARN", "contract %s has no paths: it governs no file (an agent is told about it only by the link)" % d["file"]))
        elif not hits[d["file"]]:
            out.append(("WARN", "contract %s governs none of the %d path(s) (paths: %s)" % (d["file"], len(paths), ", ".join(d["paths"]))))
    n = len(paths)
    return out, {"paths": n, "routed": n - len(orphans), "contracts": len(contracts),
                 "contracts_hit": sum(1 for d in contracts if hits[d["file"]])}


def read_paths(arg):
    """PATHS: a text file with one repository path per line (`#` comments), `-` for stdin, or a comma list."""
    if arg == "-":
        text = sys.stdin.read()
    elif os.path.isfile(arg):
        with open(arg, encoding="utf-8") as f:
            text = f.read()
    else:
        text = arg.replace(",", "\n")
    return [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]


# -- N13: references that the split would break --------------------------------------------------
HISTORY_DIRS = ("docs/plans/", "docs/validation/", "docs/history/", "docs/archive/", "docs/releases/", "CHANGELOG", "HISTORY")
TEXT_EXT = (".md", ".markdown", ".txt", ".rst", ".py", ".toml", ".yml", ".yaml", ".json", ".sh", ".cfg")


def gh_slug(text):
    s = re.sub(r"[^\w\- ]", "", text.strip().lower(), flags=re.U)
    return re.sub(r" ", "-", s)


def refs(plan, repo, source_text, history=False, skip=()):
    """[(file, line, kind, text, note)]: places in REPO that point into the source file and that the split
    changes. Report only, nothing is rewritten. Kinds: anchor (`AGENTS.md#slug` or `(#slug)` in the source itself
    of a heading that moves or is deleted), name (the heading's text next to the source file's name),
    line (`AGENTS.md:123`, line numbers shift in every split). Historical folders (HISTORY_DIRS) and SKIP are not
    read unless HISTORY."""
    src = lines_of(source_text)
    spath = (plan.get("source") or {}).get("path", "AGENTS.md")
    sname = re.escape(os.path.basename(spath))
    gone = {}   # heading text -> (segment id, where it goes)
    for g in plan.get("segments") or []:
        first = src[g["lines"][0] - 1] if g["lines"][0] <= len(src) else ""
        m = ATX_RE.match(first)
        if not m:
            continue
        dest = (g.get("dest") or {}).get("file")
        if g.get("layer") == "delete":
            gone[m.group(2).strip()] = (g["id"], "deleted")
        elif dest and dest != spath:
            gone[m.group(2).strip()] = (g["id"], "moved to " + dest)
    slugs = {gh_slug(t): (t, v) for t, v in gone.items()}
    skip_dirs = tuple(skip) + (() if history else HISTORY_DIRS)
    anchor_re = re.compile(r"%s#([\w\-]+)|\]\(#([\w\-]+)\)" % sname)
    line_re = re.compile(r"%s:(\d+)(?:-(\d+))?" % sname)
    out = []
    for f in repo_files(repo):
        if not f.endswith(TEXT_EXT) or any(f.startswith(d) or f == d.rstrip("/") for d in skip_dirs):
            continue
        p = os.path.join(repo, f)
        try:
            if os.path.getsize(p) > 1_000_000:
                continue
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        in_source = f == spath
        for n, line in enumerate(text.split("\n"), 1):
            for m in anchor_re.finditer(line):
                slug_ = m.group(1) or m.group(2)
                if slug_ in slugs and (m.group(1) or in_source):
                    t, (sid, where) = slugs[slug_]
                    out.append((f, n, "anchor", m.group(0), "heading “%s” (%s) is %s" % (t, sid, where)))
            if re.search(sname, line):
                for t, (sid, where) in gone.items():
                    if len(t) >= 4 and t in line and not ATX_RE.match(line):
                        out.append((f, n, "name", t, "heading “%s” (%s) is %s" % (t, sid, where)))
            for m in line_re.finditer(line):
                if not in_source:
                    out.append((f, n, "line", m.group(0), "line numbers of %s change in any split" % spath))
    return out


# -- command line ---------------------------------------------------------------------------------
USAGE = """usage:
  pai agents plan [REPO] [--source AGENTS.md] [--out PLAN.json]     make a plan (prints it without --out)
  pai agents plan --check PLAN.json [SOURCE] [--schema] [--rendered DIR] [--routing PATHS]
                                                                      coverage, sha256, destinations, budget, lint;
                                                                      --rendered: every source line is in the rendered files (N7);
                                                                      --routing: a text file of changed paths ("-" = stdin) (N15)
  pai agents plan --render PLAN.json SOURCE OUT [--per-line]          destination drafts + LINE-MAP.json under OUT
  pai agents plan --view PLAN.json [OUT.md|DIR] [--source-file F]    the Markdown page for Obsidian (to the file, or DIR/AGENTS-SPLIT.view.md; else stdout)
  pai agents plan --detect [REPO]                                     entry files: form, lines, who reads what
  pai agents plan --refs PLAN.json [REPO] [--history] [--skip DIR]    report only: links and names the split would break (N13)
Before integration run it as: python3 -B swarm/agents_plan.py ... (the day-0 verbs detect/check/render/view
without dashes still work)."""


def _load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f) if p.endswith(".json") else f.read()


def _opt(args, name):
    """(args without NAME VALUE, VALUE or None)."""
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[:i] + args[i + 2:], args[i + 1]
    return args, None


def _main_refs(a):
    a, skip1 = _opt(a, "--skip")
    skips = [skip1] if skip1 else []
    while "--skip" in a:
        a, v = _opt(a, "--skip")
        skips.append(v)
    history = "--history" in a
    a = [x for x in a if x != "--history"]
    if not a:
        print(USAGE, file=sys.stderr)
        return 2
    pl = _load(a[0])
    repo = a[1] if len(a) > 1 else "."
    with open(os.path.join(repo, pl["source"]["path"]), encoding="utf-8") as f:
        src = f.read()
    rows = refs(pl, repo, src, history, skips)
    for f, n, kind, text, note in rows:
        print("%s:%d: %s %s: %s" % (f, n, kind, text, note))
    print("%d reference(s) the split would change%s (report only, nothing rewritten)"
          % (len(rows), "" if history else "; history folders skipped: " + ", ".join(HISTORY_DIRS)))
    return 0


def main(argv=None):
    a = list(argv if argv is not None else sys.argv[1:])
    if a and a[0] == "plan":            # `pai agents plan ...` passed whole
        a = a[1:]
    if a and a[0] in ("detect", "check", "render", "view"):
        a[0] = "--" + a[0]
    if a and a[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    if a and a[0] == "--refs":
        return _main_refs(a[1:])
    if a and a[0] == "--detect":
        print(json.dumps(detect(a[1] if len(a) > 1 else "."), indent=1, ensure_ascii=False))
        return 0
    if a and a[0] == "--view":
        if len(a) < 2:
            print(USAGE, file=sys.stderr)
            return 2
        a, srcp = _opt(a, "--source-file")
        pl = _load(a[1])
        try:
            st = _load(srcp or pl["source"]["path"])
        except OSError:
            st = None   # the plan's source path is relative to the repository: no sizes without it
        if len(a) > 2:
            try:
                print("wrote %s" % write_view(pl, a[2], st))
            except (OSError, ValueError) as e:
                print("pai agents plan --view: %s" % e, file=sys.stderr)
                return 1
        else:
            sys.stdout.write(view(pl, st))
        return 0
    if a and a[0] == "--check":
        if len(a) < 2:
            print(USAGE, file=sys.stderr)
            return 2
        pl = _load(a[1])
        rest, rendered = _opt(a[2:], "--rendered")
        rest, route = _opt(rest, "--routing")
        rest = [x for x in rest if not x.startswith("--")]
        src = _load(rest[0]) if rest else _load(pl["source"]["path"])
        probs = check(pl, src)
        if rendered:
            probs += check_rendered(pl, src, rendered)
        summary = ""
        if route:
            rp, rs = routing(pl, read_paths(route))
            probs += rp
            summary = "; routing: %(routed)d/%(paths)d path(s) under a contract, %(contracts_hit)d/%(contracts)d contract(s) hit" % rs
        if "--schema" in a:
            try:
                probs = [("ERROR", "schema: " + m) for m in schema_problems(pl)] + probs
            except OSError:
                probs = [("WARN", "schema: %s not found, not validated" % SCHEMA_PATH)] + probs
        for lv, m in probs:
            print("%-5s %s" % (lv, m))
        try:
            sz = sizes(pl, src)
            print("INFO  constitution %s: %d line(s) from the source, %d line(s) / %d bytes rendered"
                  % (sz["file"], sz["source_lines"], sz["rendered_lines"], sz["rendered_bytes"]))
        except (KeyError, TypeError, ValueError):
            pass
        print("%d error(s), %d warning(s)%s" % (sum(1 for p in probs if p[0] == "ERROR"), sum(1 for p in probs if p[0] == "WARN"), summary))
        return 1 if any(p[0] == "ERROR" for p in probs) else 0
    if a and a[0] == "--render":
        if len(a) < 4:
            print(USAGE, file=sys.stderr)
            return 2
        a, per_line = (a, "--per-line" in a)
        a = [x for x in a if x != "--per-line"]
        pl, src, out = _load(a[1]), _load(a[2]), a[3]
        files, lmap = render(pl, src)
        for f, t in files.items():
            # an L2 destination (`@L2:<lane>`) is input for the lane definition, not a repository file
            p = os.path.join(out, "l2", f[4:] + ".md") if f.startswith("@L2:") else os.path.join(out, f)
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(t)
        with open(os.path.join(out, "LINE-MAP.json"), "w", encoding="utf-8") as fh:
            json.dump(line_map(pl, lmap, per_line), fh, indent=1)
        sz = sizes(pl, src, files)
        print("wrote %d file(s) and LINE-MAP.json%s under %s; constitution %s: %d line(s) from the source, %d line(s) / %d bytes rendered"
              % (len(files), " (per line)" if per_line else "", out, sz["file"], sz["source_lines"], sz["rendered_lines"], sz["rendered_bytes"]))
        return 0
    # make a plan
    repo, source, out = ".", "AGENTS.md", None
    i = 0
    while i < len(a):
        if a[i] == "--source" and i + 1 < len(a):
            source, i = a[i + 1], i + 2
        elif a[i] == "--out" and i + 1 < len(a):
            out, i = a[i + 1], i + 2
        elif a[i].startswith("-"):
            print(USAGE, file=sys.stderr)
            return 2
        else:
            repo, i = a[i], i + 1
    if not os.path.isfile(os.path.join(repo, source)):
        print("pai agents plan: no %s in %s (entry files: see --detect)" % (source, repo), file=sys.stderr)
        return 1
    pl = plan(repo, source)
    text = json.dumps(pl, indent=1, ensure_ascii=False) + "\n"
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        n = {}
        for g in pl["segments"]:
            n[g["layer"]] = n.get(g["layer"], 0) + 1
        print("wrote %s: %d segment(s) (%s), %d destination(s); every layer is a default by heading level: review it"
              % (out, len(pl["segments"]), ", ".join("%s %d" % kv for kv in sorted(n.items())), len(pl["dests"])))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

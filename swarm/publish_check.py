#!/usr/bin/env python3
"""Publication check: refuse AI attribution in what is about to become public history.

    publish_check.py --repo PATH --range BASE..HEAD [--range ...] [--commit SHA ...]
                     [--pr-title TEXT ...] [--pr-body-file FILE ...]
                     [--squash-message-file FILE|-] [--allow-ai-attribution] [--json]
    publish_check.py --repo PATH --range BASE..HEAD --release-notes FILE [--release-notes FILE ...]
                     [--fix] [--json]

It reads the commits themselves (`git cat-file commit`, so no log format, mailmap, notes or
replace ref stands between you and the bytes that would be pushed), the exact PR body
file, the PR title and, when given, the squash message. It writes nothing and never talks
to a remote.

Rejected by default, case-insensitively:
  * `Co-authored-by:` trailers that name Claude or Anthropic (an anthropic.com address, a
    Claude bot address, or a name such as "Claude", "Claude Code", "Claude Opus 5.5");
  * commits whose author or committer is such an identity;
  * Claude session links (claude.ai/code/session_..., chat and share links) and
    `Claude-Session:` trailers;
  * the "Generated with Claude Code" footer line.
Also rejected, in the lines a commit adds (the experiment-leftover check; `--no-leftovers` turns it off, and a
line that carries the words `publish-check: allow` is left alone):
  * a marker of unfinished work, in capitals only (not as part of a longer name): the word experiment, the phrases
    "do not commit" and "do not merge", and nocommit;
  * a new file whose name starts with `zz` or holds `Orig`, or ends in `.orig`, `.rej` or `.bak`: the copy
    a mutation experiment makes of a test;
  * only with `--tmp-paths`: a hard-coded absolute path under `/tmp/` in a Python, shell or JavaScript/TypeScript
    file (a test that names the shared temporary folder collides with other runs). A path built from a folder,
    `${TMPDIR}/tmp/x` or `$(mktemp -d)/tmp/x`, is not one. It is off by default: over the
    116 commits of this repository it listed 9 lines, all of them paths used as data, none a collision.
The commit's diff is read with `git diff-tree` (merge commits have no diff here and are not checked). A finding
names the commit, the file, the line and the rule.

Left alone: human co-authors (including people called Claude) and ordinary sentences
about having used AI.

Findings name the commit or field, the line and the rule. Session links are never
printed. `--allow-ai-attribution` is the only opt-in: it applies to this invocation, the
findings are still listed, and no environment variable, setting or manifest field can
stand in for it.

Exit: 0 nothing found (or allowed by the opt-in); 1 rejected; 2 usage;
3 could not inspect (bad range, unreadable file, nothing to check): treat as rejected.

--release-notes is a different check, run on its own (no attribution check is made): the
commit numbers written in FILE, which a rebase leaves behind. A commit number is a word of
7 to 40 hex digits that this repository knows as a commit. It is stale when it is not in
the history of HEAD (the right end of the one --range given). For a stale number the new
one is offered only when exactly one commit in BASE..HEAD has the same subject. --fix
writes those replacements into FILE and changes nothing else; without it FILE is only
read. A word with letters a-f that no commit here starts with is listed as a possible typo
and is not counted as stale: an old commit that this clone does not hold looks like that
too, so run it in the clone where the rebase was done. Words of digits only that are not
commits (dates, ticket numbers) are ignored. A subject match does not show that the two
commits have the same content.

Exit with --release-notes: 0 no stale number is left; 1 stale numbers remain; 2 usage;
3 could not inspect (bad range, unreadable file, shallow repository).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SESSION_LINK = re.compile(
    r"(?:https?://)?(?:www\.)?claude\.ai/(?:code/)?(?:session[_/-]|chat/|share/)[\w-]+[^\s)>\]]*", re.I)
# A bare session id, e.g. a link that was wrapped across two lines.
SESSION_ID = re.compile(r"\bsession_01[A-Za-z0-9]{16,}\b")
SESSION_KEY = re.compile(r"^\s*(?:x-)?claude[-_ ]?session[\w-]*\s*:", re.I)
COAUTHOR = re.compile(r"^[\s>*-]*co-authored-by\s*:\s*(.*?)\s*$", re.I)
FOOTER = re.compile(r"^\W*generated\s+(?:with|by|using)\s+\[?claude[ -]?code\]?"
                    r"(?:\s*\(\s*https?://[^)\s]*\s*\)|\s+https?://\S+)?\W*$", re.I)
IDENT = re.compile(r"^(.*?)\s*<([^<>]*)>\s*$")
# "Claude" alone, or followed by a product or model word, a version, "[bot]" or "(...)";
# anything starting with "Anthropic". Not "Claude Dupont", "Claude Monet", "Claudette".
AI_NAME = re.compile(
    r"^(?:anthropic\b.*|claude(?:[\s_-]*(?:(?:code|opus|sonnet|haiku|fable|instant|ai|bot|agent)\b|\d|\[bot\]|\().*)?)$",
    re.I)
AI_EMAIL = re.compile(
    r"^(?:.*@(?:[\w-]+\.)*anthropic\.com|(?:\d+\+)?claude(?:-code)?(?:\[bot\])?@users\.noreply\.github\.com)$", re.I)
REDACTED = "<Claude session link redacted>"
# Experiment leftovers: what an `edit, run, put back` experiment forgets in a commit.
# Capitals only: "Do not commit." is ordinary prose (an agent's instructions, a usage message).
MARKER = re.compile(r"(?<![0-9A-Za-z_])(?:EXPERIMENT|NOCOMMIT|DONOTCOMMIT|DO[ _-]NOT[ _-](?:COMMIT|MERGE))(?![0-9A-Za-z_])")  # publish-check: allow
TEMP_NAME = re.compile(r"^zz|Orig|\.(?:orig|rej|bak)$")
TMP_PATH = re.compile(r"""(?<![\w.~$/})-])/tmp/[\w.@%+=-]""")  # not after "}" or ")": ${TMPDIR}/tmp/x, $(mktemp -d)/tmp/x
CODE_FILE = re.compile(r"\.(?:py|sh|bash|js|jsx|ts|tsx|mjs|cjs)$")
ALLOW_LINE = "publish-check: allow"
LEFTOVER_RULES = ("experiment-marker", "experiment-file", "tmp-path")  # --allow-ai-attribution does not waive these
# A word that could be a commit number. ASCII letters, digits and "_" make up a word, so a
# number written straight against Chinese text or punctuation is still found.
HEXWORD = re.compile(r"(?<![0-9A-Za-z_])[0-9a-fA-F]{7,40}(?![0-9A-Za-z_])")


def redact(text):
    return SESSION_ID.sub(REDACTED, SESSION_LINK.sub(REDACTED, text))


def ai_identity(value):
    """True when `Name <email>` (or a bare name) is Claude or Anthropic, not a person."""
    m = IDENT.match(value.strip())
    name, email = (m.group(1), m.group(2)) if m else (value, "")
    name = re.sub(r"\s+", " ", name.strip().strip("\"'"))
    return bool(AI_EMAIL.match(email.strip()) or AI_NAME.match(name))


def check_text(field, text):
    """Findings for one piece of publication text."""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        m = COAUTHOR.match(line)
        if m and ai_identity(m.group(1)):
            found.append({"field": field, "line": n, "rule": "ai-co-author",
                          "detail": "Co-authored-by trailer names Claude/Anthropic: %s" % redact(m.group(1))[:120]})
        if SESSION_KEY.match(line):
            found.append({"field": field, "line": n, "rule": "claude-session", "detail": "Claude-Session trailer"})
        elif SESSION_LINK.search(line) or SESSION_ID.search(line):
            found.append({"field": field, "line": n, "rule": "claude-session", "detail": "Claude session link"})
        if FOOTER.match(line):
            found.append({"field": field, "line": n, "rule": "ai-footer", "detail": "\"Generated with Claude Code\" footer"})
    return found


class CannotInspect(Exception):
    pass


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    p = subprocess.run([os.environ.get("PAI_SWARM_GIT") or "git", "--no-replace-objects", "-C", repo] + list(args),
                       capture_output=True, env=env, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise CannotInspect("git %s failed: %s" % (" ".join(args[:2]), p.stderr.decode("utf-8", "replace").strip()[-200:]))
    return p.stdout


def commits_in(repo, ranges=(), commits=()):
    shas = []
    for r in ranges:
        if ".." not in r or r.startswith("-"):
            raise CannotInspect("range %r must look like BASE..HEAD" % r)
        got = _git(repo, "rev-list", "--reverse", r, "--").decode().split()
        if not got:
            raise CannotInspect("range %s contains no commit: nothing would be published from it" % r)
        shas += got
    for c in commits:
        if c.startswith("-"):
            raise CannotInspect("bad commit %r" % c)
        shas.append(_git(repo, "rev-parse", "--verify", c + "^{commit}").decode().strip())
    return list(dict.fromkeys(shas))


def check_commit(repo, sha):
    raw = _git(repo, "cat-file", "commit", sha).decode("utf-8", "replace")
    head, _, message = raw.partition("\n\n")
    field = "commit %s" % sha[:12]
    found = []
    for line in head.splitlines():
        role, _, rest = line.partition(" ")
        if role in ("author", "committer"):
            ident = re.sub(r"\s+\d+\s+[+-]\d{4}$", "", rest)
            if ai_identity(ident):
                found.append({"field": "%s %s" % (field, role), "line": 0, "rule": "ai-identity",
                              "detail": "%s is Claude/Anthropic: %s" % (role, redact(ident)[:120])})
    return found + check_text(field + " message", message)


def added_by_file(diff):
    """[[(line number, text)]]: for each `diff --git` section of a -U0 diff, in order, the lines it adds. Only a line
    after the section's first hunk header counts as content, so an added line that starts with `++ ` is not
    mistaken for a `+++ ` file header."""
    out, hunk, n = [], False, 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            out.append([])
            hunk = False
        elif not out:
            continue
        elif line.startswith("@@"):
            m = re.match(r"@@ -\S+ \+(\d+)", line)
            n, hunk = int(m.group(1)) if m else 0, True
        elif hunk and line.startswith("+"):
            out[-1].append((n, line[1:]))
            n += 1
    return out


def changed_files(repo, sha):
    """[(status letter, path)] of the commit, from `diff-tree --raw -z`: complete for an empty or binary file, and a
    path with a space, a tab or a quote is given as written (the patch text quotes it or ends it with a tab)."""
    raw = _git(repo, "diff-tree", "--raw", "-z", "-r", "--root", "--no-commit-id", "--no-renames", sha)
    parts, out = raw.decode("utf-8", "replace").split("\0"), []
    for i in range(0, len(parts) - 1, 2):
        out.append((parts[i].split()[-1][:1], parts[i + 1]))
    return out


def check_leftovers(repo, sha, tmp_paths=False):
    """Findings in what commit SHA adds: unfinished-work markers, experiment copies, /tmp paths."""
    diff = _git(repo, "diff-tree", "-p", "-r", "--root", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color",
                "--text", "--no-commit-id", "-U0", sha).decode("utf-8", "replace")
    files, sections = changed_files(repo, sha), added_by_file(diff)
    if len(files) != len(sections):
        raise CannotInspect("the files of commit %s do not match its diff (%d against %d)"
                            % (sha[:12], len(files), len(sections)))
    field, found = "commit %s" % sha[:12], []
    for (status, path), lines in zip(files, sections):
        where = "%s %s" % (field, path)
        if status == "A" and TEMP_NAME.search(os.path.basename(path)):
            found.append({"field": where, "line": 0, "rule": "experiment-file",
                          "detail": "a new file that looks like an experiment copy (%s); remove it, or rename it"
                                    % os.path.basename(path)})
        for n, text in lines:
            if ALLOW_LINE in text:
                continue
            m = MARKER.search(text)
            if m:
                found.append({"field": where, "line": n, "rule": "experiment-marker",
                              "detail": "%s: finish or remove it before it is published: %s" % (m.group(0), text.strip()[:100])})
            if tmp_paths and CODE_FILE.search(path) and TMP_PATH.search(text):
                found.append({"field": where, "line": n, "rule": "tmp-path",
                              "detail": "hard-coded /tmp/ path; use tempfile or $TMPDIR: %s" % text.strip()[:100]})
    return found


def check(repo=None, ranges=(), commits=(), pr_title=None, pr_bodies=(), squash_messages=(), leftovers=True, tmp_paths=False):
    """All findings plus the list of fields inspected. Raises CannotInspect."""
    found, inspected = [], []
    if (ranges or commits) and not repo:
        raise CannotInspect("--repo is required to inspect commits")
    for sha in commits_in(repo, ranges, commits) if (ranges or commits) else []:
        inspected.append("commit %s" % sha[:12])
        found += check_commit(repo, sha)
        if leftovers:
            found += check_leftovers(repo, sha, tmp_paths)
    for title in ([pr_title] if isinstance(pr_title, str) else pr_title or []):
        inspected.append("PR title")
        found += check_text("PR title", title)
    for label, paths in (("PR body", pr_bodies), ("squash message", squash_messages)):
        for path in paths:
            try:
                data = sys.stdin.buffer.read() if path == "-" else open(path, "rb").read()
            except OSError as e:
                raise CannotInspect("cannot read %s %s: %s" % (label, path, e.strerror))
            field = "%s (%s)" % (label, "stdin" if path == "-" else path)
            inspected.append(field)
            found += check_text(field, data.decode("utf-8", "replace"))
    if not inspected:
        raise CannotInspect("nothing to inspect: give --range, --commit, --pr-body-file or --squash-message-file")
    return found, inspected


def blocked(found, allowed):
    """True when the findings stop a publication: any finding, unless the AI-attribution opt-in is given, which
    waives the AI findings but never an experiment leftover. Every caller that publishes asks this."""
    return bool(found) and (not allowed or any(f["rule"] in LEFTOVER_RULES for f in found))


def report(found, inspected, allowed, stream=sys.stdout):
    left = [f for f in found if f["rule"] in LEFTOVER_RULES]
    for f in found:
        where = f["field"] + (", line %d" % f["line"] if f["line"] else "")
        waived = allowed and f["rule"] not in LEFTOVER_RULES
        print("%s  %s: %s [%s]" % ("ALLOWED " if waived else "REJECTED", where, f["detail"], f["rule"]), file=stream)
    if left:
        print("publication check: REJECTED, %d finding(s), %d of them experiment leftovers (--allow-ai-attribution does "
              "not waive those). Nothing may be pushed or opened. Remove the leftover or mark a deliberate line with "
              "'publish-check: allow'; --no-leftovers skips this check." % (len(found), len(left)), file=stream)
    elif not found:
        print("publication check: OK, no AI attribution in %d item(s): %s"
              % (len(inspected), ", ".join(inspected[:8]) + (" …" if len(inspected) > 8 else "")), file=stream)
    elif allowed:
        print("publication check: %d AI attribution finding(s) ALLOWED for this run by --allow-ai-attribution"
              % len(found), file=stream)
    else:
        print("publication check: REJECTED, %d finding(s). Nothing may be pushed or opened. Reword the commit "
              "or text (you own the history), or pass --allow-ai-attribution for this run only." % len(found),
              file=stream)


# -- commit numbers in release notes

def objects_with_prefix(repo, word):
    """[(full id, type)] of the objects whose id starts with `word`. Never a ref lookup: a
    branch or tag named like a number does not make the word a commit number."""
    ids = _git(repo, "rev-parse", "--disambiguate=" + word.lower()).decode().split()
    return [(i, _git(repo, "cat-file", "-t", i).decode().strip()) for i in ids]


def _resolve(repo, rev):
    if not rev or rev.startswith("-"):
        raise CannotInspect("bad revision %r" % rev)
    try:
        return _git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}").decode().strip()
    except CannotInspect:
        raise CannotInspect("%r names no commit in %s" % (rev, repo))


def _subjects(repo, *revs):
    out = _git(repo, "log", "--no-show-signature", "--encoding=UTF-8", "--format=%H%x00%s", *revs, "--")
    return dict(l.split("\0", 1) for l in out.decode("utf-8", "replace").split("\n") if l)


def _same_case(word, new):
    letters = [c for c in word if c.isalpha()]
    return new.upper() if letters and all(c.isupper() for c in letters) else new


def check_release_notes(repo, rng, paths):
    """Look at every commit number in `paths`. Writes nothing. Returns {"tip", "current",
    "stale", "unknown", "texts"}; a stale entry has "replacement" (or None and "why") and
    "start", its offset in texts[file]. Raises CannotInspect."""
    base, sep, head = rng.partition("..")
    if not sep or head.startswith(".") or rng.startswith("-"):
        raise CannotInspect("range %r must look like BASE..HEAD" % rng)
    if _git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise CannotInspect("%s is a shallow repository: its history is incomplete, so no number can be judged" % repo)
    base_id, tip = _resolve(repo, base or "HEAD"), _resolve(repo, head or "HEAD")
    history = set(_git(repo, "rev-list", tip, "--").decode().split())
    published = _subjects(repo, "%s..%s" % (base_id, tip))
    if not published:
        raise CannotInspect("range %s contains no commit" % rng)
    by_subject = {}
    for sha, subject in published.items():
        by_subject.setdefault(subject, []).append(sha)
    texts = {}
    for path in paths:
        try:
            with open(path, "rb") as f:  # surrogateescape: --fix must give back every other byte
                texts[path] = f.read().decode("utf-8", "surrogateescape")
        except OSError as e:
            raise CannotInspect("cannot read release notes %s: %s" % (path, e.strerror))
    result = {"tip": tip, "current": 0, "stale": [], "unknown": [], "texts": texts}
    seen = {}
    for path, text in texts.items():
        hidden = [m.span() for rx in (SESSION_LINK, SESSION_ID) for m in rx.finditer(text)]
        for m in HEXWORD.finditer(text):
            if any(a <= m.start() < b for a, b in hidden):
                continue  # part of a session link: never printed, never rewritten
            word = m.group(0)
            if word not in seen:
                seen[word] = _judge(repo, word, history, published, by_subject, rng)
            kind, fields = seen[word]
            entry = dict(file=path, line=text.count("\n", 0, m.start()) + 1, word=word, **fields)
            if kind == "current":
                result["current"] += 1
            elif kind == "stale":
                result["stale"].append(dict(entry, start=m.start()))
            elif kind == "unknown":
                result["unknown"].append(entry)
    return result


def _judge(repo, word, history, published, by_subject, rng):
    """(kind, fields): "current", "stale", "unknown" (possible typo) or "ignored"."""
    objects = objects_with_prefix(repo, word)
    commits = [i for i, kind in objects if kind == "commit"]
    if not commits:
        if word.isdigit():
            return "ignored", {}
        what = "is a %s, not a commit" % objects[0][1] if objects else "no commit here starts with it"
        return "unknown", {"why": what}
    if len(commits) > 1:
        return "stale", {"replacement": None, "subject": None,
                         "why": "%d commits start with it; write more digits" % len(commits)}
    old = commits[0]
    if old in history:
        return "current", {}
    subject = _subjects(repo, "--no-walk", old)[old]
    same = by_subject.get(subject, []) if subject else []
    if len(same) != 1:
        why = ("no commit in %s has this subject" % rng if not same
               else "%d commits in %s have this subject" % (len(same), rng))
        return "stale", {"replacement": None, "subject": redact(subject), "why": why}
    # as many digits as were written; git gives more when those no longer name one object
    new = _git(repo, "rev-parse", "--verify", "--short=%d" % len(word), same[0]).decode().strip()
    return "stale", {"replacement": _same_case(word, new), "subject": redact(subject)}


def fix_release_notes(result):
    """Write the unambiguous replacements into the files and mark those entries "fixed"."""
    written = []
    for path, text in result["texts"].items():
        todo = [f for f in result["stale"] if f["file"] == path and f["replacement"]]
        if not todo:
            continue
        for f in sorted(todo, key=lambda f: f["start"], reverse=True):
            text = text[:f["start"]] + f["replacement"] + text[f["start"] + len(f["word"]):]
        real, tmp = os.path.realpath(path), None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".publish-check-", dir=os.path.dirname(real))
            with os.fdopen(fd, "wb") as out:
                out.write(text.encode("utf-8", "surrogateescape"))
            shutil.copymode(real, tmp)
            os.replace(tmp, real)
        except OSError as e:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            done = "; already rewritten: %s" % ", ".join(written) if written else ""
            raise CannotInspect("cannot write %s: %s%s" % (path, e.strerror, done))
        written.append(path)
        for f in todo:
            f["fixed"] = True


def report_release_notes(result, ok, stream):
    for f in result["stale"]:
        where = "%s:%d  %s" % (f["file"], f["line"], f["word"])
        subject = " (%s)" % f["subject"] if f["subject"] else ""
        if f["replacement"]:
            print("%s  %s%s -> %s" % ("FIXED" if f.get("fixed") else "STALE", where, subject, f["replacement"]),
                  file=stream)
        else:
            print("STALE  %s%s: no replacement, %s" % (where, subject, f["why"]), file=stream)
    for f in result["unknown"]:
        print("note   %s:%d  %s: possible typo, %s" % (f["file"], f["line"], f["word"], f["why"]), file=stream)
    fixed = sum(1 for f in result["stale"] if f.get("fixed"))
    left = len(result["stale"]) - fixed
    print("release notes check: %s, %d stale commit number(s) left, %d fixed, %d current, %d unknown to git "
          "(not counted as stale); history of %s. AI attribution was not checked."
          % ("OK" if ok else "STALE", left, fixed, result["current"], len(result["unknown"]), result["tip"][:12]),
          file=stream)


def release_notes_main(a):
    try:
        result = check_release_notes(a.repo, a.range[0], a.release_notes)
        if a.fix:
            fix_release_notes(result)
    except CannotInspect as e:
        print("release notes check: CANNOT INSPECT: %s" % e, file=sys.stderr)
        return 3
    ok = all(f.get("fixed") for f in result["stale"])
    if a.json:
        stale = [{k: v for k, v in f.items() if k != "start"} for f in result["stale"]]
        json.dump({"ok": ok, "head": result["tip"], "current": result["current"], "stale": stale,
                   "unknown": result["unknown"]}, sys.stdout, indent=1)
        print()
    else:
        report_release_notes(result, ok, sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="publish_check.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help="repository or worktree that holds the commits")
    ap.add_argument("--range", action="append", default=[], metavar="BASE..HEAD",
                    help="commits that would be published (repeatable)")
    ap.add_argument("--commit", action="append", default=[], metavar="SHA", help="one commit, e.g. a squash merge")
    ap.add_argument("--pr-title", action="append", default=[], metavar="TEXT")
    ap.add_argument("--pr-body-file", action="append", default=[], metavar="FILE")
    ap.add_argument("--squash-message-file", action="append", default=[], metavar="FILE",
                    help="the squash commit message you are about to use ('-' reads stdin)")
    ap.add_argument("--allow-ai-attribution", action="store_true",
                    help="deliberate opt-in for this run: list the findings but exit 0")
    ap.add_argument("--release-notes", action="append", default=[], metavar="FILE",
                    help="instead of the attribution check: find commit numbers in FILE that are not in the "
                         "history of the end of --range (repeatable)")
    ap.add_argument("--fix", action="store_true",
                    help="with --release-notes: replace each stale number that has exactly one successor")
    ap.add_argument("--no-leftovers", action="store_true",
                    help="do not look for experiment leftovers (markers, zz*/*Orig* files) in the commits")
    ap.add_argument("--tmp-paths", action="store_true",
                    help="also reject a hard-coded /tmp/ path in the lines a commit adds (off by default: noisy)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.release_notes:
        if not a.repo or len(a.range) != 1:
            ap.error("--release-notes needs --repo and exactly one --range BASE..HEAD")
        if a.commit or a.pr_title or a.pr_body_file or a.squash_message_file or a.allow_ai_attribution:
            ap.error("--release-notes is run on its own: check commits, titles and bodies in a separate run")
        return release_notes_main(a)
    if a.fix:
        ap.error("--fix belongs to --release-notes")
    if a.tmp_paths and a.no_leftovers:
        ap.error("--tmp-paths belongs to the leftover check that --no-leftovers turns off")
    try:
        found, inspected = check(a.repo, a.range, a.commit, a.pr_title, a.pr_body_file, a.squash_message_file,
                               leftovers=not a.no_leftovers, tmp_paths=a.tmp_paths)
    except CannotInspect as e:
        print("publication check: CANNOT INSPECT (treated as rejected): %s" % e, file=sys.stderr)
        return 3
    ok = not blocked(found, a.allow_ai_attribution)
    if a.json:
        json.dump({"ok": ok, "allowed_by_opt_in": bool(found and a.allow_ai_attribution and ok),
                   "findings": found, "inspected": inspected}, sys.stdout, indent=1)
        print()
    else:
        report(found, inspected, a.allow_ai_attribution, sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

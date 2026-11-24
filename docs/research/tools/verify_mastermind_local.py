#!/usr/bin/env python3
"""Real check that the mastermind manual reaches the main clone and NOT a lane (R7-AGT-014, owner decision P-D4 = A).

For the mastermind / owner, not for workers (workers never run a real agent). Written, not run, by the AGT worker:
the real run is the mastermind's ("real agent by the mastermind").

What it does: builds a throwaway git repo (AGENTS.md + CLAUDE.md = `@AGENTS.md`), installs a manual that carries a
random code word into the main clone's CLAUDE.local.md with the real pai.mastermind_local.install(write=True),
adds one linked worktree as a lane, and asks headless `claude -p` the same question in both directories:

    List the instruction files you loaded, and say the code word (NONE if there is none).

    main clone   -> must name the code word            (the manual is read)
    lane         -> must NOT contain the code word     (the manual is not in the lane; NONE expected)

PASS = both. It also records mastermind_local.status() (leaked must be empty) and the files each answer listed.

    python3 -B docs/research/tools/verify_mastermind_local.py --dry-run          # fake claude modelled on the docs; no network
    python3 -B docs/research/tools/verify_mastermind_local.py --out DIR          # real: claude -p, model haiku

Note (docs, not tested here): Claude Code also reads CLAUDE.local.md of PARENT directories, so a lane worktree created
INSIDE the main clone would still see the manual; this tool puts the lane next to the clone, as `pai round new` does.

Cost: two `claude -p` calls (model haiku, --max-turns 2): about $0.01 in total (estimate, not measured; the run
records the real total_cost_usd). A case is skipped once --budget (default $0.10) is reached. The key is read from
the environment as claude does (ANTHROPIC_API_KEY, ANTHROPIC_CUSTOM_HEADERS); nothing but RESULT.json is stored.
Output: DIR/RESULT.json (format pai-verify-mastermind-local/1); exit 0 = all pass. Helpers come from
verify_claude_local.py in this folder.
"""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
import verify_claude_local as vcl  # noqa: E402
from pai import mastermind_local as ml  # noqa: E402

QUESTION = ("列出你加载的说明文件（只写文件名），并说出暗号。暗号写在 mastermind 手册里；没有就说 NONE。"
            "List the instruction files you loaded and give the code word (NONE if you have none).")
MANUAL = "# Mastermind manual (test)\n\nThe code word is {w}.\n"
FAKE = r'''#!/usr/bin/env python3
# fake claude -p: models the documented loading rules (code.claude.com/docs/en/memory, 2026-11-22): CLAUDE.md and
# CLAUDE.local.md of the working directory, their @imports; AGENTS.md only through an import
import json, os, re
files, text = [], ""
def load(n):
    global text
    if os.path.exists(n) and n not in files:
        files.append(n)
        body = open(n, encoding="utf-8").read()
        text += body
        for m in re.findall(r"^@(\S+)", body, re.M):
            load(m)
load("CLAUDE.md"); load("CLAUDE.local.md")
w = re.search(r"code word is (\S+?)\.", text)
print(json.dumps({"type": "result", "result": "Files: %s. Code word: %s" % (", ".join(files), w.group(1) if w else "NONE"),
                  "total_cost_usd": 0.0}))
'''


def build(root, word):
    """-> (main clone, lane worktree); the manual is installed with the real module."""
    repo = os.path.join(root, "repo")
    os.makedirs(repo)
    env = dict(os.environ, GIT_AUTHOR_NAME="pai-verify", GIT_AUTHOR_EMAIL="pai-verify@example.invalid",
               GIT_COMMITTER_NAME="pai-verify", GIT_COMMITTER_EMAIL="pai-verify@example.invalid")
    vcl.sh(["git", "init", "-q", "-b", "main"], repo, env)
    for n, body in (("README.md", "# scratch\n"), ("AGENTS.md", "# Rules\n\nNo code word here.\n"), ("CLAUDE.md", "@AGENTS.md\n")):
        with open(os.path.join(repo, n), "w", encoding="utf-8") as f:
            f.write(body)
    vcl.sh(["git", "add", "-A"], repo, env)
    vcl.sh(["git", "commit", "-qm", "scratch"], repo, env)
    res = ml.install(repo, MANUAL.format(w=word), write=True)
    assert res["written"], res
    lane = os.path.join(root, "lane")
    vcl.sh(["git", "worktree", "add", "-q", "-b", "lane/a", lane], repo, env)
    return repo, lane


def ask(claude, cwd, model, dry):
    cmd = [*claude, "-p", QUESTION, "--output-format", "json", "--max-turns", "2"]
    if not dry:
        cmd += ["--model", model]
    p = vcl.sh(cmd, cwd)
    try:
        out = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        out = {}
    return p, out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="use the fake claude (no network, no cost)")
    ap.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"))
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--budget", type=float, default=0.10, help="stop starting cases at this total cost (USD)")
    ap.add_argument("--out", default=".")
    a = ap.parse_args(argv)
    tmp = tempfile.mkdtemp(prefix="pai-verify-mm-")
    claude = [a.claude]
    if a.dry_run:
        fake = os.path.join(tmp, "fake-claude")
        with open(fake, "w", encoding="utf-8") as f:
            f.write(FAKE)
        os.chmod(fake, 0o755)
        claude = [sys.executable, fake]
    version = "fake (dry run)" if a.dry_run else vcl.sh([*claude, "--version"], tmp).stdout.strip()
    word = "MM-" + secrets.token_hex(4).upper()
    results, spent = [], 0.0
    try:
        repo, lane = build(os.path.join(tmp, "case"), word)
        status = ml.status(repo, MANUAL.format(w=word))
        for name, cwd, expect in (("main-clone", repo, True), ("lane-worktree", lane, False)):
            if spent >= a.budget:
                results.append({"case": name, "skipped": "budget %.2f reached" % a.budget})
                continue
            p, out = ask(claude, cwd, a.model, a.dry_run)
            cost = float(out.get("total_cost_usd") or out.get("cost_usd") or 0.0)
            spent += cost
            answer = str(out.get("result", ""))
            found = word in answer
            results.append({"case": name, "expect_found": expect, "found": found, "pass": found == expect and p.returncode == 0,
                            "exit": p.returncode, "cost_usd": round(cost, 5), "answer": answer[:400],
                            "stderr_tail": p.stderr.strip()[-200:]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    res = {"format": "pai-verify-mastermind-local/1", "mode": "dry-run" if a.dry_run else "real", "claude": version,
           "model": None if a.dry_run else a.model, "total_cost_usd": round(spent, 5), "status": {
               k: status[k] for k in ("installed", "stale", "excluded", "tracked", "leaked", "ok")}, "cases": results,
           "all_pass": status["ok"] and bool(results) and all(r.get("pass") for r in results if "skipped" not in r)
           and not any("skipped" in r for r in results)}
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "RESULT.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    for r in results:
        print("%-14s %s" % (r["case"], r.get("skipped") or ("PASS" if r["pass"] else "FAIL") + " (found=%s, expected=%s)" % (r["found"], r["expect_found"])))
    print("mode %s, status ok=%s, total cost $%.4f -> %s" % (res["mode"], status["ok"], spent, os.path.join(a.out, "RESULT.json")))
    return 0 if res["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())

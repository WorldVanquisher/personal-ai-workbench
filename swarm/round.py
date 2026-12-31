"""pai round: open a round of parallel lanes, see their state, hand them work, and close it.

    pai round new PROJECT ROUND [--lane L ...] [--lanes LANES.toml] [--prompt FILE] [--write]   preview, or create
    pai round l2 LANE [--write | --check]       one lane's L2 (CLAUDE.local.md / AGENTS.override.md), docs/LANES.md
    pai round status [ROUND.json] [--json]       one line per lane: session, window, state, worktree, checkpoint, queue
    pai round prompt render LANE [--print] [--write]  a lane's worker prompt in one step, checked
    pai round launch LANE [--paste-prompt] [--write]   start a lane's Claude Code session in tmux
    pai round launch LANE --headless --max-budget-usd N [--write]  one `claude -p` run with the guard and a cap
    pai round launch L1 L2 ... --headless --detach --write  several lanes at once, all or none
    pai round launch LANE --headless --detach --write  the same run in the background; returns once it has started
    pai round wait [LANE ...] [--timeout S] [--refusals [--full]] [--strict-handoff]  wait for headless runs to end, print each one's summary (reads only)
    pai round next LANE [--send]               a short resume message from the lane's RESTART.md
    pai round inject LANE --file F [--dry-run]   one message into a lane, only when it is safe
    pai round stop LANE [--write]                end a sealed, idle lane: /exit, wait for the process, close the window
    pai round pause [--now] [--write]            open nothing new, ask working lanes to stop after their Block; --now also
                                                 stops sealed, idle lanes
    pai round resume [--write]                   end the pause and print the order to continue in
    pai round answer LANE --trust yes|no [--write]  the owner answers a lane's folder-trust dialog (no tmux needed)
    pai round metrics [LANE] [--json]            deterministic behaviour metrics of each sealed checkpoint (no JEV)
    pai round brief                              a 1-2k token handover package for a fresh mastermind
    pai round log "DECISION" --why "REASON"      one line in COORDINATOR-LOG.md
    pai round close [--only-re RE] [--write]     acceptance checklist, then reclaim clean, idle worktrees
    pai round budget [--remaining USD]           usage per lane and how many items to hand out next
    pai round collect [--jev]                    verify each lane's handoff (SHA256SUMS), update the board
    pai round prplan LANE [--out PLAN.json]      a lane's NEXT-PR.md as a pai worktree publish preview
    pai round collect --accept                   acceptance checks: what to send back, what to read yourself
    pai round receipt --dir CP --base SHA -- CMD run tests and record what really happened
    pai round integrate --plan [--test] [--write] every lane's patch on a scratch copy: conflicts, hot files, tests
    pai round review-input LANE REVLANE [--write] the read-only input of a review lane, from LANE's patches
    pai round review LANE [REVLANE] [--write]    wait for LANE, build the review input, start the review lane, wait for it
    pai round report [--short]                   the owner's report in at most 10 lines
    pai round night [ROUND ...] [--since DATE]   every round of a night: lanes, reviews, what is open, cost (reads only)
    pai round web                                the read-only board in the browser (loopback only)

Every command that reads a round takes its ROUND.json (or state folder) both ways: positionally (`status ROUND.json`,
`next LANE ROUND.json`) or as --round-file; both given and different is a usage error (exit 2). Without either: $PAI_ROUND,
else the newest open round in the vault. Only new, receipt and route take no round file; night takes round names (or ROUND.json
files) positionally, any number of them, and no --round-file.

A round is described by one file, ROUND.json (format pai-round/1, see docs/ROUND.md), kept with
the round's other state in the vault: <vault>/Agent Inbox/<ROUND>/. Every command reads that file;
only `new --write`, `log`, `collect` (the board), `pause --write`, `resume --write` and `close --write` write anything, and none of
them commits, pushes, deletes a branch or answers a folder-trust prompt.

Standard library only (tomllib: Python 3.11+, as the workbench itself).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import gitprep  # noqa: E402

if __name__ == "__main__":  # one module object, also when run as a script
    sys.modules.setdefault("round", sys.modules[__name__])

try:
    import tomllib
except ImportError:  # pragma: no cover - the workbench needs 3.11
    tomllib = None

FORMAT, VERSION = "pai-round", 1
INBOX = "Agent Inbox"
PLACEHOLDER_RE = re.compile(r"\{\{[A-Z_]+\}\}")
LANE_LINE_RE = re.compile(r"^线名：([A-Za-z0-9_-]+)。")
LANE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
SCP_RE = re.compile(r"(?:[^/@\s]+@)?[^/:\s]{2,}:")  # git's host:path form of a remote (a one-letter "host" is a drive)
ROUND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".cache", ".npm", ".local", ".cargo", ".rustup"}


class RoundError(Exception):
    """A refusal; nothing was changed. The message says what to do."""


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def expand(path):
    return os.path.abspath(os.path.expanduser(path)) if path else path


def write_atomic(path, data, mode=0o644):
    """Write bytes or text through a temporary file and fsync, then rename into place."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# -- configuration ---------------------------------------------------------------------------
def round_home():
    """PAI_ROUND_HOME (R7-RUL-032, F13): one folder that holds a whole round's private area: round.toml, workers/{round}
    (the worktrees) and cache/{project}-{round} (the work folders). Unset: the old per-user defaults."""
    h = os.environ.get("PAI_ROUND_HOME")
    return expand(h) if h else None


def default_roots():
    """(trusted_root template, work_root template) when neither --trusted-root / --work-root nor the project's
    round.toml gives one."""
    h = round_home()
    if h:
        return os.path.join(h, "workers", "{round}"), os.path.join(h, "cache", "{project}-{round}")
    return "~/workspace/{project}-workers/{round}", "~/.cache/{project}-{round}"


def default_config():
    """round.toml when neither PAI_ROUND_CONFIG nor PAI_ROUND_HOME says: ${XDG_CONFIG_HOME:-~/.config}/pai/round.toml,
    not expanded (messages show it as written). pai/config.py round_config_path and pai/initcfg.py paths agree
    (tests/test_round_config_xdg.py); a headless worker's XDG_CONFIG_HOME is a private empty folder (round_headless)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    # Unset: the same string as before XDG was read, on every platform. The file itself is default_file().
    return os.path.join(xdg, "pai", "round.toml") if xdg else "~/.config/pai/round.toml"


def default_file():
    """The file default_config() names, joined with the platform separator (as pai/config.py round_config_path
    and pai/initcfg.py build it), so all three give the same path on Windows too."""
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join("~", ".config"), "pai", "round.toml")


def config_path(explicit=None):
    h = round_home()
    return expand(explicit or os.environ.get("PAI_ROUND_CONFIG")
                  or (os.path.join(h, "round.toml") if h else default_file()))


def load_config(explicit=None):
    """(config dict, path or None). A missing default file is an empty configuration; a missing
    explicit file, or one that cannot be parsed, is a RoundError."""
    path = config_path(explicit)
    if not os.path.isfile(path):
        if explicit or os.environ.get("PAI_ROUND_CONFIG"):
            raise RoundError("round configuration %s does not exist.\n  pai init writes a commented sample round.toml: run `pai init` "
                             "(in your project), or create the file, or point PAI_ROUND_CONFIG / --config at an existing one" % path)
        return {}, None
    if tomllib is None:
        raise RoundError("reading %s needs Python 3.11 or later (tomllib)" % path)
    try:
        with open(path, "rb") as f:
            return tomllib.load(f), path
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise RoundError("cannot read %s: %s" % (path, e))


def project_config(cfg, project):
    return dict((cfg.get("project") or {}).get(project) or {})


# -- the main clone --------------------------------------------------------------------------
def _walk_git_dirs(root, depth):
    """Directories under root (at most `depth` levels) that hold a `.git` directory: main clones
    only (a linked worktree's .git is a file)."""
    root = expand(root)
    if not os.path.isdir(root):
        return
    stack = [(root, 0)]
    while stack:
        d, level = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        if any(e.name == ".git" and e.is_dir(follow_symlinks=False) for e in entries):
            yield d
            continue  # a repository's own subfolders are not searched
        if level >= depth:
            continue
        for e in entries:
            if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS and not e.name.startswith("."):
                stack.append((e.path, level + 1))


def find_clones(github, roots, depth=5, origin_url=None):
    """Every main clone under `roots` whose `origin` points at GitHub repository `github`
    (OWNER/NAME, case-insensitive), or, with `origin_url` (R7-RUL-031, F4), whose origin is exactly that URL
    (a local or non-GitHub remote; gitprep.identity_problem's expect_url rule). Sorted."""
    want = (github or "").lower().removesuffix(".git")
    found = set()
    for r in roots:
        for d in _walk_git_dirs(r, depth):
            url = gitprep.out(d, "config", "--get", "remote.origin.url")
            if not url:
                continue
            if origin_url:
                if gitprep.identity_problem(url, None, origin_url) is None:
                    found.add(gitprep.canon(d))
            elif gitprep.github_slug(url) == want:
                found.add(gitprep.canon(d))
    return sorted(found)


def pick_clone(github, roots, explicit=None, depth=5, origin_url=None):
    """(path, how). An explicit --repo must be a main clone whose origin is `github` (or exactly `origin_url`)."""
    what = origin_url or "github.com/%s" % github
    if explicit:
        path = gitprep.canon(explicit)
        if not os.path.isdir(os.path.join(path, ".git")):
            raise RoundError("--repo %s is not a main clone (no .git directory; a linked worktree is not accepted)" % path)
        url = gitprep.out(path, "config", "--get", "remote.origin.url")
        bad = (gitprep.identity_problem(url or "", None, origin_url) if origin_url
               else None if gitprep.github_slug(url or "") == github.lower() else "x")
        if bad:
            raise RoundError("--repo %s: its origin is %s, not %s" % (path, gitprep.redact_url(url) if url else "(none)",
                                                                       gitprep.redact_url(what)))
        return path, "--repo"
    clones = find_clones(github, roots, depth, origin_url)
    if not clones:
        raise RoundError("no main clone of %s under %s; clone it, or give --repo PATH" % (gitprep.redact_url(what), ", ".join(roots)))
    if len(clones) > 1:
        raise RoundError("%d main clones of %s found; choose one with --repo:\n  %s" % (
            len(clones), gitprep.redact_url(what), "\n  ".join(clones)))
    return clones[0], "found under %s" % ", ".join(roots)


def read_base(repo, branch="main", explicit=None, timeout=30):
    """(sha, how). An explicit --base must be a full SHA; otherwise `git ls-remote origin`."""
    if explicit:
        if not SHA_RE.match(explicit):
            raise RoundError("--base must be a full commit SHA (40 hex characters), not %r" % explicit)
        return explicit, "--base"
    sha, why = gitprep.ls_remote(repo, "origin", branch, timeout=timeout)
    if not sha:
        raise RoundError("cannot read origin/%s with git ls-remote: %s" % (branch, why))
    return sha, "git ls-remote origin refs/heads/%s" % branch


def repo_label(origin_url, github):
    """What {{REPO_URL}} shows in a lane's prompt (a12 F11): the GitHub or other remote address, without a user name or
    password; for an origin that is a folder on this machine, its name only, since the full path says who the user is and
    the worktree can print it itself."""
    if not origin_url:
        return "https://github.com/%s" % github
    local = origin_url.startswith("file://") or ("://" not in origin_url and not SCP_RE.match(origin_url))
    if local:
        name = os.path.basename(origin_url.rstrip("/")) or "origin"
        return "本地仓库 %s，完整地址：git remote get-url origin" % name
    url = gitprep.redact_url(origin_url)
    return url[url.split(":", 1)[0].rfind("@") + 1:] if "://" not in url else url


# -- the vault -------------------------------------------------------------------------------
def is_vault(path):
    return bool(path) and os.path.isdir(os.path.join(path, INBOX))


def vault_from(path):
    """The nearest folder at or above `path` that holds an Agent Inbox, or None."""
    d = os.path.dirname(expand(path)) if os.path.isfile(expand(path)) else expand(path)
    while d and d != os.path.dirname(d):
        if is_vault(d):
            return d
        d = os.path.dirname(d)
    return None


def resolve_vault(explicit=None, cfg=None, prompt=None, env=None):
    """(vault, source). Order: --vault, the configuration's `vault`, the folder holding the
    prompt file (walking up to the folder with an Agent Inbox), then $VAULT. A candidate without
    an Agent Inbox is refused, not skipped, so a wrong setting is never silently replaced."""
    env = os.environ if env is None else env
    tried = []
    for source, value in (("--vault", explicit), ("config", (cfg or {}).get("vault")),
                          ("prompt location", vault_from(prompt) if prompt else None), ("VAULT", env.get("VAULT"))):
        if not value:
            continue
        v = expand(value)
        if is_vault(v):
            return v, source
        if source != "prompt location":
            raise RoundError("%s %s has no %r folder: this is not the vault (on the NAS host the vault is the "
                             "host path, not a Syncthing container path)" % (source, v, INBOX))
        tried.append(source)
    raise RoundError("no vault: give --vault, set `vault` in %s, keep the prompt inside the vault, or set VAULT"
                     % config_path())


# -- prompts ---------------------------------------------------------------------------------
def render(text, values):
    """(rendered, missing placeholders). Uses the prompt library's renderer when the prompts
    lane provides one (pai/promptlib.py: render(text, values) -> (text, missing)); else the
    r6-prepare.sh rule: replace {{NAME}} and report any {{UPPER_CASE}} left."""
    try:
        from pai import promptlib  # noqa: WPS433 (optional, from the prompts lane)
        fn = getattr(promptlib, "render", None)
    except ImportError:
        fn = None
    if callable(fn):
        out = fn(text, values)
        if isinstance(out, tuple) and len(out) == 2:  # the library lists bare names; report them as {{NAME}}
            return out[0], sorted({m if m.startswith("{{") else "{{%s}}" % m for m in out[1]})
    for k, v in values.items():
        text = text.replace("{{%s}}" % k, v)
    return text, sorted(set(PLACEHOLDER_RE.findall(text)))


def split_parts(text):
    """The ```text blocks of a prompt note, in order (r6-prepare.sh's awk)."""
    parts, cur = [], None
    for line in text.splitlines():
        if cur is None and re.match(r"^```text\s*$", line):
            cur = []
        elif cur is not None and re.match(r"^```\s*$", line):
            parts.append("\n".join(cur) + "\n")
            cur = None
        elif cur is not None:
            cur.append(line)
    return parts


def lane_prompts(text, project):
    """{lane: paste-ready text}: Part 0 plus each lane's part (its first line is 线名：LANE。). A
    note with a single block is one lane named after the project."""
    parts = split_parts(text)
    if not parts:
        raise RoundError("the prompt has no ```text block")
    if len(parts) == 1:
        return {project: parts[0]}
    out = {}
    for i, p in enumerate(parts[1:], 2):
        m = LANE_LINE_RE.match(p.splitlines()[0] if p.strip() else "")
        if not m:
            raise RoundError("text block %d does not start with 线名：<lane>。" % i)
        if m.group(1) in out:
            raise RoundError("lane %s has two parts" % m.group(1))
        out[m.group(1)] = parts[0] + "\n" + p
    return out


# -- ROUND.json ------------------------------------------------------------------------------
def state_dir(vault, round_id):
    return os.path.join(vault, INBOX, round_id)


def round_path(vault, round_id):
    return os.path.join(state_dir(vault, round_id), "ROUND.json")


def load_round(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        raise RoundError("%s does not exist; open a round with pai round new" % path)
    except (OSError, ValueError) as e:
        raise RoundError("cannot read %s: %s" % (path, e))
    if not isinstance(d, dict) or d.get("format") != FORMAT or d.get("version") != VERSION:
        raise RoundError("%s is not a %s/%d file" % (path, FORMAT, VERSION))
    if not isinstance(d.get("lanes"), list):
        raise RoundError("%s has no lanes list" % path)
    d["_path"] = os.path.abspath(path)
    return d


def dump_round(r):
    return json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, indent=1, sort_keys=True,
                      ensure_ascii=False) + "\n"


def find_round(arg=None, vault=None, cfg=None):
    """The ROUND.json to use: an explicit path or round state folder, $PAI_ROUND, or the newest
    open round under <vault>/Agent Inbox ($VAULT, else the `vault` of round.toml: a12 F8, `pai init` sets it)."""
    cand = arg or os.environ.get("PAI_ROUND")
    if cand:
        cand = expand(cand)
        return cand if cand.endswith(".json") else os.path.join(cand, "ROUND.json")
    v = vault or os.environ.get("VAULT") or (cfg or {}).get("vault")
    if v and is_vault(expand(v)):
        inbox = os.path.join(expand(v), INBOX)
        found = []
        for name in os.listdir(inbox):
            p = os.path.join(inbox, name, "ROUND.json")
            if os.path.isfile(p):
                try:
                    if load_round(p).get("status", "open") == "open":
                        found.append((os.path.getmtime(p), p))
                except RoundError:
                    continue
        if found:
            return max(found)[1]
    raise RoundError("which round? give the path of its ROUND.json, set PAI_ROUND, or set VAULT (or `vault` in %s)" % config_path())


def lane(r, name):
    for ln in r["lanes"]:
        if ln["name"] == name:
            return ln
    raise RoundError("round %s has no lane %r (lanes: %s)" % (r["round"], name, ", ".join(l["name"] for l in r["lanes"])))


def fmt(template, **kw):
    try:
        return template.format(**kw)
    except (KeyError, IndexError) as e:
        raise RoundError("template %r uses an unknown field %s" % (template, e))


# -- pai round new ---------------------------------------------------------------------------
def plan_new(a, cfg):
    """Everything `new` would do, as data: nothing is written here."""
    pc = project_config(cfg, a.project)
    if not ROUND_RE.match(a.round):
        raise RoundError("round id %r: letters, digits, . _ - only" % a.round)
    origin_url = getattr(a, "origin_url", None) or pc.get("origin_url")  # R7-RUL-031 (F4): exact origin, any host
    github = a.github or pc.get("github")
    if origin_url and not isinstance(origin_url, str):
        raise RoundError("origin_url must be a string (an exact remote URL)")
    if github and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", github):
        raise RoundError("--github %r: OWNER/NAME" % github)
    if not origin_url and not github:
        # names the file to edit (R6-FIN-005, docs N7)
        raise RoundError("which GitHub repository? give --github OWNER/NAME, or add github = \"OWNER/NAME\" under "
                         "[project.%s] in %s; a local or non-GitHub remote: origin_url = \"URL\" there, or --origin-url URL" % (
                             a.project, getattr(a, "config", None) or os.environ.get("PAI_ROUND_CONFIG")
                             or (os.path.join(os.environ["PAI_ROUND_HOME"], "round.toml") if os.environ.get("PAI_ROUND_HOME")
                                 else default_config())))
    roots = a.search or cfg.get("search") or ["~", "/srv"]
    repo, repo_how = pick_clone(github, roots, a.repo, depth=int(cfg.get("search_depth") or 5), origin_url=origin_url)
    branch = a.base_branch or pc.get("base_branch") or "main"
    base, base_how = read_base(repo, branch, a.base)
    prompt = a.prompt or pc.get("prompt")
    # The prompt may be vault-relative, so the vault is resolved from the absolute prompt first.
    prompt_abs = expand(prompt) if prompt and os.path.isabs(os.path.expanduser(prompt)) else None
    vault, vault_src = resolve_vault(a.vault, cfg, prompt_abs)
    if prompt and not prompt_abs:
        prompt_abs = os.path.join(vault, prompt)
    def_trusted, def_work = default_roots()
    trusted = expand(fmt(a.trusted_root or pc.get("trusted_root") or def_trusted, project=a.project, round=a.round))
    if "{round}" not in (a.trusted_root or pc.get("trusted_root") or "{round}"):
        trusted = os.path.join(trusted, a.round)
    work = expand(fmt(a.work_root or pc.get("work_root") or def_work, project=a.project, round=a.round))
    sdir = state_dir(vault, a.round)
    session = a.tmux_session or pc.get("tmux_session") or "%s-%s" % (a.project, a.round)
    prefix = a.window_prefix if a.window_prefix is not None else pc.get("window_prefix", "")
    name_t = pc.get("session_name") or "{PROJECT} {round} {lane}"

    prompts, prompt_sha, missing = {}, None, []
    if prompt_abs:
        if not os.path.isfile(prompt_abs) or not os.path.getsize(prompt_abs):
            raise RoundError("prompt file %s is missing or empty" % prompt_abs)
        with open(prompt_abs, encoding="utf-8") as f:
            raw = f.read()
        prompt_sha = sha256_bytes(raw.encode("utf-8"))
        values = {"RUN_ID": a.round, "BASE_SHA": base, "VAULT": vault, "WORKTREE_ROOT": trusted,
                  "WORK": work, "HANDOFF_ROOT": os.path.join(vault, INBOX), "PROJECT": a.project}
        for kv in a.set or []:
            k, _, v = kv.partition("=")
            if not re.fullmatch(r"[A-Z_]+", k):
                raise RoundError("--set %r: NAME=VALUE with NAME in upper case" % kv)
            values[k] = v
        # R7-RUL-027 (F9): the per-lane placeholders worker-base uses are filled lane by lane, after the split
        repo_url = repo_label(origin_url, github)
        miss = set()
        for ln, text in lane_prompts(raw, a.project).items():
            lane_values = {"LANE": ln, "WORKTREE": os.path.join(trusted, ln), "BRANCH": "worker/%s/%s" % (a.round, ln),
                           "WORK_DIR": os.path.join(work, ln), "REPO_URL": repo_url}
            filled, m = render(text, dict(lane_values, **values))
            prompts[ln] = filled
            miss.update(m)
        missing = sorted(miss)  # with any left, apply_new refuses and render_new names them
    import lane_l2  # R7-RUL-003: LANES.toml (pai-lanes/1) -> each lane's `def`
    try:
        lanes_path, lanes_how = lane_l2.find_lanes_file(sdir, getattr(a, "lanes", None))
        ldoc = lane_l2.load_lanes(lanes_path) if lanes_path else None
    except lane_l2.L2Error as e:
        raise RoundError(str(e))
    lanes = a.lane or (list(ldoc["lanes"]) if ldoc else []) or list(prompts) or pc.get("lanes") or []
    if not lanes:
        raise RoundError("no lanes: give --lane NAME (repeatable) or a prompt whose parts start with 线名：<lane>。")
    for ln in lanes:
        if not LANE_RE.match(ln):
            raise RoundError("lane name %r: letters, digits, _ and - only" % ln)
    if prompts and a.lane:
        unknown = [ln for ln in a.lane if ln not in prompts]
        if unknown:
            raise RoundError("the prompt has no part for lane(s) %s (it has: %s)" % (", ".join(unknown), ", ".join(prompts)))
    r = {"format": FORMAT, "version": VERSION, "round": a.round, "project": a.project, "github": (github or "").lower(),
         **({"origin_url": origin_url} if origin_url else {}), "repo": repo, "repo_found": repo_how, "base_branch": branch, "base_sha": base, "base_source": base_how,
         "vault": vault, "vault_source": vault_src, "trusted_root": trusted, "work_root": work, "state_dir": sdir,
         "tmux_session": session, "prompt": {"file": prompt_abs, "sha256": prompt_sha} if prompt_abs else None,
         "created": now(), "status": "open", "lanes": []}
    for ln in lanes:
        text = prompts.get(ln)
        pfile = os.path.join(work, "prompts", ln + ".txt") if text is not None else None
        r["lanes"].append({
            "name": ln, "worktree": os.path.join(trusted, ln), "branch": "worker/%s/%s" % (a.round, ln),
            "session_name": fmt(name_t, project=a.project, PROJECT=a.project.upper(), round=a.round, lane=ln),
            "tmux_target": "%s:%s%s" % (session, prefix, ln),
            "prompt_file": pfile, "prompt_sha256": sha256_bytes(text.encode("utf-8")) if text is not None else None,
            "work_dir": os.path.join(work, ln), "handoff_dir": os.path.join(sdir, ln)})
    if ldoc:
        try:
            lane_l2.attach_defs(r, ldoc, lanes_how)
        except lane_l2.L2Error as e:
            raise RoundError(str(e))
    # PFX-001..003 (cold start P1-P3): a lane with a definition gets its queue and, without a round prompt note,
    # its worker prompt (worker-base + the lane part), checked for one rule stated two ways.
    import round_prompt
    queues, clashes = {}, []
    for ln in r["lanes"]:
        if ln.get("def") is None:
            continue
        ln["queue"] = os.path.join(ln["work_dir"], "queue")
        queues[ln["name"]] = round_prompt.queue_plan(r, ln)
    if a.set:
        bad = [kv for kv in a.set if not re.fullmatch(r"[A-Z_]+=.*", kv, re.S)]
        if bad:
            raise RoundError("--set %r: NAME=VALUE with NAME in upper case" % bad[0])
        r["set"] = dict(kv.partition("=")[::2] for kv in a.set)
    for ln in r["lanes"]:
        if ln.get("def") is None:
            continue
        if prompt_abs:
            text = prompts.get(ln["name"])
            if text is None:
                continue
            try:
                l2_text = lane_l2.render_body(r, ln, ln["def"], lane_l2._contracts(ln["def"], None))[0]
            except lane_l2.L2Error as e:
                raise RoundError(str(e))
            clashes += ["%s: %s" % (ln["name"], c) for c in round_prompt.conflicts([("prompt", text), ("L2", l2_text)])]
            continue
        res = round_prompt.render_lane(r, ln)
        text = prompts[ln["name"]] = res["text"]
        missing = sorted(set(missing) | set(res["missing"]))
        clashes += ["%s: %s" % (ln["name"], c) for c in res["conflicts"]]
        ln.update(prompt_file=os.path.join(work, "prompts", ln["name"] + ".txt"),
                  prompt_sha256=sha256_bytes(text.encode("utf-8")), prompt_source=res["source"])
    actions = worktree_actions(r)
    core = core_plan(r, pc.get("core_project"), bool(getattr(a, "no_core_config", False)))
    core["round"] = r["round"]
    if core["state"] != "skipped":
        r["core_config"] = {"path": core["path"], "project": core["project"]}
    return {"round": r, "prompts": prompts, "missing": missing, "actions": actions, "core": core, "queues": queues,
            "conflicts": clashes, "allow_conflicts": bool(getattr(a, "allow_conflicts", False)),
            "lane_warnings": ldoc["warnings"] if ldoc else []}


def plan_refused(p):
    return bool(p["missing"] or any(x["action"] == "CONFLICT" for x in p["actions"])
                or (p.get("conflicts") and not p.get("allow_conflicts")))


def status_watch(a, out, sleep=None, count=None, cfg=None):
    """`pai round status --watch SECONDS` (R7-RUL-036, AC-4): rewrite the round's vault notes every SECONDS until Ctrl-C, reading
    the round and collect results afresh each time. A note whose content did not change is still touched when its `updated`
    is 5 minutes old, so PAI/Home.md and the lane notes stay under 15 minutes old even in a quiet round. `count` ends the loop
    after that many refreshes (tests)."""
    import time
    import round_status
    import round_vault
    import round_pause
    sleep = sleep or time.sleep
    held = None  # A18: the paused_at of the pause the watch is holding for
    if a.watch <= 0:
        raise RoundError("--watch SECONDS: a positive number")
    n = 0
    try:
        while True:
            r = _round(a, cfg=cfg)
            rows = round_status.status(r, cfg=cfg)
            rec = round_pause.record(r)
            idle = bool(rec) and not round_pause.pending_and_done(r, rows)[0]  # paused and no lane works any more
            if not (idle and held == rec.get("paused_at")):
                if held and not rec:
                    print("%s  resumed: refreshing again" % now(), file=out, flush=True)
                res = round_vault.write_vault(r, rows, round_vault.last_collect(r), lambda s: None, touch_after=min(300, max(60, a.watch)))
                tally = {}
                for v in res.values():
                    tally[v.split()[0]] = tally.get(v.split()[0], 0) + 1
                print("%s  refreshed %d note(s): %s; lanes: %s" % (now(), len(res), ", ".join("%s %d" % kv for kv in sorted(tally.items())),
                      ", ".join("%s %s" % (x["lane"], x["state"]) for x in rows)), file=out, flush=True)
                held = rec.get("paused_at") if idle else None
                if held:
                    print("%s  round paused since %s and no lane is working: holding, no refresh until pai round resume --write"
                          % (now(), held), file=out, flush=True)
            n += 1
            if count and n >= count:
                return 0
            sleep(a.watch)
    except KeyboardInterrupt:
        print("stopped (Ctrl-C) after %d refresh(es)" % n, file=out)
        return 0


# -- the core configuration (R7-RUL-033, F21) ------------------------------------------------------
def core_plan(r, key=None, skip=False):
    """What `pai handoff seal` needs and `pai round` never made: the project in PAI's core configuration (PAI_CONFIG, else
    pai.local.toml / the user config). -> {"path", "project", "state": ok | add | create | skipped | problem, "text", "problem",
    "command", "args"}; "text" is the file as it would be written. Reads only. The table and its checks are the one-step
    `pai init`'s (pai/initcfg.py core_project, R7-INIT-013), so both commands write the same thing."""
    key = key or r["project"]
    out = {"project": key, "path": None, "state": "skipped", "text": None, "problem": None, "command": None}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from pai import config as core, initcfg
    out["path"] = core.config_path()
    out["args"] = {"repo": r["repo"], "vault": r["vault"], "memory": "%s/%s" % (INBOX, r["round"]), "inbox": INBOX,
                   "note": "`pai round new` for round %s (R7-RUL-033)" % r["round"]}
    import shlex  # --config belongs to `pai` itself (before `init`), and "Agent Inbox" has a space: quote every word
    out["command"] = "pai --config %s init %s --repo %s --vault %s --memory %s --inbox %s --write" % tuple(shlex.quote(x) for x in (
        out["path"], key, r["repo"], r["vault"], out["args"]["memory"], INBOX))
    if skip:
        return out
    res = initcfg.core_project(out["path"], key, **out["args"])
    out.update(state=res["state"], text=res["text"])
    if res["state"] == "problem":
        out["problem"] = "cannot build [projects.%s] from this round: %s" % (key, res["problem"])
    return out


def core_apply(core, log):
    """Write what core_plan listed: a new file (mode 0600, exclusive) or the table appended to the existing one. Another
    project's table is never touched. A problem is a RoundError that names the command to run by hand."""
    if core["state"] == "problem":
        raise RoundError("%s\n  Fix it, or create the project by hand:  %s" % (core["problem"], core["command"]))
    if core["state"] not in ("add", "create"):
        return
    from pai import initcfg
    res = initcfg.core_project(core["path"], core["project"], write=True, **core["args"])
    if res["state"] == "problem":
        raise RoundError("%s\n  Fix it, or create the project by hand:  %s" % (res["problem"], core["command"]))
    log("  core config %s: [projects.%s] %s" % (core["path"], core["project"], "created" if core["state"] == "create" else "added"))


def worktree_actions(r):
    """One action per lane: exists | create-branch | add-existing-branch | CONFLICT, with why.
    Re-running is safe: a lane whose worktree is already there on its branch is `exists`."""
    repo = r["repo"]
    have = {w["path"]: w for w in gitprep.worktree_list(repo)}
    out = []
    root = gitprep.canon(r["trusted_root"])
    for ln in r["lanes"]:
        path = gitprep.canon(ln["worktree"])
        if not gitprep.under(path, root):
            out.append({"lane": ln["name"], "action": "CONFLICT", "why": "%s is outside the trusted root %s" % (path, root)})
            continue
        w = have.get(path)
        if w:
            if w["branch"] == ln["branch"]:
                out.append({"lane": ln["name"], "action": "exists", "why": "already a worktree on %s" % ln["branch"]})
            else:
                out.append({"lane": ln["name"], "action": "CONFLICT",
                            "why": "%s is a worktree on %s, not %s" % (path, w["branch"] or "a detached HEAD", ln["branch"])})
            continue
        if os.path.exists(path):
            out.append({"lane": ln["name"], "action": "CONFLICT", "why": "%s exists and is not a worktree of %s" % (path, repo)})
            continue
        used = [p for p, w in have.items() if w["branch"] == ln["branch"]]
        if used:
            out.append({"lane": ln["name"], "action": "CONFLICT", "why": "branch %s is checked out at %s" % (ln["branch"], used[0])})
        elif gitprep.branch_sha(repo, ln["branch"]):
            out.append({"lane": ln["name"], "action": "add-existing-branch", "why": "branch %s exists; its commits are kept"
                        % ln["branch"]})
        else:
            out.append({"lane": ln["name"], "action": "create-branch", "why": "new branch %s at %s" % (ln["branch"], r["base_sha"][:12])})
    return out


def write_round(path, r):
    """Replace ROUND.json with `r` under its lock, keeping the pause record that is on disk now (A18): `r` may have been
    read before a `pai round pause` or `resume` that ran meanwhile."""
    import fcntl
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if os.path.exists(path):
            cur = load_round(path)
            if "pause" in cur:
                r["pause"] = cur["pause"]
            else:
                r.pop("pause", None)
        write_atomic(path, dump_round(r))


def apply_new(p, log):
    r = p["round"]
    if p["missing"]:
        raise RoundError("placeholders left in the prompt: %s; nothing was written" % ", ".join(p["missing"]))
    bad = [x for x in p["actions"] if x["action"] == "CONFLICT"]
    if bad:
        raise RoundError("CONFLICT: %s; nothing was written" % "; ".join("%s: %s" % (x["lane"], x["why"]) for x in bad))
    if p.get("conflicts") and not p.get("allow_conflicts"):
        raise RoundError("CONFLICT: the worker prompt states a rule two ways: %s; nothing was written (fix LANES.toml or "
                         "the lane text; --allow-conflicts when the check is wrong)" % "; ".join(p["conflicts"]))
    path = round_path(r["vault"], r["round"])
    if not os.path.exists(path):
        return _apply_new(p, log)
    import round_pause
    existing = load_round(path)
    with round_pause.dispatch_lock(existing, "pai round new --write"):  # no pause lands while lanes are added
        round_pause.refuse(existing, "pai round new --write")  # a paused round gets no new lanes, and keeps its record
        return _apply_new(p, log)


def _apply_new(p, log):
    r = p["round"]
    if p.get("core"):  # before any worktree: a project the core config cannot take refuses the whole write
        core_apply(p["core"], log)
    path = round_path(r["vault"], r["round"])
    if os.path.exists(path):
        old = load_round(path)
        if old.get("base_sha") != r["base_sha"] or old.get("repo") != r["repo"]:
            raise RoundError("MISMATCH: %s already describes round %s at base %s in %s; a round keeps its base. Use a "
                             "new round id, or pai round close the old one first" % (path, old["round"], old.get("base_sha", "?")[:12], old.get("repo")))
        r["created"] = old.get("created", r["created"])
        was = {l["name"]: l.get("prompt_sha256") for l in old["lanes"]}
        for l in r["lanes"]:
            if was.get(l["name"]) and l.get("prompt_sha256") != was[l["name"]]:
                log("  CHANGED     the prompt of %s differs from the one recorded before: the owner confirms it again"
                    % l["name"])
        names = {l["name"] for l in r["lanes"]}
        r["lanes"] = r["lanes"] + [l for l in old["lanes"] if l["name"] not in names]
    if any(x["action"] in ("create-branch", "add-existing-branch") for x in p["actions"]) and \
            not gitprep.rev(r["repo"], r["base_sha"]):
        raise RoundError("the base %s is not in %s yet: run `git -C %s fetch origin %s` first; nothing was written"
                         % (r["base_sha"][:12], r["repo"], r["repo"], r["base_branch"]))
    by = {l["name"]: l for l in r["lanes"]}
    for x in p["actions"]:
        ln = by[x["lane"]]
        if x["action"] == "exists":
            log("  exists      %s  [%s]" % (ln["worktree"], ln["branch"]))
            continue
        os.makedirs(os.path.dirname(ln["worktree"]), exist_ok=True)
        args = ["worktree", "add", "-q", ln["worktree"], ln["branch"]] if x["action"] == "add-existing-branch" else \
            ["worktree", "add", "-q", "-b", ln["branch"], ln["worktree"], r["base_sha"]]
        proc = gitprep.git(r["repo"], *args)
        if proc.returncode != 0:
            raise RoundError("git %s failed: %s (lanes before it are in place; re-run is safe)" % (
                " ".join(args[:3]), proc.stderr.strip()[-300:]))
        log("  created     %s  [%s @ %s]" % (ln["worktree"], ln["branch"], r["base_sha"][:12]))
    for name, text in p["prompts"].items():
        if name in by and by[name]["prompt_file"]:
            write_atomic(by[name]["prompt_file"], text, 0o600)
    if p["prompts"]:
        env = "RUN=%s\nBASE=%s\nVAULT=%s\n" % (r["round"], r["base_sha"], r["vault"])
        write_atomic(os.path.join(r["work_root"], "prompts", "run.env"), env, 0o600)
    for ln in r["lanes"]:
        os.makedirs(ln["work_dir"], exist_ok=True)
        if not os.path.isdir(ln["handoff_dir"]):
            os.makedirs(ln["handoff_dir"])  # an existing handoff folder is never touched
    import round_prompt
    for name, q in (p.get("queues") or {}).items():
        if q["state"] == "create":
            round_prompt.queue_write(q, "%s %s" % (r["round"], name))
            log("  queue       %s  %d item(s), checkpoints %s" % (q["path"], len(q["items"]), ", ".join(q["checkpoints"])))
        else:
            log("  queue       %s  %s: %s" % (q["path"], q["state"], q["why"]))
    p["l2_refused"] = [] if getattr(p.get("args"), "no_l2", False) else l2_write_all(r, log)  # R7-RUL-010
    write_round(path, r)
    r["_path"] = path
    import round_board
    round_board.write_board(r, None, log)
    log("  wrote       %s" % path)
    return path


def l2_write_all(r, log):
    """Write each defined lane's L2 (R7-RUL-010, lane_l2.write_lane). A refusal is reported and leaves that lane's
    `l2` as it was; the other lanes go on. Returns the refused lane names."""
    import lane_l2
    refused = []
    for ln in r["lanes"]:
        if ln.get("def") is None:
            continue
        try:
            plan, res = lane_l2.write_lane(r, ln["name"])
        except lane_l2.L2Error as e:
            log("  REFUSED     l2 %s: %s" % (ln["name"], e))
            refused.append(ln["name"])
            continue
        log("  l2          %s  %s %s (%d bytes, sha256 %s)%s" % (
            ln["name"], "wrote" if res["written"] else "unchanged", plan["target"]["path"], len(plan["text"].encode("utf-8")),
            plan["sha256"][:12], "; previous copy kept in %s" % res["backup"] if res["backup"] else ""))
    return refused


def l2_main(a, out, cfg=None):
    """pai round l2 LANE [--write | --check] (R7-RUL-011): preview, write or check one lane's L2."""
    import lane_l2
    path = find_round(a.round_file, cfg=cfg)
    r = load_round(path)
    ln = lane(r, a.lane)
    if ln.get("def") is None:
        raise RoundError("lane %s has no definition in ROUND.json: this round was opened without a LANES.toml "
                         "(pai round new ... --lanes LANES.toml --write adds it)" % a.lane)
    try:
        if a.check:
            probs = lane_l2.check_l2(r, a.lane)
            for x in probs:
                print("%-5s %-15s %s" % (x["level"].upper(), x["code"], x["message"]), file=out)
            if not probs:
                print("ok    l2 of %s is current (%s)" % (a.lane, (ln.get("l2") or {}).get("target")), file=out)
            return 1 if any(x["level"] == "error" for x in probs) else 0
        d, dsha, where = lane_l2.current_def(r, ln)
        if dsha != ln.get("def_sha256"):
            print("def         %s changed since ROUND.json was written: the L2 uses the new definition" % where, file=out)
        if not a.write:
            ln2 = dict(ln, **{"def": d, "def_sha256": dsha})
            r2 = dict(r, lanes=[ln2 if x is ln else x for x in r["lanes"]])
            plan = lane_l2.plan_l2(r2, a.lane, repo_split=lane_l2.repo_split(ln.get("worktree")))
            print("pai round l2 %s  (preview: add --write)" % a.lane, file=out)
            print("  target    %s  (%s)" % (plan["target"]["path"], plan["target"]["why"]), file=out)
            print("  bytes     %d, sha256 %s%s" % (len(plan["text"].encode("utf-8")), plan["sha256"][:16],
                                                  "  (unchanged)" if plan["unchanged"] else ""), file=out)
            for x in plan["problems"]:
                print("  %-7s   %s: %s" % (x["level"].upper(), x["code"], x["message"]), file=out)
            print("\n".join(plan["diff"]) if plan["diff"] else "  (no change)", file=out)
            return 1 if any(x["level"] == "error" for x in plan["problems"]) else 0
        plan, res = lane_l2.write_lane(r, a.lane, refresh_def=True)
    except lane_l2.L2Error as e:
        raise RoundError("REFUSED: %s" % e)
    write_round(path, r)
    print("%s %s (sha256 %s); ROUND.json updated%s" % ("wrote" if res["written"] else "unchanged", plan["target"]["path"],
                                                       plan["sha256"][:12], "; previous copy kept in %s" % res["backup"]
                                                       if res["backup"] else ""), file=out)
    return 0


SMALL_ROUND_ITEMS = 5  # the manual's rule of thumb (COORDINATOR section 1): one lane with this few items needs no round


def size_note(p):
    """A hint, never a refusal (B3, B4): a round costs more than it gives for one lane with very few items."""
    import lane_l2
    lanes = p["round"]["lanes"]
    n = len(lane_l2.item_ids(lanes[0].get("def") or {})) if len(lanes) == 1 else 0
    if not 0 < n <= SMALL_ROUND_ITEMS:
        return None
    return ("1 lane, %d item(s): for work this small you can skip the round and do it in one session "
            "(the mastermind manual, section 1). This is a hint; nothing is blocked." % n)


def render_new(p, write):
    r = p["round"]
    lines = ["pai round new %s %s%s" % (r["project"], r["round"], "" if write else "  (preview: nothing is written; add --write)"),
             "  repository  %s  (%s)" % (r["repo"], r["repo_found"]),
             "  base        %s  (%s)" % (r["base_sha"], r["base_source"]),
             "  vault       %s  (%s)" % (r["vault"], r["vault_source"]),
             "  state       %s" % r["state_dir"],
             "  worktrees   %s" % r["trusted_root"],
             "  work        %s" % r["work_root"],
             "  tmux        session %s" % r["tmux_session"]]
    if r["prompt"]:
        lines.append("  prompt      %s  sha256 %s" % (r["prompt"]["file"], r["prompt"]["sha256"][:16]))
    else:
        for ln in r["lanes"]:
            if ln.get("prompt_source"):
                lines.append("  prompt      %s: %s from %s + LANES.toml  sha256 %s" % (
                    ln["name"], ln["prompt_file"], ln["prompt_source"]["file"], ln["prompt_sha256"][:16]))
            else:
                lines.append("  prompt      %s: none (no definition in LANES.toml and no --prompt note)" % ln["name"])
    for name, q in (p.get("queues") or {}).items():
        lines.append("  queue       %s: %s  %s, %d item(s), %d with a title%s" % (
            name, q["path"], q["state"], len(q["items"]), q["titled"], "  (%s)" % q["why"] if q["why"] else ""))
    for c in p.get("conflicts") or []:
        lines.append("  %s %s" % ("ALLOWED conflict:" if p.get("allow_conflicts") else "REFUSED: conflict:", c))
    c = p.get("core")
    if c:
        lines.append("  core config %s  [projects.%s]: %s" % (c["path"], c["project"], {
            "ok": "present", "skipped": "not checked (--no-core-config)", "problem": "PROBLEM",
            "add": "MISSING: --write appends this table", "create": "NO FILE: --write creates it with this table"}[c["state"]]))
        if c["state"] == "problem":
            lines.append("       %s\n       by hand: %s" % (c["problem"], c["command"]))
        if c["text"] and c["state"] in ("add", "create"):
            lines += ["       " + t for t in c["text"].split("\n") if t and not t.startswith("#")]
    if p["missing"]:
        lines.append("  REFUSED: placeholders left in the prompt: %s" % ", ".join(p["missing"]))
    if r.get("lanes_file"):
        lines.append("  lanes       %s  sha256 %s  (%s)" % (r["lanes_file"]["path"], r["lanes_file"]["sha256"][:16],
                                                          r["lanes_file"]["how"]))
    lines += ["  warning     lanes: %s" % w for w in p.get("lane_warnings") or []]
    import lane_l2
    l2 = lane_l2.preview_lines(r)
    by = {x["lane"]: x for x in p["actions"]}
    for ln in r["lanes"]:
        x = by.get(ln["name"], {"action": "?", "why": ""})
        lines.append("  lane %-10s %-20s %s  [%s]  window %s%s" % (
            ln["name"], x["action"], ln["worktree"], ln["branch"], ln["tmux_target"],
            "  prompt %s" % ln["prompt_sha256"][:12] if ln["prompt_sha256"] else ""))
        if x["action"] == "CONFLICT":
            lines.append("       CONFLICT: %s" % x["why"])
        if ln["name"] in l2:
            lines.append("       %s" % l2[ln["name"]])
        of = (ln.get("def") or {}).get("review_of")
        if of:  # a review lane that LANES.toml's `review = true` adds (docs/LANES.md)
            lines.append("       review lane of %s (%s); writes only its handoff and work folders; task book: %s" % (
                of["lane"], of["items"], ln["def"].get("review_template") or "built-in review-lane.md"))
    note = size_note(p)
    if note:
        lines.append("  note        %s" % note)
    return "\n".join(lines)


# -- command line ----------------------------------------------------------------------------
# Every command that reads a round takes its ROUND.json both ways (O5, "accept both, change nothing"): as a positional
# argument and as --round-file. The two land in private dests; RoundParser merges them into `round_file` after parsing.
ROUND_FILE_POS, ROUND_FILE_OPT = "_round_file_pos", "_round_file_opt"
# the positional lists that may hold the round file among lane names (the rule of `wait`: ends in .json, or a round folder)
ROUND_FILE_IN_LISTS = ("more_lanes", "targets")


def round_file_args(p, positional=True):
    """Add the round file to subcommand parser `p`: an optional positional ROUND.json (unless the command's own positional
    list takes it, see ROUND_FILE_IN_LISTS) and --round-file. Both end up in `round_file` (RoundParser)."""
    if positional:
        p.add_argument(ROUND_FILE_POS, nargs="?", metavar="ROUND.json",
                       help="the round's ROUND.json or state folder (the same as --round-file)")
    p.add_argument("--round-file", dest=ROUND_FILE_OPT, metavar="ROUND.json",
                   help="the round's ROUND.json or state folder (the same as the positional ROUND.json)")


def is_round_file_arg(t):
    """A positional that names a round file rather than a lane: it ends in .json, or it is a folder with a ROUND.json."""
    return t.endswith(".json") or os.path.isfile(os.path.join(expand(t), "ROUND.json"))


def _same_round_file(x, y):
    def norm(t):
        t = expand(t)
        return t if t.endswith(".json") else os.path.join(t, "ROUND.json")
    return norm(x) == norm(y)


def merge_round_file(a):
    """Move the round file from its private dests (and from a lane slot or lane list) into a.round_file.
    Returns an error message (two different round files) or None. A namespace without the dests is left alone."""
    if not (hasattr(a, ROUND_FILE_POS) or hasattr(a, ROUND_FILE_OPT)):
        return None
    pos, opt = vars(a).pop(ROUND_FILE_POS, None), vars(a).pop(ROUND_FILE_OPT, None)
    found = [pos] if pos is not None else []
    for name in ROUND_FILE_IN_LISTS:
        items = getattr(a, name, None)
        if items:
            setattr(a, name, [t for t in items if not is_round_file_arg(t)])
            found += [t for t in items if is_round_file_arg(t)]
    lane_ = getattr(a, "lane", None)
    if lane_ and is_round_file_arg(lane_):
        # ROUND.json written first (as `status` takes it): the next positional is the lane
        if pos is not None and not is_round_file_arg(pos):
            found, a.lane = [t for t in found if t is not pos], pos
        elif getattr(a, "more_lanes", None):
            a.lane = a.more_lanes.pop(0)
        else:
            a.lane = None
        found.insert(0, lane_)
        if a.lane is None and a.cmd != "metrics":
            return "%s is the round file; the lane is missing" % lane_
    for t in found[1:]:
        if not _same_round_file(found[0], t):
            return "two round files given (%s and %s)" % (found[0], t)
    if found and opt is not None and not _same_round_file(found[0], opt):
        return "two different round files given: %s (positional) and --round-file %s; give one of them" % (found[0], opt)
    a.round_file = opt if opt is not None else (found[0] if found else None)
    return None


class RoundParser(argparse.ArgumentParser):
    """The `pai round` parser: parses as argparse does, then merges the two forms of the round file (merge_round_file);
    two different round files are a usage error (exit 2) of the subcommand."""

    def parse_known_args(self, args=None, namespace=None):
        a, rest = super().parse_known_args(args, namespace)
        err = merge_round_file(a)
        if err:
            self._subcommand_parser(a).error(err)
        return a, rest

    def _subcommand_parser(self, a):
        p = self
        for dest in ("cmd", "pcmd"):
            sp = [x for x in p._actions if isinstance(x, argparse._SubParsersAction) and x.dest == dest]
            if not sp or getattr(a, dest, None) not in sp[0].choices:
                break
            p = sp[0].choices[getattr(a, dest)]
        return p



def _percent_arg(text):
    """A percent as the quota line prints it: `92` or `92%` (the range is checked later, with a message of its own)."""
    return float(text[:-1] if text.endswith("%") else text)


_percent_arg.__name__ = "percent"  # argparse names the type in its error: "invalid percent value: '92%%'", not "invalid _percent_arg value"


def parser():
    ap = RoundParser(prog="pai round", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="round configuration (default $PAI_ROUND_CONFIG, $PAI_ROUND_HOME/round.toml or "
                    "${XDG_CONFIG_HOME:-~/.config}/pai/round.toml)")
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=argparse.ArgumentParser)
    n = sub.add_parser("new", help="open a round: main clone, base, vault, worktrees, prompts, board (preview unless --write)")
    n.add_argument("project")
    n.add_argument("round")
    n.add_argument("--lane", action="append", help="lane name (repeatable; default: the prompt's parts)")
    n.add_argument("--prompt", help="the round prompt note (absolute, or relative to the vault)")
    n.add_argument("--github", help="OWNER/NAME of the GitHub repository")
    n.add_argument("--origin-url", help="the main clone's exact origin URL (a local or non-GitHub remote; or origin_url under "
                   "[project.NAME] in round.toml). Without --github the repository is identified by this URL alone")
    n.add_argument("--repo", help="the main clone (default: found by its GitHub remote under --search)")
    n.add_argument("--search", action="append", help="where to look for the main clone (repeatable; default ~ and /srv)")
    n.add_argument("--base", help="the owner-confirmed base SHA (default: git ls-remote origin BASE_BRANCH)")
    n.add_argument("--base-branch", help="default main")
    n.add_argument("--vault", help="the vault folder (default: config, the prompt's location, then $VAULT)")
    n.add_argument("--trusted-root", help="where the worktrees go (default ~/workspace/{project}-workers/{round})")
    n.add_argument("--work-root", help="logs, queues, prompts (default ~/.cache/{project}-{round})")
    n.add_argument("--tmux-session", help="tmux session (default {project}-{round})")
    n.add_argument("--window-prefix", help="tmux window name prefix (default none)")
    n.add_argument("--set", action="append", metavar="NAME=VALUE", help="an extra prompt placeholder value")
    n.add_argument("--allow-conflicts", action="store_true", help="write even though the prompt check found one rule "
                   "stated two ways (when the check is wrong)")
    n.add_argument("--lanes", metavar="LANES.toml", help="the lane definitions (pai-lanes/1, docs/LANES.md; default: "
                   "LANES.toml in the round folder when it is there)")
    n.add_argument("--no-core-config", action="store_true", help="do not check or create the project in PAI's core configuration "
                   "(PAI_CONFIG / pai.local.toml); `pai handoff seal` needs it")
    n.add_argument("--no-l2", action="store_true", help="do not write the lanes' L2 files (CLAUDE.local.md / "
                   "AGENTS.override.md; written by default when the lanes have a LANES.toml definition)")
    n.add_argument("--json", action="store_true")
    n.add_argument("--write", action="store_true", help="create what the preview shows")
    l2 = sub.add_parser("l2", help="preview, --write or --check one lane's L2 (after AGENTS.md or LANES.toml changed, or "
                        "the worktree was recreated)")
    l2.add_argument("lane")
    round_file_args(l2)
    l2g = l2.add_mutually_exclusive_group()
    l2g.add_argument("--write", action="store_true", help="write it (re-reads the lane from LANES.toml first)")
    l2g.add_argument("--check", action="store_true", help="exit 1 when it is missing, stale, edited or dirty")
    pr = sub.add_parser("prompt", help="a lane's worker prompt: render it in one step (placeholders, rule conflicts)")
    prs = pr.add_subparsers(dest="pcmd", required=True)
    rn = prs.add_parser("render", help="render LANE's worker prompt, check it, record it (preview unless --write)")
    rn.add_argument("lane")
    round_file_args(rn)
    rn.add_argument("--print", action="store_true", help="print the whole prompt (to stdout; the report goes to stderr)")
    rn.add_argument("--allow-conflicts", action="store_true", help="write despite a reported conflict (the check is wrong)")
    rn.add_argument("--write", action="store_true", help="write prompt_file and record its sha256 in ROUND.json")
    s = sub.add_parser("status", help="one line per lane (reads tmux, /proc and files; no model)")
    round_file_args(s)
    s.add_argument("--json", action="store_true")
    s.add_argument("--board", action="store_true", help="also rewrite the board's generated block")
    s.add_argument("--write-vault", action="store_true", help="also write PAI/rounds/<ROUND>/, PAI/decisions/ and PAI/Home.md")
    s.add_argument("--watch", type=float, metavar="SECONDS", help="refresh the vault notes every SECONDS until Ctrl-C (implies --write-vault; "
                   "the notes' `updated` never gets older than 5 minutes while it runs)")
    la = sub.add_parser("launch", help="start a lane's Claude Code session in tmux (preview unless --write)")
    la.add_argument("lane")
    la.add_argument("more_lanes", nargs="*", metavar="LANE|ROUND.json", help="more lanes, all started at once: needs --headless "
                    "--detach --write; none starts when one would be refused (name the lanes before the options); an argument "
                    "ending in .json, or a round folder, is the round file")
    round_file_args(la, positional=False)
    la.add_argument("--paste-prompt", action="store_true", help="paste the lane's prompt once the input box is ready")
    la.add_argument("--wait", type=float, default=60.0, help="seconds to wait for the input box (with --paste-prompt)")
    la.add_argument("--write", action="store_true")
    la.add_argument("--no-guard", action="store_true", help="start without the guard hooks (swarm/guard.py via --settings)")
    la.add_argument("--allow-stale-l2", action="store_true", help="start even when the lane's L2 is missing, stale or "
                    "dirty (pai round l2 LANE --check says why)")
    la.add_argument("--allow-unbracketed", action="store_true", help="paste even when this tmux cannot tell whether the program asked for bracketed paste and it is not "
                    "claude, node or codex (each line may then be entered on its own)")
    la.add_argument("--headless", action="store_true", help="no window: one unattended `claude -p` run with the guard and a "
                    "budget cap; stays in the foreground and records the cost (swarm/round_headless.py)")
    la.add_argument("--max-budget-usd", type=float, help="with --headless: the run's cap in US dollars (required, or "
                    "max_budget_usd under [headless] in round.toml)")
    la.add_argument("--stop-at-5h", type=_percent_arg, metavar="PERCENT", help="with --headless: refuse to start when the newest unexpired "
                    "5-hour reading in the round's headless logs is at or above PERCENT (claude's figure for the whole account)")
    la.add_argument("--stop-at-week", type=_percent_arg, metavar="PERCENT", help="with --headless: the same for the weekly reading")
    la.add_argument("--resume", action="store_true", help="with --headless: continue the lane's last headless session")
    la.add_argument("--timeout", type=float, help="with --headless: kill the run after SECONDS (default 7200)")
    la.add_argument("--grace", type=float, help="with --headless: after --timeout or an interrupt, SECONDS between SIGTERM and "
                    "SIGKILL of the run (default 30)")
    la.add_argument("--detach", action="store_true", help="with --headless --write: run it in a session of its own and return once it "
                    "has started (pai round wait LANE waits for it)")
    la.add_argument("--signin-checked", action="store_true", help=argparse.SUPPRESS)  # set by a batch for its background runs
    nx = sub.add_parser("next", help="a short resume message from the lane's latest RESTART.md")
    nx.add_argument("lane")
    round_file_args(nx)
    nx.add_argument("--send", action="store_true", help="send it with the same checks as pai round inject")
    nx.add_argument("--no-enter", action="store_true", help="with --send: paste only, do not press Enter")
    nx.add_argument("--queue-ok", action="store_true", help="with --send: let a busy Claude queue it")
    nx.add_argument("--allow-unbracketed", action="store_true", help="paste even when this tmux cannot tell whether the program asked for bracketed paste and it is not "
                    "claude, node or codex (each line may then be entered on its own)")
    ij = sub.add_parser("inject", help="one message into a lane, only when safe (no dialog, no draft, window there)")
    ij.add_argument("lane")
    ij.add_argument("--file", help="the message (UTF-8 text)")
    ij.add_argument("--clear-draft", action="store_true", help="instead of a message: clear unsent text left in the input box (Ctrl-U once; "
                    "preview unless --write)")
    ij.add_argument("--write", action="store_true", help="with --clear-draft: do it")
    round_file_args(ij)
    ij.add_argument("--queue-ok", action="store_true", help="allow it while Claude is working (Claude queues it); "
                    "an owner draft in the input box still refuses")
    ij.add_argument("--dry-run", action="store_true", help="show what would be sent and to whom; send nothing")
    ij.add_argument("--again", action="store_true", help="send a text that was already sent once more")
    ij.add_argument("--no-enter", action="store_true", help="paste only; Enter is yours")
    ij.add_argument("--wait", type=float, default=10.0, help="seconds to wait for the lane to become ready")
    ij.add_argument("--allow-unbracketed", action="store_true", help="paste even when this tmux cannot tell whether the program asked for bracketed paste and it is not "
                    "claude, node or codex (each line may then be entered on its own)")
    sp = sub.add_parser("stop", help="end a sealed, idle lane's session: /exit, wait, close the window (preview unless --write)")
    sp.add_argument("lane")
    round_file_args(sp)
    sp.add_argument("--write", action="store_true", help="do it (the default only previews)")
    sp.add_argument("--wait", type=float, default=10.0, help="seconds to wait for the lane to become ready for /exit")
    sp.add_argument("--exit-wait", type=float, default=30.0, help="seconds to wait for Claude to exit after /exit")
    pz = sub.add_parser("pause", help="open nothing new until resume, and ask working lanes to stop after their Block "
                        "(preview unless --write)")
    round_file_args(pz)
    pz.add_argument("--now", action="store_true", help="also run pai round stop for every lane whose Claude runs (it ends "
                    "sealed, idle sessions; a working lane is never interrupted)")
    pz.add_argument("--write", action="store_true", help="record the pause (the default only previews)")
    pz.add_argument("--no-stop-message", action="store_true", help="do not ask the working lanes to stop after their current "
                    "Block (by default each is sent that request once)")
    pz.add_argument("--lock-wait", type=float, default=60.0, help="seconds to wait for a command that is starting or sending "
                    "something (the round's dispatch lock) before giving up")
    pz.add_argument("--wait", type=float, default=10.0, help="seconds to wait for a lane to become ready for the stop request or, "
                    "with --now, for /exit")
    pz.add_argument("--exit-wait", type=float, default=30.0, help="with --now: seconds to wait for Claude to exit after /exit")
    rm = sub.add_parser("resume", help="end a pause and print the order to continue in (preview unless --write)")
    round_file_args(rm)
    rm.add_argument("--write", action="store_true", help="end the pause (the default only previews)")
    rm.add_argument("--lock-wait", type=float, default=60.0, help="seconds to wait for the round's dispatch lock before giving up")
    an = sub.add_parser("answer", help="the owner's answer to a lane's folder-trust dialog (preview unless --write)")
    an.add_argument("lane")
    an.add_argument("--trust", required=True, choices=("yes", "no"))
    round_file_args(an)
    an.add_argument("--write", action="store_true", help="press the keys (the default only previews)")
    an.add_argument("--wait", type=float, default=10.0, help="seconds to wait for the dialog to go away after the keys")
    mt = sub.add_parser("metrics", help="behaviour metrics of each checkpoint: stop, placeholders, Totals vs queue, labelled numbers, "
                        "NEXT-PR readable (deterministic; no JEV)")
    mt.add_argument("lane", nargs="?")
    round_file_args(mt)
    mt.add_argument("--json", action="store_true")
    b = sub.add_parser("brief", help="a 1-2k token package for a fresh mastermind")
    round_file_args(b)
    b.add_argument("--out", help="also write it to this file")
    b.add_argument("--max-tokens", type=int, default=2000)
    lg = sub.add_parser("log", help="append one decision to COORDINATOR-LOG.md")
    lg.add_argument("decision")
    lg.add_argument("--why", required=True)
    round_file_args(lg)
    c = sub.add_parser("close", help="acceptance checklist, then reclaim clean idle worktrees (preview unless --write)")
    round_file_args(c)
    c.add_argument("--only-re", help="only worktree paths matching this regular expression are candidates")
    c.add_argument("--all-worktrees", action="store_true", help="also old worktrees of the repository, not only this round's")
    c.add_argument("--write", action="store_true")
    bu = sub.add_parser("budget", help="usage per lane and a suggested next batch")
    round_file_args(bu)
    bu.add_argument("--remaining", type=float, help="remaining budget in USD")
    bu.add_argument("--no-write", action="store_true", help="do not record each lane's Claude tokens in ROUND.json")
    bu.add_argument("--per-item", type=float, help="assumed USD per item (default: measured, else 0.5)")
    bu.add_argument("--add", nargs=2, metavar=("LANE", "USD"), help="record a Remote Control session's usage by hand")
    bu.add_argument("--note", help="with --add: where the number comes from")
    bu.add_argument("--json", action="store_true")
    co = sub.add_parser("collect", help="verify each lane's handoff and update the board")
    round_file_args(co)
    co.add_argument("--jev", action="store_true", help="ask JEV whether each handoff's claims match its evidence")
    co.add_argument("--json", action="store_true")
    co.add_argument("--write", action="store_true", help="write COLLECT.json and the board")
    co.add_argument("--strict", action="store_true", help="exit 1 and write nothing while a lane's work folder holds an "
                    "unsealed HANDOFF.md / NEXT-PR.md draft (default: a warning)")
    co.add_argument("--write-vault", action="store_true", help="also write the vault notes (as status --write-vault)")
    co.add_argument("--accept", action="store_true", help="instead: the one-page acceptance checks (reads only)")
    co.add_argument("--lane", help="with --accept: one lane")
    co.add_argument("--only", help="with --accept: one class, D1..D9")
    co.add_argument("--require-receipts", action="store_true", help="with --accept: a pass claim without receipts.json "
                    "is an automatic rejection")
    co.add_argument("--carried", action="store_true", help="with --accept: also list the items left off because the "
                    "previous checkpoint already had them")
    rcp = sub.add_parser("receipt", help="run a test command and record its real exit code and the patch it tested")
    import round_accept
    round_accept.receipt_arguments(rcp)
    rp = sub.add_parser("report", help="the report for the owner in at most 10 lines: done, acceptable, what to do")
    round_file_args(rp)
    rp.add_argument("--short", action="store_true", help="the short form (the only one; accepted so the manual's command reads as meant)")
    nt = sub.add_parser("night", help="every round of a night in one read-only summary: lanes, reviews, what is not finished, cost")
    nt.add_argument("rounds", nargs="*", metavar="ROUND", help="round names, state folders or ROUND.json files "
                    "(default: the rounds of --since)")
    nt.add_argument("--since", metavar="YYYY-MM-DD", help="the rounds created on this local date or later (default: yesterday)")
    nt.add_argument("--vault", metavar="DIR", help="the vault whose Agent Inbox holds the rounds (default: as the other commands)")
    nt.add_argument("--json", action="store_true", help="the same facts as JSON")
    rt = sub.add_parser("route", help="the model and effort for a kind of work ([routing] in round.toml)")
    rt.add_argument("kind")
    rt.add_argument("--text", help="the item text, for a JEV tier suggestion (--jev)")
    rt.add_argument("--jev", action="store_true")
    pp = sub.add_parser("prplan", help="a lane's NEXT-PR.md as a pai worktree publish preview plan (reads only)")
    pp.add_argument("lane")
    round_file_args(pp)
    pp.add_argument("--commit", type=int, default=1)
    pp.add_argument("--next-pr", help="default: NEXT-PR.md of the lane's newest checkpoint")
    pp.add_argument("--offline", action="store_true", help="do not ask the remote or GitHub")
    pp.add_argument("--out", help="write the plan (a new file)")
    ig = sub.add_parser("integrate", help="every lane's patch on a scratch copy of the base: conflicts, hot files, tests")
    round_file_args(ig)
    ig.add_argument("--plan", action="store_true", help="apply the lanes' patches (and proposals) in order and report")
    ig.add_argument("--test", action="store_true", help="also run tools/verify.py on the merged copy")
    ig.add_argument("--order", help="lane order, comma-separated (default: ROUND.json's)")
    ig.add_argument("--proposals", choices=("all", "none"), default="none", help="also apply the lanes' proposals/*.patch "
                    "to the scratch copy (default none: nobody has approved them)")
    ig.add_argument("--with-reviews", action="store_true", help="after each lane's own patch, apply the proposals/*.patch of its "
                    "review lane (the lane named <lane>rev in the same round, once it has DONE); default off")
    ig.add_argument("--write", action="store_true", help="write INTEGRATION.md / INTEGRATION.json to the state folder")
    ig.add_argument("--resolutions", help="approved ways to settle listed conflicts (pai-resolutions/1 JSON; off by default)")
    rv = sub.add_parser("review-input", help="the read-only input of a review lane from a finished lane's patches (changes no repository)")
    rv.add_argument("lane", metavar="LANE", help="the lane to be reviewed (its handoff has DONE and patches/)")
    rv.add_argument("revlane", metavar="REVLANE", help="the review lane; the input goes to its work folder, input/")
    round_file_args(rv)
    rv.add_argument("--spec", metavar="FILE", help="the task text for the reviewer (default: the lane's block of the round prompt note)")
    rv.add_argument("--write", action="store_true", help="create input/ (default: check everything and preview)")
    wt = sub.add_parser("wait", help="wait for headless runs to end and print each one's summary (reads only)")
    wt.add_argument("targets", nargs="*", metavar="LANE|ROUND.json", help="lanes to wait for (default: every lane with a headless run "
                    "going); an argument ending in .json, or a round folder, is the round file")
    round_file_args(wt, positional=False)
    wt.add_argument("--timeout", type=float, metavar="SECONDS", help="stop waiting after SECONDS (exit 2)")
    wt.add_argument("--refusals", action="store_true",
                    help="after each summary, list every tool call the run was refused: kind, whole reason, the command")
    wt.add_argument("--full", action="store_true",
                    help="with the refusals, show each refused command whole (default: a here-document's body is left out)")
    wt.add_argument("--strict-handoff", action="store_true",
                    help="exit 1 when a lane's handoff folder is incomplete (default: only a line is printed)")
    rr = sub.add_parser("review", help="the whole review of a finished lane in one command: wait, review-input, launch, wait "
                        "(preview unless --write; run again to go on after a stop)")
    rr.add_argument("targets", nargs="+", metavar="LANE|REVLANE|ROUND.json",
                    help="LANE, the lane to be reviewed, and REVLANE, the review lane (default: the one `review = true` made for "
                    "LANE); an argument ending in .json, or a round folder, is the round file")
    round_file_args(rr, positional=False)
    rr.add_argument("--spec", metavar="FILE", help="as for review-input: the task text for the reviewer")
    rr.add_argument("--write", action="store_true", help="do the steps (default: print what each would do and where it stands)")
    rr.add_argument("--max-budget-usd", type=float, help="the review run's cap in US dollars, as for launch --headless")
    rr.add_argument("--timeout", type=float, help="kill the review run after SECONDS, as for launch --headless (default 7200)")
    rr.add_argument("--resume", action="store_true", help="continue the review lane's last headless session")
    w = sub.add_parser("web", help="the read-only round board in the browser (127.0.0.1 only)")
    round_file_args(w)
    w.add_argument("--port", type=int, default=0)
    w.add_argument("--no-browser", action="store_true")
    return ap


def _round(a, attr="round_file", cfg=None):
    return load_round(find_round(getattr(a, attr, None), cfg=cfg))


def main(argv=None):
    a = parser().parse_args(argv)
    out = sys.stdout
    try:
        cfg, _ = load_config(a.config)
        if a.cmd == "new":
            p = plan_new(a, cfg)
            if a.json and not a.write:
                print(json.dumps({"round": p["round"], "actions": p["actions"], "missing": p["missing"],
                                  "conflicts": p["conflicts"], "lane_warnings": p["lane_warnings"],
                                  "note": size_note(p)}, indent=1,
                                 ensure_ascii=False))
                return 1 if plan_refused(p) else 0
            print(render_new(p, a.write))
            if not a.write:
                return 1 if plan_refused(p) else 0
            p["args"] = a
            apply_new(p, print)
            return 1 if p.get("l2_refused") else 0
        if a.cmd == "l2":
            return l2_main(a, out, cfg)
        if a.cmd == "prompt":
            import round_prompt
            return round_prompt.main(a, load_round(find_round(a.round_file, cfg=cfg)), out)
        if a.cmd == "status" and getattr(a, "watch", None):
            return status_watch(a, out, cfg=cfg)
        if a.cmd == "status":
            import round_status
            r = _round(a, cfg=cfg)
            rows = round_status.status(r, cfg=cfg)
            if a.board:
                import round_board
                round_board.write_board(r, rows, lambda s: None)
            if a.write_vault:
                import round_vault
                round_vault.write_vault(r, rows, round_vault.last_collect(r), lambda s: print(s, file=sys.stderr))
            print(json.dumps(round_status.as_json(r, rows), indent=1, ensure_ascii=False) if a.json
                  else round_status.render(r, rows))
            return 0
        if a.cmd == "metrics":
            import round_metrics
            return round_metrics.main(a, load_round(find_round(a.round_file, cfg=cfg)), cfg, out)
        if a.cmd == "answer":
            import round_answer
            r = load_round(find_round(a.round_file, cfg=cfg))
            return round_answer.main(a, r, cfg, out)
        if a.cmd == "stop":
            import round_stop
            r = load_round(find_round(a.round_file, cfg=cfg))
            return round_stop.main(a, r, cfg, out)
        if a.cmd in ("pause", "resume"):
            import round_pause
            return round_pause.main(a, _round(a, cfg=cfg), out, cfg)
        if a.cmd == "launch" and a.more_lanes:
            if not (a.headless and a.detach and a.write):
                raise RoundError("several lanes (%s) go with --headless --detach --write (the foreground cannot run more than "
                                 "one); nothing was started" % " ".join([a.lane] + a.more_lanes))
            import round_headless
            r = load_round(find_round(a.round_file, cfg=cfg))
            return round_headless.batch(r, [a.lane] + a.more_lanes, a, cfg, lambda s: print(s, flush=True))
        if a.cmd == "launch" and a.detach:
            if not (a.headless and a.write):
                raise RoundError("--detach goes with --headless --write (a preview starts nothing; a window launch has no "
                                 "background run); nothing was started")
            import round_headless
            r = load_round(find_round(a.round_file, cfg=cfg))
            return round_headless.detach(r, lane(r, a.lane), a, cfg, lambda s: print(s, flush=True))
        if a.cmd in ("launch", "next", "inject"):
            import round_launch
            r = load_round(find_round(a.round_file, cfg=cfg))
            return round_launch.main(a, r, cfg, out)
        if a.cmd == "brief":
            import round_board
            r = _round(a, cfg=cfg)
            text, tokens = round_board.brief(r, a.max_tokens)
            if a.out:
                write_atomic(expand(a.out), text)
            print(text)
            print("(about %d tokens%s)" % (tokens, "" if tokens <= a.max_tokens else "; OVER the %d limit" % a.max_tokens),
                  file=sys.stderr)
            return 0
        if a.cmd == "log":
            import round_board
            r = load_round(find_round(a.round_file, cfg=cfg))
            print(round_board.log_decision(r, a.decision, a.why))
            return 0
        if a.cmd == "close":
            import round_close
            return round_close.main(a, _round(a, cfg=cfg), out)
        if a.cmd == "budget":
            import round_collect
            return round_collect.budget_main(a, _round(a, cfg=cfg), out, cfg)
        if a.cmd == "collect":
            import round_collect
            return round_collect.collect_main(a, _round(a, cfg=cfg), out)
        if a.cmd == "receipt":
            import round_accept
            return round_accept.receipt_main(a, out)
        if a.cmd == "report":
            import round_report
            return round_report.main(a, _round(a, cfg=cfg), out)
        if a.cmd == "night":
            import round_night
            return round_night.main(a, cfg, out)
        if a.cmd == "route":
            import round_collect
            return round_collect.route_main(a, cfg, out)
        if a.cmd == "prplan":
            import round_prplan
            return round_prplan.main(a, load_round(find_round(a.round_file, cfg=cfg)), out)
        if a.cmd == "integrate":
            import round_integrate
            return round_integrate.main(a, _round(a, cfg=cfg), out)
        if a.cmd == "review-input":
            import round_review
            return round_review.main(a, _round(a, cfg=cfg), out)
        if a.cmd == "review":
            import round_review
            return round_review.review_main(a, cfg, out)
        if a.cmd == "wait":
            import round_wait
            return round_wait.main(a, cfg, out)
        if a.cmd == "web":
            import round_web
            return round_web.main(find_round(a.round_file, cfg=cfg), a.port, a.no_browser, out=out)
    except RoundError as e:
        msg = str(e)
        print("pai round: %s" % msg, file=sys.stderr)
        return 1 if msg.startswith(("CONFLICT", "MISMATCH", "REFUSED")) else 2
    return 2


if __name__ == "__main__":
    sys.exit(main())

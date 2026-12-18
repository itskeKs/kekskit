#!/usr/bin/env python3
"""Fill a session brief with a project's values.

The briefs in this folder start with a placeholder table. This script reads that table,
takes the values from a per-project file outside the repository
(~/.config/project-kit/briefs/<project>.env) and prints everything below the brief's `---`
with the placeholders filled in, optionally straight into the clipboard. Placeholders a
session fills at run time (such as <PR_NO> in the issue brief) are not in the table and stay.

    fill-brief.py init [<repo-path>]                    write the project file with derived values and TODOs
    fill-brief.py check [<project>]                     list keys that are still missing or TODO
    fill-brief.py issue [<project>] <issue-no> [--milestone T] [--handover "after merge"|"after PR"|none] [--mode implement|reconcile|check] [--outcome ID] [--copy]
    fill-brief.py maintainer [<project>] <pr-no> [--milestone T] [--handover "after merge"|"after PR"|none] [--outcome ID] [--from-issue N --head SHA --base BRANCH] [--copy]
    fill-brief.py triage [<project>] [--copy]
    fill-brief.py consolidate [<project>] [--copy]
    fill-brief.py outcome [<project>] <outcome-id> [--copy]
    fill-brief.py update [<project>] [--copy]           port the kit's changes of the copied files since KIT_SYNCED into the project
    fill-brief.py synced [<project>] [--commit <rev>]   record the kit commit the project's copied files come from

<project> is a checkout path or a project name that matches one file in the config folder
(a unique part of the name is enough, e.g. "shop"). Left out, it is the project whose
checkout contains the current directory.

Values given on the command line win over the project file; the project file wins over the
derived defaults. Nothing here touches the repository.

`synced` sets KIT_SYNCED in the project file to the full sha of <rev> in the kit checkout this script lives in
(default: its HEAD) and prints old -> new. KIT_SYNCED is optional: the kit commit whose copied files the project
carries, so that kit-status.py can say how many of them changed since. `init`, `check` and every brief but
`update` never need it. Every other line of the project file stays as it is. `synced` refuses a rev that is no commit of the kit
checkout, and, without --commit, a kit checkout with uncommitted changes under kit/: HEAD would not describe
what bootstrap.sh copies.

The triage brief takes no number: it empties the project's inbox issue. A project with MERGE_BY=maintainer
has no inbox (its sessions post nothing), so `triage` refuses it.

The consolidate brief takes no number either: it reduces the project's open tier 3 issues once, on the owner's word, and
changes the tracker only after the owner's yes. A project with MERGE_BY=maintainer has no tracker of its own, so
`consolidate` refuses it as well.

The update brief takes no number either: it ports, by hand and as one PR, what changed in the files bootstrap.sh copies
(kit/common and the project's kit/<host>/repo) between the recorded KIT_SYNCED and the kit checkout's HEAD. It pins both
commits when it is filled (<KIT_SYNCED> in full, <KIT_HEAD> in full), so the session ports exactly that range, and the host
directory (<KIT_HOST>, github or gitlab, from HOST_CLI). It refuses, with one line and a non-zero exit: KIT_SYNCED not set
in the project file (it never guesses one: record it with `synced <project> --commit <rev>`), KIT_SYNCED no commit of the
kit checkout or not an ancestor of its HEAD, uncommitted changes under kit/ (as `synced` without --commit does), a HOST_CLI
other than gh or glab, and no copied file changed in the range ("nothing to port"). It accepts MERGE_BY=maintainer: the brief
then opens its PR without an issue and posts nothing.

The outcome brief works one outcome of the Outcomes section of the project's docs/roadmap.md (format:
outcomes.py) as the orchestrator, issue after issue. `outcome` refuses a project with MERGE_BY=maintainer,
a roadmap without that section and an id that is not one of its outcomes (it names the known ones).
`issue --mode` (default implement) tells the issue session how its issue is worked: build it, reconcile it
with what is already there, or run the integrated check of a parent; reconcile and check need a project
with an Outcomes section.

HANDOVER (project file, overridden by `--handover` of `issue` and `maintainer`) shapes the chain of sessions:
`after merge` (the default) is the relay: the issue session hands its open PR to a fresh maintainer session,
which reviews and merges it and then starts the issue session for the next issue, so one issue is in progress
at a time. `after PR` is the parallel chain: the issue session starts its successor as soon as its PR is open
and reviews and merges the PR itself. `none` starts no successor; with MERGE_BY=session the issue session still
hands its PR to a maintainer session, which then starts nothing. Any other value is an error. MILESTONE=none
only removes the milestone filter of the next-issue pick.

`--outcome ID` (issue, maintainer) is the outcome the owner prefers, carried along the chain: the next-issue
pick stays with it while it has a workable issue. It needs MERGE_BY=session, HANDOVER `after merge` and an
Outcomes section; an id the section does not know (any more) is no error: one warning line on stderr, and the
brief is filled without a preference. `maintainer --from-issue N --head SHA --base BRANCH` (all three or none)
are the hand-over facts: the issue, the head and the target branch of the PR as the session that last pushed to
it left it. The issue session of the relay chain passes them when it hands its PR over, and `/kit pr` passes
them, in every mode, once the owner has confirmed that that session has ended; the brief gets the paragraph
that gives the maintainer session the PR. Without these options the brief shows no trace of them.

The briefs hold conditional blocks, each marker on a line of its own; a block may sit inside another and is
then kept only when the enclosing branch is kept too:

    <!-- if MERGE_BY=maintainer -->
    text kept when the project file says MERGE_BY=maintainer
    <!-- else -->
    text kept for every other value (optional; without it nothing is kept)
    <!-- endif -->

A block may key on MERGE_BY (the project file) or on a key derived here and set for every command:
- ORDER, how the next issue is picked: `maintainer` for MERGE_BY=maintainer, else `outcomes` when the roadmap
  on origin/<MAIN_BRANCH> (else in the checkout) has an Outcomes section, else `tier`;
- MODE, the `issue --mode` value, `implement` for every other command;
- CHAIN, who reviews and merges an issue's PR: `relay` (MERGE_BY=session with HANDOVER `after merge` or `none`:
  a fresh maintainer session) or `own` (HANDOVER `after PR`, and every MERGE_BY=maintainer project);
- NEXT_ISSUE, `yes` when the session picks and starts the next issue itself in the section "Next issue"
  (MERGE_BY=session with HANDOVER `after merge`), else `no`;
- HANDOFF, `yes` with `maintainer --from-issue/--head/--base`, else `no`;
- PREFER, `yes` with `--outcome`, else `no`.
`<PROJECT_FILE>` is the project file's name without `.env`: what fill-brief.py and kit-status.py select the
project by (kit-status.py takes a whole file name before a part of one), whatever PROJECT_NAME says.
`<PREFERRED_OUTCOME>`, `<HANDOFF_ISSUE>`, `<HANDOFF_SHA>` and `<HANDOFF_BASE>` carry the values of `--outcome`,
`--from-issue`, `--head` and `--base`; a brief names them only inside the blocks those options select.

The marker lines are dropped and the selected branches stay, character for character; a project file
without MERGE_BY or HANDOVER gets the defaults (session, after merge), so the relay.
"""

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # outcomes.py lies next to this script, whatever the current directory is

import outcomes  # noqa: E402

KIT_PATH = HERE.parent.parent
BRIEFS = {"issue": HERE / "issue-session.md", "maintainer": HERE / "maintainer-session.md",
          "triage": HERE / "triage-session.md", "outcome": HERE / "outcome-session.md",
          "consolidate": HERE / "consolidate-session.md", "update": HERE / "update-session.md"}
CONFIG_DIR = Path(os.environ.get("PROJECT_KIT_CONFIG", Path.home() / ".config" / "project-kit")) / "briefs"
TODO = "TODO"
MERGE_BY_VALUES = ("session", "maintainer")
HANDOVER_VALUES = ("after merge", "after PR", "none")
# with MERGE_BY=maintainer these need a value only where a brief still names them (INBOX_ISSUE: such a project posts nothing)
MERGE_ONLY = ("MERGE_METHOD", "LOCK_MAX", "INBOX_ISSUE")
# set only by an option (--outcome, --from-issue/--head/--base); a brief names them only inside the blocks the option selects
OPTION_KEYS = ("PREFERRED_OUTCOME", "HANDOFF_ISSUE", "HANDOFF_SHA", "HANDOFF_BASE")
# set only by `update`, from the kit checkout and the project file; the update brief names them in its table
UPDATE_KEYS = ("KIT_SYNCED", "KIT_HEAD", "KIT_HOST")
CONDITIONAL = re.compile(r"<!-- (?:if (\w+)=(\w+)|(else)|endif) -->")
MARKER = re.compile(r"^<!-- (?:if \w+=\w+|else|endif) -->", re.M)

# Keys the owner fills once per project, with the help text written into the project file.
PROJECT_KEYS = [
    ("PROJECT_NAME", "short project name; also the prefix of the /tmp locks"),
    ("REPO", "owner/name on GitHub or group/project on GitLab"),
    ("HOST_CLI", "gh or glab"),
    ("HOST_PR_ABBR", "PR (GitHub) or MR (GitLab)"),
    ("HOST_ISSUE_TEMPLATE", "path of the issue template in the project"),
    ("HOST_PR_TEMPLATE", "path of the PR/MR template in the project"),
    ("TEST_CMD", "command behind make test"),
    ("LINT_CMD", "command behind make lint"),
    ("SUITE_DURATION", "how long make test takes, e.g. 'two minutes'"),
    ("TEST_DB", "how the test database is provided, or 'none'"),
    ("LOCK_RULE", "how shared test resources are serialized, or 'none: tests use isolated resources'"),
    ("ACCEPTANCE_ENV", "how the acceptance environment is started and stopped, and whether it is isolated per run"),
    ("UI_EVIDENCE", "the evidence required for UI changes"),
    ("PRODUCTION_TABOOS", "what is never touched: containers, volumes, databases, hosts, releases, keys"),
    ("BLOCKER_CATEGORIES", "finding categories still fixed after the scope freeze: data loss or corruption, wrong core results, access across users or tenants, data protection"),
    ("REPO_PATH", "absolute path of the main checkout"),
    ("KIT_PATH", "absolute path of this kit"),
    ("MAIN_BRANCH", "main, master, develop ..."),
    ("MERGE_METHOD", "squash or merge"),
    ("MERGE_BY", "'session' (our sessions merge our PRs) or 'maintainer' (upstream: someone else merges; the session hands over and never merges)"),
    ("LOCAL_GATE", "gates the CI cannot run, or 'none'"),
    ("LOCK_MAX", "twice SUITE_DURATION plus 30 minutes, e.g. '34 minutes'"),
    ("MILESTONE", "default milestone for issue chains, or 'none' (no milestone filter)"),
    ("HANDOVER", "'after merge' (relay, one issue at a time: the issue session hands its open PR to a fresh maintainer session, which merges it and starts the next issue), 'after PR' (parallel chain: the issue session starts its successor once its PR is open and merges the PR itself) or 'none' (no successor)"),
    ("INBOX_ISSUE", "number of the project's one standing inbox issue (label INBOX_LABEL), where findings that fit no bundle and no open issue are recorded; create it once, see onboarding.md"),
    ("INBOX_LABEL", "label of the inbox issue"),
    ("BUNDLE_LABEL", "label of the bundle issues, one open issue per class of defect"),
    ("TIER_1_LABEL", "label for tier 1, launch blocker"),
    ("TIER_2_LABEL", "label for tier 2, before launch"),
    ("TIER_3_LABEL", "label for tier 3, after launch"),
    ("OUTCOME_LABEL_PREFIX", "prefix of the label that puts an issue into an outcome (prefix + outcome id); used only when docs/roadmap.md has an Outcomes section"),
]

# Optional keys: never written by init, never reported by check, needed by no brief but the update brief. `synced` writes this one.
KIT_SYNCED = "KIT_SYNCED"
KIT_SYNCED_HELP = "full sha of the kit commit whose copied files this project carries (optional; set by fill-brief.py synced)"

# Keys that have a sensible value without asking; a project file that does not name them gets these.
DEFAULTS = {
    "MERGE_METHOD": "squash",
    "LOCAL_GATE": "none",
    "HANDOVER": "after merge",
    "MERGE_BY": "session",
    "MILESTONE": "none",
    "INBOX_LABEL": "inbox",
    "BUNDLE_LABEL": "bundle",
    "TIER_1_LABEL": "tier:1",
    "TIER_2_LABEL": "tier:2",
    "TIER_3_LABEL": "tier:3",
    "OUTCOME_LABEL_PREFIX": outcomes.DEFAULT_LABEL_PREFIX,
}


def run(cmd, cwd=None):
    try:
        return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def table_keys(brief: Path):
    """Placeholder names from the brief's table: <NAME> and {{NAME}} in the first cell (capitals, digits, underscore)."""
    keys = []
    for line in brief.read_text().splitlines():
        if line == "---":
            break
        if not line.startswith("| `"):
            continue
        cell = line.split("|")[1]
        keys += re.findall(r"<([A-Z][A-Z0-9_]*)>|\{\{([A-Z][A-Z0-9_]*)\}\}", cell)
    return [a or b for a, b in keys]


def derive(repo: Path):
    """Values that can be read from the checkout; the rest is TODO."""
    values = {k: DEFAULTS.get(k, TODO) for k, _ in PROJECT_KEYS}
    values["PROJECT_NAME"] = repo.name
    values["REPO_PATH"] = str(repo)
    values["KIT_PATH"] = str(KIT_PATH)
    url = run(["git", "-C", str(repo), "remote", "get-url", "origin"])
    m = re.match(r"(?:git@|https?://)([^:/]+)[:/](.+?)(?:\.git)?$", url)
    if m:
        host, path = m.group(1), m.group(2)
        values["REPO"] = path
        if host == "github.com":
            values["HOST_CLI"], values["HOST_PR_ABBR"] = "gh", "PR"
            if (repo / ".github/ISSUE_TEMPLATE/task.md").exists():
                values["HOST_ISSUE_TEMPLATE"] = ".github/ISSUE_TEMPLATE/task.md"
            if (repo / ".github/PULL_REQUEST_TEMPLATE.md").exists():
                values["HOST_PR_TEMPLATE"] = ".github/PULL_REQUEST_TEMPLATE.md"
        else:
            values["HOST_CLI"], values["HOST_PR_ABBR"] = "glab", "MR"
            if (repo / ".gitlab/issue_templates/Default.md").exists():
                values["HOST_ISSUE_TEMPLATE"] = ".gitlab/issue_templates/Default.md"
            if (repo / ".gitlab/merge_request_templates/Default.md").exists():
                values["HOST_PR_TEMPLATE"] = ".gitlab/merge_request_templates/Default.md"
    head = run(["git", "-C", str(repo), "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
    if head.startswith("origin/"):
        values["MAIN_BRANCH"] = head[len("origin/"):]
    makefile = repo / "Makefile"
    if makefile.exists():
        targets = set(re.findall(r"^([a-zA-Z_-]+):", makefile.read_text(), re.M))
        if "test" in targets:
            values["TEST_CMD"] = "make test"
        if "lint" in targets:
            values["LINT_CMD"] = "make lint"
    return values


def config_path(repo: Path) -> Path:
    return CONFIG_DIR / f"{repo.name}.env"


def repo_here(cwd: Path):
    """The registered checkout that contains `cwd`, else None; `below` lists the projects under a workspace folder."""
    cwd = Path(cwd).resolve()
    repo_here.below = []
    for f in sorted(CONFIG_DIR.glob("*.env")):
        repo = read_config(f).get("REPO_PATH", "")
        if not repo:
            continue
        repo = Path(repo).resolve()
        if repo in (cwd, *cwd.parents):
            return repo
        if cwd in repo.parents:
            repo_here.below.append(f.stem)
    return None


def resolve_repo(arg) -> Path:
    """A checkout path, a project name that matches exactly one project file, or (None) the project of the current directory."""
    if arg is None:
        here = repo_here(Path.cwd())
        if here is None:
            names = ", ".join(repo_here.below) or ", ".join(p.stem for p in sorted(CONFIG_DIR.glob("*.env"))) or "none yet (run init <repo-path>)"
            sys.exit(f"not inside a registered project; name one: {names}")
        return here
    path = Path(arg).expanduser()
    if (path / ".git").exists():
        return path.resolve()
    hits = sorted(p for p in CONFIG_DIR.glob("*.env") if arg.lower() in p.stem.lower())
    exact = [p for p in hits if p.stem.lower() == arg.lower()]
    hits = exact or hits
    if len(hits) != 1:
        names = ", ".join(p.stem for p in sorted(CONFIG_DIR.glob("*.env"))) or "none yet (run init <repo-path>)"
        sys.exit(f"{arg!r} is neither a checkout nor exactly one project; projects: {names}")
    repo = Path(read_config(hits[0]).get("REPO_PATH", ""))
    if not (repo / ".git").exists():
        sys.exit(f"{hits[0]}: REPO_PATH {repo} is not a checkout")
    return repo


def read_config(path: Path):
    values = {}
    if not path.exists():
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def write_config(path: Path, values):
    lines = [
        f"# Values for the session briefs of {values['PROJECT_NAME']}, read by fill-brief.py.",
        "# One KEY=value per line. Replace every TODO; quotes are optional.",
        "",
    ]
    for key, help_text in PROJECT_KEYS:
        lines.append(f"# {help_text}")
        lines.append(f"{key}={values[key]}")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))


def set_line(text, key, value, help_text):
    """`text` with `key=value`: the last line that sets `key` replaced, else the key appended after a comment line.
    Every other line, line ending and comment stays exactly as it is."""
    lines = text.splitlines(keepends=True)
    for index in range(len(lines) - 1, -1, -1):
        raw = lines[index].strip()
        if raw and not raw.startswith("#") and "=" in raw and raw.split("=", 1)[0].strip() == key:
            ending = lines[index][len(lines[index].rstrip("\r\n")):]
            lines[index] = f"{key}={value}" + (ending or "\n")
            return "".join(lines)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += "\n"
    return "".join(lines) + ("\n" if lines else "") + f"# {help_text}\n{key}={value}\n"


def kit_git(*args):
    """Output of `git -C <kit checkout> <args>`, stripped; None when git is missing, times out or fails."""
    try:
        return subprocess.run(["git", "-C", str(KIT_PATH), *args], check=True, capture_output=True, text=True,
                              timeout=30).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return None


def kit_commit(rev):
    """The full sha of the commit `rev` names in the kit checkout; exits when it names none."""
    if not rev or rev.startswith("-"):
        sys.exit(f"--commit must be a commit of the kit checkout, is {rev!r}")
    sha = kit_git("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if not sha:
        sys.exit(f"{rev!r} is no commit of the kit checkout {KIT_PATH}")
    return sha


def require_kit_checkout(purpose):
    """Exits unless the kit this script lives in is the top of a git checkout: only then can a kit commit be told."""
    top = kit_git("rev-parse", "--show-toplevel")
    if top is None or Path(top).resolve() != KIT_PATH.resolve():
        sys.exit(f"{KIT_PATH} is not the top of a git checkout, so no kit commit can be told; clone the kit to {purpose}")


def kit_dirty():
    """Whether the kit checkout has uncommitted or untracked files under kit/: what bootstrap.sh copies, which no commit describes."""
    return bool(kit_git("status", "--porcelain", "--untracked-files=all", "--", "kit"))


def record_synced(path, commit):
    """Set KIT_SYNCED in the project file `path` to `commit` (default: the kit checkout's HEAD) and report old -> new."""
    if not path.exists():
        sys.exit(f"{path} does not exist; run init <repo-path> first")
    require_kit_checkout("record one")
    sha = kit_commit("HEAD" if commit is None else commit)
    if commit is None and kit_dirty():
        sys.exit(f"the kit checkout {KIT_PATH} has uncommitted changes under kit/: HEAD would not describe the files "
                 f"that were copied; commit them, or name the commit the copies come from with --commit <rev>")
    with open(path, newline="") as handle:
        text = handle.read()
    old = read_config(path).get(KIT_SYNCED, "")
    if old == sha:
        print(f"{path}: {KIT_SYNCED} already {sha[:7]}")
        return
    with open(path, "w", newline="") as handle:
        handle.write(set_line(text, KIT_SYNCED, sha, KIT_SYNCED_HELP))
    print(f"{path}: {KIT_SYNCED} {old[:7] if old else 'not recorded'} -> {sha[:7]}")


def kit_status_module():
    """kit-status.py, loaded when `update` needs it: the list of paths bootstrap.sh copies and the shape of a commit are
    defined there once (kit-status.py counts the same files for the `kit:` line)."""
    spec = importlib.util.spec_from_file_location("kit_status", HERE / "kit-status.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def kit_is_ancestor(old, new):
    try:
        return subprocess.run(["git", "-C", str(KIT_PATH), "merge-base", "--is-ancestor", old, new], capture_output=True,
                              timeout=30).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def update_facts(values, path):
    """Pin what the update session ports: KIT_SYNCED (the recorded commit, in full), KIT_HEAD (the kit checkout's HEAD, in
    full), KIT_HOST (github or gitlab) and KIT_PATH (this kit checkout) go into `values`. Exits with one line when there
    is nothing to port or the range cannot be told: no recorded KIT_SYNCED, no commit or no ancestor of HEAD, an unusable
    HOST_CLI, uncommitted changes under kit/, or no copied file changed. Never guesses a commit."""
    stem = values["PROJECT_FILE"]
    record = f"fill-brief.py synced {stem} --commit <rev>"
    recorded = values.get(KIT_SYNCED, "")
    if recorded in ("", TODO):
        sys.exit(f"{KIT_SYNCED} is not set in {path}: the update ports what changed in the kit since the commit the project's "
                 f"copied files come from, and never guesses it; record it with {record}")
    cli = values.get("HOST_CLI", TODO)
    if cli in ("", TODO):
        sys.exit(f"missing or TODO: HOST_CLI (edit {path})")
    ks = kit_status_module()
    if cli not in ks.KIT_HOST_DIRS:
        sys.exit(f"update needs HOST_CLI gh or glab, is {cli!r}: the kit copies a host directory only for those")
    require_kit_checkout("port from it")
    old = kit_git("rev-parse", "--verify", "--quiet", f"{recorded}^{{commit}}") if ks.KIT_SHA.fullmatch(recorded) else None
    if not old:
        sys.exit(f"{KIT_SYNCED} {recorded!r} is no commit of the kit checkout {KIT_PATH}; record the commit the project's "
                 f"copied files come from with {record}")
    head = kit_commit("HEAD")
    if kit_dirty():
        sys.exit(f"the kit checkout {KIT_PATH} has uncommitted changes under kit/: the update would port, and bootstrap.sh "
                 f"would copy, files that no commit describes; commit or stash them first")
    if not kit_is_ancestor(old, head):
        sys.exit(f"{KIT_SYNCED} {old[:7]} is not an ancestor of the HEAD {head[:7]} of the kit checkout {KIT_PATH}: the kit "
                 f"checkout is behind the recorded state or on another branch, so {old[:7]}..{head[:7]} is not what changed since")
    paths = ks.kit_copy_paths(cli)
    changed = kit_git("diff", "--name-only", "--no-renames", old, head, "--", *paths)
    if changed is None:
        sys.exit(f"could not compare {old[:7]} and {head[:7]} in the kit checkout {KIT_PATH}")
    if not changed:
        sys.exit(f"nothing to port: no file under {' or '.join(paths)} changed in the kit between {old[:7]} and {head[:7]}")
    # the session reads the range in the checkout the commits were checked in, whatever KIT_PATH of the project file says
    values.update({KIT_SYNCED: old, "KIT_HEAD": head, "KIT_HOST": ks.KIT_HOST_DIRS[cli].split("/")[1], "KIT_PATH": str(KIT_PATH)})


def missing(values, keys):
    return [k for k in keys if values.get(k, TODO) in ("", TODO)]


def merge_by_error(values):
    """Why the project's MERGE_BY is not usable, or ''."""
    if values["MERGE_BY"] in MERGE_BY_VALUES:
        return ""
    return f"MERGE_BY must be {' or '.join(MERGE_BY_VALUES)}, is {values['MERGE_BY']!r}"


def handover_error(values):
    """Why the project's HANDOVER is not usable, or '' (a missing value is left to the TODO check)."""
    value = values.get("HANDOVER", TODO)
    if value in ("", TODO) or value in HANDOVER_VALUES:
        return ""
    return f"HANDOVER must be {', '.join(repr(v) for v in HANDOVER_VALUES[:-1])} or {HANDOVER_VALUES[-1]!r}, is {value!r}"


def derive_chain(values):
    """The derived keys of the chain: CHAIN (relay or own) and NEXT_ISSUE (yes when the session itself picks the next issue)."""
    session = values["MERGE_BY"] == "session"
    return {"CHAIN": "relay" if session and values["HANDOVER"] in ("after merge", "none") else "own",
            "NEXT_ISSUE": "yes" if session and values["HANDOVER"] == "after merge" else "no"}


def resolve_conditionals(body, values):
    """Keep the branch of every `<!-- if KEY=value -->` block that the project's values select; blocks may nest,
    and a line is kept only when every block around it keeps the branch it stands in."""
    kept, stack = [], []  # per open block: [branch taken, else seen]
    for line in body.splitlines(keepends=True):
        marker = CONDITIONAL.fullmatch(line.rstrip("\n"))
        if marker is None:
            if MARKER.match(line):  # a marker with more text on its line
                sys.exit("unbalanced conditional marker in the brief")
            if all(taken for taken, _ in stack):
                kept.append(line)
            continue
        key, expected, otherwise = marker.groups()
        if key:
            if key not in values:
                sys.exit(f"conditional block on unknown key {key}")
            stack.append([values[key] == expected, False])
        elif not stack or (otherwise and stack[-1][1]):
            sys.exit("unbalanced conditional marker in the brief")
        elif otherwise:
            stack[-1] = [not stack[-1][0], True]
        else:
            stack.pop()
    if stack:
        sys.exit("unbalanced conditional marker in the brief")
    return "".join(kept)


def inbox_error(values):
    """Why INBOX_ISSUE is not usable, or '': once set, it is the bare issue number."""
    value = values.get("INBOX_ISSUE", TODO)
    if value in ("", TODO) or value.isdigit():
        return ""
    return f"INBOX_ISSUE must be the issue number without '#', is {value!r}"


UNUSABLE = {
    "triage": "triage needs MERGE_BY=session: a project whose maintainer merges has no inbox, its sessions post nothing",
    "outcome": "outcome needs MERGE_BY=session: a project whose maintainer merges has no outcome view, its sessions post nothing",
    "consolidate": "consolidate needs MERGE_BY=session: a project whose maintainer merges has no tracker of its own, its sessions post nothing",
}


def usable(kind, values):
    """Whether the project can use this brief: a project whose maintainer merges has no inbox to triage, no
    outcome to work and no tracker to consolidate."""
    return not (kind in UNUSABLE and values["MERGE_BY"] != "session")


def load_queue(values):
    """(Queue, source) of the project's Outcomes section; (None, '') for a project that merges by maintainer or whose
    checkout is not known yet."""
    repo = values.get("REPO_PATH", TODO)
    if values["MERGE_BY"] != "session" or repo in ("", TODO):
        return None, ""
    return outcomes.load(repo, values.get("MAIN_BRANCH", ""))


def derive_order(values):
    """How the next issue is picked: `maintainer`, `outcomes` (the roadmap has an Outcomes section) or `tier`."""
    if values["MERGE_BY"] == "maintainer":
        return "maintainer"
    return "outcomes" if load_queue(values)[0] is not None else "tier"


def outcome_error(values):
    """Why the outcome brief cannot be filled for values['OUTCOME'], or ''."""
    queue, source = load_queue(values)
    if queue is None:
        return (f"{values['REPO_PATH']} has no Outcomes section in docs/roadmap.md"
                f"{f' (read {source})' if source else ''}: outcomes need one with at least one '### <id>: <sentence>' heading, "
                f"see the docstring of {HERE / 'outcomes.py'}")
    return unknown_outcome(queue, source, values["OUTCOME"])


def unknown_outcome(queue, source, outcome_id):
    """Why `outcome_id` is not an outcome of the section, or ''."""
    if queue.outcome(outcome_id) is not None:
        return ""
    known = ", ".join(o.id for o in queue.outcomes) or "none"
    return f"no outcome {outcome_id!r} in the Outcomes section of {source}; outcomes: {known}"


def chain_options(args, values):
    """Check --outcome and --from-issue/--head/--base against the project and set their keys; exits with one line.
    An --outcome id the Outcomes section does not know only warns: the preference has ended, the brief carries none."""
    outcome_id = getattr(args, "outcome", None)
    if outcome_id is not None:
        if values["ORDER"] != "outcomes":
            sys.exit("--outcome needs MERGE_BY=session and an Outcomes section in docs/roadmap.md: the outcome ids come from it")
        if values["NEXT_ISSUE"] != "yes":
            sys.exit(f"--outcome needs HANDOVER 'after merge', is {values['HANDOVER']!r}: only that chain picks a next issue")
        problem = unknown_outcome(*load_queue(values), outcome_id)
        if problem:
            print(f"warning: {problem}; the brief carries no preferred outcome", file=sys.stderr)
        else:
            values["PREFER"], values["PREFERRED_OUTCOME"] = "yes", outcome_id
    facts = [getattr(args, key, None) for key in ("from_issue", "head", "base")]
    if facts.count(None) not in (0, 3):
        sys.exit("--from-issue, --head and --base go together: give all three or none")
    if facts[0] is None:
        return
    issue, head, base = facts
    if not re.fullmatch(r"[0-9]+", issue) or int(issue) < 1:
        sys.exit(f"--from-issue must be a positive issue number, is {issue!r}")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", head):
        sys.exit(f"--head must be a commit SHA of 7 to 40 hex characters, is {head!r}")
    if not re.fullmatch(r"[^\s`~^:?*\[\\]+", base) or base.startswith("-"):
        sys.exit(f"--base must be a branch name, is {base!r}")
    values.update(HANDOFF="yes", HANDOFF_ISSUE=str(int(issue)), HANDOFF_SHA=head, HANDOFF_BASE=base)


def brief_body(kind, values):
    """The brief below its separator, conditional blocks resolved, placeholders still in place."""
    if merge_by_error(values):
        sys.exit(merge_by_error(values))
    if not usable(kind, values):
        sys.exit(UNUSABLE[kind])
    if kind == "outcome" and outcome_error(values):
        sys.exit(outcome_error(values))
    return resolve_conditionals(BRIEFS[kind].read_text().split("\n---\n", 1)[1], values)


def names(text, key):
    return f"<{key}>" in text or f"{{{{{key}}}}}" in text


def fill(kind, values):
    brief = BRIEFS[kind]
    keys = table_keys(brief)
    body = brief_body(kind, values)
    gaps = [k for k in missing(values, keys) if k not in OPTION_KEYS or names(body, k)]
    if values["MERGE_BY"] != "session":
        gaps = [k for k in gaps if k not in MERGE_ONLY or names(body, k)]
    if gaps:
        sys.exit(f"missing or TODO: {', '.join(gaps)} (edit {config_path(Path(values['REPO_PATH']))})")
    if names(body, "INBOX_ISSUE") and inbox_error(values):
        sys.exit(inbox_error(values))
    for key in keys:
        if key in values:  # an option key without its option is in no kept block (checked above)
            body = body.replace(f"<{key}>", values[key]).replace(f"{{{{{key}}}}}", values[key])
    left = [k for k in keys if names(body, k)]
    if left:
        sys.exit(f"placeholders left after filling: {', '.join(left)}")
    return body.lstrip("\n")


def copy_to_clipboard(text):
    for tool in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(tool[0]):
            subprocess.run(tool, input=text, text=True, check=True)
            return tool[0]
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="write the project file with derived values and TODOs")
    p_init.add_argument("repo", nargs="?", default=".", help="the checkout to register; default: the current directory")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing project file")
    p_check = sub.add_parser("check", help="list keys that are still missing or TODO")
    p_check.add_argument("repo", nargs="?", help="project name or checkout; default: the project of the current directory")
    p_synced = sub.add_parser("synced", help="record the kit commit the project's copied files come from (KIT_SYNCED)")
    p_synced.add_argument("repo", nargs="?", help="project name or checkout; default: the project of the current directory")
    p_synced.add_argument("--commit", metavar="REV", help="the kit commit to record; default: HEAD of the kit checkout, which must have no uncommitted changes under kit/")
    for kind, number in (("issue", "issue_no"), ("maintainer", "pr_no"), ("triage", None), ("outcome", "outcome_id"), ("consolidate", None),
                           ("update", None)):
        p = sub.add_parser(kind, help=f"fill the {kind} brief")
        p.add_argument("repo", nargs="?", help="project name or checkout; default: the project of the current directory")
        if number:
            p.add_argument(number, type=str if kind == "outcome" else int)
        p.add_argument("--copy", action="store_true", help="copy the brief to the clipboard instead of printing it")
        p.add_argument("--out", help="write the brief to this file")
        if kind in ("issue", "maintainer"):
            p.add_argument("--milestone", help="milestone the next issue comes from, or 'none' (no milestone filter)")
            p.add_argument("--handover", choices=HANDOVER_VALUES,
                           help="the chain: 'after merge' (relay), 'after PR' (parallel) or 'none' (no successor)")
            p.add_argument("--outcome", help="the outcome the owner prefers, carried along the chain; needs HANDOVER 'after merge' and an Outcomes section")
        if kind == "issue":
            p.add_argument("--mode", choices=outcomes.MODES, default="implement",
                           help="how the issue is worked: implement (default), reconcile or check; the last two need an Outcomes section")
        if kind == "maintainer":
            p.add_argument("--from-issue", help="hand-over facts: the issue the PR closes or references (with --head and --base)")
            p.add_argument("--head", help="hand-over facts: the PR's head SHA as the session that last pushed left it (with --from-issue and --base)")
            p.add_argument("--base", help="hand-over facts: the PR's target branch as that session left it (with --from-issue and --head)")
    args = parser.parse_args(argv)
    if args.cmd == "init":
        repo = Path(args.repo).expanduser().resolve()
        if not (repo / ".git").exists():
            sys.exit(f"{repo} is not a git checkout")
    else:
        repo = resolve_repo(args.repo)
    path = config_path(repo)

    if args.cmd == "init":
        if path.exists() and not args.force:
            sys.exit(f"{path} exists; edit it, or run init --force to rebuild it from the checkout")
        values = derive(repo)
        write_config(path, values)
        todo = missing(values, [k for k, _ in PROJECT_KEYS])
        print(f"wrote {path}")
        print(f"fill in: {', '.join(todo)}" if todo else "no TODOs left")
        return

    if args.cmd == "synced":
        record_synced(path, args.commit)
        return

    values = {**{k: DEFAULTS.get(k, TODO) for k, _ in PROJECT_KEYS}, **read_config(path)}
    if handover_error(values):
        sys.exit(f"{path}: {handover_error(values)}")
    if args.cmd in ("issue", "maintainer"):
        if args.milestone:
            values["MILESTONE"] = args.milestone
        if args.handover:
            values["HANDOVER"] = args.handover
    # derived, set for every command: blocks on these keys always resolve
    values["MODE"] = getattr(args, "mode", "implement")
    values["ORDER"] = derive_order(values)
    values.update(derive_chain(values), HANDOFF="no", PREFER="no")
    values["PROJECT_FILE"] = path.stem  # the name that selects this project in fill-brief.py and kit-status.py, whatever PROJECT_NAME says
    if args.cmd == "check":
        if merge_by_error(values):
            sys.exit(f"{path}: {merge_by_error(values)}")
        todo = missing(values, [k for k, _ in PROJECT_KEYS])
        if values["MERGE_BY"] != "session":
            text = "".join(brief_body(kind, values) for kind in BRIEFS if usable(kind, values))
            todo = [k for k in todo if k not in MERGE_ONLY or names(text, k)]
        problem = inbox_error(values)
        if problem:
            sys.exit(f"{path}: {problem}")
        print(f"{path}: " + (f"fill in {', '.join(todo)}" if todo else "complete"))
        return

    if args.cmd == "issue":
        if args.mode != "implement" and values["ORDER"] != "outcomes":
            sys.exit(f"--mode {args.mode} needs MERGE_BY=session and an Outcomes section in docs/roadmap.md: the modes come from it")
        values["TASK"] = f"Issue #{args.issue_no}"
        chain_options(args, values)
    elif args.cmd == "maintainer":
        values["PR_NO"] = str(args.pr_no)
        chain_options(args, values)
    elif args.cmd == "update":
        update_facts(values, path)
    elif args.cmd == "outcome":
        values["OUTCOME"] = args.outcome_id
        values["OUTCOME_LABEL"] = values["OUTCOME_LABEL_PREFIX"] + args.outcome_id
    text = fill(args.cmd, values)

    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out} ({len(text)} bytes)", file=sys.stderr)
    if args.copy:
        tool = copy_to_clipboard(text)
        if tool:
            print(f"copied {len(text)} bytes to the clipboard with {tool}; paste into a new, empty chat in {repo}", file=sys.stderr)
        else:
            sys.exit("no clipboard tool found (pbcopy, wl-copy, xclip); use --out or print")
    if not args.out and not args.copy:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()

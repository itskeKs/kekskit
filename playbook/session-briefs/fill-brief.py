#!/usr/bin/env python3
"""Fill a session brief with a project's values.

The briefs in this folder start with a placeholder table. This script reads that table,
takes the values from a per-project file outside the repository
(~/.config/project-kit/briefs/<project>.env) and prints everything below the brief's `---`
with the placeholders filled in, optionally straight into the clipboard. Placeholders a
session fills at run time (such as <PR_NO> in the issue brief) are not in the table and stay.

    fill-brief.py init [<repo-path>]                    write the project file with derived values and TODOs
    fill-brief.py check [<project>]                     list keys that are still missing or TODO
    fill-brief.py issue [<project>] <issue-no> [--milestone T] [--handover "after merge"|"after PR"] [--mode implement|reconcile|check] [--copy]
    fill-brief.py maintainer [<project>] <pr-no> [--copy]
    fill-brief.py triage [<project>] [--copy]
    fill-brief.py consolidate [<project>] [--copy]
    fill-brief.py outcome [<project>] <outcome-id> [--copy]

<project> is a checkout path or a project name that matches one file in the config folder
(a unique part of the name is enough, e.g. "shop"). Left out, it is the project whose
checkout contains the current directory.

Values given on the command line win over the project file; the project file wins over the
derived defaults. Nothing here touches the repository.

The triage brief takes no number: it empties the project's inbox issue. A project with MERGE_BY=maintainer
has no inbox (its sessions post nothing), so `triage` refuses it.

The consolidate brief takes no number either: it reduces the project's open tier 3 issues once, on the owner's word, and
changes the tracker only after the owner's yes. A project with MERGE_BY=maintainer has no tracker of its own, so
`consolidate` refuses it as well.

The outcome brief works one outcome of the Outcomes section of the project's docs/roadmap.md (format:
outcomes.py) as the orchestrator, issue after issue. `outcome` refuses a project with MERGE_BY=maintainer,
a roadmap without that section and an id that is not one of its outcomes (it names the known ones).
`issue --mode` (default implement) tells the issue session how its issue is worked: build it, reconcile it
with what is already there, or run the integrated check of a parent; reconcile and check need a project
with an Outcomes section.

The briefs hold conditional blocks, each marker on a line of its own, no nesting:

    <!-- if MERGE_BY=maintainer -->
    text kept when the project file says MERGE_BY=maintainer
    <!-- else -->
    text kept for every other value (optional; without it nothing is kept)
    <!-- endif -->

A block may key on MERGE_BY (the project file), on ORDER or on MODE (both derived here, set for every
command). ORDER says how the next issue is picked: `maintainer` for MERGE_BY=maintainer, else `outcomes`
when the roadmap on origin/<MAIN_BRANCH> (else in the checkout) has an Outcomes section, else `tier`.
MODE is the `issue --mode` value, `implement` for every other command. `<PROJECT_FILE>`, in the outcome blocks
and the outcome brief, is the project file's name without `.env`: what fill-brief.py and kit-status.py select
the project by (kit-status.py takes a whole file name before a part of one), whatever PROJECT_NAME says.

The marker lines are dropped and one branch stays, so with MERGE_BY=session (the default, also for a
project file without the key), a roadmap without an Outcomes section and `--mode implement` a brief
renders exactly as it did before the blocks existed.
"""

import argparse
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
          "consolidate": HERE / "consolidate-session.md"}
CONFIG_DIR = Path(os.environ.get("PROJECT_KIT_CONFIG", Path.home() / ".config" / "project-kit")) / "briefs"
TODO = "TODO"
MERGE_BY_VALUES = ("session", "maintainer")
# with MERGE_BY=maintainer these need a value only where a brief still names them (INBOX_ISSUE: such a project posts nothing)
MERGE_ONLY = ("MERGE_METHOD", "LOCK_MAX", "INBOX_ISSUE")
CONDITIONAL = re.compile(
    r"^<!-- if (\w+)=(\w+) -->\n(.*?)^(?:<!-- else -->\n(.*?))?<!-- endif -->(?:\n|\Z)", re.M | re.S)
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
    ("MERGE_BY", "'session' (the issue session merges its own PR) or 'maintainer' (upstream: someone else merges; the session hands over and never merges)"),
    ("LOCAL_GATE", "gates the CI cannot run, or 'none'"),
    ("LOCK_MAX", "twice SUITE_DURATION plus 30 minutes, e.g. '34 minutes'"),
    ("MILESTONE", "default milestone for issue chains, or 'none'"),
    ("HANDOVER", "'after merge' (one issue at a time) or 'after PR' (parallel chain)"),
    ("INBOX_ISSUE", "number of the project's one standing inbox issue (label INBOX_LABEL), where findings that fit no bundle and no open issue are recorded; create it once, see onboarding.md"),
    ("INBOX_LABEL", "label of the inbox issue"),
    ("BUNDLE_LABEL", "label of the bundle issues, one open issue per class of defect"),
    ("TIER_1_LABEL", "label for tier 1, launch blocker"),
    ("TIER_2_LABEL", "label for tier 2, before launch"),
    ("TIER_3_LABEL", "label for tier 3, after launch"),
    ("OUTCOME_LABEL_PREFIX", "prefix of the label that puts an issue into an outcome (prefix + outcome id); used only when docs/roadmap.md has an Outcomes section"),
]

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


def missing(values, keys):
    return [k for k in keys if values.get(k, TODO) in ("", TODO)]


def merge_by_error(values):
    """Why the project's MERGE_BY is not usable, or ''."""
    if values["MERGE_BY"] in MERGE_BY_VALUES:
        return ""
    return f"MERGE_BY must be {' or '.join(MERGE_BY_VALUES)}, is {values['MERGE_BY']!r}"


def resolve_conditionals(body, values):
    """Keep the branch of every `<!-- if KEY=value -->` block that the project's values select."""
    def pick(match):
        key, expected, then, otherwise = match.groups()
        if key not in values:
            sys.exit(f"conditional block on unknown key {key}")
        return then if values[key] == expected else (otherwise or "")

    body = CONDITIONAL.sub(pick, body)
    if MARKER.search(body):
        sys.exit("unbalanced conditional marker in the brief")
    return body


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
    if queue.outcome(values["OUTCOME"]) is None:
        known = ", ".join(o.id for o in queue.outcomes) or "none"
        return f"no outcome {values['OUTCOME']!r} in the Outcomes section of {source}; outcomes: {known}"
    return ""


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
    gaps = missing(values, keys)
    if values["MERGE_BY"] != "session":
        gaps = [k for k in gaps if k not in MERGE_ONLY or names(body, k)]
    if gaps:
        sys.exit(f"missing or TODO: {', '.join(gaps)} (edit {config_path(Path(values['REPO_PATH']))})")
    if names(body, "INBOX_ISSUE") and inbox_error(values):
        sys.exit(inbox_error(values))
    for key in keys:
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
    for kind, number in (("issue", "issue_no"), ("maintainer", "pr_no"), ("triage", None), ("outcome", "outcome_id"), ("consolidate", None)):
        p = sub.add_parser(kind, help=f"fill the {kind} brief")
        p.add_argument("repo", nargs="?", help="project name or checkout; default: the project of the current directory")
        if number:
            p.add_argument(number, type=str if kind == "outcome" else int)
        p.add_argument("--copy", action="store_true", help="copy the brief to the clipboard instead of printing it")
        p.add_argument("--out", help="write the brief to this file")
        if kind == "issue":
            p.add_argument("--milestone", help="milestone the next issue comes from, or 'none'")
            p.add_argument("--handover", choices=["after merge", "after PR"], help="when the successor session starts")
            p.add_argument("--mode", choices=outcomes.MODES, default="implement",
                           help="how the issue is worked: implement (default), reconcile or check; the last two need an Outcomes section")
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

    values = {**{k: DEFAULTS.get(k, TODO) for k, _ in PROJECT_KEYS}, **read_config(path)}
    values["MODE"] = getattr(args, "mode", "implement")  # derived, set for every command: blocks on MODE and ORDER always resolve
    values["ORDER"] = derive_order(values)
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
        if args.milestone:
            values["MILESTONE"] = args.milestone
        if args.handover:
            values["HANDOVER"] = args.handover
    elif args.cmd == "maintainer":
        values["PR_NO"] = str(args.pr_no)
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

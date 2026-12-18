#!/usr/bin/env python3
"""Overview of the kit's session chains across all registered projects.

Reads the per-project files outside the repository (~/.config/project-kit/briefs/*.env, or
$PROJECT_KIT_CONFIG/briefs/*.env, the same files fill-brief.py uses) and, read-only, asks gh / glab
and git what is going on: open PRs/MRs with CI state and the latest kit marker from their comments,
open issues with their flags, the findings intake (issues created and closed in the last seven days,
open lines on the inbox issue, open bundles, open items per tier), the worktrees `<repo>-issue-N` /
`<repo>-review-N`, and the merge, acceptance, triage and consolidate locks in /tmp. A final section "Needs you"
collects what only the owner can resolve.

    kit-status.py [project ...] [--json] [--no-issues | --picker | --next] [--milestone NAME]
                  [--exclude-issue N] [--outcome ID]

Use --next for one compact next-issue decision, or --picker for full candidate data. Both read all
matching tier or maintainer candidates and their comments and set picker_ok only when selection data
is available. --milestone NAME overrides the registered filter for one project; "none" removes it.
--next accepts --exclude-issue N for a successor selection and --outcome ID, which prefers one outcome
of a project that works by outcomes (below). The decision always has the keys `preferred` and `outcomes`:
`preferred` is null without --outcome or when the project does not work by outcomes, else
{id (at most NEXT_TEXT characters), known, used, reason}: known is false when the id is not in the Outcomes
section, true otherwise; used is true when the pick is an issue of that outcome and false, with the reason
(unknown id, passed, held, nothing workable, a ship-together group that comes first), when the normal pick
stays. `outcomes` is null for a project without an Outcomes section (and when its view could not be
computed: `order` is then "outcomes" and picker_ok false), else the outcomes in the section's order, at
most NEXT_OUTCOMES of them (the total is counts.outcomes), each {id, sentence, release_critical, status,
state, open, closed, next, next_action}. `state` is passed, held (the outcome is on hold), in_progress (a
member issue is closed, has a PR, a worktree or an evidence record) or not_started; `status` is the one
of the full view; counts.outcome_states has the number of outcomes in each state over all of them, not only
the listed ones. The pick does not stop at an issue: the issue given with --exclude-issue and an open issue
that has a branch `issue-N` and no worktree (a leftover claim; counts.leftover_branches counts them, nothing
deletes one) are passed over like a blocked issue and the pick goes on; in the outcomes' order, where each is
named in `skipped` with its reason (also for a preferred pick), as in the tier order.

A project argument is the name of an env file (`shop` for shop.env, not for shop-site.env) or, when no file
has that name, a part of one (several arguments add up); without one all projects are read. Errors (auth,
network, missing CLI) are reported in the project's block and never stop the run. Optional keys in a
project file: GITLAB_HOST (otherwise taken from the checkout's
origin remote), MERGE_BY (`session`, the default, or `maintainer`: someone else merges, so only our own
open PRs are listed, as "Waiting for maintainer" with CI, review decision and whether others committed
to them, and only the owner's issues: assigned to the owner, or opened by the owner without an assignee).
Intake keys of a project file: INBOX_ISSUE (the inbox issue's number; the open lines are the unticked
`- [ ]` lines in its comments), INBOX_LABEL, BUNDLE_LABEL, TIER_1_LABEL, TIER_2_LABEL, TIER_3_LABEL (defaults
inbox, bundle, tier:1, tier:2, tier:3). What a project does not have yet shows as "not set up": no
INBOX_ISSUE, or labels that do not exist on the host. A project whose maintainer merges has no intake.
OUTCOME_LABEL_PREFIX (default `outcome:`) is the label prefix of the outcome an issue belongs to. A project
(MERGE_BY=session) whose docs/roadmap.md has an `## Outcomes` section (format: outcomes.py, next to this
script) also gets the outcome view: per outcome its status, issues and next action, the next issue to work
on and why earlier ones were skipped, the open issues that belong to no outcome, and the rule violations;
it needs one issue list per outcome label, a lookup of each issue the section names that no list holds, and
the open issues. When a call fails, `outcomes` is null and an error line says why; such a project gets no
pick by tier instead. In the text view the outcome block comes before the issue list. Without a section
nothing changes: no further call, the same text and JSON as before (only the --next decision has the keys
`preferred` and `outcomes`, both null).
Only evidence comments by the project's own accounts count: the login `gh` / `glab` is authenticated as, plus
the logins of OUTCOME_EVIDENCE_AUTHORS (optional, separated by commas or spaces); a comment in the evidence
format by anybody else is ignored. When the login cannot be read, `outcomes` is null and an error line says why.
KIT_SYNCED (optional, set by `fill-brief.py synced`) is the kit commit whose copied files the project carries; every
project block then ends with one line `kit: ...`: how many files under kit/common and the project's host directory
(kit/github/repo or kit/gitlab/repo), the files bootstrap.sh copies, changed in this kit checkout since that commit,
with their names, or that the copies are in sync, or that the commit is not recorded or not found. It is information: nothing under "Needs you", and a git failure
is a note. The JSON has the same facts as the project's `kit` object.
$PROJECT_KIT_LOCK_DIR replaces /tmp as the place of the lock directories.

Nothing here writes to a host, a repository or a lock.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
KIT_PATH = HERE.parent.parent  # the kit checkout this script lives in: the one whose files bootstrap.sh copies
sys.path.insert(0, str(HERE))  # outcomes.py lies next to this script, whatever the current directory is

import outcomes  # noqa: E402

ISSUE_CAP = 25  # open issues shown without a milestone, and issues whose comments are fetched
GITHUB_COMMENT_LIMIT = 100  # comments included by gh list and view
ORPHAN_HOURS = 24  # an issue worktree without PR/MR that idle for longer is an orphan claim
REMNANT_MINUTES = 30  # a lock naming a PR that is no longer open is a remnant after this long
DEFAULT_LOCK_MAX = 120
CALL_TIMEOUT = 45  # seconds per gh / glab / git call
WORKTREE_RE = re.compile(r"-(issue|review)-(\d+)$")
INTAKE_DAYS = 7  # the window of "issues created and closed"
DEFAULT_TIERS = ("tier:1", "tier:2", "tier:3")  # launch blocker, before launch, after launch
OUTCOME_LIMIT = 200  # issues listed per outcome label (and the page limit of the same list on GitLab)
OPEN_ISSUE_LIMIT = 1000  # open issues listed for the outcome view
OUTCOME_NOTES_CAP = 100  # issues whose notes are fetched one by one (GitLab); open issues first
OUTCOME_SHOWN = 5  # skipped candidates, unassigned issues and rules listed in the text block
NEXT_DETAILS = 5  # samples per diagnostic in the compact decision
NEXT_OUTCOMES = 25  # outcomes listed in the compact decision; counts.outcomes has the total
NEXT_TEXT = 200  # characters of free-form tracker text in the compact decision
FINISH_GROUP = "finishes ship-together group"  # start of outcomes.py's reason for the pick that completes a partly merged group
KIT_HOST_DIRS = {"gh": "kit/github/repo", "glab": "kit/gitlab/repo"}  # next to kit/common, what bootstrap.sh copies for that host
KIT_FILES_SHOWN = 8  # copied files named in the text line; the JSON has all of them
KIT_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
NOT_FOUND = re.compile(r"could not resolve to an issue|\b404\b", re.I)  # gh / glab: no such issue
# a keyword of a description (any case, optional colon) and the '#N' list after it on the same line: "#1", "#1 #2", "#1, #2 and #3"
REF_KEYWORD = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|references):?[ \t]+"
                         r"(#\d+\b(?:(?:[ \t]*,[ \t]*(?:and[ \t]+)?|[ \t]+and[ \t]+|[ \t]+)#\d+\b)*)", re.I)
OPEN_LINE = re.compile(r"^[ \t]*[-*][ \t]+\[ \](?:[ \t]|$)", re.M)  # an unticked line of the inbox: "- [ ] ..."

# ---------------------------------------------------------------------------------------------
# Pure helpers: parsing and classification (these are what tests/test_kit_status.py exercises)
# ---------------------------------------------------------------------------------------------


def parse_env(text: str) -> dict:
    """KEY=value lines; blank lines and # comments skipped; one pair of quotes around a value dropped."""
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def config_root() -> Path:
    return Path(os.environ.get("PROJECT_KIT_CONFIG", Path.home() / ".config" / "project-kit"))


def parse_lock_max(value, default: int = DEFAULT_LOCK_MAX) -> int:
    """Leading integer of '34 minutes' as minutes ('2 hours' as 120); missing or unparsable gives the default."""
    match = re.match(r"\s*(\d+)\s*(h|hours?)?\b", str(value or ""), re.I)
    if not match:
        return default
    minutes = int(match.group(1)) * (60 if match.group(2) else 1)
    return minutes if minutes > 0 else default


class Project(NamedTuple):
    stem: str
    name: str
    repo: str
    host_cli: str
    pr_abbr: str
    repo_path: str
    main_branch: str
    milestone: str  # "" when there is none
    lock_max: int
    gitlab_host: str
    merge_by: str = "session"  # "maintainer": someone else merges our PRs
    inbox_issue: str = ""  # number of the inbox issue; "" when the project has none yet
    inbox_label: str = "inbox"
    bundle_label: str = "bundle"
    tier_labels: tuple = DEFAULT_TIERS
    outcome_label_prefix: str = outcomes.DEFAULT_LABEL_PREFIX
    evidence_authors: tuple = ()  # logins besides the authenticated one whose evidence comments count
    kit_synced: str = ""  # the kit commit whose copied files the project carries; "" when it is not recorded


def project_from_env(env: dict, stem: str) -> Project:
    def value(key):
        found = env.get(key, "").strip()
        return "" if found.upper() == "TODO" else found

    host_cli = value("HOST_CLI") or "gh"
    milestone = value("MILESTONE")
    return Project(
        stem=stem,
        name=value("PROJECT_NAME") or stem,
        repo=value("REPO"),
        host_cli=host_cli,
        pr_abbr=value("HOST_PR_ABBR") or ("PR" if host_cli == "gh" else "MR"),
        repo_path=os.path.expanduser(value("REPO_PATH")),
        main_branch=value("MAIN_BRANCH"),
        milestone="" if milestone.lower() == "none" else milestone,
        lock_max=parse_lock_max(env.get("LOCK_MAX")),
        gitlab_host=value("GITLAB_HOST"),
        merge_by="maintainer" if value("MERGE_BY").lower() == "maintainer" else "session",
        inbox_issue=value("INBOX_ISSUE") if value("INBOX_ISSUE").isdigit() else "",
        inbox_label=value("INBOX_LABEL") or "inbox",
        bundle_label=value("BUNDLE_LABEL") or "bundle",
        tier_labels=tuple(value(f"TIER_{n}_LABEL") or DEFAULT_TIERS[n - 1] for n in (1, 2, 3)),
        outcome_label_prefix=value("OUTCOME_LABEL_PREFIX") or outcomes.DEFAULT_LABEL_PREFIX,
        evidence_authors=tuple(value("OUTCOME_EVIDENCE_AUTHORS").replace(",", " ").split()),
        kit_synced=value("KIT_SYNCED"),
    )


def projects_here(root: Path, cwd: Path) -> list:
    """Project file stems for `cwd`: the project whose REPO_PATH contains `cwd` (inside a checkout),
    else every project whose REPO_PATH lies under `cwd` (a workspace folder above several checkouts)."""
    cwd = Path(cwd).resolve()
    inside, below = [], []
    for f in sorted((Path(root) / "briefs").glob("*.env")):
        repo = parse_env(f.read_text()).get("REPO_PATH", "")
        if not repo:
            continue
        repo = Path(repo).resolve()
        if repo in (cwd, *cwd.parents):
            inside.append(f.stem)
        elif cwd in repo.parents:
            below.append(f.stem)
    return inside[:1] or below


def load_projects(root: Path, names=()) -> list:
    """Every `<root>/briefs/*.env`, or per name the file with exactly that name (case-insensitive) and, when there is
    none, those whose file name contains it. `shop` is `shop.env` alone even next to `shop-site.env`."""
    files = sorted((Path(root) / "briefs").glob("*.env"))
    if names:
        chosen = set()
        for name in (n.lower() for n in names):
            exact = [f for f in files if f.stem.lower() == name]
            chosen |= set(exact or [f for f in files if name in f.stem.lower()])
        files = [f for f in files if f in chosen]
    return [project_from_env(parse_env(f.read_text()), f.stem) for f in files]


def remote_host(url: str) -> str:
    """Host of a git remote URL: git@host:group/project.git, ssh://git@host:22/..., https://host/..."""
    url = url.strip()
    match = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)", url, re.I) or re.match(r"^(?:[^@/]*@)?([^/:]+):", url)
    return match.group(1) if match else ""


def lead(body: str) -> str:
    """The comment's first non-empty line without markdown decoration in front."""
    for line in (body or "").splitlines():
        line = line.strip()
        if line:
            return re.sub(r"^[#*_>`\s-]+", "", line)
    return ""


def first_line(body: str, limit: int = 200) -> str:
    for line in (body or "").splitlines():
        line = " ".join(line.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _body(comment) -> str:
    return comment if isinstance(comment, str) else (comment.get("body") or "")


_ROUND = re.compile(r"^round\s+(\d+)\b", re.I)
_NOT_MERGED = re.compile(r"^not merged\b", re.I)
_MERGED = re.compile(r"^Merged(?:\s+(?:after|as is)\b|[.:(!]|$)")
_BLOCKED = re.compile(r"^blocked:", re.I)


def classify_pr_comments(comments) -> dict:
    """Latest kit marker among a PR/MR's comments (oldest first): the newest comment that starts with
    'Not merged', 'Round <k>', 'Merged' or 'Blocked:'. Kind is one of not_merged, round, merged,
    blocked, none; `line` is the comment's first line, `round` the number k."""
    for comment in reversed(list(comments or [])):
        head = lead(_body(comment))
        found = None
        if _NOT_MERGED.match(head):
            found = {"kind": "not_merged", "round": None}
        elif _BLOCKED.match(head):
            found = {"kind": "blocked", "round": None}
        elif _MERGED.match(head):
            found = {"kind": "merged", "round": None}
        else:
            match = _ROUND.match(head)
            if match:
                found = {"kind": "round", "round": int(match.group(1))}
        if found:
            found["line"] = first_line(_body(comment))
            found["url"] = "" if isinstance(comment, str) else comment.get("url", "")
            return found
    return {"kind": "none", "round": None, "line": "", "url": ""}


def marker_label(marker) -> str:
    if not marker:
        return "unknown"
    kind = marker["kind"]
    if kind == "round":
        return f"Round {marker['round']}"
    if kind == "merged":
        return "Merged"
    if kind in ("not_merged", "blocked"):
        return marker["line"] or ("Not merged" if kind == "not_merged" else "Blocked:")
    return "no review yet"


_ASKS = re.compile(r"^owner decisions?\s+(needed|requested|required)\b")  # a question, not an answer


def _is_decision(comment) -> bool:
    head = lead(_body(comment)).lower()
    return (head.startswith("owner decision") and not _ASKS.match(head)) or head.startswith("decision:")


def _is_question(comment) -> bool:
    body = _body(comment)
    head = lead(body).lower()
    return head.startswith("questions before implementation") or "blocked: owner decision" in body.lower() or bool(_ASKS.match(head))


def issue_flags(comments, has_pr: bool, has_worktree: bool) -> dict:
    """Flags of an open issue from its comments (oldest first). `blocked`: the newest comment starting
    with 'Blocked:' has no later 'Owner decision' / '**Decision:**' comment. `question`: the newest
    'Questions before implementation' comment, or one containing 'Blocked: owner decision' (or opening
    with the older 'Owner decision needed'), has no later decision. `note` is the first line of the
    comment that blocks or asks."""
    comments = list(comments or [])
    last_decision = max((i for i, c in enumerate(comments) if _is_decision(c)), default=-1)
    last_blocked = max((i for i, c in enumerate(comments) if _BLOCKED.match(lead(_body(c)))), default=-1)
    last_question = max((i for i, c in enumerate(comments) if _is_question(c)), default=-1)
    blocked = last_blocked > last_decision
    question = last_question > last_decision
    at = max(last_blocked, last_question) if blocked or question else -1
    return {
        "pr": bool(has_pr),
        "blocked": blocked,
        "question": question,
        "in_progress": bool(has_worktree),
        "note": first_line(_body(comments[at])) if at >= 0 else "",
    }


def issue_refs(title: str, body: str, branch: str) -> list:
    """Issue numbers a PR/MR names: the number of a branch such as issue-N, every '#N' of the title, and in the
    description only the numbers a keyword names (REF_KEYWORD, e.g. 'Closes #12, #13 and #14'). A bare '#N' in the
    description is prose ('Out of scope: #20') and does not count: it must not start an outcome or hide an issue."""
    refs = {int(n) for n in re.findall(r"(?<![\w&/])#(\d+)\b", title or "")}
    for found in REF_KEYWORD.finditer(body or ""):
        refs |= {int(n) for n in re.findall(r"#(\d+)", found[1])}
    refs |= {int(n) for n in re.findall(r"(?:^|[/_-])issue[-_/]?(\d+)(?![\d])", branch or "")}
    return sorted(refs)


def count_open_lines(comments) -> int:
    """Open lines on the inbox: the unticked `- [ ]` lines in the comments (a ticked `- [x]` line is handled)."""
    return sum(len(OPEN_LINE.findall(_body(comment))) for comment in comments or [])


def tier_of(labels, tier_labels):
    """Index (0 = most urgent) of the most urgent tier label among `labels`, or None when there is none."""
    ranks = [tier_labels.index(name) for name in labels or [] if name in tier_labels]
    return min(ranks) if ranks else None


def intake_counts(issues, project) -> dict:
    """Open bundles and open items per tier over all open issues of the project (`issues`: dicts with
    'labels'). The inbox issue is no work item. An issue with several tier labels counts under the most
    urgent; `none` counts the work items without any."""
    tiers = {label: 0 for label in project.tier_labels}
    tiers["none"] = bundles = 0
    for found in issues:
        labels = found.get("labels") or []
        if project.inbox_label in labels:
            continue
        bundles += project.bundle_label in labels
        rank = tier_of(labels, project.tier_labels)
        tiers["none" if rank is None else project.tier_labels[rank]] += 1
    return {"bundles": bundles, "tiers": tiers}


def summarize_checks(entries) -> str:
    """GitHub statusCheckRollup entries (CheckRun and StatusContext) as green, red, pending or none."""
    red = pending = ok = False
    for entry in entries or []:
        if entry.get("__typename") == "StatusContext" or ("state" in entry and "status" not in entry):
            state = (entry.get("state") or "").upper()
            red |= state in ("FAILURE", "ERROR")
            pending |= state in ("PENDING", "EXPECTED", "")
            ok |= state == "SUCCESS"
            continue
        if (entry.get("status") or "").upper() != "COMPLETED":
            pending = True
            continue
        conclusion = (entry.get("conclusion") or "").upper()
        if conclusion in ("SUCCESS", "NEUTRAL", "SKIPPED"):
            ok |= conclusion == "SUCCESS"
        else:  # FAILURE, CANCELLED, TIMED_OUT, ACTION_REQUIRED, STARTUP_FAILURE, STALE
            red = True
    return "red" if red else "pending" if pending else "green" if ok else "none"


def summarize_pipeline(status) -> str:
    """GitLab pipeline status as green, red, pending or none."""
    status = (status or "").lower()
    if status in ("success", "success_with_warnings"):
        return "green"
    if status in ("failed", "canceled", "cancelled"):
        return "red"
    if status in ("", "skipped"):
        return "none"
    return "pending"  # created, waiting_for_resource, preparing, pending, running, scheduled, manual


def foreign_authors(authors, own) -> list:
    """Authors of a PR's commits that are not ours. `authors` holds one tuple of identifiers per commit author
    (a GitHub login, e-mail and name; a GitLab name and e-mail), `own` our identifiers; an author is ours when any
    of its identifiers matches one of ours, case-insensitively. Returns each foreign author's first identifier,
    sorted, once; an author without any identifier cannot be told apart and is skipped."""
    mine = {o.strip().casefold() for o in own if o and o.strip()}
    found = {}
    for identifiers in authors or []:
        known = [i.strip() for i in identifiers if i and i.strip()]
        if known and not any(i.casefold() in mine for i in known):
            found.setdefault(known[0].casefold(), known[0])
    return sorted(found.values(), key=str.casefold)


REVIEW_LABELS = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes requested", "REVIEW_REQUIRED": "review required"}


def waiting_label(pr) -> str:
    """What one of our PRs that waits for the maintainer shows next to its CI state: that the maintainer took it
    over, or its conflicts and review decision."""
    if pr.get("taken_over"):
        return "taken over by maintainer"
    parts = ["conflicts"] if pr.get("conflicts") else []
    review = REVIEW_LABELS.get((pr.get("review") or "").upper())
    if review:
        parts.append(review)
    return ", ".join(parts) or "waiting"


def _parse_time(text: str):
    text = (text or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def lock_state(info_text: str, now: datetime, lock_max: int, fallback=None, open_prs=None) -> dict:
    """State of a lock from its `info` file ('<pr-no> <iso-time>'). Stale when older than `lock_max`
    minutes; also when `open_prs` (a set of open PR numbers, if known) lacks the PR it names and it is
    older than 30 minutes. `fallback` (a datetime) stands in for an unreadable time."""
    text = (info_text or "").strip()
    match = re.match(r"^#?(\d+)\s+(\S+)", text)
    pr = int(match.group(1)) if match else None
    since = _parse_time(match.group(2)) if match else None
    note = ""
    if since is None and fallback is not None:
        since, note = fallback, "info unreadable, age from the directory"
    elif since is None:
        note = "info unreadable"
    age = max(0, int((now - since).total_seconds() // 60)) if since else None
    stale = age is not None and age > lock_max
    if stale:
        note = f"older than {lock_max} minutes"
    elif age is not None and pr is not None and open_prs is not None and pr not in open_prs and age > REMNANT_MINUTES:
        stale, note = True, f"names #{pr}, which is not open"
    return {
        "pr": pr,
        "since": since.strftime("%Y-%m-%dT%H:%M:%SZ") if since else None,
        "age_minutes": age,
        "stale": stale,
        "note": note,
        "info": text,
    }


def parse_worktrees(text: str) -> list:
    """`git worktree list --porcelain` as [{'path', 'head', 'branch'}]; branch is None when detached."""
    entries, current = [], None
    for line in text.splitlines():
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "head": "", "branch": None}
            entries.append(current)
        elif current is not None and line.startswith("HEAD "):
            current["head"] = line[len("HEAD "):]
        elif current is not None and line.startswith("branch "):
            ref = line[len("branch "):]
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    return entries


def fmt_hours(hours) -> str:
    return fmt_age(None if hours is None else hours * 60)


def fmt_age(minutes) -> str:
    if minutes is None:
        return "?"
    if minutes < 90:
        return f"{int(minutes)}m"
    if minutes < 48 * 60:
        return f"{int(minutes // 60)}h"
    return f"{int(minutes // 1440)}d"


def named_issues(queue) -> set:
    """Every issue number the Outcomes section names, wherever in a rule."""
    found = set(queue.placed) | set(queue.modes) | set(queue.requires) | set(queue.holds)
    found |= {n for required in queue.requires.values() for n in required}
    found |= {n for group in queue.together for n in group}
    found |= {n for children in queue.children.values() for n in children or ()}
    return found


def normalize_state(state) -> str:
    """GitHub OPEN / CLOSED and GitLab opened / closed as open or closed."""
    return "closed" if str(state or "").lower() == "closed" else "open"


KIND_ORDER = ["error", "stale_lock", "blocked", "question", "not_merged", "pr_blocked", "parked", "orphan", "rule", "unassigned",
              "chain_ended"]


def outcome_items(proj, running, add) -> None:
    """needs_you items of a project with an outcome view: its rule violations, the open issues no outcome has
    (once) and the end of the chain, computed from the pick instead of milestone and tiers."""
    view = proj["outcomes"]
    for violation in view["violations"]:
        add("rule", f"{violation['kind']}: {violation['text']}")
    if view["unassigned"]:
        first = view["unassigned"][0]
        add("unassigned", f"{len(view['unassigned'])} open issue(s) without an outcome are never picked: assign them (/kit queue);"
                          f" first #{first['number']} {first['title']}", first.get("url", ""))
    if not proj.get("picker_ok", True) or not proj.get("prs_ok") or proj.get("prs") or running:
        return
    pick = view["next"]
    if pick:
        add("chain_ended", f"nothing in progress, but next is #{pick['number']} {pick['title']} ({pick['outcome']}, {pick['mode']})",
            pick.get("url", ""))
    elif view["skipped"]:
        first = view["skipped"][0]
        what = f"#{first['number']} " if first["number"] else ""
        add("chain_ended", f"nothing workable: {first['outcome']}: {what}{first['reason']}")


def needs_you(projects) -> list:
    """What only the owner can resolve, across the per-project result dicts of collect_project:
    [{'project', 'kind', 'text', 'url'}], grouped by project, most urgent kind first."""
    items = []
    for proj in projects:
        name, abbr = proj["name"], proj.get("pr_abbr", "PR")
        found = []

        def add(kind, text, url=""):
            found.append({"project": name, "kind": kind, "text": text, "url": url})

        for error in proj.get("errors", []):
            add("error", error)
        for pr in proj.get("prs", []):
            label = f"{abbr} #{pr['number']} {pr['title']}"
            marker = pr.get("marker") or {}
            if marker.get("kind") == "not_merged":
                add("not_merged", f"{label}: {marker.get('line') or 'Not merged'}", pr.get("url", ""))
            elif marker.get("kind") == "blocked":
                add("pr_blocked", f"{label}: {marker.get('line') or 'Blocked:'}", pr.get("url", ""))
            if pr.get("parked"):
                add("parked", f"{label} is parked", pr.get("url", ""))
        for issue in proj.get("issues", []):
            flags = issue.get("flags", {})
            reason = flags.get("note") or ""
            if flags.get("blocked"):
                add("blocked", f"#{issue['number']} {issue['title']}" + (f": {reason}" if reason else ""), issue.get("url", ""))
            elif flags.get("question"):
                add("question", f"#{issue['number']} {issue['title']}: open owner question", issue.get("url", ""))
        for lock in proj.get("locks", []):
            if lock.get("stale"):
                age = fmt_age(lock.get("age_minutes"))
                add("stale_lock", f"{lock['name']} \"{lock.get('info', '')}\" is stale ({age}, {lock.get('note', '')})", lock["path"])
        if proj.get("prs_ok", True):
            for wt in proj.get("worktrees", []):
                idle = wt.get("idle_hours", wt.get("commit_age_hours"))
                if wt["kind"] == "issue" and not wt.get("pr") and idle is not None and idle > ORPHAN_HOURS:
                    add("orphan", f"worktree {wt['name']} has no {abbr} and has been idle for {fmt_hours(idle)}"
                                  f" (last commit {fmt_hours(wt.get('commit_age_hours') or idle)} ago): orphan claim", wt["path"])
        upstream = proj.get("merge_by") == "maintainer"  # our open PRs wait for the maintainer: no running chain
        running = [wt for wt in proj.get("worktrees", []) if wt["kind"] == "issue" and not (upstream and wt.get("pr"))]
        if "outcomes" in proj:  # works by outcomes; a view that could not be computed (None) picks nothing
            if proj["outcomes"] is not None:
                outcome_items(proj, running, add)
        elif (proj.get("picker_ok", True) and proj.get("milestone") and proj.get("prs_ok") and proj.get("issues_ok")
              and (upstream or not proj.get("prs")) and not running):
            free = [i for i in proj.get("issues", [])
                    if i.get("checked", True) and not any(i["flags"].get(k) for k in ("pr", "blocked", "question", "in_progress"))]
            untiered = []
            if not upstream:  # the next issue is picked by tier; the inbox and an issue without a tier are never picked
                tiers = tuple(proj.get("tier_labels") or DEFAULT_TIERS)
                free = [i for i in free if proj.get("inbox_label", "inbox") not in (i.get("labels") or [])]
                untiered = [i for i in free if tier_of(i.get("labels"), tiers) is None]
                free = sorted((i for i in free if tier_of(i.get("labels"), tiers) is not None),
                              key=lambda i: (tier_of(i.get("labels"), tiers), i["number"]))
            quiet = "nothing in progress" if upstream else f"no open {abbr} and nothing in progress"
            if free:
                add("chain_ended", f"{quiet}, but {len(free)} open unblocked issue(s), "
                                   f"next #{free[0]['number']} {free[0]['title']}", free[0].get("url", ""))
            elif untiered:
                add("chain_ended", f"{quiet}, but {len(untiered)} open unblocked issue(s) without a tier label, "
                                   f"which are never picked: tier them (first #{untiered[0]['number']} {untiered[0]['title']})",
                    untiered[0].get("url", ""))
        found.sort(key=lambda item: KIND_ORDER.index(item["kind"]))
        items.extend(found)
    return items


# ---------------------------------------------------------------------------------------------
# Collecting: gh / glab / git, read-only
# ---------------------------------------------------------------------------------------------


class ToolError(Exception):
    pass


_SLOTS = threading.BoundedSemaphore(16)  # concurrent child processes over all projects


def run_cmd(cmd, env_extra=None, timeout=CALL_TIMEOUT, ok_exit=(0,)) -> str:
    env = {**os.environ, "NO_COLOR": "1", "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0", **(env_extra or {})}
    try:
        with _SLOTS:
            proc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise ToolError(f"{cmd[0]} not found")
    except subprocess.TimeoutExpired:
        raise ToolError(f"{' '.join(cmd[:3])} timed out after {timeout}s")
    if proc.returncode not in ok_exit:
        text = " ".join((proc.stderr.strip() or proc.stdout.strip()).split())
        text = re.sub(r"^ERROR\s+", "", text)
        text = text[:160] or f"exit {proc.returncode}"
        raise ToolError(text if text.startswith(f"{cmd[0]}:") else f"{cmd[0]}: {text}")
    return proc.stdout


def run_json(cmd, env_extra=None):
    out = run_cmd(cmd, env_extra)
    try:
        return json.loads(out)
    except ValueError:
        raise ToolError(f"{cmd[0]}: unexpected output ({' '.join(out.split())[:80] or 'empty'})")


def _comment(body, created, url, author=""):
    return {"body": body or "", "created": created or "", "url": url or "", "author": author or ""}


def _login(data, key, cli):
    """The login in the answer of the host's "who am I" call, else a ToolError."""
    login = str((data or {}).get(key) or "").strip()
    if not login:
        raise ToolError(f"{cli}: no login in the answer for the authenticated user")
    return login


def _chronological(comments):
    return sorted(comments, key=lambda c: c["created"])


class GitHub:
    """gh: two bulk calls per project, comments and checks come with the lists."""

    def __init__(self, project):
        self.p = project
        parts = project.repo.rsplit("/", 2)
        self.api_host = ["--hostname", parts[0]] if len(parts) == 3 else []
        self.base = "repos/" + "/".join(parts[-2:])
        self.pr_limit = 20 if project.merge_by == "maintainer" else 100

    @staticmethod
    def _comments(raw):
        return _chronological([_comment(c.get("body"), c.get("createdAt"), c.get("url"), (c.get("author") or {}).get("login"))
                               for c in raw or []])

    def login(self):
        """The login that `gh` is authenticated as."""
        return _login(run_json(["gh", "api", "user", *self.api_host]), "login", "gh")

    def prs(self):
        if self.p.merge_by == "maintainer":
            return self.own_prs()
        data = run_json(["gh", "pr", "list", "-R", self.p.repo, "--state", "open", "--limit", str(self.pr_limit), "--json",
                         "number,title,headRefName,isDraft,labels,url,body,comments,statusCheckRollup"])
        return [{"number": d["number"], "title": d["title"], "branch": d["headRefName"], "draft": bool(d["isDraft"]),
                 "labels": [label["name"] for label in d.get("labels") or []], "url": d.get("url", ""),
                 "body": d.get("body") or "", "comments": self._comments(d.get("comments")),
                 "ci": summarize_checks(d.get("statusCheckRollup"))} for d in data]

    def own_prs(self):
        """MERGE_BY=maintainer: only our PRs; no comments (nobody posts markers), but the review decision,
        mergeability and the authors of the commits, which tell whether the maintainer has taken one over."""
        # 20, not 100: `commits` asks GitHub for up to 100 commits with up to 100 authors each per PR, and
        # 100 PRs of that exceed GraphQL's 500,000-node limit; 20 open PRs of our own is plenty.
        data = run_json(["gh", "pr", "list", "-R", self.p.repo, "--state", "open", "--author", "@me", "--limit", str(self.pr_limit), "--json",
                         "number,title,headRefName,isDraft,labels,url,body,statusCheckRollup,reviewDecision,mergeable,commits,author"])
        return [{"number": d["number"], "title": d["title"], "branch": d["headRefName"], "draft": bool(d["isDraft"]),
                 "labels": [label["name"] for label in d.get("labels") or []], "url": d.get("url", ""),
                 "body": d.get("body") or "", "comments": [], "ci": summarize_checks(d.get("statusCheckRollup")),
                 "author": (d.get("author") or {}).get("login", ""), "author_name": (d.get("author") or {}).get("name", ""),
                 "review": d.get("reviewDecision") or "", "conflicts": d.get("mergeable") == "CONFLICTING",
                 "commit_authors": [(a.get("login"), a.get("email"), a.get("name"))
                                    for commit in d.get("commits") or [] for a in commit.get("authors") or []]} for d in data]

    def issues(self):
        cmd = ["gh", "issue", "list", "-R", self.p.repo, "--state", "open", "--limit", "100", "--json",
               "number,title,labels,url,comments"]
        if self.p.milestone:
            cmd += ["--milestone", self.p.milestone]
        if self.p.merge_by == "maintainer":  # the owner's issues: assigned to the owner, or opened by the owner and not assigned
            data = {}
            for extra in (["--assignee", "@me"], ["--author", "@me", "--search", "no:assignee"]):
                data.update({d["number"]: d for d in run_json(cmd + extra)})
            data = [data[number] for number in sorted(data)]
        else:
            data = run_json(cmd)
        return [{"number": d["number"], "title": d["title"], "url": d.get("url", ""),
                 "labels": [label["name"] for label in d.get("labels") or []], "comments": self._comments(d.get("comments"))}
                for d in data]

    def paged(self, path):
        pages = run_json(["gh", "api", f"{self.base}/{path}", "--paginate", "--slurp", *self.api_host])
        if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
            raise ToolError("gh: expected a paginated list")
        return [item for page in pages for item in page]

    def candidate_issues(self):
        path = "issues?state=open&per_page=100"
        title = self.p.milestone
        if self.p.milestone:
            milestones = self.paged("milestones?state=all&per_page=100")
            milestone = next((m for m in milestones if m["title"] == self.p.milestone), None)
            if milestone is None:
                milestone = next((m for m in milestones if str(m["number"]) == self.p.milestone), None)
            if milestone is None:
                raise ToolError(f"gh: no milestone found with the title or number '{self.p.milestone}'")
            path += f"&milestone={milestone['number']}"
            title = milestone["title"]
        login = self.login() if self.p.merge_by == "maintainer" else None
        found = []
        for issue in self.paged(path):
            if "pull_request" in issue:
                continue  # the repository issues endpoint also lists PRs
            if login:
                assignees = [a["login"] for a in issue.get("assignees") or []]
                author = (issue.get("user") or {}).get("login")
                if login not in assignees and (assignees or author != login):
                    continue
            found.append({"number": issue["number"], "title": issue["title"], "url": issue.get("html_url", ""),
                          "labels": [label["name"] for label in issue.get("labels") or []],
                          "comments": None if issue["comments"] else []})
        return found, title

    def candidate_comments(self, number):
        raw = self.paged(f"issues/{number}/comments?per_page=100")
        return _chronological([_comment(c.get("body"), c.get("created_at"), c.get("html_url"), (c.get("user") or {}).get("login"))
                               for c in raw])

    def complete_pr(self, pr, picker=False):
        if picker:
            pr["comments"] = self.candidate_comments(pr["number"])

    # Intake: the whole project, not the milestone view of issues(); each call is one number of the intake block.
    def open_issue_labels(self):
        data = run_json(["gh", "issue", "list", "-R", self.p.repo, "--state", "open", "--limit", "1000", "--json", "number,labels"])
        return [{"number": d["number"], "labels": [label["name"] for label in d.get("labels") or []]} for d in data]

    def label_names(self):
        return {d["name"] for d in run_json(["gh", "label", "list", "-R", self.p.repo, "--limit", "1000", "--json", "name"])}

    def count_issues(self, state, field, since):
        stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        return len(run_json(["gh", "issue", "list", "-R", self.p.repo, "--state", state, "--search", f"{field}:>={stamp}",
                             "--limit", "1000", "--json", "number"]))

    def inbox_comments(self, number):
        data = run_json(["gh", "issue", "view", str(number), "-R", self.p.repo, "--json", "comments"])
        return self._comments(data.get("comments"))

    # Outcomes: issues of any state with their comments, the evidence of an outcome is a comment.
    OUTCOME_FIELDS = "number,title,state,labels,url,comments,stateReason"

    def _outcome_issue(self, d):
        state = normalize_state(d.get("state"))
        return {"number": d["number"], "title": d["title"], "url": d.get("url", ""), "state": state,
                "dropped": state == "closed" and str(d.get("stateReason") or "").upper() == "NOT_PLANNED",  # closed, never merged
                "labels": [label["name"] for label in d.get("labels") or []], "comments": self._comments(d.get("comments"))}

    def label_issues(self, label):
        return [self._outcome_issue(d) for d in run_json(["gh", "issue", "list", "-R", self.p.repo, "--state", "all", "--label", label,
                                                          "--limit", str(OUTCOME_LIMIT), "--json", self.OUTCOME_FIELDS])]

    def find_issue(self, number):
        """One issue as label_issues() lists it, or None when the host does not know the number."""
        try:
            data = run_json(["gh", "issue", "view", str(number), "-R", self.p.repo, "--json", self.OUTCOME_FIELDS])
        except ToolError as exc:
            if NOT_FOUND.search(str(exc)):
                return None
            raise
        return self._outcome_issue(data)

    def open_issues(self):
        data = run_json(["gh", "issue", "list", "-R", self.p.repo, "--state", "open", "--limit", str(OPEN_ISSUE_LIMIT), "--json", "number,title,labels,url"])
        return [{"number": d["number"], "title": d["title"], "url": d.get("url", ""),
                 "labels": [label["name"] for label in d.get("labels") or []]} for d in data]


CI_QUERY = "query($path: ID!) { project(fullPath: $path) { mergeRequests(state: opened, first: 100) { nodes { iid headPipeline { status } } } } }"


class GitLab:
    """glab api: the lists say how many user notes an item has, notes are fetched only for those;
    the CI state of all open MRs comes from one GraphQL call (REST per MR as the fallback)."""

    def __init__(self, project, host):
        self.p = project
        self.env = {"GITLAB_HOST": host} if host else {}
        self.base = f"projects/{quote(project.repo, safe='')}"
        self.pr_limit = 100

    def api(self, path):
        return run_json(["glab", "api", f"{self.base}/{path}"], self.env)

    @staticmethod
    def _note(n):
        return _comment(n.get("body"), n.get("created_at"), f"#note_{n.get('id')}", (n.get("author") or {}).get("username"))

    def login(self):
        """The username that `glab` is authenticated as."""
        return _login(run_json(["glab", "api", "user"], self.env), "username", "glab")

    def notes(self, path, full=False):
        """User notes of an MR or issue, oldest first. Status reads the 100 newest entries."""
        if full:
            raw = self.paged(f"{path}/notes?sort=asc&order_by=created_at", pages=None)
        else:
            raw = self.api(f"{path}/notes?sort=desc&order_by=created_at&per_page=100")
        return _chronological([self._note(n) for n in raw if not n.get("system")])

    def ci_map(self):
        data = run_json(["glab", "api", "graphql", "-f", f"query={CI_QUERY}", "-f", f"path={self.p.repo}"], self.env)
        nodes = (((data.get("data") or {}).get("project") or {}).get("mergeRequests") or {}).get("nodes")
        if nodes is None:
            raise ToolError("glab: no merge request data in the GraphQL answer")
        return {int(n["iid"]): summarize_pipeline((n.get("headPipeline") or {}).get("status")) for n in nodes}

    def prs(self):
        own = self.p.merge_by == "maintainer"  # only our MRs; no notes, but commit authors and approval, fetched by complete_pr
        raw = self.api(f"merge_requests?state=opened&per_page={self.pr_limit}" + ("&scope=created_by_me" if own else ""))
        try:
            ci = self.ci_map()
        except ToolError:
            ci = {}  # complete_pr asks the single MR instead
        found = [{"number": d["iid"], "title": d["title"], "branch": d["source_branch"],
                  "draft": bool(d.get("draft") or d.get("work_in_progress")), "labels": list(d.get("labels") or []),
                  "url": d.get("web_url", ""), "body": d.get("description") or "",
                  "comments": [] if own or not d.get("user_notes_count") else None, "ci": ci.get(d["iid"])} for d in raw]
        if own:
            for pr, d in zip(found, raw):
                pr.update({"author": (d.get("author") or {}).get("username", ""), "author_name": (d.get("author") or {}).get("name", ""),
                           "conflicts": bool(d.get("has_conflicts")), "commit_authors": None, "review": None})
        return found

    def issues(self, full=False):
        path = "issues?state=opened&order_by=created_at&sort=desc"
        if self.p.milestone:
            path += f"&milestone={quote(self.p.milestone, safe='')}"

        def fetch(query):
            return self.paged(query, pages=None) if full else self.api(query + "&per_page=100")

        if self.p.merge_by == "maintainer":  # the owner's issues: assigned to the owner, or opened by the owner and not assigned
            data = {}
            for extra in ("&scope=assigned_to_me", "&scope=created_by_me&assignee_id=None"):
                data.update({d["iid"]: d for d in fetch(path + extra)})
            raw = [data[number] for number in sorted(data)]
        else:
            raw = fetch(path + ("&scope=all" if full else ""))
        return [{"number": d["iid"], "title": d["title"], "url": d.get("web_url", ""), "labels": list(d.get("labels") or []),
                 "comments": [] if not d.get("user_notes_count") else None} for d in raw]

    def candidate_issues(self):
        return self.issues(full=True), self.p.milestone

    def candidate_comments(self, number):
        return self.notes(f"issues/{number}", full=True)

    def paged(self, path, pages=10):
        """Entries of a list endpoint, 100 per page. With pages=None, read to the end."""
        found = []
        for page in count(1):
            part = self.api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            if not isinstance(part, list):
                raise ToolError("glab: expected a paginated list")
            found += part
            if len(part) < 100 or page == pages:
                break
        return found

    # Intake: the whole project, not the milestone view of issues().
    def open_issue_labels(self):
        return [{"number": d["iid"], "labels": list(d.get("labels") or [])} for d in self.paged("issues?state=opened")]

    def label_names(self):
        return {d["name"] for d in self.paged("labels")}

    def count_issues(self, state, field, since):
        stamp = quote(since.strftime("%Y-%m-%dT%H:%M:%SZ"), safe="")
        if field == "created":
            return len(self.paged(f"issues?scope=all&created_after={stamp}"))
        closed = self.paged(f"issues?scope=all&state=closed&updated_after={stamp}")  # GitLab has no closed_after
        return sum(1 for d in closed if (_parse_time(d.get("closed_at")) or since - timedelta(days=1)) >= since)

    def inbox_comments(self, number):
        raw = self.paged(f"issues/{number}/notes?sort=asc&order_by=created_at")
        return _chronological([self._note(n) for n in raw if not n.get("system")])

    # Outcomes: issues of any state; notes are fetched afterwards for those that have user notes (comments None).
    @staticmethod
    def _outcome_issue(d):
        return {"number": d["iid"], "title": d["title"], "url": d.get("web_url", ""), "state": normalize_state(d.get("state")),
                "labels": list(d.get("labels") or []), "comments": [] if not d.get("user_notes_count") else None}

    def label_issues(self, label):
        return [self._outcome_issue(d) for d in self.paged(f"issues?labels={quote(label, safe='')}&state=all", OUTCOME_LIMIT // 100)]

    def find_issue(self, number):
        """One issue as label_issues() lists it, or None when the host does not know the number."""
        try:
            data = self.api(f"issues/{number}")
        except ToolError as exc:
            if NOT_FOUND.search(str(exc)):
                return None
            raise
        return self._outcome_issue(data)

    def open_issues(self):
        return [{"number": d["iid"], "title": d["title"], "url": d.get("web_url", ""), "labels": list(d.get("labels") or [])}
                for d in self.paged("issues?state=opened", OPEN_ISSUE_LIMIT // 100)]

    def complete_pr(self, pr, picker=False):
        """Fetch what prs() left open (None): the notes and, without the GraphQL answer, the pipeline."""
        failure = None
        if pr["comments"] is None:
            try:
                pr["comments"] = self.notes(f"merge_requests/{pr['number']}", full=picker)
            except ToolError as exc:
                failure = exc
        if pr["ci"] is None:
            try:
                mr = self.api(f"merge_requests/{pr['number']}")
                pr["ci"] = summarize_pipeline((mr.get("head_pipeline") or mr.get("pipeline") or {}).get("status"))
            except ToolError as exc:
                failure = failure or exc
        if pr.get("commit_authors", []) is None:
            try:
                commits = self.api(f"merge_requests/{pr['number']}/commits?per_page=100")
                pr["commit_authors"] = [(c.get("author_name"), c.get("author_email")) for c in commits]
            except ToolError as exc:
                failure = failure or exc
        if pr.get("review", "") is None:
            try:
                pr["review"] = "APPROVED" if self.api(f"merge_requests/{pr['number']}/approvals").get("approved") else ""
            except ToolError as exc:
                failure = failure or exc
        if failure:
            raise failure

    def issue_comments(self, number):
        return self.notes(f"issues/{number}")


def make_host(project):
    if project.host_cli == "gh":
        return GitHub(project)
    host = project.gitlab_host
    if not host and project.repo_path:
        try:
            host = remote_host(run_cmd(["git", "-C", project.repo_path, "remote", "get-url", "origin"]))
        except ToolError:
            host = ""
    return GitLab(project, host)


def git_identity(project) -> list:
    """The name and e-mail git commits under in the project's checkout: what our own commits carry."""
    found = []
    if not project.repo_path or not os.path.isdir(project.repo_path):
        return found
    for key in ("user.name", "user.email"):
        try:
            found.append(run_cmd(["git", "-C", project.repo_path, "config", key]).strip())
        except ToolError:
            pass
    return found


def collect_worktrees(project, now):
    if not project.repo_path or not os.path.isdir(project.repo_path):
        raise ToolError(f"REPO_PATH {project.repo_path or '(not set)'} is not a directory")
    found = []
    for wt in parse_worktrees(run_cmd(["git", "-C", project.repo_path, "worktree", "list", "--porcelain"])):
        match = WORKTREE_RE.search(os.path.basename(wt["path"].rstrip("/")))
        if not match:
            continue
        commit_ts = activity_ts = None
        if os.path.isdir(wt["path"]):
            try:
                commit_ts = float(run_cmd(["git", "-C", wt["path"], "log", "-1", "--format=%ct"]).strip() or "nan")
            except (ToolError, ValueError):
                commit_ts = None
            try:
                gitdir = run_cmd(["git", "-C", wt["path"], "rev-parse", "--absolute-git-dir"]).strip()
                stamps = [os.stat(os.path.join(gitdir, name)).st_mtime for name in ("index", "HEAD")
                          if os.path.exists(os.path.join(gitdir, name))]
                activity_ts = max(stamps) if stamps else None
            except (ToolError, OSError):
                activity_ts = None
        commit_age = (now.timestamp() - commit_ts) / 3600 if commit_ts and commit_ts == commit_ts else None
        newest = max((t for t in (commit_ts, activity_ts) if t and t == t), default=None)
        idle = (now.timestamp() - newest) / 3600 if newest else None
        found.append({"path": wt["path"], "name": os.path.basename(wt["path"].rstrip("/")), "kind": match.group(1),
                      "number": int(match.group(2)), "branch": wt["branch"], "missing": not os.path.isdir(wt["path"]),
                      "commit_age_hours": round(commit_age, 1) if commit_age is not None else None,
                      "idle_hours": round(idle, 1) if idle is not None else None, "pr": None})
    return found


def collect_locks(project, now, lock_dir, open_prs=None):
    locks = []
    pattern = os.path.join(glob.escape(lock_dir), glob.escape(project.name) + "-*.lock")
    for path in sorted(glob.glob(pattern)):
        try:
            info = Path(path, "info").read_text()
        except OSError:
            info = ""
        try:
            fallback = datetime.fromtimestamp(os.stat(path).st_mtime, timezone.utc)
        except OSError:
            fallback = None
        name = os.path.basename(path)[len(project.name) + 1:]
        # a triage or consolidate lock names the inbox issue, not a PR: only its age can make it stale
        state = lock_state(info, now, project.lock_max, fallback=fallback, open_prs=None if name in ("triage.lock", "consolidate.lock") else open_prs)
        locks.append({"name": os.path.basename(path)[len(project.name) + 1:], "path": path, **state})
    return locks


def collect_intake(project, host, now) -> dict:
    """The findings-intake numbers of a project. Never raises: a call that fails leaves its number None and adds
    a note. `not_set_up` names what the project does not have yet: the inbox (no INBOX_ISSUE), the bundle label,
    the tier labels (none of the three exists on the host)."""
    out = {"days": INTAKE_DAYS, "created": None, "closed": None, "inbox": None, "bundles": None, "tiers": None,
           "not_set_up": [], "notes": []}

    def attempt(what, call):
        try:
            return call()
        except ToolError as exc:
            out["notes"].append(f"intake {what}: {exc}")
            return None

    since = now - timedelta(days=INTAKE_DAYS)
    out["created"] = attempt("created", lambda: host.count_issues("all", "created", since))
    out["closed"] = attempt("closed", lambda: host.count_issues("closed", "closed", since))
    if project.inbox_issue:
        comments = attempt(f"inbox #{project.inbox_issue}", lambda: host.inbox_comments(project.inbox_issue))
        if comments is not None:
            out["inbox"] = {"issue": int(project.inbox_issue), "open_lines": count_open_lines(comments)}
    else:
        out["not_set_up"].append("inbox")
    names = attempt("labels", host.label_names)
    issues = attempt("open issues", host.open_issue_labels)
    if names is not None:
        if project.bundle_label not in names:
            out["not_set_up"].append("bundles")
        if not any(label in names for label in project.tier_labels):
            out["not_set_up"].append("tiers")
    if issues is not None and names is not None:
        counts = intake_counts(issues, project)
        if "bundles" not in out["not_set_up"]:
            out["bundles"] = counts["bundles"]
        if "tiers" not in out["not_set_up"]:
            out["tiers"] = counts["tiers"]
    return out


def kit_copy_paths(host_cli) -> list:
    """The paths of the kit checkout that bootstrap.sh copies into a project of this host: kit/common and the host's directory
    (kit/<host>/repo). fill-brief.py update reads the same list, so the two never disagree on what a project carries."""
    return ["kit/common"] + ([KIT_HOST_DIRS[host_cli]] if host_cli in KIT_HOST_DIRS else [])


def collect_kit(project, notes, kit_path=None) -> dict:
    """How far the files the project copied from the kit are behind the kit checkout: the files changed under kit/common and
    the project's host directory (kit/<host>/repo) since the commit KIT_SYNCED names. Never raises: a failing git call is a note and the state
    `unavailable`. state: not_recorded, unknown_commit (not a commit of the checkout), in_sync, changed, unavailable."""
    kit_path = kit_path or KIT_PATH
    paths = kit_copy_paths(project.host_cli)
    out = {"state": "not_recorded", "synced": project.kit_synced, "paths": paths, "files": [],
           "record": f"fill-brief.py synced {project.stem} --commit <rev>"}
    if not project.kit_synced:
        return out
    try:
        found = ""
        if KIT_SHA.fullmatch(project.kit_synced):  # exit 1 without output: no such commit; any other failure is unavailable
            found = run_cmd(["git", "-C", str(kit_path), "rev-parse", "--verify", "--quiet", f"{project.kit_synced}^{{commit}}"],
                            ok_exit=(0, 1)).strip()
        if not found:
            out["state"] = "unknown_commit"
            return out
        names = run_cmd(["git", "-C", str(kit_path), "diff", "--name-only", "-z", "--no-renames", found, "HEAD", "--", *paths])
    except (ToolError, OSError) as exc:
        out["state"] = "unavailable"
        notes.append(f"kit copies not compared: {exc}")
        return out
    out["files"] = sorted(name for name in names.split("\0") if name)
    out["state"] = "changed" if out["files"] else "in_sync"
    return out


def settle(jobs, errors, describe) -> tuple:
    """({key: result}, failures) of `jobs` ({future: key}); each failed call is an error line `describe(key): reason`."""
    found, failures = {}, 0
    for job in concurrent.futures.as_completed(list(jobs)):
        key = jobs[job]
        try:
            found[key] = job.result()
        except Exception as exc:  # a malformed answer must not take the project's other blocks down
            errors.append(f"{describe(key)}: {exc if isinstance(exc, ToolError) else f'{type(exc).__name__}: {exc}'}")
            failures += 1
    return found, failures


def start_outcome_fetch(pool, host, project, queue) -> dict:
    """Submit the first calls of the outcome view: the issues of every outcome label and the open issues."""
    return {"labels": {pool.submit(host.label_issues, label): label
                       for label in (project.outcome_label_prefix + found.id for found in queue.outcomes)},
            "open": {pool.submit(host.open_issues): "open"}}


def finish_outcome_fetch(pool, host, queue, started, errors, notes, picker=False):
    """(issues, open_issues) for outcomes.evaluate(), or None after an error line when a call failed. Looks up the issues
    the section names that no label list holds (missing: the host does not know the number) and fetches the notes of
    GitLab issues that have some; a failed notes call is an error line and leaves that issue's comments unchecked."""
    by_label, failures = settle(started["labels"], errors, lambda label: f"outcome issues {label}")
    listed, more = settle(started["open"], errors, lambda _: "open issue list")
    if failures or more:
        return None
    if picker and len(listed["open"]) >= OPEN_ISSUE_LIMIT:
        errors.append(f"open issue list: may be incomplete at the {OPEN_ISSUE_LIMIT}-issue limit")
        return None
    issues = {}
    for label, found in sorted(by_label.items()):
        if len(found) >= OUTCOME_LIMIT:
            if picker:
                errors.append(f"outcome issues {label}: may be incomplete at the {OUTCOME_LIMIT}-issue limit")
                return None
            notes.append(f"outcome issues {label}: the first {OUTCOME_LIMIT} are listed, there may be more")
        for issue in found:
            issues.setdefault(issue["number"], issue)
    wanted = sorted(named_issues(queue) - set(issues))
    looked, failures = settle({pool.submit(host.find_issue, number): number for number in wanted}, errors,
                              lambda number: f"outcome issue #{number}")
    if failures:
        return None
    for number in wanted:
        issues[number] = looked[number] or {"number": number, "title": "", "url": "", "state": "closed", "labels": [],
                                            "comments": None, "missing": True}
    pending = sorted((n for n, issue in issues.items() if not issue.get("missing")
                      and (issue["comments"] is None or (picker and len(issue["comments"]) >= GITHUB_COMMENT_LIMIT))),
                     key=lambda n: (issues[n]["state"] != "open", -n))
    if not picker and len(pending) > OUTCOME_NOTES_CAP:
        notes.append(f"outcome issues: comments fetched for {OUTCOME_NOTES_CAP} of {len(pending)} issues that have some (capped)")
        pending = pending[:OUTCOME_NOTES_CAP]
    if not pending:
        return issues, listed["open"]
    comments = host.candidate_comments if picker else host.issue_comments
    fetched, failures = settle({pool.submit(comments, number): number for number in pending}, errors,
                               lambda number: f"outcome issue #{number}")
    if picker and failures:
        return None
    for number, comments in fetched.items():
        issues[number]["comments"] = comments
    return issues, listed["open"]


def evidence_authors(host, project, errors):
    """The logins whose evidence comments count: the one the CLI is authenticated as plus OUTCOME_EVIDENCE_AUTHORS.
    None after an error line when the login cannot be read: nothing is then taken for evidence."""
    try:
        login = host.login()
    except ToolError as exc:
        errors.append(f"outcome evidence authors: {exc}")
        return None
    return {login, *project.evidence_authors}


def outcome_flags(issues, prs, worktrees) -> None:
    """The flags of every open issue of the outcome view, as for the milestone issues: PR links from the open PRs'
    refs and the issue worktrees. None where the comments are not known; closed issues have none."""
    claimed = {wt["number"] for wt in worktrees if wt["kind"] == "issue"}
    for number, issue in issues.items():
        if issue["state"] != "open" or issue["comments"] is None:
            issue["flags"] = None
            continue
        linked = sorted({pr["number"] for pr in prs if number in pr["refs"]}
                        | {wt["pr"] for wt in worktrees if wt["kind"] == "issue" and wt["number"] == number and wt["pr"]})
        issue["flags"] = {**issue_flags(issue["comments"], bool(linked), number in claimed), "pr_numbers": linked}


def new_result(project):
    return {"name": project.name, "repo": project.repo, "host_cli": project.host_cli, "pr_abbr": project.pr_abbr,
            "main_branch": project.main_branch, "milestone": project.milestone or None, "lock_max_minutes": project.lock_max,
            "merge_by": project.merge_by, "waiting": [],
            "tier_labels": list(project.tier_labels), "inbox_label": project.inbox_label, "bundle_label": project.bundle_label,
            "intake": None, "kit": None,
            "errors": [], "notes": [], "prs": [], "issues": [], "worktrees": [], "locks": [],
            "prs_ok": False, "issues_ok": False}


def collect_project(project, now, include_issues=True, lock_dir="/tmp", picker=False, next_only=False, exclude_issue=None, prefer=None):
    """Everything for one project. Never raises: problems land in result['errors']."""
    res = new_result(project)
    if picker:
        res["picker_ok"] = False
    errors = res["errors"]
    milestone_title = project.milestone
    try:
        milestone_title = _collect(project, now, include_issues, lock_dir, res, picker)
    except Exception as exc:  # a bug or surprise in one project must not hide the others
        errors.append(f"{type(exc).__name__}: {exc}")
    if next_only:
        return compact_next(project, res, milestone_title, exclude_issue, prefer)
    res["kit"] = collect_kit(project, res["notes"])
    return res


def _collect(project, now, include_issues, lock_dir, res, picker):
    errors, abbr = res["errors"], project.pr_abbr
    remote = True
    if project.host_cli not in ("gh", "glab"):
        errors.append(f"HOST_CLI must be gh or glab, is '{project.host_cli}'")
        remote = False
    elif not project.repo:
        errors.append("REPO is missing in the project file")
        remote = False
    elif not shutil.which(project.host_cli):
        errors.append(f"{project.host_cli} not found in PATH")
        remote = False

    queue = source = None
    milestone_title = project.milestone
    if remote and include_issues and project.merge_by != "maintainer":  # only these projects can work by outcomes
        queue, source = outcomes.load(project.repo_path, project.main_branch)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        wt_future = pool.submit(collect_worktrees, project, now)
        host = make_host(project) if remote else None
        pr_future = pool.submit(host.prs) if remote else None
        issue_future = None
        if remote and include_issues and (not picker or queue is None):
            issue_future = pool.submit(host.candidate_issues if picker else host.issues)
        intake_future = (pool.submit(collect_intake, project, host, now)
                         if remote and include_issues and not picker and project.merge_by != "maintainer" else None)
        outcome_start = start_outcome_fetch(pool, host, project, queue) if queue is not None else None

        worktrees = []
        try:
            worktrees = wt_future.result()
        except (ToolError, OSError) as exc:
            errors.append(str(exc))

        prs = []
        if pr_future:
            try:
                prs = pr_future.result()
                res["prs_ok"] = True
                if picker and len(prs) >= host.pr_limit:
                    errors.append(f"{abbr} list: may be incomplete at the {host.pr_limit}-item limit")
            except ToolError as exc:
                errors.append(f"{abbr} list: {exc}")
        issues = []
        if issue_future:
            try:
                found = issue_future.result()
                if picker:
                    found, milestone_title = found
                issues = sorted(found, key=lambda i: i["number"])
                res["issues_ok"] = True
            except ToolError as exc:
                errors.append(f"issue list: {exc}")

        if intake_future:
            res["intake"] = intake_future.result()
            res["notes"] += res["intake"].pop("notes")

        if res["issues_ok"] and project.milestone and not issues:
            res["notes"].append(f"milestone '{project.milestone}' has no open issues (or the name is misspelled)")
        shown = issues
        if not picker and issues and not project.milestone and len(issues) > ISSUE_CAP:
            more = "+" if len(issues) >= 100 else ""
            res["notes"].append(f"showing the newest {ISSUE_CAP} of {len(issues)}{more} open issues (capped)")
            shown = issues[-ISSUE_CAP:]
        to_fetch = [i for i in shown if i["comments"] is None]
        if not picker and len(to_fetch) > ISSUE_CAP:
            res["notes"].append(f"comments fetched for {ISSUE_CAP} of {len(to_fetch)} issues that have some (capped)")
            to_fetch = to_fetch[:ISSUE_CAP]

        pr_jobs = {pool.submit(host.complete_pr, pr, picker): pr for pr in prs
                   if (pr["comments"] is None or pr["ci"] is None or pr.get("commit_authors", []) is None
                       or pr.get("review", "") is None
                       or (picker and len(pr["comments"]) >= GITHUB_COMMENT_LIMIT))}
        issue_jobs = {}
        if to_fetch:
            comments = host.candidate_comments if picker else host.issue_comments
            issue_jobs = {pool.submit(comments, i["number"]): i for i in to_fetch}
        for job in concurrent.futures.as_completed(list(pr_jobs) + list(issue_jobs)):
            try:
                result = job.result()
                if job in issue_jobs:
                    issue_jobs[job]["comments"] = result
            except ToolError as exc:
                target = pr_jobs.get(job)
                errors.append(f"{abbr} #{target['number']}: {exc}" if target else f"issue #{issue_jobs[job]['number']}: {exc}")
        fetched = finish_outcome_fetch(pool, host, queue, outcome_start, errors, res["notes"], picker) if outcome_start else None

    upstream = project.merge_by == "maintainer"
    own = set(git_identity(project)) if upstream else set()
    for pr in prs:
        pr["ci"] = pr["ci"] or "unknown"
        found_comments = pr.pop("comments")
        if upstream:  # our PR waits for the maintainer: no kit markers, but who else committed to it
            pr["foreign_authors"] = foreign_authors(pr.pop("commit_authors", None) or [], own | {pr.get("author"), pr.get("author_name")})
            pr["taken_over"] = bool(pr["foreign_authors"])
            pr["review"] = pr.get("review") or ""
            pr["marker"], pr["marker_label"] = None, waiting_label(pr)
        else:
            pr["marker"] = classify_pr_comments(found_comments) if found_comments is not None else None
            pr["marker_label"] = marker_label(pr["marker"])
        pr["parked"] = "parked" in [label.lower() for label in pr["labels"]]
        pr["refs"] = issue_refs(pr["title"], pr.pop("body"), pr["branch"])
    res["prs"] = sorted(prs, key=lambda p: p["number"])
    if upstream:
        res["waiting"] = [pr["number"] for pr in res["prs"]]

    open_numbers = {pr["number"] for pr in prs}
    for wt in worktrees:
        if wt["kind"] == "review":
            wt["pr"] = wt["number"] if wt["number"] in open_numbers else None
        else:
            linked = [pr["number"] for pr in prs if (wt["branch"] and pr["branch"] == wt["branch"]) or wt["number"] in pr["refs"]]
            wt["pr"] = linked[0] if linked else None
    res["worktrees"] = worktrees

    issue_worktrees = {wt["number"] for wt in worktrees if wt["kind"] == "issue"}
    for issue in shown:
        linked = sorted({pr["number"] for pr in prs if issue["number"] in pr["refs"]}
                        | {wt["pr"] for wt in worktrees if wt["kind"] == "issue" and wt["number"] == issue["number"] and wt["pr"]})
        found_comments = issue.pop("comments")
        issue["pr_numbers"] = linked
        issue["checked"] = found_comments is not None
        issue["flags"] = issue_flags(found_comments or [], bool(linked), issue["number"] in issue_worktrees)
    res["issues"] = shown

    res["locks"] = collect_locks(project, now, lock_dir, open_numbers if res["prs_ok"] else None)

    if queue is None:
        if picker:
            res["picker_ok"] = res["issues_ok"] and res["prs_ok"] and not errors
        return milestone_title
    res["outcomes"] = None  # the project works by outcomes; None until the view is computed (never a tier pick instead)
    if fetched is not None and not res["prs_ok"]:
        res["notes"].append("outcomes not evaluated: the PR list is unknown")
    elif fetched is not None and (not picker or not errors) and (authors := evidence_authors(host, project, errors)) is not None:
        outcome_issues, open_issues = fetched
        outcome_flags(outcome_issues, res["prs"], worktrees)
        res["outcomes"] = outcomes.evaluate(queue, outcome_issues, open_issues, label_prefix=project.outcome_label_prefix,
                                            tier_labels=project.tier_labels, inbox_label=project.inbox_label, pr_abbr=abbr, source=source,
                                            evidence_authors=authors)
    if picker:
        res["picker_ok"] = res["outcomes"] is not None and not errors
    return milestone_title


# ---------------------------------------------------------------------------------------------
# Next-issue decision and output
# ---------------------------------------------------------------------------------------------


def clip(text: str, width: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[: width - 1] + "…"


def roadmap_issue_order(roadmap, milestone):
    """Positions of issue references in the configured milestone's Markdown lists."""
    if not milestone:
        return {}
    marker = milestone.casefold()
    scope_depth = None
    milestones_depth = None
    order = {}
    for line in roadmap.splitlines():
        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            depth, name = len(heading[1]), heading[2].casefold()
            if scope_depth is not None and depth <= scope_depth:
                scope_depth = None
            if milestones_depth is not None and depth <= milestones_depth:
                milestones_depth = None
            if name == "milestones":
                milestones_depth = depth
            title = re.sub(r"^\d+[.)]?\s+", "", name)
            if marker in (name, title, title.partition(":")[0].strip()):
                scope_depth = depth
            continue
        item = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$", line)
        if not item:
            continue
        label, _, refs = item[1].partition(":")
        if scope_depth is not None:
            refs = item[1]
        elif milestones_depth is None or label.strip().casefold() != marker:
            continue
        for number in re.findall(r"(?<![\w&/])#(\d+)\b|/issues/(\d+)\b", refs):
            order.setdefault(int(number[0] or number[1]), len(order))
    return order


def running_chain(result):
    """One running issue claim without a PR, or an active PR in a session-merge project. A parked PR is not
    active: only the owner releases it, so no chain is at work on it."""
    claims = [wt["number"] for wt in result["worktrees"] if wt["kind"] == "issue" and not wt["pr"]]
    if claims:
        return {"kind": "issue", "number": min(claims)}
    if result["merge_by"] == "session":
        for pr in result["prs"]:
            if not pr.get("parked") and (pr["marker"] or {}).get("kind") not in ("not_merged", "merged"):
                return {"kind": "pr", "number": pr["number"]}
    return None


def next_tier_issue(project, result, milestone_title, exclude_issue, leftover, counts):
    roadmap = outcomes.read_roadmap(project.repo_path)[0] if milestone_title else ""
    positions = roadmap_issue_order(roadmap, milestone_title)
    upstream = project.merge_by == "maintainer"
    eligible = []
    for issue in result["issues"]:
        number, flags = issue["number"], issue["flags"]
        if number == exclude_issue:
            continue
        if not upstream and project.inbox_label in issue["labels"]:
            counts["inbox"] += 1
            continue
        tier = 0 if upstream else tier_of(issue["labels"], project.tier_labels)
        if tier is None:
            counts["untiered"] += 1
        reasons = [key for key in ("pr", "blocked", "question", "in_progress") if flags[key]]
        if number in leftover:
            reasons.append("leftover_branch")
        for reason in reasons:
            counts[reason] += 1
        if tier is not None and not reasons:
            eligible.append(((tier, positions.get(number, len(positions)), number), issue))
    return {**min(eligible, key=lambda row: row[0])[1], "mode": "implement"} if eligible else None


def next_item(item, keys):
    """Project a picker row, limiting free-form tracker text but keeping exact issue URLs."""
    return {key: clip(item[key], NEXT_TEXT) if key in ("title", "reason", "text") else item[key]
            for key in keys if key in item}


def started_issues(result) -> set:
    """Numbers of the issues that have an open PR/MR (one naming them) or an issue worktree."""
    return {number for pr in result["prs"] for number in pr["refs"]} | {wt["number"] for wt in result["worktrees"] if wt["kind"] == "issue"}


def outcome_state(outcome, started) -> str:
    """What the owner sees of an outcome: passed; held (it is on hold); in_progress (a member issue is closed, has a PR or
    a worktree, or has an evidence record); else not_started. `status` stays the one of the full view."""
    if outcome["status"] == "passed":
        return "passed"
    if outcome["hold"] is not None:
        return "held"
    begun = any(item["state"] == "closed" or item["evidence"] or item["number"] in started for item in outcome["issues"])
    return "in_progress" if begun else "not_started"


def next_outcomes(view, result) -> list:
    """The outcomes of the view in the section's order, the first NEXT_OUTCOMES of them, one short row each."""
    started = started_issues(result)
    return [{"id": outcome["id"], "sentence": clip(outcome["sentence"], NEXT_TEXT), "release_critical": outcome["release_critical"],
             "status": outcome["status"], "state": outcome_state(outcome, started),
             "open": sum(item["state"] == "open" for item in outcome["issues"]),
             "closed": sum(item["state"] == "closed" for item in outcome["issues"]),
             "next": outcome["next"], "next_action": clip(outcome["next_action"], NEXT_TEXT)}
            for outcome in view["outcomes"][:NEXT_OUTCOMES]]


def outcome_state_counts(view, result) -> dict:
    """How many of ALL the outcomes of the view are in each state (the list of the decision holds only the first few)."""
    started = started_issues(result)
    found = dict.fromkeys(("passed", "held", "in_progress", "not_started"), 0)
    for outcome in view["outcomes"]:
        found[outcome_state(outcome, started)] += 1
    return found


def passed_over(leftover, exclude_issue) -> dict:
    """Issue number -> why the pick goes past it: the issue just handled (--exclude-issue), or an issue that has a branch
    `issue-N` and no worktree, a leftover claim of a session that ended (nothing here deletes it)."""
    found = {number: f"leftover branch issue-{number} without a worktree" for number in leftover}
    if exclude_issue is not None:
        found[exclude_issue] = "excluded: the issue just handled (--exclude-issue)"
    return found


def skipped_entry(outcome_id, item, reason) -> dict:
    return {"outcome": outcome_id, "number": item["number"], "title": item["title"], "reason": reason}


def next_pick(view, passed):
    """(pick, skipped) of the outcome view with the issues of `passed` passed over as a blocked issue is: each is named in
    `skipped` with its reason and the pick goes on to the next workable issue (the walk of outcomes.py, so every other skip
    rule and the wording of the pick's reason hold). The view itself is not changed."""
    pick, skipped = view["next"], view["skipped"]
    if pick is None or pick["number"] not in passed:
        return pick, skipped
    marked = [{**outcome, "issues": [{**item, "skip": passed[item["number"]] if item["state"] == "open" and item["skip"] is None
                                      and item["number"] in passed else item["skip"]} for item in outcome["issues"]]}
              for outcome in view["outcomes"]]
    found, skipped = outcomes._walk(marked)
    if pick["reason"].startswith(FINISH_GROUP) and all(entry["number"] != pick["number"] for entry in skipped):
        skipped = [skipped_entry(pick["outcome"], pick, passed[pick["number"]]), *skipped]  # a group's pick comes from outside the walk
    return found, skipped


def preferred_pick(view, outcome_id, normal, passed):
    """(pick, "", passed over) for the outcome the owner prefers: its first workable issue that is not passed over (the
    outcome view's own skip rules hold), built like the normal pick; else (None, why the preference cannot be used, passed
    over). The third item lists, as skipped rows, the workable issues of that outcome that were passed over on the way. A
    partly merged ship-together group is finished first, whatever the preference: its pick (`normal`) stays, and counts as
    the preferred outcome's when the group belongs to it."""
    outcome = next((o for o in view["outcomes"] if o["id"] == outcome_id), None)
    if outcome is None:
        return None, f"no outcome {outcome_id} in the Outcomes section", []
    if outcome["status"] == "passed":
        return None, "the outcome has passed", []
    if outcome["hold"] is not None:
        return None, "the outcome is on hold " + (f"until {outcome['hold']}" if outcome["hold"] else "until the owner's word"), []
    workable = [i for i in outcome["issues"] if i["state"] == "open" and i["skip"] is None]
    item, skipped = None, []
    for candidate in workable:
        if candidate["number"] not in passed:
            item = candidate
            break
        skipped.append(skipped_entry(outcome_id, candidate, passed[candidate["number"]]))
    if item is None:
        why = f"#{workable[0]['number']}: {passed[workable[0]['number']]}" if workable else outcome["next_action"]
        return None, f"nothing workable: {why}", skipped
    if normal and normal["reason"].startswith(FINISH_GROUP):
        return ((normal, "", skipped) if normal["outcome"] == outcome_id
                else (None, f"#{normal['number']} {normal['reason']}, which comes first", []))
    return {"number": item["number"], "title": item["title"], "url": item["url"], "outcome": outcome_id, "mode": item["mode"],
            "children": list(item["children"]), "reason": f"first workable issue of the preferred outcome {outcome_id}"}, "", skipped


def compact_next(project, result, milestone_title, exclude_issue, prefer=None):
    """One bounded decision, independent of the number of scanned candidates. `prefer`: the id of the outcome to work
    first in a project that works by outcomes."""
    view = result.get("outcomes")
    order = "outcomes" if "outcomes" in result else ("maintainer" if project.merge_by == "maintainer" else "tier")
    decision = {"project": project.stem, "name": project.name, "repo": project.repo, "host_cli": project.host_cli,
                "pr_abbr": project.pr_abbr, "merge_by": project.merge_by, "milestone": result["milestone"],
                "picker_ok": False, "running": None, "order": order, "preferred": None, "outcomes": None, "next": None}
    if prefer is not None and order == "outcomes":  # not known to be wrong: nothing can be checked without the view
        decision["preferred"] = {"id": clip(prefer, NEXT_TEXT), "known": True, "used": False, "reason": "the outcome view is not available (see errors)"}
    errors = result["errors"]
    counts = {"errors": 0}
    pick = None
    if result["picker_ok"] and not errors:
        try:
            branches = run_cmd(["git", "-C", project.repo_path, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/issue-*"])
        except (ToolError, OSError) as exc:
            errors.append(f"issue branches: {exc}")
        else:
            claims = {wt["number"] for wt in result["worktrees"] if wt["kind"] == "issue"}
            leftover = {int(m[1]) for branch in branches.splitlines() if (m := re.fullmatch(r"issue-(\d+)", branch))} - claims
            decision["picker_ok"] = True
            decision["running"] = running_chain(result)
            if view is not None:
                passed = passed_over(leftover, exclude_issue)
                pick, skipped = next_pick(view, passed)
                if prefer is not None:
                    chosen, reason, extra = preferred_pick(view, prefer, pick, passed)
                    known = any(outcome["id"] == prefer for outcome in view["outcomes"])
                    decision["preferred"] = {"id": clip(prefer, NEXT_TEXT), "known": known, "used": chosen is not None, "reason": clip(reason, NEXT_TEXT)}
                    pick = chosen or pick
                    seen = {(entry["outcome"], entry["number"]) for entry in skipped}
                    skipped = skipped + [entry for entry in extra if (entry["outcome"], entry["number"]) not in seen]
                decision["outcomes"] = next_outcomes(view, result)
                counts.update({kind: len(view[kind]) for kind in ("outcomes", "unassigned", "violations")})
                counts["skipped"] = len(skipped)
                counts["leftover_branches"] = len(leftover & {item["number"] for outcome in view["outcomes"] for item in outcome["issues"]
                                                              if item["state"] == "open"})
                counts["outcome_states"] = outcome_state_counts(view, result)
                decision["skipped"] = [next_item(row, ("number", "outcome", "reason")) for row in skipped[:NEXT_DETAILS]]
                decision["violations"] = [next_item(row, ("kind", "text")) for row in view["violations"][:NEXT_DETAILS]]
            else:
                counts.update(dict.fromkeys(("inbox", "untiered", "pr", "blocked", "question", "in_progress", "leftover_branch"), 0))
                counts["leftover_branches"] = len(leftover & {issue["number"] for issue in result["issues"]})
                pick = next_tier_issue(project, result, milestone_title, exclude_issue, leftover, counts)
    if pick:
        decision["next"] = next_item(pick, ("number", "title", "url", "mode", "outcome", "reason"))
    counts["errors"] = len(errors)
    decision["counts"] = counts
    decision["errors"] = [clip(error, NEXT_TEXT) for error in sorted(errors)[:NEXT_DETAILS]]
    return decision


def intake_lines(intake) -> list:
    """The lines of the intake block; `?` for a number whose call failed, `not set up` for what the project lacks."""
    def number(value):
        return "?" if value is None else str(value)

    missing = intake["not_set_up"]
    lines = [f"issues created {number(intake['created'])}, closed {number(intake['closed'])} in the last {intake['days']} days"]
    if "inbox" in missing:
        lines.append("inbox: not set up")
    elif intake["inbox"] is None:
        lines.append("inbox: ?")
    else:
        count = intake["inbox"]["open_lines"]
        lines.append(f"inbox #{intake['inbox']['issue']}: {count} open line{'' if count == 1 else 's'}")
    if "bundles" in missing:
        lines.append("bundles: not set up")
    else:
        lines.append(f"bundles: {number(intake['bundles'])} open")
    if "tiers" in missing:
        lines.append("tiers: not set up")
    elif intake["tiers"] is None:
        lines.append("tiers: ?")
    else:
        lines.append("tiers (open): " + ", ".join(f"{label} {count}" for label, count in intake["tiers"].items()))
    return lines


def kit_line(kit) -> str:
    """The one line about the kit copies of a project, or '' (state unavailable: the note says why)."""
    state, synced = kit["state"], kit["synced"]
    if state == "not_recorded":
        return f"kit: sync commit not recorded ({kit['record']})"
    if state == "unknown_commit":
        return f"kit: sync commit {clip(synced, 20)} not found in the kit checkout ({kit['record']})"
    if state == "in_sync":
        return f"kit: copies in sync with {synced[:7]}"
    if state == "changed":
        files, count = kit["files"], len(kit["files"])
        names = ", ".join(files[:KIT_FILES_SHOWN]) + (f", +{count - KIT_FILES_SHOWN} more" if count > KIT_FILES_SHOWN else "")
        return f"kit: {count} copied file{'' if count == 1 else 's'} changed since {synced[:7]}: {names}"
    return ""


def outcome_detail(item) -> str:
    """What an issue line of the outcome block says: why an open issue waits, else its evidence, else that it is workable."""
    evidence = (item["evidence"] or {}).get("effective", "")
    if item["state"] == "open":
        return item["skip"] or evidence or "workable"
    return "unknown issue" if item["state"] == "unknown" else f"evidence {evidence}" if evidence else "no evidence"


def outcome_lines(view) -> list:
    """The outcome block: per outcome one line and, while it is not passed, one line per issue; then the pick, the
    candidates skipped before it, the unassigned issues and the rule violations (at most OUTCOME_SHOWN of each)."""
    def more(entries):
        return [f"... and {len(entries) - OUTCOME_SHOWN} more"] if len(entries) > OUTCOME_SHOWN else []

    lines = []
    for position, outcome in enumerate(view["outcomes"], 1):
        critical = " [release-critical]" if outcome["release_critical"] else ""
        lines.append(f"{position}. {outcome['id']}{critical}  {outcome['status']}  {clip(outcome['next_action'], 70)}")
        if outcome["status"] != "passed":
            lines += [f"     #{i['number']:<5} {i['mode']:<9} {i['state']:<7} {clip(outcome_detail(i), 44):<44}  {clip(i['title'], 34)}"
                      for i in outcome["issues"]]
    pick = view["next"]
    lines.append(f"Next: #{pick['number']} ({pick['outcome']}, {pick['mode']})  {clip(pick['title'], 50)}" if pick else "Next: none")
    if view["skipped"]:
        lines.append(f"Skipped ({len(view['skipped'])})")
        lines += [f"  {e['outcome']}: " + (f"#{e['number']} {clip(e['title'], 36)}: " if e["number"] else "") + clip(e["reason"], 80)
                  for e in view["skipped"][:OUTCOME_SHOWN]] + more(view["skipped"])
    if view["unassigned"]:
        lines.append(f"Unassigned ({len(view['unassigned'])})")
        lines += [f"  #{i['number']:<5} {clip(i['title'], 50)}  [{clip(i['reason'], 40)}]"
                  for i in view["unassigned"][:OUTCOME_SHOWN]] + more(view["unassigned"])
    if view["violations"]:
        lines.append(f"Rules ({len(view['violations'])})")
        lines += [f"  {v['kind']}: {clip(v['text'], 110)}" for v in view["violations"][:OUTCOME_SHOWN]] + more(view["violations"])
    return lines


def render_text(results, items) -> str:
    out = []
    for res in results:
        abbr = res["pr_abbr"]
        ms = res["milestone"] or "none"
        who = ", maintainer merges" if res["merge_by"] == "maintainer" else ""
        out.append(f"== {res['name']}  ({res['repo'] or '?'}, {res['host_cli']}, {res['main_branch'] or '?'}, milestone: {ms}{who})")
        for error in res["errors"]:
            out.append(f"  ! {error}")
        for note in res["notes"]:
            out.append(f"  note: {note}")
        if res["prs"] and res["merge_by"] == "maintainer":
            out.append(f"  Waiting for maintainer ({len(res['prs'])})")
            for pr in res["prs"]:
                flags = ("  DRAFT" if pr["draft"] else "") + ("  PARKED" if pr["parked"] else "")
                who = f" ({', '.join(pr['foreign_authors'])})" if pr["taken_over"] else ""
                out.append(f"    #{pr['number']:<5} {clip(pr['title'], 56):<56}  ci {pr['ci']:<7} {pr['marker_label']}{who}{flags}  [{pr['branch']}]")
        elif res["prs"]:
            out.append(f"  {abbr}s ({len(res['prs'])})")
            for pr in res["prs"]:
                flags = ("  DRAFT" if pr["draft"] else "") + ("  PARKED" if pr["parked"] else "")
                out.append(f"    #{pr['number']:<5} {clip(pr['title'], 56):<56}  ci {pr['ci']:<7} {clip(pr['marker_label'], 48)}{flags}  [{pr['branch']}]")
        elif res["prs_ok"]:
            out.append(f"  {abbr}s: none open")
        if res.get("outcomes"):
            out.append(f"  Outcomes ({res['outcomes']['source'] or '?'})")
            out += [f"    {line}" for line in outcome_lines(res["outcomes"])]
        if res["issues"]:
            out.append(f"  Issues ({len(res['issues'])})")
            for issue in res["issues"]:
                flags = issue["flags"]
                tags = [name.replace("_", " ") for name in ("blocked", "question", "in_progress") if flags[name]]
                if flags["pr"]:
                    tags.insert(0, "pr " + ",".join(f"#{n}" for n in issue["pr_numbers"]))
                if not issue["checked"]:
                    tags.append("comments not checked")
                out.append(f"    #{issue['number']:<5} {clip(issue['title'], 60):<60}  {', '.join(tags)}")
        elif res["issues_ok"]:
            out.append("  Issues: none open")
        if res.get("intake"):
            out.append("  Intake")
            out += [f"    {line}" for line in intake_lines(res["intake"])]
        if res["worktrees"]:
            out.append("  Worktrees")
            for wt in res["worktrees"]:
                link = f"{abbr} #{wt['pr']}" if wt["pr"] else f"no open {abbr}"
                gone = "  MISSING DIR" if wt["missing"] else ""
                out.append(f"    {wt['name']:<28} {clip(wt['branch'] or '(detached)', 30):<30} idle {fmt_hours(wt['idle_hours'])}"
                           f", last commit {fmt_hours(wt['commit_age_hours'])} ago  {link}{gone}")
        if res["locks"]:
            out.append("  Locks")
            for lock in res["locks"]:
                state = f"STALE ({lock['note']})" if lock["stale"] else "ok" + (f" ({lock['note']})" if lock["note"] else "")
                out.append(f"    {lock['name']:<22} \"{lock['info']}\"  {fmt_age(lock['age_minutes'])} old, max {res['lock_max_minutes']}m  {state}")
        if res.get("kit") and kit_line(res["kit"]):
            out.append(f"  {kit_line(res['kit'])}")
        out.append("")
    out.append(f"Needs you ({len(items)})" if items else "Needs you: nothing")
    for item in items:
        url = f"  {item['url']}" if item["url"] else ""
        out.append(f"  [{item['project']}] {item['kind']}: {item['text']}{url}")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Overview of the kit's session chains across projects (read-only).")
    parser.add_argument("projects", nargs="*", help="a project file name, else a part of one; default: the project of the current directory, the projects below it, else all")
    parser.add_argument("--all", action="store_true", help="all projects, even when run inside a project checkout")
    parser.add_argument("--json", action="store_true", help="print one JSON document instead of text")
    issue_mode = parser.add_mutually_exclusive_group()
    issue_mode.add_argument("--no-issues", action="store_true", help="skip the issue list (faster; no issue flags or chain check)")
    issue_mode.add_argument("--picker", action="store_true", help="read all next-issue candidates, with a picker_ok completeness flag")
    issue_mode.add_argument("--next", action="store_true", help="print a compact next-issue decision as JSON for one project")
    parser.add_argument("--milestone", help="override the milestone with --picker or --next for one project; 'none' removes the filter")
    parser.add_argument("--exclude-issue", type=int, help="exclude the just-handled issue from --next")
    parser.add_argument("--outcome", help="prefer this outcome (its id) in --next: its first workable issue, else the normal pick")
    args = parser.parse_args(argv)
    if args.milestone is not None and not (args.picker or args.next):
        parser.error("--milestone requires --picker or --next")
    if args.exclude_issue is not None and (not args.next or args.exclude_issue < 1):
        parser.error("--exclude-issue requires --next and a positive issue number")
    if args.outcome is not None and (not args.next or not args.outcome.strip()):
        parser.error("--outcome requires --next and an outcome id")

    root = config_root()
    names = list(args.projects)
    if not names and not args.all:
        names = projects_here(root, Path.cwd())
    projects = load_projects(root, names)
    if not projects:
        where = f"{root / 'briefs'}/*.env"
        print(f"no project file matches {' '.join(args.projects)!r} in {where}" if args.projects else f"no project files in {where}",
              file=sys.stderr)
        return 1
    for name in names:
        if not any(name.lower() in p.stem.lower() for p in projects):
            print(f"warning: no project file name contains {name!r}", file=sys.stderr)
    if args.milestone is not None:
        if len(projects) != 1:
            parser.error("--milestone requires a single project")
        milestone = args.milestone.strip()
        projects = [projects[0]._replace(milestone="" if milestone.lower() == "none" else milestone)]

    now = datetime.now(timezone.utc)
    lock_dir = os.environ.get("PROJECT_KIT_LOCK_DIR", "/tmp")
    if args.next:
        if len(projects) != 1:
            parser.error("--next requires a single project")
        result = collect_project(projects[0], now, lock_dir=lock_dir, picker=True, next_only=True, exclude_issue=args.exclude_issue,
                                 prefer=args.outcome.strip() if args.outcome is not None else None)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(projects)) as pool:
        results = list(pool.map(lambda p: collect_project(p, now, not args.no_issues, lock_dir, args.picker), projects))
    items = needs_you(results)
    if args.json:
        print(json.dumps({"generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "projects": results, "needs_you": items},
                         indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render_text(results, items))
    return 0


if __name__ == "__main__":
    sys.exit(main())

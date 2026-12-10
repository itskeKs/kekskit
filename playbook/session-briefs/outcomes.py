#!/usr/bin/env python3
"""The Outcomes section of a project's docs/roadmap.md: parsing, evidence and the pick of the next issue.

A project that works by outcomes groups its backlog into ordered functional outcomes, each a sentence
about what a user can do afterwards. The order and the logic between issues live in a section
`## Outcomes` of docs/roadmap.md; which outcome an issue belongs to is its label `<prefix><id>`
(OUTCOME_LABEL_PREFIX in the project file, default `outcome:`). Without the section a project works
by tier as before. The format, one rule per line:

    ## Outcomes

    ### checkout: A customer pays for the cart by card and receives a receipt. [release-critical]

    - #12 reconcile
    - #14 requires #11
    - #20 check after #14 #15
    - ship together #14 #15
    - hold #16 until the payment provider has signed

    ### wishlist: A customer saves an item and finds it again after signing in.

    - hold until the checkout outcome is released

- `### <id>: <sentence>` starts an outcome; ids are lowercase letters, digits and `-`; the order of
  the headings is the work order. `[release-critical]` at the end marks a release-critical outcome.
- `- #N implement | reconcile | check [after #A #B ...]` sets the mode of issue N (default
  implement). `check` without `after` waits for all other issues of the outcome.
- `- #N requires #A [#B ...]`: N starts only after A (and B) are closed.
- `- ship together #A #B [...]`: these land in one release, with no release in between.
- `- hold #N [#M ...] [until <condition>]` defers issues; `- hold [until <condition>]` the whole
  outcome. Without `until` the hold lasts until the owner's word; the owner lifts a hold by
  removing its line.

A line that names an issue first (mode, requires, hold) places that issue under the outcome it
stands in: its label must name the same outcome. Prose, blank lines, HTML comments and fenced code
are ignored; any other list line is a format problem, and so is an issue number that is 0 or has more
than nine digits (`MAX_ISSUE`). A roadmap whose section holds no `### <id>:` heading has no outcomes:
`parse` returns None, as for a roadmap without the section.

Evidence is a comment on the issue that opens with
`Evidence for outcome <id>: passed | failed | partially evidenced | blocked` and lists the fields
Issue/PR, Candidate SHA, Evidence, Observed, Blocker and Next action as `- Field: value` lines
(`none`, `-`, `n/a` and an empty value mean nothing, whatever punctuation follows them). The newest
record per outcome id wins (`parse_evidence`), among the comments of the project's own accounts: a comment
in this format by anybody else is ignored, so that a stranger on a public tracker cannot set a verdict.
A `passed` record counts as `partially evidenced` unless it has an Observed value and its Evidence
holds at least one URL that is not a CI run (a URL containing `/actions/runs/`, `/runs/`, `/checks`,
`/-/pipelines/` or `/-/jobs/`): a green build is no user check, and words without a link prove nothing.

An issue that the host reports as closed as not planned (GitHub: stateReason NOT_PLANNED; GitLab has no
close reason) is dropped: it never counts as merged. It does not satisfy a `requires` (the section
needs that line removed), it does not make a ship-together group partly merged, it does not hold a
check back and it is not an issue of its outcome for status and evidence.

`evaluate()` turns the Queue, the tracker's issues and the open issues into one plain structure (dicts
and lists only, so it survives `json.dumps`): per outcome its issues in work order with mode, tier,
latest evidence and the reason an open issue cannot be worked now, its status (failed, blocked, passed,
partially evidenced, not started), the next workable issue and the next action; the single next issue to
work on with the reason it was chosen, the candidates skipped before it and why; the open issues that
belong to no outcome; and the rule violations (format, label, requires, ship_together, check, order).
The check violations include a cycle of checks that wait for each other.

This module is imported by kit-status.py and fill-brief.py; it has no dependencies beyond the
standard library and never writes anything.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SECTION = "Outcomes"
ROADMAP = "docs/roadmap.md"
DEFAULT_LABEL_PREFIX = "outcome:"
MODES = ("implement", "reconcile", "check")
RELEASE_MARK = "[release-critical]"
OWNERS_WORD = ""  # the condition of a hold without `until`: it lasts until the owner's word
MAX_ISSUE = 999_999_999  # issue numbers run from 1 to this; anything else is a format problem, never looked up

_SECTION_START = re.compile(r"^##\s+Outcomes\s*$")
_SECTION_END = re.compile(r"^#{1,2}\s")
_HEADING = re.compile(r"^###\s+(?P<id>[a-z0-9][a-z0-9-]*)\s*:\s*(?P<rest>\S.*?)\s*$")
_ITEM = re.compile(r"^\s*[-*]\s+(?P<body>.*?)\s*$")
_NUMBERS = re.compile(r"^#\d+(?:(?:\s*,\s*|\s+and\s+|\s+)#\d+)*$", re.I)
_MODE = re.compile(r"^#(?P<n>\d+)\s+(?P<mode>implement|reconcile)$", re.I)
_CHECK = re.compile(r"^#(?P<n>\d+)\s+check(?:\s+after\s+(?P<after>.+))?$", re.I)
_REQUIRES = re.compile(r"^#(?P<n>\d+)\s+requires\s+(?P<list>.+)$", re.I)
_TOGETHER = re.compile(r"^ship\s+together\s*:?\s*(?P<list>.+)$", re.I)
_HOLD = re.compile(r"^hold(?:\s+(?P<list>#\d+(?:(?:\s*,\s*|\s+and\s+|\s+)#\d+)*))?(?:\s+until\s+(?P<until>\S.*))?$", re.I)


@dataclass
class Outcome:
    id: str
    sentence: str
    release_critical: bool
    line: int  # line number of the heading in docs/roadmap.md
    hold: str | None = None  # None: not held; OWNERS_WORD (""): until the owner's word; else the condition
    issues: list = field(default_factory=list)  # issues placed under this outcome, in the order of their first line


@dataclass
class Queue:
    outcomes: list = field(default_factory=list)  # Outcome, in work order
    modes: dict = field(default_factory=dict)  # issue -> "implement" | "reconcile" | "check"
    children: dict = field(default_factory=dict)  # check issue -> tuple of issues, or None for "all others of its outcome"
    requires: dict = field(default_factory=dict)  # issue -> list of issues it requires, in the order written
    together: list = field(default_factory=list)  # tuples of issues that ship together
    holds: dict = field(default_factory=dict)  # issue -> condition (OWNERS_WORD: until the owner's word)
    placed: dict = field(default_factory=dict)  # issue -> id of the outcome whose block names it first
    problems: list = field(default_factory=list)  # "line N: ..." for everything that could not be read

    def outcome(self, outcome_id):
        return next((o for o in self.outcomes if o.id == outcome_id), None)


def _in_range(digits: str) -> bool:
    significant = digits.lstrip("0")
    return bool(significant) and len(significant) <= len(str(MAX_ISSUE))


def numbers(text: str):
    """The issue numbers of '#1 #2', '#1, #2' or '#1 and #2', in order; None when the text is anything else
    or a number is 0 or has more than nine digits."""
    text = (text or "").strip()
    if not _NUMBERS.match(text):
        return None
    found = re.findall(r"#(\d+)", text)
    return [int(n) for n in found] if all(_in_range(n) for n in found) else None


def _range_problem(body: str) -> str:
    """The problem text when the rule `body` names an issue number that is 0 or has more than nine digits, else ''.
    Only the numbers of the rule count; the free text after `hold ... until` is no issue list."""
    for rule in (_MODE, _CHECK, _REQUIRES, _TOGETHER, _HOLD):
        match = rule.match(body)
        if match:
            groups = match.groupdict()
            listed = ((groups.get("after") or "") + " " + (groups.get("list") or ""))
            for digits in ([groups["n"]] if groups.get("n") else []) + re.findall(r"#(\d+)", listed):
                if not _in_range(digits):
                    return f"issue numbers run from 1 to {MAX_ISSUE}: #{digits if len(digits) <= 12 else digits[:12] + '…'}"
            return ""
    return ""


def section_lines(roadmap: str):
    """(line number, text) of the lines inside the first `## Outcomes` section, or None without one.
    Fenced code blocks and HTML comments are left out."""
    lines = roadmap.splitlines()
    start = next((i for i, line in enumerate(lines) if _SECTION_START.match(line)), None)
    if start is None:
        return None
    found, fence, comment = [], False, False
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if not fence and not comment and _SECTION_END.match(line):
            break
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = not fence
            continue
        if fence:
            continue
        if comment:
            comment = "-->" not in stripped
            continue
        if stripped.startswith("<!--"):
            comment = "-->" not in stripped
            continue
        found.append((index + 1, line))
    return found


def parse(roadmap: str):
    """The Queue of a roadmap text, or None when it has no Outcomes section or the section holds no outcome heading."""
    lines = section_lines(roadmap or "")
    if lines is None:
        return None
    queue = Queue()
    current = None

    def place(number, at):
        if number in queue.placed and queue.placed[number] != current.id:
            queue.problems.append(f"line {at}: #{number} is placed under both {queue.placed[number]} and {current.id}")
            return
        if number not in queue.placed:
            queue.placed[number] = current.id
            current.issues.append(number)

    for at, line in lines:
        if line.startswith("###"):
            match = _HEADING.match(line)
            if not match:
                queue.problems.append(f"line {at}: an outcome heading is '### <id>: <sentence>' (id: a-z, 0-9, -)")
                current = None
                continue
            rest = match.group("rest")
            critical = rest.lower().endswith(RELEASE_MARK)
            if critical:
                rest = rest[: -len(RELEASE_MARK)].rstrip()
            if not rest:
                queue.problems.append(f"line {at}: outcome {match.group('id')} has no sentence")
            if queue.outcome(match.group("id")):
                queue.problems.append(f"line {at}: outcome {match.group('id')} is defined twice; the second is ignored")
                current = None
                continue
            current = Outcome(match.group("id"), rest, critical, at)
            queue.outcomes.append(current)
            continue
        item = _ITEM.match(line)
        if not item:
            continue  # prose and blank lines
        body = item.group("body")
        if current is None:
            queue.problems.append(f"line {at}: rule outside an outcome: {body}")
            continue
        problem = _rule(queue, current, body, at, place)
        if problem:
            queue.problems.append(f"line {at}: {problem}")
    return queue if queue.outcomes else None


def _rule(queue, current, body, at, place):
    """Apply one list line of an outcome block; return a problem text or ''."""
    problem = _range_problem(body)
    if problem:
        return problem
    match = _MODE.match(body)
    if match:
        return _set_mode(queue, int(match.group("n")), match.group("mode").lower(), None, at, place)
    match = _CHECK.match(body)
    if match:
        after = None
        if match.group("after") is not None:
            after = numbers(match.group("after"))
            if not after:
                return f"'check after' needs issue numbers: {body}"
            if int(match.group("n")) in after:
                return f"#{match.group('n')} cannot check after itself"
        return _set_mode(queue, int(match.group("n")), "check", tuple(after) if after else None, at, place)
    match = _REQUIRES.match(body)
    if match:
        number, required = int(match.group("n")), numbers(match.group("list"))
        if not required:
            return f"'requires' needs issue numbers: {body}"
        if number in required:
            return f"#{number} cannot require itself"
        place(number, at)
        listed = queue.requires.setdefault(number, [])
        listed += [n for n in required if n not in listed]
        return ""
    match = _TOGETHER.match(body)
    if match:
        group = numbers(match.group("list"))
        if not group or len(set(group)) < 2:
            return f"'ship together' needs two or more issue numbers: {body}"
        queue.together.append(tuple(dict.fromkeys(group)))
        return ""
    match = _HOLD.match(body)
    if match:
        condition = (match.group("until") or "").strip() or OWNERS_WORD
        if match.group("list") is None:
            if current.hold is not None:
                return f"outcome {current.id} is held twice"
            current.hold = condition
            return ""
        for number in numbers(match.group("list")):
            if number in queue.holds:
                return f"#{number} is held twice"
            place(number, at)
            queue.holds[number] = condition
        return ""
    return f"unknown rule: {body}"


def _set_mode(queue, number, mode, children, at, place):
    if number in queue.modes:
        return f"#{number} has a mode already ({queue.modes[number]})"
    place(number, at)
    queue.modes[number] = mode
    if mode == "check":
        queue.children[number] = children
    return ""


def read_roadmap(repo_path, main_branch="") -> tuple:
    """(text, source) of the project's roadmap: `origin/<main>:docs/roadmap.md` as last fetched, else the
    file in the checkout, else ('', ''). Read-only: nothing is fetched. Bytes that are not UTF-8 become
    replacement characters (the roadmap is prose around the section), and without a checkout path no
    file is read: an empty path is not the working directory."""
    if not str(repo_path or "").strip():
        return "", ""
    repo = Path(repo_path).expanduser()
    if main_branch and repo.is_dir():
        try:
            text = subprocess.run(["git", "-C", str(repo), "show", f"origin/{main_branch}:{ROADMAP}"], check=True,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=30).stdout
            return text, f"origin/{main_branch}:{ROADMAP}"
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            pass
    path = repo / ROADMAP
    try:
        return path.read_text(encoding="utf-8", errors="replace"), str(path)
    except OSError:
        return "", ""


def load(repo_path, main_branch=""):
    """(Queue or None, source) for a checkout."""
    text, source = read_roadmap(repo_path, main_branch)
    return parse(text), source


# --- evidence -----------------------------------------------------------------------------------------------

EVIDENCE_STATUSES = ("passed", "failed", "partially evidenced", "blocked")
PARTIAL = "partially evidenced"

_EVIDENCE_HEAD = re.compile(r"^evidence\s+for\s+outcome\s+(?P<id>[a-z0-9][a-z0-9-]*)\s*:\s*(?P<status>.*?)\s*$", re.I)
_BULLET = re.compile(r"^\s*[-*+]\s+")
_FIELD = re.compile(r"^(?P<open>[*_`]*)(?P<name>[A-Za-z][A-Za-z/ ]*?)[*_`]*\s*:(?P<close>[*_`]*)\s*(?P<value>.*?)\s*$")
_EVIDENCE_FIELDS = {"issue/pr": "issue_pr", "candidate sha": "sha", "evidence": "evidence", "observed": "observed",
                    "blocker": "blocker", "next action": "next_action"}
_URL = re.compile(r"https?://[^\s<>)\]]+")
_CI_URL_PARTS = ("/actions/runs/", "/runs/", "/checks", "/-/pipelines/", "/-/jobs/")


def _comment_body(comment) -> str:
    return comment if isinstance(comment, str) else (comment.get("body") or "")


def _evidence_head(lines):
    """(outcome id, status text) when the first non-empty line reads 'Evidence for outcome <id>: <status>'
    (markdown decoration tolerated), else None."""
    for line in lines:
        if line.strip():
            plain = re.sub(r"[*_`]", "", re.sub(r"^[#>\s*_`-]+", "", line.strip()))
            match = _EVIDENCE_HEAD.match(plain)
            return (match.group("id").lower(), match.group("status")) if match else None
    return None


def _field_value(text: str) -> str:
    """The value of a field line; `none`, `-`, `n/a` and an empty value mean nothing, whatever decoration or
    trailing punctuation they carry (`n/a.`, `**none**`)."""
    if re.sub(r"[`*_\s]", "", text).lower().rstrip(".,;:!?") in ("", "-", "none", "n/a"):
        return ""
    return text.strip()


def _evidence_fields(lines) -> dict:
    found = {}
    for line in lines:
        match = _FIELD.match(_BULLET.sub("", line.strip()))
        if not match:
            continue
        name = re.sub(r"\s*/\s*", "/", " ".join(match.group("name").lower().split()))
        key = _EVIDENCE_FIELDS.get(name)
        if key and key not in found:
            # `**Field:** value` closes its decoration after the colon; a value may itself start with one
            found[key] = _field_value(("" if match.group("open") else match.group("close")) + match.group("value"))
    return found


def _is_ci_run(url: str) -> bool:
    return any(part in url for part in _CI_URL_PARTS)


def _why_not_passed(record: dict) -> str:
    """Why a `passed` record is only partially evidenced, or '' when it stands: it needs an Observed value and an
    Evidence with at least one URL that is not a CI run."""
    reasons = []
    if not record["observed"]:
        reasons.append("no Observed value")
    urls = _URL.findall(record["evidence"])
    if not record["evidence"]:
        reasons.append("no Evidence")
    elif not urls:
        reasons.append("no link in the Evidence")
    elif all(_is_ci_run(url) for url in urls):
        reasons.append("the Evidence is a CI run only: a green build is no user check")
    return "; ".join(reasons)


def _evidence_record(lines, status_text: str, url: str) -> dict:
    status = " ".join(status_text.lower().rstrip(".").split())
    fields = _evidence_fields(lines[next(i for i, line in enumerate(lines) if line.strip()) + 1:])
    record = {"status": status, "effective": status, "note": ""}
    record.update({key: fields.get(key, "") for key in _EVIDENCE_FIELDS.values()})
    record["url"] = url
    if status not in EVIDENCE_STATUSES:
        record.update(effective=PARTIAL, note=f"unknown status '{status}': use {', '.join(EVIDENCE_STATUSES)}")
    elif status == "passed" and _why_not_passed(record):
        record.update(effective=PARTIAL, note=_why_not_passed(record))
    return record


def parse_evidence(comments, outcome_id, authors=None):
    """The newest evidence record for `outcome_id` among `comments` (oldest first; each a dict with "body",
    "url" and "author", or a plain string), or None. With `authors` (logins, compared without regard to case)
    only a comment by one of them counts; a comment without an author never does, and an empty set accepts
    nothing. Without `authors` (None) every comment counts. The record holds `status` (as written),
    `effective` (a `passed` record without an Observed value, without an Evidence link or with a CI run as its
    only link counts as `partially evidenced`; so does an unknown status), `note` (why it was downgraded, else
    ""), the fields `issue_pr`, `sha`, `evidence`, `observed`, `blocker`, `next_action` ("" for none) and the
    comment's `url`."""
    wanted = (outcome_id or "").lower()
    own = None if authors is None else {str(name).casefold() for name in authors}
    for comment in reversed(list(comments or [])):
        if own is not None and (isinstance(comment, str) or str(comment.get("author") or "").casefold() not in own):
            continue
        lines = _comment_body(comment).splitlines()
        head = _evidence_head(lines)
        if head and head[0] == wanted:
            return _evidence_record(lines, head[1], "" if isinstance(comment, str) else (comment.get("url") or ""))
    return None


# --- the outcome view and the pick --------------------------------------------------------------------------

DEFAULT_TIER_LABELS = ("tier:1", "tier:2", "tier:3")

_PROBLEMS = {"held": "is held", "blocked": "is blocked", "question": "has an open owner question", "missing": "is missing"}


@dataclass
class _World:
    """What evaluate() and its helpers read: the Queue, the issues and the derived membership."""
    queue: Queue
    issues: dict
    prefix: str
    tiers: tuple
    pr_abbr: str
    member_of: dict = field(default_factory=dict)  # issue -> id of the outcome whose label it carries
    order: dict = field(default_factory=dict)  # outcome id -> its member issues in work order
    skips: dict = field(default_factory=dict)  # open member -> (kind, reason): why it cannot be worked now
    authors: set | None = None  # logins whose evidence comments count; None: every comment counts

    def state(self, number) -> str:
        """open, closed, dropped (closed as not planned: never merged), or unknown (not in `issues`, or missing on the host)."""
        issue = self.issues.get(number)
        if not issue or issue.get("missing"):
            return "unknown"
        if issue.get("state") == "open":
            return "open"
        return "dropped" if issue.get("dropped") else "closed"

    def flags(self, number) -> dict:
        return self.issues[number].get("flags") or {}

    def outcome_held(self, number) -> bool:
        found = self.queue.outcome(self.member_of.get(number))
        return bool(found) and found.hold is not None


def _outcome_ids(labels, prefix) -> list:
    return [label[len(prefix):] for label in labels or [] if label.startswith(prefix) and len(label) > len(prefix)]


def _tier_label(labels, tiers):
    ranks = [tiers.index(label) for label in labels or [] if label in tiers]
    return tiers[min(ranks)] if ranks else None


def _until(condition) -> str:
    return f"until {condition}" if condition else "until the owner's word"


def _numbers_text(numbers) -> str:
    return ", ".join(f"#{n}" for n in numbers)


def _membership(world) -> dict:
    found = {}
    for number, issue in sorted(world.issues.items()):
        ids = [] if issue.get("missing") else _outcome_ids(issue.get("labels"), world.prefix)
        if len(ids) == 1 and world.queue.outcome(ids[0]):
            found[number] = ids[0]
    return found


def _ordered_members(world, outcome) -> list:
    """The issues of the outcome that were not dropped: tier first (unknown last), then the written position under
    the outcome (unplaced after), then number."""
    def key(number):
        tier = _tier_label(world.issues[number].get("labels"), world.tiers)
        rank = world.tiers.index(tier) if tier else len(world.tiers)
        return (rank, outcome.issues.index(number) if number in outcome.issues else len(outcome.issues), number)
    return sorted((n for n, oid in world.member_of.items() if oid == outcome.id and world.state(n) != "dropped"), key=key)


def _check_children(world, number) -> list:
    """For a check issue: its children, given by `after` or all other members of its outcome."""
    given = world.queue.children.get(number)
    if given is not None:
        return list(given)
    return [n for n in world.order.get(world.member_of.get(number), []) if n != number]


def _children(world, number) -> list:
    """For a check issue: its children; else []."""
    return _check_children(world, number) if world.queue.modes.get(number, "implement") == "check" else []


# skip rules: each returns (kind, reason) or None; evaluate in this order, the first that applies wins

def _skip_unchecked(world, number):
    return None if world.issues[number].get("flags") is not None else ("unchecked", "comments not checked")


def _skip_pr(world, number):
    flags = world.flags(number)
    if not flags.get("pr"):
        return None
    numbers = flags.get("pr_numbers") or []
    return ("pr", f"has {world.pr_abbr} {_numbers_text(numbers)}" if numbers else f"has {world.pr_abbr}")


def _skip_progress(world, number):
    return ("progress", "in progress (worktree)") if world.flags(number).get("in_progress") else None


def _skip_blocked(world, number):
    flags = world.flags(number)
    if not flags.get("blocked"):
        return None
    note = re.sub(r"^blocked:\s*", "", flags.get("note") or "", flags=re.I).strip()
    return ("blocked", f"blocked: {note}" if note else "blocked")


def _skip_question(world, number):
    return ("question", "open owner question") if world.flags(number).get("question") else None


def _skip_held(world, number):
    if number in world.queue.holds:
        return ("held", f"held {_until(world.queue.holds[number])}")
    outcome = world.queue.outcome(world.member_of[number])
    return ("held", f"outcome held {_until(outcome.hold)}") if outcome.hold is not None else None


_WAITING_FOR = {"open": "open", "dropped": "closed as not planned", "unknown": "unknown issue"}


def _skip_requires(world, number):
    waiting = [(n, world.state(n)) for n in world.queue.requires.get(number, []) if world.state(n) != "closed"]
    if not waiting:
        return None
    return ("requires", "requires " + ", ".join(f"#{n} ({_WAITING_FOR[state]})" for n, state in waiting))


def _skip_check(world, number):
    open_children = [n for n in _children(world, number) if world.state(n) not in ("closed", "dropped")]
    return ("check", f"integrated check waits for {_numbers_text(open_children)}") if open_children else None


def _partner_problem(world, number):
    """Why member `number` of a ship-together group holds the group back (a key of _PROBLEMS), or None."""
    state = world.state(number)
    if state != "open":
        return "missing" if state == "unknown" else None
    if number in world.queue.holds or world.outcome_held(number):
        return "held"
    flags = world.flags(number)
    return "blocked" if flags.get("blocked") else "question" if flags.get("question") else None


def _skip_together(world, number):
    for group in world.queue.together:
        if number not in group or any(world.state(n) == "closed" for n in group):
            continue
        for partner in (n for n in group if n != number):
            problem = _partner_problem(world, partner)
            if problem:
                return ("together", f"ship together with #{partner}, which {_PROBLEMS[problem]}")
    return None


_SKIP_RULES = (_skip_unchecked, _skip_pr, _skip_progress, _skip_blocked, _skip_question, _skip_held,
               _skip_requires, _skip_check, _skip_together)


def _skip_of(world, number):
    for rule in _SKIP_RULES:
        found = rule(world, number)
        if found:
            return found
    return None


def _issue_view(world, outcome, number) -> dict:
    issue = world.issues[number]
    skip = world.skips.get(number)
    return {
        "number": number,
        "title": issue.get("title") or "",
        "url": issue.get("url") or "",
        "state": world.state(number),
        "mode": world.queue.modes.get(number, "implement"),
        "children": _children(world, number),
        "requires": list(world.queue.requires.get(number, [])),
        "hold": world.queue.holds.get(number),
        "tier": _tier_label(issue.get("labels"), world.tiers),
        "evidence": parse_evidence(issue.get("comments"), outcome.id, world.authors),
        "skip": skip[1] if skip else None,
    }


def _effective(item) -> str:
    return item["evidence"]["effective"] if item["evidence"] else ""


def _is_stuck(world, items) -> bool:
    """Open members, none workable, and at least one waits for a blocker, an answer or a hold."""
    open_items = [i for i in items if i["state"] == "open"]
    return bool(open_items) and all(i["skip"] for i in open_items) and any(
        world.skips[i["number"]][0] in ("blocked", "question", "held") for i in open_items)


def _outcome_status(world, outcome, items) -> str:
    effective = [_effective(i) for i in items]
    if "failed" in effective:
        return "failed"
    if "blocked" in effective or outcome.hold is not None or _is_stuck(world, items):
        return "blocked"
    if items and all(i["state"] == "closed" and _effective(i) == "passed" for i in items):
        return "passed"
    if any(effective):
        return PARTIAL
    return "not started"


def _evidence_gap(items) -> str:
    missing = [i["number"] for i in items if not i["evidence"]]
    partial = [i["number"] for i in items if i["evidence"] and _effective(i) != "passed"]
    parts = ([f"evidence missing for {_numbers_text(missing)}"] if missing else []) + (
        [f"partial evidence for {_numbers_text(partial)}"] if partial else [])
    return "; ".join(parts)


def _next_action(world, outcome, items, status, workable) -> str:
    failed = next((i for i in items if _effective(i) == "failed"), None)
    if failed:
        return f"fix #{failed['number']}: {failed['evidence']['next_action'] or 'failed'}"
    if outcome.hold is not None:
        return f"held {_until(outcome.hold)}"
    if status == "passed":
        return "none"
    if workable is not None:
        return f"#{workable['number']} {workable['mode']}"
    blocked = next((i for i in items if _effective(i) == "blocked"), None)
    if blocked:
        record = blocked["evidence"]
        return f"unblock #{blocked['number']}: {record['blocker'] or record['next_action'] or 'blocked'}"
    if not items:
        return f"label issues with {world.prefix}{outcome.id}"
    open_items = [i for i in items if i["state"] == "open"]
    if not open_items:
        return _evidence_gap(items)
    return f"#{open_items[0]['number']}: {open_items[0]['skip']}"


def _outcome_view(world, outcome) -> dict:
    items = [_issue_view(world, outcome, n) for n in world.order[outcome.id]]
    workable = next((i for i in items if i["state"] == "open" and i["skip"] is None), None)
    status = _outcome_status(world, outcome, items)
    return {
        "id": outcome.id,
        "sentence": outcome.sentence,
        "release_critical": outcome.release_critical,
        "label": world.prefix + outcome.id,
        "hold": outcome.hold,
        "issues": items,
        "status": status,
        "next": workable["number"] if workable else None,
        "next_action": _next_action(world, outcome, items, status, workable),
    }


def _pick_entry(item, outcome_id, reason) -> dict:
    return {"number": item["number"], "title": item["title"], "url": item["url"], "outcome": outcome_id,
            "mode": item["mode"], "children": list(item["children"]), "reason": reason}


def _skipped_entry(view, item, reason) -> dict:
    return {"outcome": view["id"], "number": item["number"] if item else None,
            "title": item["title"] if item else "", "reason": reason}


def _finish_group(world, by_number):
    """The ship-together group that is partly merged comes first: its first workable open member, or None."""
    for group in world.queue.together:
        states = [world.state(n) for n in group]
        if "closed" not in states or "open" not in states:
            continue
        for number in group:
            if world.state(number) == "open" and number in world.member_of and number not in world.skips:
                reason = "finishes ship-together group " + " ".join(f"#{n}" for n in group)
                return _pick_entry(by_number[number], world.member_of[number], reason)
    return None


def _walk(views):
    """(pick or None, skipped) over the outcomes in work order; a passed outcome is passed over silently."""
    skipped = []
    for view in views:
        if view["status"] == "passed":
            continue
        open_items = [i for i in view["issues"] if i["state"] == "open"]
        if view["hold"] is not None:
            skipped.append(_skipped_entry(view, None, f"outcome held {_until(view['hold'])}"))
            continue
        if not open_items:
            skipped.append(_skipped_entry(view, None, view["next_action"]))
            continue
        for item in open_items:
            if item["skip"] is None:
                earlier = any(entry["outcome"] != view["id"] for entry in skipped)
                reason = "first workable issue of " + (f"outcome {view['id']}" if earlier else "the first unfinished outcome")
                return _pick_entry(item, view["id"], reason), skipped
            skipped.append(_skipped_entry(view, item, item["skip"]))
    return None, skipped


def _unassigned(world, open_issues, inbox_label) -> list:
    found = []
    for issue in sorted(open_issues, key=lambda i: i["number"]):
        labels = issue.get("labels") or []
        ids = _outcome_ids(labels, world.prefix)
        if inbox_label in labels:
            continue
        if not ids:
            reason = "no outcome label"
        elif len(ids) > 1:
            reason = "two outcome labels: " + ", ".join(world.prefix + i for i in ids)
        elif not world.queue.outcome(ids[0]):
            reason = f"label {world.prefix}{ids[0]} names no outcome in {ROADMAP}"
        else:
            continue
        found.append({"number": issue["number"], "title": issue.get("title") or "", "url": issue.get("url") or "",
                      "reason": reason})
    return found


# --- violations ---------------------------------------------------------------------------------------------

def _format_violations(world) -> list:
    queue = world.queue
    named = set(queue.placed) | set(queue.requires) | set(queue.modes) | set(queue.holds)
    named |= {n for required in queue.requires.values() for n in required} | {n for group in queue.together for n in group}
    named |= {n for children in queue.children.values() for n in children or ()}
    texts = list(queue.problems) + [f"#{n} named in the Outcomes section does not exist" for n in sorted(named)
                                    if (world.issues.get(n) or {}).get("missing")]
    return [{"kind": "format", "text": text} for text in texts]


def _label_violations(world, open_issues) -> list:
    found = {}
    for number, placed in world.queue.placed.items():
        issue = world.issues.get(number)
        if not issue or issue.get("missing"):
            continue  # reported as a format problem
        ids = _outcome_ids(issue.get("labels"), world.prefix)
        if ids != [placed]:
            labelled = "labelled " + ", ".join(world.prefix + i for i in ids) if ids else "has no outcome label"
            found[number] = f"#{number} is listed under {placed} but {labelled}"
    for issue in open_issues:
        ids = _outcome_ids(issue.get("labels"), world.prefix)
        if len(ids) > 1 and issue["number"] not in found:
            found[issue["number"]] = f"#{issue['number']} has two outcome labels: " + ", ".join(world.prefix + i for i in ids)
    return [{"kind": "label", "text": found[n]} for n in sorted(found)]


def _cycles(waits) -> list:
    """Each cycle of a graph once, as issue numbers starting at the smallest (B -> A: B waits for A);
    `waits` maps an issue to the issues it waits for."""
    found, done, path = [], set(), []

    def visit(node):
        if node in path:
            cycle = path[path.index(node):]
            start = cycle.index(min(cycle))
            found.append(cycle[start:] + cycle[:start])
        elif node not in done:
            path.append(node)
            for waited in waits.get(node, ()):
                visit(waited)
            path.pop()
            done.add(node)

    for node in sorted(waits):
        visit(node)
    return found


def _started_while_required_is_open(world, number) -> str:
    """How `number` got ahead of an open required issue: 'is closed', 'has a PR', 'is in progress' or ''."""
    if world.state(number) == "closed":
        return "is closed"
    if world.state(number) == "open":
        flags = world.flags(number)
        return f"has a {world.pr_abbr}" if flags.get("pr") else "is in progress" if flags.get("in_progress") else ""
    return ""


def _requires_violations(world) -> list:
    texts = []
    for number in sorted(world.queue.requires):
        ahead = _started_while_required_is_open(world, number)
        for required in world.queue.requires[number]:
            if world.state(required) == "dropped":
                if world.state(number) == "open":  # it waits for work that will never be merged: the line is wrong
                    texts.append(f"#{number} requires #{required}, which was closed as not planned: remove #{required} from its requires line")
            elif ahead and world.state(required) != "closed":
                texts.append(f"#{number} requires #{required}, but #{number} {ahead} while #{required} is {world.state(required)}")
    texts += ["requires cycle: " + " -> ".join(f"#{n}" for n in cycle + cycle[:1]) for cycle in _cycles(world.queue.requires)]
    return [{"kind": "requires", "text": text} for text in texts]


def _is_or_are(numbers) -> str:
    return "is" if len(numbers) == 1 else "are"


def _stuck_members(world, numbers) -> list:
    """'#n is held' / 'is blocked' / 'has an open owner question' for the members that hold a group back."""
    problems = [(n, _partner_problem(world, n)) for n in numbers]
    return [f"#{n} {_PROBLEMS[problem]}" for n, problem in problems if problem]


def _together_violations(world) -> list:
    texts = []
    for group in world.queue.together:
        merged = [n for n in group if world.state(n) == "closed"]
        waiting = [n for n in group if world.state(n) == "open"]
        if not merged or not waiting:
            continue
        text = (f"ship together {' '.join(f'#{n}' for n in group)}: {_numbers_text(merged)} {_is_or_are(merged)} merged, "
                f"{_numbers_text(waiting)} {_is_or_are(waiting)} open: no release until the group is complete")
        stuck = _stuck_members(world, waiting)
        texts.append(text + (", and " + ", ".join(stuck) if stuck else ""))
    return [{"kind": "ship_together", "text": text} for text in texts]


def _check_violations(world) -> list:
    checks = sorted(n for n, mode in world.queue.modes.items() if mode == "check")
    texts = []
    for number in (n for n in checks if world.state(n) == "closed"):
        texts += [f"#{number} (check) is closed while #{n} is open" for n in _check_children(world, number) if world.state(n) == "open"]
    waits = {n: [child for child in _check_children(world, n) if world.queue.modes.get(child) == "check"] for n in checks}
    texts += ["check cycle: " + " -> ".join(f"#{n}" for n in cycle + cycle[:1]) + " (each waits for the next, none can start)"
              for cycle in _cycles(waits)]
    return [{"kind": "check", "text": text} for text in texts]


def _order_violations(world) -> list:
    outcomes, texts = world.queue.outcomes, []
    for index, later in enumerate(outcomes):
        earlier = next((o for o in outcomes[:index] if not o.release_critical), None)
        if later.release_critical and earlier:
            texts.append(f"release-critical outcome {later.id} comes after {earlier.id}, which is not release-critical")
    for index, first in enumerate(outcomes):
        for second in outcomes[index + 1:]:
            for number in world.order[first.id]:
                for required in world.queue.requires.get(number, []):
                    if world.state(number) == "open" and world.member_of.get(required) == second.id and world.state(required) == "open":
                        texts.append(f"outcome {first.id} comes before {second.id}, but #{number} requires #{required}")
    return [{"kind": "order", "text": text} for text in texts]


def evaluate(queue, issues, open_issues, *, label_prefix=DEFAULT_LABEL_PREFIX, tier_labels=DEFAULT_TIER_LABELS,
             inbox_label="inbox", pr_abbr="PR", source="", evidence_authors=None) -> dict:
    """The outcome view and the pick of the next issue, as plain dicts and lists.

    `evidence_authors`: the logins whose evidence comments count (`parse_evidence`); None counts every comment,
    so a caller that reads a public tracker always passes it.

    `issues`: number -> {"number", "title", "url", "state": "open"|"closed", "labels", "comments" (oldest first,
    or None), "flags" (kit-status issue_flags() plus "pr_numbers"; None when the comments could not be read),
    "dropped" (optional: closed as not planned), "missing" (optional: the host does not know the number)}; it
    holds every issue that carries an outcome label and every issue the section names. `open_issues`:
    [{"number", "title", "url", "labels"}], every open issue of the project, to find the unassigned ones.

    Returns {"source", "label_prefix", "outcomes", "next", "skipped", "unassigned", "violations"}:
    - outcomes: per outcome in work order {id, sentence, release_critical, label, hold (None, "" = until the
      owner's word, or the condition), issues, status, next, next_action}; each issue {number, title, url,
      state, mode, children, requires, hold, tier, evidence, skip (why an open issue cannot be worked now)}.
    - next: {number, title, url, outcome, mode, children, reason} or None; skipped: the candidates passed over
      before it, {outcome, number (None for a whole outcome), title, reason}, in walk order.
    - unassigned: open issues that belong to no outcome and are never picked; violations: {kind, text}."""
    world = _World(queue, issues, label_prefix, tuple(tier_labels), pr_abbr, authors=evidence_authors)
    world.member_of = _membership(world)
    world.order = {outcome.id: _ordered_members(world, outcome) for outcome in queue.outcomes}
    for number in world.member_of:
        skip = _skip_of(world, number) if world.state(number) == "open" else None
        if skip:
            world.skips[number] = skip
    views = [_outcome_view(world, outcome) for outcome in queue.outcomes]
    by_number = {item["number"]: item for view in views for item in view["issues"]}
    pick, skipped = _finish_group(world, by_number), []
    if pick is None:
        pick, skipped = _walk(views)
    return {
        "source": source,
        "label_prefix": label_prefix,
        "outcomes": views,
        "next": pick,
        "skipped": skipped,
        "unassigned": _unassigned(world, open_issues, inbox_label),
        "violations": (_format_violations(world) + _label_violations(world, open_issues) + _requires_violations(world)
                       + _together_violations(world) + _check_violations(world) + _order_violations(world)),
    }

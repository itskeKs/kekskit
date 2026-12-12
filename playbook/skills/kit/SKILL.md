---
name: kit
description: >
  Run when the user invokes /kit. Works on the project whose checkout the chat runs in: /kit status
  shows its open PRs, issues, worktrees and locks and what needs the owner; /kit next, /kit issue <N>
  and /kit pr <N> start a detached issue or maintainer session for it; /kit bug <text> and
  /kit feat <text> draft the issue from a sentence, create it after the owner's OK and start its
  session; /kit triage starts the detached session that empties the project's inbox of recorded
  findings; /kit consolidate starts, on the owner's word, the one-off session that proposes and then
  merges the project's open tier 3 issues. In a project that works by outcomes, /kit outcome <id> starts the detached session that
  works one outcome and /kit queue drafts the outcome order and the labels for the owner's yes.
  Outside a project checkout the project is named, and /kit status covers all projects.
  /kit init registers a project; /kit scripts lists procedures that sessions repeat by hand and
  that could become scripts.
---

# /kit — start and oversee this project's session chain

The kit lives at `~/Developer/project-kit` (KIT below). A project is registered by a file
`~/.config/project-kit/briefs/<project>.env` whose `REPO_PATH` is its main checkout. **The project
is the one whose checkout contains the current working directory**; both scripts below work that
out themselves when no project is given. In a workspace folder above several checkouts (e.g.
`~/Developer/acme`), `/kit status` covers exactly those projects, and a command that starts a
session needs `<project>`: a unique part of the file name (e.g. `shop`) or a path. Elsewhere (the
kit, a launcher chat) `/kit status` covers all projects and every other command needs `<project>`.
Never ask the user which project they mean while the chat is inside a checkout.

Everything you write into files, issues, PRs or briefs is English; answer the user in the
language they use. Keep this chat small: run the scripts, start sessions, report in a few lines.
Never read a brief into the chat except to pass it as a prompt, never paste script output
verbatim, never do the project work here.

## `/kit` or `/kit status`

1. Run `python3 KIT/playbook/session-briefs/kit-status.py` (inside a checkout it reports that
   project only; elsewhere all projects, or `kit-status.py <project>`; `--all` forces all).
2. Report "Needs you" first, one line per item with its URL (blocked issues and open owner
   questions, PRs marked "Not merged" with the reason, parked PRs, stale locks, orphan worktrees,
   an ended chain). Then open PRs with CI state and review marker, the milestone's issues with
   their flags, the intake numbers (issues created and closed in seven days, open inbox lines, open
   bundles, open items per tier; "not set up" where the project has no inbox or labels yet),
   worktrees and locks. Omit empty sections. A project with `MERGE_BY=maintainer`
   (someone else merges; `merge_by` in the JSON) lists only our own PRs, as "Waiting for maintainer"
   with CI state, review decision and "taken over by maintainer" where others committed to one, and
   only the owner's issues: report those PRs as waiting, never as a running chain. When the
   project's JSON has `outcomes` (an `## Outcomes` section in its `docs/roadmap.md`,
   `MERGE_BY=session`), also report per outcome its status and next action, the next pick, the number of unassigned
   issues and the rule violations; the last two also appear under "Needs you", as the kinds `rule`
   and `unassigned`.
3. If the user wants to know which sessions are running, call `list_sessions` and match titles
   starting with "Issue" or "Maintainer" or names `issue-*`/`maint-*`/`outcome-*`; do not guess.
4. End with the one or two commands that make sense next (e.g. `/kit next`, `/kit pr <N>` for a
   "Not merged" PR whose reason is gone, `/kit triage` when the inbox holds 15 or more open lines).

## `/kit issue <N> [--milestone T] [--handover "after merge"|"after PR"] [--mode implement|reconcile|check]`

`--mode` says what the session does with the issue: build it (`implement`, the default), check
whether the work is already there and close or cut the issue (`reconcile`), or run the parent's
user check once its children are done (`check`). In an outcome project (the project's
`kit-status.py --json` has `outcomes`), look the issue up in that view first. When it is listed as
unassigned, or its skip reason is a hold, an open required issue, an integrated check waiting for its
children or an incomplete ship-together partner, tell the owner that and start only on an explicit
yes. Without `--mode`, take the issue's mode from the view.

1. Run `python3 KIT/playbook/session-briefs/fill-brief.py issue <N> [options] --out <scratchpad>/kit-brief.md`
   (outside a checkout: `issue <project> <N>`). If it exits non-zero, show its one-line reason
   (usually TODO values in the project file, or no registered project here) and stop.
2. `REPO_PATH`: the checkout you are in; outside one, `grep '^REPO_PATH=' ~/.config/project-kit/briefs/<project>.env`.
3. Start the session with `start_session`: `initiation: "user_asked"`, `context: "fresh"`,
   `use_worktree: false`, `cwd: <REPO_PATH>` (omit `cwd` when the chat already runs there),
   `prompt`: the full content of the brief file, `background`: "Issue session for <project>
   issue #<N>, started with /kit; the brief is the full prompt.", `name`: `issue-<N>`,
   `title`: "<project> #<N>" (the session renames itself to "<project> #<N>: <issue title>" once it
   has read the issue). Do not pass a model or effort.
4. Right after the start, call `detach_session` with the new session's id, so this chat is not
   woken by its turns (the brief also detaches itself; doing both is fine).
5. Delete the scratch brief file. Reply in one or two lines: the session link
   (`[Issue #<N>](#<sessionId>)`), that it runs on its own, and that `/kit status` shows progress.

The brief follows the project's `MERGE_BY`. With `maintainer` the session hands its PR over to the
maintainer instead of merging it and posts no comment on the issue or the PR.

## `/kit next`

1. Run `python3 KIT/playbook/session-briefs/kit-status.py --json --picker` (plus `<project>` outside
   a checkout). If the project's `picker_ok` is false, report its errors and stop.
2. If a chain is already running (an issue in progress without PR, or an open PR whose newest
   marker is neither "Not merged" nor "Merged"), say so with the number and stop: one chain per
   project unless the user asks for a parallel one. With `MERGE_BY=maintainer` only an issue in
   progress without PR is a running chain: our open PRs wait for the maintainer.
3. Use the project's `issues` and their `flags`. Pick the first open issue that has no PR, is not blocked, has no open owner question and is
   not in progress, by tier and order, not by issue number: ignore the issue with the project's
   inbox label (`INBOX_LABEL`, default `inbox`) and every issue without a tier label
   (`TIER_1_LABEL`, `TIER_2_LABEL`, `TIER_3_LABEL`, defaults `tier:1`, `tier:2`, `tier:3`; read them
   from the project file, the defaults apply where it does not name them); sort the rest by tier
   (`tier:1` first), inside a tier by the position in the lists of `docs/roadmap.md` of the
   checkout when the project file names a milestone (read only the roadmap lines that list that
   milestone's issues; issues the roadmap does not list come after those), then by issue number.
   Issues with the bundle label (`BUNDLE_LABEL`, default `bundle`) are ordinary work items. If none
   qualifies, say what blocks the candidates (owner questions, PRs) and how many open issues have
   no tier label (they are never picked), and stop. With `MERGE_BY=maintainer` the issue list is
   already limited to issues assigned to the owner, or opened by the owner without an assignee;
   never pick another person's issue, and the tier labels do not apply: the order is the roadmap
   order of the milestone, else the issue number.
   In a project whose JSON has `outcomes` (an `## Outcomes` section in `docs/roadmap.md`,
   `MERGE_BY=session`), step 3 is replaced: the pick is `outcomes.next`, the first workable issue of
   the first unfinished outcome (an issue of a partially merged ship-together group comes first).
   Say its outcome and mode and, one line each for at most five, why earlier candidates were skipped
   (`outcomes.skipped`). With no pick, say why (the skipped reasons, the number of unassigned issues,
   the rule violations) and stop. `outcomes` is `null` when the view could not be computed (an
   error line of the project says why): report that and stop; never fall back to the tier order.
4. Continue as `/kit issue <N>` with the milestone from the project file; in an outcome project as
   `/kit issue <N> --mode <mode>` with the mode of the pick.

## `/kit pr <N>`

Same as `/kit issue`, with `fill-brief.py maintainer <N>`, `name: maint-<N>`, title
"<project> #<issue>: review PR <N>" where `<issue>` is the issue the PR closes or references
(`gh pr view <N> --json body` / `glab mr view <N>`: `Closes #` or `Refs #`; without one, use
"<project>: review PR <N>"), and background "Maintainer session for
<project> PR <N>, started with /kit for a PR no session works on any more." Start it only for a PR
that carries a "Not merged" comment, has no live session, or that the user names explicitly. With
`MERGE_BY=maintainer` the brief is the one-round PR session (fixes, merges `origin/<main>` into the
branch, pushes once, never merges, posts nothing): start it for a PR under "Waiting for maintainer"
with red CI, conflicts or review comments to answer, and never for one marked "taken over by
maintainer": say that it is hands off instead.

## `/kit triage`

Starts the session that turns the findings recorded on the project's inbox issue into issues (only
for tier 1 and tier 2 lines), bundles and dispositions. It changes no code. Start it when the owner asks, when `/kit status`
shows 15 or more open inbox lines, or when five PRs were merged since the last "Triage run" comment
on the inbox issue.

1. If `kit-status.py` (as in `/kit status`) shows a lock `triage.lock` or `consolidate.lock` for the
   project that is not stale, a run is active: say so and stop.
2. Run `python3 KIT/playbook/session-briefs/fill-brief.py triage --out <scratchpad>/kit-brief.md`
   (outside a checkout: `triage <project>`). If it exits non-zero, show its one-line reason (no
   `INBOX_ISSUE` in the project file, `MERGE_BY=maintainer`, TODO values) and stop.
3. Start it like `/kit issue`, with `name`: `triage`, `title`: "<project>: triage", `background`:
   "Triage session for <project>, started with /kit to empty the inbox issue; it changes no code and
   writes to the issue tracker only; the brief is the full prompt." and `model`: a cheap model id
   (Sonnet or Haiku; the work is reading and writing tracker text), no `effort`.
4. Detach it, delete the scratch brief file, reply in one or two lines with the session link.

## `/kit consolidate`

Starts the one-off session that reduces the project's open `tier:3` issues: it proposes read-only
where each goes (into an existing bundle, into a new collected issue, as a duplicate, kept, closed
as obsolete), the owner says yes in that session's chat, and only then it creates the targets, verifies
them and closes the members. It changes no code. Start it only when the owner asks; there is no
trigger and `/kit status` never suggests it. Refused with `MERGE_BY=maintainer`.

1. If `kit-status.py` (as in `/kit status`) shows a lock `consolidate.lock` or `triage.lock` for the
   project that is not stale, a run is active: say so and stop.
2. Run `python3 KIT/playbook/session-briefs/fill-brief.py consolidate --out <scratchpad>/kit-brief.md`
   (outside a checkout: `consolidate <project>`). If it exits non-zero, show its one-line reason
   and stop.
3. Start it like `/kit triage`, with `name`: `consolidate`, `title`: "<project>: consolidate",
   `background`: "Consolidation session for <project>, started with /kit; it proposes first and
   changes the issue tracker only after the owner's yes in its chat; it changes no code; the brief
   is the full prompt." and `model`: a mid-tier model id (Sonnet) with `effort`: high; judging
   placement from issue bodies is not mechanical, but nothing here needs the top model.
4. Detach it, delete the scratch brief file, reply in one or two lines with the session link and
   that the owner answers the proposal there, in that session's chat.

## `/kit outcome [<id>]`

Starts the orchestrator session for one outcome of a project that works by outcomes: it works the
outcome's issues with one fresh subagent per task and merges them one after the other. It is a
second way of working beside the chain of `/kit issue` and `/kit next`, which stays. Without `<id>`
read `kit-status.py --json --picker`. If the project's `picker_ok` is false, report its errors and
stop. Take the outcome of `outcomes.next`, else the first outcome that is not `passed`.

1. Run `python3 KIT/playbook/session-briefs/fill-brief.py outcome <id> --out <scratchpad>/kit-brief.md`
   (outside a checkout: `outcome <project> <id>`). If it exits non-zero, show its one-line reason
   (no Outcomes section, unknown id, `MERGE_BY=maintainer`, TODO values) and stop.
2. If an issue chain is running (as in `/kit next`, step 2) or an outcome session for the project
   runs (`list_sessions`, names `outcome-*`), say so, delete the scratch brief and stop, unless the
   user asks for a parallel one. Never two sessions on the same outcome.
3. Start it like `/kit issue`, with `name`: `outcome-<id>`, `title`: "<project> outcome <id>",
   `background`: "Outcome session for <project> outcome <id>, started with /kit; it works the
   outcome's issues with one fresh subagent per task and merges them one by one; the brief is the
   full prompt." Do not pass a model or effort: it orchestrates on the chat model.
4. Detach it, delete the scratch brief file, reply in one or two lines with the session link.

## `/kit bug <description>` and `/kit feat <description>`

The owner describes a defect or a capability in a sentence or two; you turn it into an issue that
follows the project's template and rules, get the owner's OK, create it, and start its session.

1. Facts: `REPO`, `HOST_CLI`, `HOST_ISSUE_TEMPLATE`, `MAIN_BRANCH`, `MILESTONE` from the project
   file; `REPO_PATH` is the checkout.
2. Draft with a `builder` subagent (say "You are at delegation level 1 of max 2 — do not spawn
   subagents"), so this chat stays small. Its brief: the owner's words verbatim; the template file
   at `REPO_PATH/HOST_ISSUE_TEMPLATE`; the rules "Work comes from issues" and "Cut before coding" in
   `REPO_PATH/AGENTS.md`; `docs/acceptance/README.md` for the user check. It reads the code only as
   far as the draft needs (`rg -n`, line ranges) and returns, in English: a title (imperative, under
   70 characters) and the body in the template's sections. For `bug`: "Why it happens" is
   mandatory, with file references checked against `origin/<MAIN_BRANCH>`, and the acceptance list
   names the regression test that is red before the fix. For `feat`: leave "Why it happens" out.
   "User check" has concrete values worked out from the domain, never from the implementation,
   and "Checked by: agent" unless an agent cannot go there (real device, mail, payment) — then
   `owner`. Acceptance keeps only the boxes that apply. "Out of scope" names what is deliberately
   left out. If the description bundles more than one mechanism, the builder returns one draft per
   mechanism, in build order. It may add at most two questions where the owner's words leave a
   fact open that the draft cannot do without.
3. Show the owner the title and the full body (and the builder's questions, if any) and wait for
   the OK or corrections. Do not create anything before the OK; apply corrections yourself.
4. Create it: GitHub `gh issue create -R REPO --title "<title>" --body-file <scratchpad>/kit-issue.md --label task [--milestone "<MILESTONE>"]`;
   GitLab `glab issue create -R REPO -t "<title>" -F <scratchpad>/kit-issue.md -l task [-m "<MILESTONE>"]`
   (if `-F` is not accepted, pass `-d "$(cat <file>)"`). With `MERGE_BY=maintainer` leave out the
   label: the tracker and its labels are the maintainer's, and `task` may not exist there, which
   makes the create fail. The issue is still the owner's own, opened without an assignee, so
   `/kit next` can pick it. Take the number from the output, delete the scratch file, and post the
   issue link.
5. Ask in one line whether to start it now; on yes, continue as `/kit issue <N>` (one chain per
   project: if a chain is running, say so and leave the issue for `/kit next`). With several
   drafts, create all, start only the first.

## `/kit init [<repo-path>]`

Run `python3 KIT/playbook/session-briefs/fill-brief.py init <repo-path>` (default: the checkout
you are in) and show the TODO keys it reports with their meaning (the project file explains each
key in a comment). Do not invent values; ask the user for the ones you cannot derive, write them
into the file, and run `fill-brief.py check`.
Then offer `/kit scripts` once: a project that adopts the kit usually has procedures its sessions
have been running by hand.

## `/kit scripts`

Finds procedures that sessions run by hand again and again, so that they can become scripts and
stop costing tokens on every run. It changes nothing and creates an issue only after the owner's
yes. Run it once for a project that adopts the kit and whenever the owner asks; between those,
sessions record such procedures as `repeat` lines in the inbox and the triage run asks the owner
about them.

1. Start ONE fresh `builder` agent for this one task (never a resumed one) with this brief: "In
   <repo-path>, read-only: read `AGENTS.md`, `CONTRIBUTING.md`, the Makefile, `scripts/` and the CI
   file, the comments of the last 30 merged PRs (`gh pr list -R <repo> --state merged --limit 30
   --json number`, then `gh pr view <n> -R <repo> --comments`; GitLab: `glab mr list -R <repo>
   --merged`, `glab mr view <n> --comments`) and the open `repeat` lines of the inbox issue. List
   every procedure of three or more commands that was run by hand at least twice and that no
   script, make target or documented command covers. Per procedure: what it is for, the commands,
   two places where you saw it, how often it runs (every PR, every release, rarely) and the step
   of a session that would call a script. Change nothing and file nothing. No candidate is a valid
   answer. You are at delegation level 1 and a leaf."
2. Show the user the list, the most frequent first, and ask which ones should become scripts.
3. For each one the user picks, draft the issue as in `/kit feat` (title `chore(scripts): …`;
   Proposed change: one script or make target, a test of its refusals, its row in the command
   table of `AGENTS.md` and the session step that calls it; User check: none) and create it after
   the owner has seen the full draft. For each one the user refuses, post a comment headed "Owner
   decision" on the inbox issue that names the procedure, so that a triage run dismisses later
   `repeat` lines for it.

## `/kit queue`

Drafts how a project's open backlog is grouped into outcomes: the order of the outcomes, the issues
of each and the logic between them. It is how a project starts to work by outcomes, and how issues
that no outcome has yet are placed. It is refused with `MERGE_BY=maintainer`: the tracker and its
labels are the maintainer's there. It only drafts: nothing is written before the owner's yes.

1. Start ONE fresh `builder` agent for this one task (never a resumed one) with this brief, KIT
   written out as its full path: "In <repo-path>, read-only: read the open issues with their
   labels and bodies (`gh issue list -R <repo> --state open --limit 300 --json
   number,title,labels,body`; GitLab: the equivalent in `kit/gitlab/cli.md`), the comments only of
   issues whose body points at dependencies, `docs/roadmap.md` (the milestones and an existing
   `## Outcomes` section), `docs/feature-status.md` and `docs/acceptance/journeys.md`. The format
   of the section is the module docstring of KIT/playbook/session-briefs/outcomes.py. Read the
   code only to judge whether the work of an issue is already there (`rg`). Return (a) the complete `## Outcomes` section in that format:
   outcomes ordered release-critical first, then by dependency, then by the most urgent tier; each
   sentence says what a user can do afterwards; a mode for every issue that is not plain
   implement, each with a one-line reason (reconcile: where the code already seems to meet the
   acceptance list; check: a parent and its children); `requires`, `ship together` and `hold`
   lines, each with where you saw the dependency; (b) the outcome label of every issue; (c) the
   issues you could not place, with the reason; (d) at most three questions. Change nothing, file
   nothing and post nothing. You are at delegation level 1 and a leaf: do not spawn subagents."
2. Show the owner the section verbatim, the table of issues and their labels, the issues that could
   not be placed and the questions, and wait. Apply corrections yourself. Write nothing before the
   owner's yes.
3. On the yes: create the missing labels `<OUTCOME_LABEL_PREFIX><id>` (default prefix `outcome:`;
   `gh label create`, GitLab `glab label create --name`) and give each issue its one outcome label
   while removing any other outcome label (GitHub `gh issue edit N --add-label … --remove-label …`,
   GitLab `glab issue update N --label … --unlabel …`). The section itself is a change to
   `docs/roadmap.md` and goes the project's normal way: create the issue `docs(roadmap): add the
   outcomes section` as `/kit feat` step 4 does (the section verbatim under "Proposed change", User
   check: none) and start it with `/kit issue <N>`. The owner's yes on the draft covers creating
   the issue. The owner may also commit the section directly instead.

## Rules

- This chat starts sessions and drafts issues; it never implements, reviews, merges, triages or consolidates itself. With
  `MERGE_BY=maintainer` no session merges either, and none comments on the maintainer's issues
  or PRs.
- An issue is created only after the owner has seen the full draft and said yes.
- `/kit scripts` only searches and lists: it changes nothing in the repository, and an issue for a
  script goes through the same full draft and yes.
- One chain per project at a time unless the user asks for a parallel chain (`--handover "after PR"`).
- `/kit queue` only drafts and lists: it changes nothing until the owner has seen the section, the
  labels and the open questions and said yes. `/kit outcome` and `/kit queue` are never used for
  `MERGE_BY=maintainer`.
- One outcome session per outcome. The open issue worktrees and PRs of an outcome session count as
  a running chain for `/kit next`.
- Never start a maintainer session for a PR whose issue session is still running.
- Never remove locks or worktrees from here; report them and let the user decide.

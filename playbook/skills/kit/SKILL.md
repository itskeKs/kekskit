---
name: kit
description: >
  Run when the user invokes /kit. Works on the project whose checkout the chat runs in: /kit status
  shows its open PRs, issues, worktrees and locks and what needs the owner; /kit next [<outcome-id>],
  /kit issue <N> and /kit pr <N> start a detached issue or maintainer session, the first link of a
  chain (the issue session hands its PR to a fresh maintainer session, which merges it and starts
  the next issue; /kit next picks by outcome) that goes on by itself in Codex and with one click of
  the owner per hand-over in the Claude desktop app; /kit bug <text> and
  /kit feat <text> draft the issue from a sentence, create it after the owner's OK and start its
  session; /kit triage starts the detached session that empties the project's inbox of recorded
  findings; /kit consolidate starts, on the owner's word, the one-off session that proposes and then
  merges the project's open tier 3 issues; /kit update starts the detached session that ports the
  kit's changes of the files it copied into the project and opens one PR for them. In a project that
  works by outcomes, /kit outcome <id> starts the detached session that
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

The work runs as a chain of sessions, each with an empty context. By default an issue session takes
one issue to an open PR and hands the PR to a fresh maintainer session, which reviews, fixes and
merges it and then starts the issue session for the next issue, so one issue is in progress at a
time (`/kit issue` names the other timings). The chain keeps going past an issue or PR that ends
blocked or unmerged (the session records the reason on the issue or PR) and ends only when the
picker has no issue left, its data is incomplete, or another chain is running.
`/kit next`, `/kit issue <N>` and `/kit pr <N>` each start the chain at one link; this chat never
runs a link itself. In Codex the chain goes on by itself from there. In the Claude desktop app the
app starts a session only on the owner's own turn and refuses the start in a session that another
session started, so each hand-over takes one click of the owner: the session ends its report with a
closing question (`Start the maintainer session for PR <N>?`, `Start the session for issue #<N>?`)
that the app renders as a button, and the command (`/kit pr <N>`, `/kit next`) is the other way to
the same start; the owner uses one of the two. Sessions propose no card for it.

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
   worktrees and locks, and the project's one `kit` line (how many files the project copied from the
   kit changed in the kit since its `KIT_SYNCED` commit, or that none did, or that the commit is not
   recorded: information, never an item of "Needs you"; never record a commit yourself, the owner
   names it). Omit empty sections. A project with `MERGE_BY=maintainer`
   (someone else merges; `merge_by` in the JSON) lists only our own PRs, as "Waiting for maintainer"
   with CI state, review decision and "taken over by maintainer" where others committed to one, and
   only the owner's issues: report those PRs as waiting, never as a running chain. When the
   project's JSON has `outcomes` (an `## Outcomes` section in its `docs/roadmap.md`,
   `MERGE_BY=session`), lead with the outcomes, right after "Needs you": per outcome its status
   (passed, partially evidenced, not started, blocked or failed; a held outcome says so in its next
   action), how many of its issues are closed, and its next action; then the next pick, the number
   of unassigned issues and the rule violations (the last two also appear under "Needs you", as
   the kinds `rule` and `unassigned`). Leave the milestone's issue list out there and name an
   issue only where it needs the owner or is an outcome's next action.
3. If the user wants to know which sessions are running, call `list_sessions` and match titles
   starting with "Issue" or "Maintainer" or names `issue-*`/`maint-*`/`outcome-*`; do not guess.
4. End with the one or two commands that make sense next (e.g. `/kit next`, `/kit pr <N>` for a
   "Not merged" PR whose reason is gone, `/kit triage` when the inbox holds 15 or more open lines,
   `/kit update` when the `kit` line reports copied files changed since the sync commit).

## `/kit issue <N> [--milestone T] [--handover "after merge"|"after PR"|none] [--mode implement|reconcile|check] [--outcome <id>]`

`--mode` says what the session does with the issue: build it (`implement`, the default), check
whether the work is already there and close or cut the issue (`reconcile`), or run the parent's
user check once its children are done (`check`). In an outcome project (the project's
`kit-status.py --json` has `outcomes`), project that output locally to the entry for #N and
any errors for its project. When it is listed as
unassigned, or its skip reason is a hold, an open required issue, an integrated check waiting for its
children or an incomplete ship-together partner, tell the owner that and start only on an explicit
yes. Without `--mode`, take the issue's mode from the view.

`--milestone` and `--handover` override the project file for this chain. In the default relay
(`--handover "after merge"`) the issue session takes the issue to an open PR and hands that PR to
a fresh maintainer session, which merges it and starts the issue session for the next issue, one
issue at a time; `none` makes the chain a single link (the PR still goes to a maintainer session,
which merges it and starts nothing), and `after PR` is the parallel chain, in which the issue
session starts its successor once its PR is open and reviews and merges the PR itself. `--milestone none` only removes
the milestone filter of the next-issue pick; it no longer ends the chain. `--outcome <id>` prefers
that outcome all along the chain; `fill-brief.py` accepts it only with `after merge` and in a
project with an Outcomes section, and refuses it otherwise.

Before step 1, run `python3 KIT/playbook/session-briefs/kit-status.py --next` as `/kit next` step 1
does and read only `picker_ok`, `running`, `outcomes` and `merge_by`. When `running` names a claim
or an active PR that is not issue #N's own (a claim of #N, or a PR that closes or references #N),
another chain is at work: say so with its kind and number, and start only on the user's explicit
yes, which makes this a second chain. If `picker_ok` is false, the check cannot be made: report
its errors and start only on the user's yes as well. When `merge_by` is `session` and `outcomes` is
`null`, add one line to the reply of step 5: the project has no outcomes, the chain goes by tier,
and `/kit queue` sets them up. That line blocks nothing.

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
   (`[Issue #<N>](#<sessionId>)`), that it runs on its own (the app asks for one click at each hand-over to the next session), and that `/kit status` shows progress.

The brief follows the project's `MERGE_BY`. With `maintainer` the session hands its PR over to the
maintainer instead of merging it and posts no comment on the issue or the PR.

## `/kit next [<outcome-id>]`

Starts the chain at the next due issue. `<outcome-id>` prefers that outcome: the chain stays with it
while it has a workable issue and then follows the normal order by itself. When an outcome is
finished the chain goes on with the next one.

1. Run `python3 KIT/playbook/session-briefs/kit-status.py --next` (plus `<project>` outside
   a checkout, and `--outcome <id>` when the user named an outcome). Pass an explicit
   `--milestone` override as one literal argument. If `picker_ok` is false, report the bounded
   `errors` and `counts.errors` and stop.
2. If `running` names an issue claim without a PR or an active PR, say so with its number and
   stop unless the user explicitly asks for a parallel chain. An open PR with a latest marker
   of "Not merged" or "Merged", or with the label `parked`, does not count as running. In
   maintainer mode, open PRs wait for the maintainer.
3. Report in a few lines, never the JSON. When `outcomes` is a list, name the outcomes grouped by
   `state` (in progress, not started, passed, held; for those in progress the closed and open
   issues and `next_action`), a `status` of blocked or failed where an outcome has one, the pick
   (`next`) with its outcome and mode and the reasons in `skipped`, the `preferred.reason` when
   `preferred.used` is false, and, when `counts.unassigned` is above zero, that that many issues
   carry no outcome label and `/kit queue` places them. When `outcomes` is `null` and `merge_by`
   is `session`, the project has no outcomes yet: say so and continue as `/kit queue` (it drafts
   the section and the labels, and nothing is written or started before the owner's yes); when the
   owner answers that the work should go by tier, use the returned tier pick instead. With
   `merge_by` `maintainer` there are no outcomes and nothing changes.
4. If there is no pick (`next` is null), report why using `counts` and any `skipped` or
   `violations` samples, and for outcomes whether every outcome has passed (from
   `counts.outcome_states`, not from the listed `outcomes`, which may be cut short) or nothing is
   workable and how many issues are unassigned, then end. With or without a pick, name
   `counts.leftover_branches` when it is above zero: open issues with a branch `issue-N` but no
   worktree, the leftover of an aborted session, which the pick passes over (in the outcomes'
   order it names them in `skipped`) until the owner removes the branch.
5. Otherwise start at once as `/kit issue <N>` with the returned mode, the effective milestone as
   `--milestone` (use `--milestone none` for JSON `null`) and, when the user named an outcome,
   `preferred.known` is true and the project's handover is `after merge`, `--outcome <id>`, also
   when `preferred.used` is false at this pick: the preference then carries along the chain. With
   `preferred.known` false, report `preferred.reason` and go on without a preference. The pick
   already includes its Outcomes eligibility, so skip the separate Outcomes lookup for a manually
   chosen issue, and step 2 stands for the `running` check of `/kit issue`. Keep the claim and
   duplicate checks.

## `/kit pr <N> [--milestone T] [--handover "after merge"|"after PR"|none] [--outcome <id>]`

Same as `/kit issue`, with `fill-brief.py maintainer <N>` (it takes `--milestone`, `--handover` and
`--outcome` as `/kit issue` does), `name: maint-<N>`, title
"<project> #<issue>: review PR <N>" where `<issue>` is the issue the PR closes or references
(`gh pr view <N> --json body` / `glab mr view <N>`: `Closes #` or `Refs #`; without one, use
"<project>: review PR <N>"), and background "Maintainer session for
<project> PR <N>, started with /kit for a PR no session works on any more." Of the check before
`/kit issue` step 1 it keeps only the line on outcomes: a maintainer session finishes a PR that is
already there, and its "Next issue" starts nothing while another chain runs. When the PR's latest
push or comment is less than two hours old and it carries no "Not merged" comment, the session's
step 1 would take it for a PR a session still works on and end. If the PR closes or references an
issue, ask the user once whether the session that last pushed to it, usually its issue session,
has ended or was aborted (after a failed hand-over the issue session's report says that it has
ended). On a yes, add the hand-over facts read from the host,
`--from-issue <the issue the PR closes or references> --head <the PR's head SHA> --base <the PR's target branch>`
(`gh pr view <N> --json headRefOid,baseRefName,body` / `glab mr view <N> -F json`: `sha`,
`target_branch`, `description`); they render the hand-over paragraph that lifts the two-hour rule,
with every `MERGE_BY` and every handover. On a no, and for a PR that names no issue (the facts
need one, so there is nothing to ask), start nothing and say when the two hours are over. After its merge, or
after an exit without one ("Not merged"), the session continues the chain and starts the issue session for the next issue (in the Claude desktop app once the owner has clicked its closing question), unless the handover (the
option or the project file) is `none` or `after PR`. Start it only for a PR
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

## `/kit update`

Starts the session that ports the kit's changes of the files it copied into the project (the `kit`
line of `/kit status`: `kit: N copied files changed since <sha>`) by hand, hunk by hunk, into the
project's own files and opens one PR with a table of what was ported and what was skipped and why.
It changes nothing else in the project and reviews and merges nothing: the PR goes to
`/kit pr <N>`, whose maintainer session records the new `KIT_SYNCED` after the merge. Start it when
the owner asks, and offer it when `/kit status` shows copied files changed since the sync commit.
With `MERGE_BY=maintainer` it works too: no issue, nothing posted, and the owner records the state
once the maintainer has merged the PR.

1. If an open PR from a branch `chore/kit-update-*` exists (`gh pr list -R <REPO> --state open
   --limit 200 --json number,headRefName`; GitLab `glab mr list -R <REPO> -P 100 -F json`, field `source_branch`;
   `REPO` and `HOST_CLI` from the project file), a run is under way: name it, offer `/kit pr <N>`
   instead of a second run, and stop.
2. Run `python3 KIT/playbook/session-briefs/fill-brief.py update --out <scratchpad>/kit-brief.md`
   (outside a checkout: `update <project>`). If it exits non-zero, show its one-line reason and
   stop. For "KIT_SYNCED is not set" ask the owner which kit commit the project's copied files come
   from (the sha `bootstrap.sh` printed, or the commit they were last ported from) and record it
   only after their answer, with `fill-brief.py synced <project> --commit <sha>`; never guess it
   and never take the kit's `HEAD` for it. For "nothing to port" say so: the copies are in sync.
3. Start it like `/kit triage`, with `name`: `kit-update`, `title`: "<project>: kit update",
   `background`: "Kit update session for <project>, started with /kit; it ports the kit's changes of
   the copied files into the project by hand and opens one PR; it reviews and merges nothing; the
   brief is the full prompt." and `model`: a mid-tier model id (Sonnet) with `effort`: high; writing
   a rule into a project's own wording is judgment, but nothing here needs the top model.
4. Detach it, delete the scratch brief file, reply in one or two lines with the session link and
   that its PR goes to `/kit pr <N>` once it is open (`--handover none` when no chain is to follow
   its merge). Say too that an open update PR counts as a chain at work: until it is merged or
   parked, `/kit next` and a running chain start no further issue.

## `/kit outcome [<id>]`

Starts the orchestrator session for one outcome of a project that works by outcomes: it works the
outcome's issues with one fresh subagent per task and merges them one after the other. It is a
second way of working beside the chain of `/kit issue` and `/kit next`, which stays. Without `<id>`,
read `kit-status.py --json --picker` for the selected project. Project the output locally to
`picker_ok`, at most five errors and their total count, `outcomes.next`, and the first outcome
whose status differs from `passed`. If `picker_ok` is false, report its errors and stop. Take the
outcome of `outcomes.next`, else that first unfinished outcome.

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
   70 characters) and the body in the template's sections. For `bug`: it triggers the defect
   before it names a cause, with the smallest command, existing test or request that shows the
   wrong behaviour, and changes nothing in the checkout (a throwaway test lives in the scratchpad
   and is deleted afterwards; it starts no service that is not already running). "Why it happens"
   is mandatory and begins with `Reproduced: <what was run> → <what it showed>` or
   `Not reproduced: <reason>` (a real device, production data, a service it may not start); the
   cause follows with file references checked against `origin/<MAIN_BRANCH>`, marked as assumed
   where the reproduction did not confirm it, and the acceptance list names the regression test
   that is red before the fix. For `feat`: leave "Why it happens" out. It searches the code for
   the capability first (`rg` for its terms, the routes, commands or screens it would touch), and
   "Proposed change" begins with where the capability attaches: the existing mechanism it reuses
   and the entry points it touches, each with a file reference checked against
   `origin/<MAIN_BRANCH>`, and which part of it the code already does. If the code already does
   all of it, the builder returns that with the references instead of a draft, and you tell the
   owner and create nothing.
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
5. Ask in one line whether to start it now; on yes, continue as `/kit issue <N>` (it starts the
   chain at that issue, and the chain then goes on in the picker's order). Its `running` check
   applies: if another chain is running, say so; a second chain starts only on the user's explicit
   yes, and otherwise the picker takes the issue in its turn. With several drafts, create all,
   start only the first.

## `/kit init [<repo-path>]`

Run `python3 KIT/playbook/session-briefs/fill-brief.py init <repo-path>` (default: the checkout
you are in) and show the TODO keys it reports with their meaning (the project file explains each
key in a comment). Do not invent values; ask the user for the ones you cannot derive, write them
into the file, and run `fill-brief.py check`. `KIT_SYNCED` is no TODO: ask the owner once which kit
commit the project's copied files come from (the sha `bootstrap.sh` printed) and record it with
`fill-brief.py synced <repo-path> --commit <sha>`; when they do not know it, leave it unset
(`/kit update` needs it).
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
   check: none) and start it with `/kit issue <N>` (the chain then goes on by the new section after
   its merge; `--handover none` ends it there). The owner's yes on the draft covers creating
   the issue. The owner may also commit the section directly instead.

## Rules

- This chat starts sessions and drafts issues; it never implements, reviews, merges, triages, consolidates or ports
  kit changes itself. With
  `MERGE_BY=maintainer` no session merges either, and none comments on the maintainer's issues
  or PRs.
- An issue is created only after the owner has seen the full draft and said yes.
- `/kit scripts` only searches and lists: it changes nothing in the repository, and an issue for a
  script goes through the same full draft and yes.
- One chain per project at a time. `/kit next` and `/kit issue` name a running claim or PR
  (`running`) and start a second chain only on the user's explicit yes; `--handover "after PR"` is
  the parallel chain. `/kit next`, `/kit issue` and `/kit pr` each start one chain.
- `/kit queue` only drafts and lists: it changes nothing until the owner has seen the section, the
  labels and the open questions and said yes. `/kit outcome` and `/kit queue` are never used for
  `MERGE_BY=maintainer`.
- One kit update run per project: an open PR from a branch `chore/kit-update-*` is the run in
  progress, and `/kit pr <N>` finishes it. Only `fill-brief.py synced` records `KIT_SYNCED`, at the
  owner's word or in the maintainer session that merged the update PR.
- One outcome session per outcome. The open issue worktrees and PRs of an outcome session count as
  a running chain for `/kit next`.
- Never start a maintainer session for a PR whose issue session is still running.
- Never remove locks or worktrees from here; report them and let the user decide.

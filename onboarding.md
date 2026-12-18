# Onboarding a new project

One session, one afternoon: at the end the repo has the working contract, the gates, the
templates, milestones and issues, and the first issue session can start. The steps build on each
other; anyone taking over an existing repo with a backlog needs all of them except step 9, which is
optional.

## Prerequisites

The global layer is on the machine: `~/.claude/CLAUDE.md`, the agents in `~/.claude/agents/`, the
skills `/rpa-init` and `/rpa-gen-rules`, the wrapper `codex-task`. `./install-global.sh` in the kit
directory installs the policy and the four agents and skips what already exists (`--dry-run`
previews it); the skills and `codex-task` you provide yourself. The host CLI (`glab` or `gh`) is
logged in by the owner: `glab auth status --hostname <host>` or `gh auth status`. Agents never
enter tokens; if the login is missing, the session reports it and keeps working locally.
`make doctor` in the kit directory checks all of this read-only and prints the fix for each gap.

The kit itself is never pushed into a project; only the copied files land in the target
repository. For a self-hosted GitLab instance the host is a parameter everywhere there:
`glab auth login --hostname <host>`, `GITLAB_HOST=<host>` for `glab` commands in the project,
`kit/gitlab/protect.sh --host <host>`.

## 1 Bootstrap

```bash
./bootstrap.sh /path/to/repo --host gitlab
```

The target must exist and be a Git repo (`mkdir … && git -C … init -b main`).
`bootstrap.sh` copies `kit/common/` and `kit/gitlab/repo/` (or `kit/github/repo/`), creates the
symlink `CLAUDE.md -> AGENTS.md`, replaces the host placeholders and `{{DEFAULT_BRANCH}}` in the
copied files and prints the next steps. It reads the main branch from the remote's current
default branch (`origin/HEAD`, set on a clone) and otherwise from the checked-out branch; an
existing repo therefore stays on `main`, `master` or `develop`.
Anyone copying the kit from a feature branch into a repo without `origin/HEAD` passes
`--default-branch <name>`; the output says where the value came from. Bytecode (`__pycache__`,
`*.pyc`) is never copied. Existing files are left untouched and listed as skipped;
if the repo already has a `Makefile`, the targets from `kit/common/Makefile`
(`test-agent-rules`, `docs-check`, `hooks`, the `TESTDB_LOCK`) are taken over by hand. First
commit: `chore: add project kit`. The output also names the kit commit it copied from; step 10 records it.

## 2 Warm up context: `/rpa-init`

Start a Claude Code session in the target repo and run `/rpa-init`. The skill reads code, docs and
tests, sets up the development environment the way the repo documents it, runs the tests and
writes a short project report (behavior from tests, gaps, risks). This report is the source for
`AGENTS.md` "What the code does not tell you", for the placeholders `{{TEST_CMD}}`,
`{{LINT_CMD}}`, `{{TEST_DB}}` and for the first issues.

## 3 Generate rules: `/rpa-gen-rules`

`/rpa-gen-rules` generates the paired rules `.claude/rules/<topic>.md` and
`.cursor/rules/<topic>.mdc` from code, tests and docs; the Codex hook from the kit
(`.codex/hooks.json`, `.codex/hooks/attach_rules.py`) attaches them. Afterwards:

```bash
make test-agent-rules
```

The test checks parity of the two trees, the symlink and the hook; before the rules are generated
it skips the rule tests with a clear notice. After that it requires, for every topic with `globs`,
a representative path in the dictionary `PROJECT_CASES` at the top of
`scripts/test_agent_rules.py` (path → topic; the set of topics must match the generated rules
exactly), so that a moved path or a new topic without a case stands out; the always-on topics are
checked by the SessionStart test.
Codex needs `/hooks` once per clone to confirm the two handlers.

## 4 Fill in the project facts

`grep -rn '{{' --exclude-dir=.git .` lists the open placeholders. Order:

- `AGENTS.md`: intro sentence, stack, license, owner; "What the code does not tell you" from the
  rpa-init report; the gates table with the real commands and `{{SUITE_DURATION}}`; under
  "Verification" the evidence for surface changes (`{{UI_EVIDENCE}}`: web, app or
  "no user interface", the comment names the three forms) and the sentence on the sweep test, if
  there is one; under "Databases and containers" keep exactly one of the two variants: A for
  projects with a database, migrations and a shared test DB (test DB, lock, production taboos),
  B for projects without a database (server, app, library: production is then hosts, releases,
  signing keys). The rules marked with `<!-- proven -->` stay, the HTML comments
  go. Without a test DB the lock section in `CONTRIBUTING.md` and the
  `TESTDB_LOCK` block in the Makefile also go.
- For the session briefs: note `{{SUITE_DURATION}}`, `{{LOCK_RULE}}` ("none" if the tests
  use isolated resources), `{{UI_EVIDENCE}}`, `{{BLOCKER_CATEGORIES}}` (the finding categories
  that are still fixed after the third review: data loss or corruption, wrong results in the
  core domain, access across users or tenants, data protection; `AGENTS.md` carries the same
  list) and `<LOCK_MAX>` (twice the suite duration plus 30 minutes); they appear in the tables
  of the briefs.
- `DESIGN.md`: derive it from the existing surface (tokens, components, states, formats);
  note deviations as debt with an issue number. Without a UI the file governs the visible
  surface that does exist (CLI output, API shapes, error codes).
- `docs/architecture.md`, `docs/feature-status.md`, `docs/roadmap.md`, `SECURITY.md`,
  `CONTRIBUTING.md`, the project's `README.md` (the docs map `docs/README.md` links to it).
- CI: in `.gitlab-ci.yml` the image `{{CI_IMAGE}}` and, if needed, the database service; in
  `.github/workflows/tests-on-pr.yaml` the toolchain step. Both only call Make targets. The
  gates (`lint`, `test`, `docs-check`) start immediately, release and deploy jobs depend on them
  and carry explicit rules so that an MR pipeline never creates a deploy job; manual
  runs ("Run pipeline") go through the gates like a push. Gates that CI cannot run
  (such as a build that needs macOS) are listed in the CI header comment, in `AGENTS.md` and as
  `<LOCAL_GATE>` in the briefs. If tests check file permissions, GitLab's Docker executor needs
  `FF_DISABLE_UMASK_FOR_DOCKER_EXECUTOR` (comment in the `test` job).

Then get `make lint`, `make test`, `make docs-check` and `make hooks` green and commit.

### Contract tests that pin down the old state

Many repos have tests that check sentences or sections of the previous `AGENTS.md`, `README.md`
or docs (documentation contracts, router tests). After the bootstrap they turn red. Before filling
in, search with `rg -n 'AGENTS.md|README.md|CONTRIBUTING.md' tests/` (or the stack's test
directory) and plan for them: these tests are switched to the new contract in the same PR or MR,
not loosened or deleted; a sentence that a test demands and that still holds stays in the
new `AGENTS.md`. Budget a round of its own per repo for this.

## 5 Backlog into milestones and issues

The roadmap (`docs/roadmap.md`) gets the goal in one sentence and the milestones as
headings with numbered issue lists; milestone 1 "Foundation" is pre-filled. Each backlog item
becomes an issue in the spec format of the template (`.gitlab/issue_templates/Default.md` or
`.github/ISSUE_TEMPLATE/task.md`): What, Why it happens (defects and gaps only, reproduced first, checked against
`main` with file:line), Proposed change (smallest change, reuse, files named; for a new capability
where it attaches), Acceptance
(checkboxes, each one verifiable), Out of scope (where it belongs instead). What only the owner
can decide goes in "Open decisions" of the roadmap and as an issue comment, never as a silent
assumption. Every issue gets a tier label (step 8): the issue sessions pick the next issue by tier,
and an issue without one is never picked.

Commands for GitLab are in [kit/gitlab/cli.md](kit/gitlab/cli.md) (`glab milestone create`,
`glab issue create --description-file … --label task --milestone …`); for GitHub the
`gh` column of the same table. The issue session can take over the transfer if the
backlog exists as a file; the decision what goes in stays with the owner.

## 6 Core journeys and first acceptance

Write five to fifteen core journeys with the owner in `docs/acceptance/journeys.md`: the flows
the product exists for, in user language, with a shared sample world (placeholders
`{{PERSONA}}`, `{{SAMPLE_DATA}}`, `{{JOURNEY_TITLE}}`) and results calculated by hand; the
files a user would bring along go under `docs/acceptance/data/`. In `AGENTS.md` under
"Verification" is `{{ACCEPTANCE_ENV}}`: where acceptance runs take place (local dev stack, portable
package, staging), never production, and whether every run gets its own environment. The owner
says this; if it is shared (shared staging, fixed ports), the sessions serialize their runs
via `/tmp/<project>-acceptance.lock`.

For an **existing project**, a first run of the blind acceptance agent over all journeys on the
main branch follows immediately ([playbook/acceptance.md](playbook/acceptance.md)). It shows what
does not work for a user today, before new work is added. The owner sorts the findings (Defect,
Usability, False alarm, As intended); the defects and usability problems are recorded as the briefs
prescribe (step 8): defects of one class together as one bundle issue in the spec format with a user
check, the rest as issues, and they come in the roadmap before new capabilities. A project that only
agents have checked in particular is green at issue level and still unusable for a user; this run
is the honest starting point. The automated twins of the journeys (`features/journeys/`)
come into being with these issues: every finding fails as a step in the twin before its fix.

## 7 CI gates and protection of the main branch

Let a pipeline or workflow run first so that the job names exist, then:

```bash
kit/gitlab/protect.sh group/project --host <host>
```

sets the protected main branch (`--branch` if it is not called `main`; nobody pushes directly,
maintainers merge), "Pipelines must succeed", "all discussions resolved", delete the source branch
after the merge; with `--approvals N` additionally required approvals, as far as the instance
offers them: on GitLab Free and on a self-hosted instance without Premium there are no
enforceable approvals, the API answers 403 or 404, and the script reports that and carries on.
Finally it lists CI variables that are not "protected": MR pipelines run branch code and can read
every unprotected variable, so deploy keys and tokens are set to "Protect variable" in the
project settings (the script does not change them). For GitHub:

```bash
kit/github/protect.sh owner/repo --check lint --check test --check docs
```

with exactly the job names from `tests-on-pr.yaml` as required checks (`--branch` if the main
branch is not called `main`). A pull request is required
(without required approvals, so that a single maintainer can merge; `--reviews N` raises that),
direct pushes are thereby off, admins are included, force-push and deletion are off. The release
job and the release workflow react to tags `vX.Y.Z`, which must lie on the main branch, and push
the image to the host's registry.

## 8 Findings intake (once per project)

Sessions do not file an issue per finding of a review or an acceptance run: a small one is fixed in
their own PR/MR, any other they record as one comment line on the open bundle of its class, on the
open issue that covers it, or on a standing inbox issue, and a triage run later sorts the lines (an
issue of its own only for a tier 1 or tier 2 line)
([workflow.md](playbook/workflow.md), "Findings: record first, triage later"). The briefs refuse
to fill until the project has these four things. Skip the step for a repository whose maintainer
merges (`MERGE_BY=maintainer`): its sessions post nothing on the tracker.

1. **Labels.** The default names are `bundle`, `inbox`, `tier:1` (launch blocker), `tier:2` (before
   launch) and `tier:3` (after launch). GitHub:
   ```bash
   gh label create bundle --description "One open issue per class of defect" --color 5319E7
   gh label create inbox --description "Standing issue for recorded findings" --color BFD4F2
   gh label create tier:1 --description "Launch blocker" --color B60205
   gh label create tier:2 --description "Before launch" --color D93F0B
   gh label create tier:3 --description "After launch" --color FBCA04
   ```
   GitLab: `glab label create --name bundle --description "…" --color "#5319E7"` and so on
   ([kit/gitlab/cli.md](kit/gitlab/cli.md)). Other names go into the project file as
   `BUNDLE_LABEL`, `INBOX_LABEL`, `TIER_1_LABEL`, `TIER_2_LABEL`, `TIER_3_LABEL`.
2. **The inbox issue.** One issue with the label `inbox`; sessions only add comment lines to it, the
   triage run ticks them, nobody closes it. Note its number.
   ```bash
   gh issue create --title "Findings inbox" --label inbox --body "Standing issue. Sessions record findings here as comment lines (- [ ] class | place | what was seen | SHA | PR). The triage run (/kit triage) gives each line a disposition. Do not close."
   ```
3. **Tiers.** Give every open issue one tier label (`gh issue edit N --add-label tier:2`; GitLab
   `glab issue update N --label tier:2`). The tier is the work order: tier 1 before tier 2 before
   tier 3, inside a tier the roadmap order, then the issue number. An issue without a tier label,
   and the inbox, are never picked; `/kit status` shows how many open issues have none. Bundles
   are ordinary work items.
4. **The key.** Add one line to the project file `~/.config/project-kit/briefs/<project>.env`:
   `INBOX_ISSUE=<number>` (the number only, no `#`). The labels need no keys while they carry the
   default names. `fill-brief.py check <project>` then reports the file as complete; for a new
   project `fill-brief.py init` writes the line as a TODO.

`/kit triage` starts the triage run ([playbook/session-briefs/triage-session.md](playbook/session-briefs/triage-session.md))
when the inbox holds 15 or more open lines, five PRs were merged since the last run, or you want it.

The same inbox collects what sessions do by hand again and again. A session that runs a procedure
of three or more commands which an earlier session ran too records it as a line with the class
`repeat`. The triage run turns such a line into an issue for a script and asks you "Build this
script?" as a blocking question on that issue; `/kit status` shows it under "Needs you". Answer
with a comment headed "Owner decision"; a no is remembered, and later lines for the same procedure
are dismissed. For a project that already has a history, `/kit scripts` does this search once
over its documents and the comments of its last merged PRs and shows you the candidates.

A project that arrives with a large open backlog of tier 3 issues runs `/kit consolidate` once
after this step: a session proposes, read-only, which of them merge into a bundle or a new
collected issue, which are duplicates or obsolete, and changes the tracker only after your yes.

## 9 Working by outcomes (optional)

By default the sessions pick the next issue by tier. A project whose backlog, worked by issue
number, delivers pieces that nobody can use yet can work by outcomes instead: the issues are grouped
into ordered outcomes, each a sentence about what a user can do afterwards, with the logic between
the issues ([workflow.md](playbook/workflow.md), "Working by outcomes"). It builds on step 8, because
the tier still orders the issues inside an outcome. Skip it for a repository whose maintainer merges
(`MERGE_BY=maintainer`): its tracker and labels are not ours, and `/kit outcome` and `/kit queue`
refuse there.

1. **Draft.** `/kit queue`, in a chat that runs in the project's checkout. A fresh read-only agent
   reads the open issues, the roadmap, the feature status and the core journeys and returns the
   `## Outcomes` section, the outcome of every issue, the issues it could not place and at most three
   questions. Nothing is written yet.
2. **The owner's yes.** Read the section as a whole: is every sentence something a user can do, are
   the release-critical outcomes first, are the `reconcile`, `requires`, `ship together` and `hold`
   lines right? Correct it, answer the questions, then say yes.
3. **Labels.** On the yes, `/kit queue` creates the labels `outcome:<id>` and gives every issue
   exactly one (`gh label create outcome:checkout …`, `gh issue edit N --add-label outcome:checkout`;
   GitLab `glab label create --name …`, `glab issue update N --label …`). Another prefix goes into
   the project file as `OUTCOME_LABEL_PREFIX`. Labels come before the section: with the section but
   without labels, every issue counts as unassigned and nothing is picked.
4. **The roadmap.** The section is a change to `docs/roadmap.md`: `/kit queue` creates the issue
   `docs(roadmap): add the outcomes section` and starts its session, or you commit the section
   yourself. From its merge on, `/kit status` shows the outcomes first, `/kit next` names them with
   their state and starts at once on the next due issue (the first workable issue of the first
   unfinished outcome, whether or not a later one is already in progress; `/kit next <id>` prefers
   one outcome), and an issue without an outcome label is never
   picked. Before the section exists, `/kit next` in a `MERGE_BY=session` project says so and
   continues as `/kit queue`; you may answer that the work should go by tier. `/kit queue` runs
   again whenever new issues need a place.

## 10 Start the session chain

Every issue gets its own session with empty context, which takes it from claiming it to an open
PR/MR (to the handover to the maintainer, where the project file says `MERGE_BY=maintainer`: see
below). In Claude Code and in Codex alike that session hands the PR/MR to a fresh maintainer
session, which reviews, fixes and merges it and then starts the issue session for the next issue,
so one issue at a time is in progress. The templates are in
[playbook/session-briefs/](playbook/session-briefs/) (`<KIT_PATH>` in the templates is the kit's
local path, because the playbook does not live in the project). The owner starts only the
beginning of a chain (in the Claude desktop app, which starts a session only on the owner's own turn,
the owner also clicks once per hand-over, on the closing question a session ends its report with; in
Codex the chain goes on by itself), and the chain goes on past an issue that is released as blocked
or a PR/MR that ends unmerged, until the picker has no issue left, its data is incomplete or another
chain is running ([Workflow](playbook/workflow.md), "One session, one task"). `HANDOVER` in the project file
sets the timing: `after merge` (the default) is the chain above; with `after PR` the issue session
starts its successor as soon as its own PR/MR is open and reviews and merges that PR/MR itself, so
issues overlap; `none` starts no successor. Start with `after merge`; switch to `after PR` once the
chain runs smoothly. `MILESTONE=none` only means that the next issue is not filtered by milestone.

The simplest way is the `/kit` skill, used in a chat that runs in the project's main checkout:
link it once with `ln -s <KIT_PATH>/playbook/skills/kit ~/.claude/skills/kit`, register the project
with `/kit init` and complete the TODO values it names, then `/kit next` starts the chain at the next
unblocked issue by tier (in a project with an Outcomes section, step 9: by outcome, and `/kit next <id>`
prefers one; `/kit outcome <id>` starts a session for a whole outcome) as a detached session,
`/kit issue <N>` the chain at that issue, `/kit pr <N>` a maintainer session for a PR/MR (it
continues the chain after its merge), `/kit triage` a triage session for the inbox,
`/kit update` a session that ports the kit's changes to the copied files into the project as one
PR/MR, `/kit consolidate` (once, on your word) the
consolidation session for a grown tier 3 backlog, `/kit bug <text>` or
`/kit feat <text>` drafts an issue from a sentence and starts it after your OK, `/kit scripts` lists
procedures that sessions repeat by hand and that could become scripts, and `/kit status`
shows the project's PRs, issues, worktrees and locks and what needs you. Outside a checkout the commands take
the project name, and `/kit status` covers all registered projects.

Once the project is registered, record the kit commit its copied files come from, once:
`playbook/session-briefs/fill-brief.py synced <repo-path> --commit <sha>` with the sha `bootstrap.sh`
printed (`KIT_SYNCED` in the project file; without `--commit`, the `HEAD` of a clean kit checkout). A
project bootstrapped earlier names the kit commit its files were last ported from, or leaves it unset.
`/kit status` then counts the copied files that changed in the kit since, and `/kit update` ports them
and, after the merge of its PR/MR, records the new commit with the same command
([REFERENCE.md](REFERENCE.md#porting-a-change-to-a-bootstrapped-project)); without a recorded
commit it refuses and asks for one.

In Codex the same commands run as `$kit …`: link the supplement once with
`ln -s <KIT_PATH>/playbook/skills/kit-codex ~/.agents/skills/kit`. It reads the Claude skill and
maps the desktop app's session tools to the Codex app's thread tools. Run `$kit status` to see the
available work, then `$kit issue <N>` to choose an issue, `$kit pr <N>` for a PR/MR or `$kit next`
to use the picker. The chain is the one described above, with threads in place of sessions, and it
goes on when no milestone is configured. A block or failure leaves its thread visible and the chain
goes on past it. Each successful task archives its own chat after reporting and confirming any
required hand-over. Add the project name outside its checkout. To recover a PR/MR with no active
owner, use `$kit pr <N>`, which continues the chain after its merge. See
[Working with Codex](REFERENCE.md#working-with-codex) for the other entry points.

To start the sessions by hand:

1. A new, empty chat with the [issue session](playbook/session-briefs/issue-session.md) and
   `<TASK>` = first issue of the milestone; `playbook/session-briefs/fill-brief.py issue <repo-path> <N>
   --copy` fills the brief from `~/.config/project-kit/briefs/<project>.env`, which
   `fill-brief.py init <repo-path>` creates once. It has its diff checked by a `verifier`, opens the
   PR/MR and hands it to a fresh maintainer session, which has the PR/MR reviewed by a `verifier`
   with fresh context, fixes the findings, merges it and starts the issue session for the next
   issue. With `--handover "after PR"` the issue session instead starts its successor as soon as
   its PR/MR is open and reviews and merges it itself. If there is no unblocked issue left, the
   chain ends, and the owner restarts it as soon as the milestone has open issues again.
2. The [maintainer session](playbook/session-briefs/maintainer-session.md), which the issue
   session starts at its hand-over, and by hand only for a PR/MR that no session is working on
   anymore, with `<PR_NO>` = that PR/MR: a session ended without a merge (it never waits for the
   owner, for example for a user check `owner` or an answer, and waits at most an hour for a stack
   base; the comment "Not merged" on the PR/MR and its report give the reason), a session was
   aborted or a hand-over failed, a parked PR/MR has been released, or it comes from outside the
   kit. It brings the PR/MR to completion and, with `HANDOVER` `after merge`, then starts the issue
   session for the next issue. For a member of a stack whose session ended before the base was
   merged, in the parallel chain the base's session starts it itself after its merge.
3. The [triage session](playbook/session-briefs/triage-session.md) for the inbox issue, with
   `playbook/session-briefs/fill-brief.py triage <repo-path> --copy`: it records a disposition next
   to every open line, creates bundles and issues (for tier 1 and tier 2 lines) with a tier and changes no code.
4. The [outcome session](playbook/session-briefs/outcome-session.md), only for a project with an
   Outcomes section (step 9), with `playbook/session-briefs/fill-brief.py outcome <repo-path> <id>
   --copy`: it works the issues of one outcome with a fresh subagent per task and merges them one
   after the other.
5. The [consolidation session](playbook/session-briefs/consolidate-session.md), once and only on
   your word, with `playbook/session-briefs/fill-brief.py consolidate <repo-path> --copy`: it
   proposes how the open tier 3 issues merge, and changes the tracker only after your yes in its chat.
6. The [kit update session](playbook/session-briefs/update-session.md), when the files the project
   copied from the kit changed in the kit, with `playbook/session-briefs/fill-brief.py update
   <repo-path> --copy` (it needs `KIT_SYNCED`): it ports each change by hand into the project's own
   file or skips it with a reason, and opens one PR/MR with the table, which a maintainer session
   (`/kit pr <N>`) merges.

For a repository whose PRs someone else merges (an upstream project), set `MERGE_BY=maintainer` in
the project file (`session` is the default). The briefs then hold their maintainer-mode blocks:
the session assigns the issue to the owner and posts no comment on any issue or PR, hands its PR over
instead of merging it (no merge lock, no `pr merge`), merges `origin/<main>` into its branch and never
rebases or force-pushes, stops at once when anyone else pushes to or reworks the PR, and picks
successor issues only from the owner's own (assigned to the owner, or opened by the owner without an
assignee). The maintainer session then serves our open PR for one round and never merges. `MERGE_METHOD`
and `INBOX_ISSUE` may stay `TODO` (no maintainer-mode text reads them); `LOCK_MAX` is still needed for the acceptance lock.
`playbook/session-briefs/kit-status.py` lists such PRs as "Waiting for maintainer".

In the Claude desktop app a session starts its successor session with `start_session` (fresh
context, no fork, without an app worktree); that is why the owner also starts the first session of
each chain in the main checkout without an app worktree, because a successor session inherits its
predecessor's location.
The owner starts it from a new, empty chat, never from the chat in which they are planning: the app
wakes a session's starter with its whole context at the end of each of that session's turns, and
a full planning chat pays for that again for every finished session. Every session therefore
detaches from its starter first thing with `detach_session` (it is in the briefs). The app also
refuses `start_session` in a session that another session started (it starts sessions only on the
owner's own turn). Such a session proposes no session as a card, because one started from a card
cannot be detached, and ends its report with one closing question, `Start the maintainer session
for PR 42?` or `Start the session for issue #17?`, which the app renders as a button: each
hand-over takes one click of the owner, and the command the report names (`/kit pr 42`,
`/kit next`) is the other way to the same start, of which only one is used. For the
project sessions only the connectors and plugins the project needs should be switched on;
every MCP server pays its tool list in every step of every session.
In the terminal a session names the next issue or the PR/MR in its report, and the owner copies the
filled-in brief into a new chat. All sessions of a project run on one machine,
because the locks under `/tmp` and the worktree claims apply only there. Merging happens one at a
time under a short lock (`/tmp/<project>-merge.lock`), which a session holds only around updating
and merging, at most `<LOCK_MAX>` long; anyone who finds it taken waits for a limited time. All
sessions follow the [workflow](playbook/workflow.md) and the [roles](playbook/roles.md); Codex
briefs follow [playbook/codex-briefs.md](playbook/codex-briefs.md).

## What is deliberately not copied

- The project rules under `.claude/rules/` and `.cursor/rules/`: they describe layers,
  paths and invariants of a specific project and are generated per project with
  `/rpa-gen-rules`. Only the hook that attaches them comes from the kit.
- Domain pages (`docs/m*.md`), ADR contents, feature catalog, operations pages: the kit supplies
  skeletons and the rule for when a page comes into being, not the content.
- Deploy scripts, installers, compose files, server bootstrap: too project-specific. The kit
  names only the form (release on tag, deploy via an SSH key with a forced command,
  production taboos in `AGENTS.md`).
- The global layer (`~/.claude/…`, `codex-task`, skills): is already on the machine (the policy
  and the agents come from `install-global.sh`) and is maintained per machine, not per repo.
- `.gitignore`, license file, `.env.example`: depend on the stack and on the owner's choice of
  license.

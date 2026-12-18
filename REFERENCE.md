# project-kit: reference

This is the technical reference. [README.md](README.md) is the short version, [onboarding.md](onboarding.md)
the step-by-step recipe.

project-kit is a way of working for repositories in which several coding agents work in parallel,
plus the files and scripts that install it. Each issue gets its own agent session, every change is
reviewed by a fresh agent, and every milestone is accepted from the user's side. The owner decides
and logs in; agents do everything else that an agent can do. The kit targets GitHub and GitLab.

## How it works

The kit has three layers. Only the second is copied into your repository.

| Layer | Where it lives | What belongs to it |
| --- | --- | --- |
| 1 Global tooling | On your machine; policy and agents ship in [kit/global/](kit/global/) | The skills `/rpa-init` and `/rpa-gen-rules` (both hosts); with Claude Code the orchestration policy in `~/.claude/CLAUDE.md` and the agents `scout`, `builder`, `verifier` and `architect` in `~/.claude/agents/`; with Codex its own orchestration; in a mixed setup the Codex wrapper `codex-task` |
| 2 Files in the repo | [kit/](kit/) | Working contract `AGENTS.md` with a `CLAUDE.md` symlink, `DESIGN.md`, docs skeleton with a template for the core journeys, `SECURITY.md`, `CONTRIBUTING.md`, Makefile with `docs-check` and a rule test, Codex hook, Gherkin guide; per host an issue template, a PR/MR template, CI and a script that protects the main branch |
| 3 Process | [playbook/](playbook/) | The workflow, the roles, acceptance from the user's side, Codex briefs, the session prompts and the `/kit` skill that starts and oversees sessions |

The kit is not a dependency of the projects it serves. Clone it once, run `install-global.sh` once
per machine for the policy and the agents of layer 1, and `bootstrap.sh` copies layer 2 into each
repository. Project rules (`.claude/rules/`, `.cursor/rules/`) are not copied.
`/rpa-init` and `/rpa-gen-rules` generate them per project, and the Codex hook from the kit
attaches them.

A change follows this path. The owner keeps a roadmap with milestones. Each backlog item becomes an
issue in a spec format, with a user check that says what a user does and sees. The issue session
works in its own worktree, writes tests red first and opens the PR (GitLab: MR). In Claude Code and
in Codex alike it then hands the PR to a fresh maintainer session, which takes ownership. An
independent `verifier` reviews it, and the session that owns the PR fixes the findings
in rounds. A small finding outside the scope is fixed in that PR and listed under "Fixed in
passing"; every other one, and every finding after the third review, when the scope is frozen, is
recorded: a line on the open bundle of its class, on the open issue that covers it, or on the
project's inbox issue, which a triage session later sorts (an issue of its own only for a tier 1 or
tier 2 line; a blocker-category finding or a core journey step a user cannot finish is filed at
once). A procedure of several commands that sessions
keep running by hand is recorded the same way, with the class `repeat`; the triage session turns it
into an issue for a script and asks the owner first. After the merge, or after an exit without
one, the maintainer session starts the session for the next unblocked issue, so one issue is in
progress at a time and the chain keeps going past a block; it ends when nothing is left to pick.
The project key `HANDOVER` can start the successor as soon as the PR is open or not at all.
Before the merge of a PR with a user check, a blind acceptance agent
without code access tries the user check. Per milestone it runs over all core journeys, and the
owner accepts the result. A maintainer session that the owner starts (`/kit pr N`) recovers a PR
with no active owner and continues the chain the same way. In Codex each successor is started by
the session that ends; the Claude desktop app starts a session only on a turn the owner began and
refuses the start in every session that another session started, so there each hand-over takes one
click of the owner: the session ends its report with one closing question, which the app renders as
a button, and never proposes the session as a card (a session started from a card cannot be
detached). The command (`/kit next`, `/kit pr N`) is the other way to the same start.
Merges run one at a time under a short lock, so CI has checked exactly what lands.

In a repository where someone else merges (an upstream project we contribute to), the project file
says `MERGE_BY=maintainer`. The same briefs then switch blocks: the session claims its issue by
assigning it to the owner, hands its PR over to the maintainer instead of merging it, posts no
comment on issues or PRs (questions and outcomes go into its report), merges `origin/<main>` into
its branch, never rebases or force-pushes, and stops at once when anyone else pushes to the PR. It
picks successor issues only from the owner's own (assigned to the owner, or opened by the owner
without an assignee), and the maintainer session shrinks to one round of fixes on our open PR.
`kit-status.py` lists those PRs as "Waiting for maintainer". Without the key, `MERGE_BY=session`
applies and nothing changes. Working by outcomes ([Outcomes](#outcomes)) is for `MERGE_BY=session`
only.

Details: [workflow.md](playbook/workflow.md) (the path of a change), [roles.md](playbook/roles.md)
(owner, orchestrator, Codex, subagents), [acceptance.md](playbook/acceptance.md) (user check and
acceptance), [session-briefs/](playbook/session-briefs/) (the session prompts).

## Requirements

- `git`, `bash` and Python 3.
- `gh` (GitHub) or `glab` (GitLab), logged in by the owner. Agents never enter credentials.
- Claude Code or the Codex app; both run the whole process. In Claude Code the `/kit` skill starts
  detached sessions with the desktop app's session tools; in Codex the supplement skill runs the
  same commands as `$kit` and starts threads (see [Working with Codex](#working-with-codex)). In a
  terminal you paste the filled brief into a new chat instead. In the Claude desktop app each
  hand-over of a chain takes one click of the owner (see [How it works](#how-it-works)); in Codex the
  chain goes on by itself.
- Optional: ShellCheck or Docker, for the shell lint in `make test`.

The briefs expect the following on your machine. The kit ships the first two, which only Claude
Code needs, and installs them with `install-global.sh`; the rest is yours.

- With Claude Code: the orchestration policy in `~/.claude/CLAUDE.md`. Source: [kit/global/orchestration-policy.md](kit/global/orchestration-policy.md).
  It sets who orchestrates, which model does which work, how deep delegation goes, and how long an
  agent lives: one task per agent, resumed only for rework on that task while its context is small,
  and scripts instead of agents for what repeats. `install-global.sh` appends the policy once and
  never updates an existing block; after a change to the policy, replace the block between the
  markers by hand.
- With Claude Code: the agents `scout`, `builder`, `verifier` and `architect` in `~/.claude/agents/`. Source:
  [kit/global/agents/](kit/global/agents/). [roles.md](playbook/roles.md) describes what each one does.
  Codex has no counterpart to install; the supplement skill maps these roles to Codex threads and
  subagents.
- The skills `/rpa-init` and `/rpa-gen-rules`, from [EvilFreelancer/rpa-skills](https://github.com/EvilFreelancer/rpa-skills)
  (MIT). In Claude Code: `/plugin marketplace add EvilFreelancer/rpa-skills`, then
  `/plugin install rpa-init@rpa-skills` and `/plugin install rpa-gen-rules@rpa-skills`. In Codex:
  `codex plugin marketplace add EvilFreelancer/rpa-skills`, then install both from `/plugins`.
- The wrapper `codex-task DIR BRIEF_FILE [LOG]`, needed only in the mixed setup where Claude Code
  is the host and delegates implementation to Codex. You supply it; [kit/global/README.md](kit/global/README.md)
  says what the briefs expect of it. A Codex-hosted session implements directly and needs no wrapper.

`./install-global.sh` copies `kit/global/agents/*.md` to `~/.claude/agents/` and appends
`kit/global/orchestration-policy.md` to `~/.claude/CLAUDE.md`, inside a block between `<!-- project-kit:begin -->`
and `<!-- project-kit:end -->`. It creates missing directories and honors `HOME`. It never
overwrites an existing agent file and never adds a second block; it reports and skips both. A
policy that you pasted into `~/.claude/CLAUDE.md` by hand, without the markers, is recognized by its
heading "Subagent orchestration policy" and kept the same way; `doctor.sh` reports it as present.
`--dry-run` prints what it would do and changes nothing. To take a newer version of a file, remove
the old one (or the block) by hand and run it again. It does not touch `settings.json`.

If you use other tooling for these pieces, provide equivalents before you start sessions.

## Quick start

[onboarding.md](onboarding.md) has the long form. In short:

1. Clone the kit. Any path works for `bootstrap.sh`; the docs and the `/kit` skill assume
   `~/Developer/project-kit`. Install the policy and the agents once per machine.
   ```bash
   git clone git@github.com:itskeKs/kekskit.git ~/Developer/project-kit
   cd ~/Developer/project-kit && ./install-global.sh
   ```
   `make doctor` then checks the machine against [Requirements](#requirements): it prints one line
   per item with the fix for each gap and changes nothing.
2. Bootstrap the target repository, a new one or an existing one. Run this from the kit
   directory. Existing files are never overwritten, and skipped files are reported. Add
   `--dry-run` to preview.
   ```bash
   git -C ~/work/acme init -b main      # skip for an existing repository
   ./bootstrap.sh ~/work/acme --host github   # or --host gitlab
   ```
   The main branch comes from `origin/HEAD`, else the checked-out branch. `--default-branch NAME`
   sets it explicitly. The output names the kit commit the files were copied from and the command
   that records it (step 7).
3. Start Claude Code in the target repository. Run `/rpa-init`, then `/rpa-gen-rules`, then
   `make test-agent-rules`.
4. Fill `AGENTS.md` and `DESIGN.md` with the project facts and replace the open placeholders
   (see [Placeholders](#placeholders)). Then get `make lint`, `make test`, `make docs-check` and
   `make hooks` green and commit.
5. Move the backlog into milestones and issues in the spec format. Write the core journeys in
   `docs/acceptance/journeys.md` with the owner. [kit/gitlab/cli.md](kit/gitlab/cli.md) maps
   every `gh` command of the process to `glab`.
6. Let CI run once so the job names exist, then protect the main branch. Run this from the kit
   directory. `--host` is for a self-hosted GitLab instance.
   ```bash
   kit/github/protect.sh owner/repo --check lint --check test --check docs
   kit/gitlab/protect.sh group/project --host gitlab.example.com
   ```
   The checks are the job names from `tests-on-pr.yaml`. The GitLab script also lists unprotected
   CI variables; the owner protects those.
7. Start the first issue session in a new, empty chat, from the kit directory.
   `fill-brief.py init` writes the project file `~/.config/project-kit/briefs/<project>.env`
   once. Complete the TODO values it lists; `MERGE_BY` is `session` unless someone else merges the
   project's PRs. `/kit` reads the same file.
   ```bash
   playbook/session-briefs/fill-brief.py init ~/work/acme
   playbook/session-briefs/fill-brief.py synced ~/work/acme --commit <the sha bootstrap.sh printed>
   playbook/session-briefs/fill-brief.py issue ~/work/acme 1 --copy
   ```
   Or use the skill: `ln -s ~/Developer/project-kit/playbook/skills/kit ~/.claude/skills/kit`.
   In a chat that runs in the project checkout, `/kit init` does the same as `fill-brief.py init`.
   `/kit next` then starts the chain at the next unblocked issue (`/kit next <outcome-id>` prefers an
   outcome), and `/kit status` shows what needs the owner. `/kit issue <N>` and `/kit pr <N>` start
   the chain at one issue or one PR, and `/kit bug <text>`, `/kit feat <text>`, `/kit triage`, `/kit update` and, once and
   on the owner's word, `/kit consolidate` start other sessions. `/kit scripts` searches the project once, read-only, for procedures that were run by hand
   at least twice and lists them; a script is built only from an issue the owner agreed to. A project
   that wants to work by outcomes drafts them with `/kit queue` and starts the session of one with
   `/kit outcome <id>` ([Outcomes](#outcomes)). Before the first session, set up the findings intake once per project: the labels, the
   inbox issue and `INBOX_ISSUE` in the project file ([onboarding.md](onboarding.md), step 8).

All sessions of a project run on one machine, because the merge lock and the worktree claims live
under `/tmp`. See [Working with Codex](#working-with-codex) for the Codex tools.

## Repository layout

```
bootstrap.sh              copies kit/common and kit/<host>/repo into a repository,
                          creates CLAUDE.md -> AGENTS.md, fills host placeholders and the main branch,
                          names the kit commit it copied from
install-global.sh         copies kit/global/agents/*.md to ~/.claude/agents/ and appends the policy
                          to ~/.claude/CLAUDE.md in a marker block; never overwrites, --dry-run previews
AGENTS.md                 the contract for agents working in this checkout: rules, the two jobs
                          (set up a project, change the kit), where to read; CLAUDE.md links to it
doctor.sh                 read-only check of the machine against the requirements: tools, host CLI
                          login, the global layer, the skills; prints the fix for each gap
.claude/skills/kit        symlink to playbook/skills/kit, so /kit works in a chat in this checkout
.agents/skills/kit        symlink to playbook/skills/kit-codex, the same for $kit in Codex
onboarding.md             the recipe for a new project
Makefile                  make test, make docs-check and make doctor for the kit itself
assets/banner.svg         the banner at the top of README.md
playbook/
  workflow.md             the path of a change from roadmap to merge
  roles.md                owner, orchestrator, Codex worker, subagents, acceptance agent
  acceptance.md           user check, blind acceptance agent, owner's acceptance
  codex-briefs.md         what a Codex brief contains and why runs fail
  session-briefs/         issue-session.md, maintainer-session.md, triage-session.md,
                          consolidate-session.md, update-session.md, outcome-session.md,
                          fill-brief.py, kit-status.py, outcomes.py
  skills/kit/             the /kit skill for Claude Code
  skills/kit-codex/       supplement that runs the same commands as $kit in Codex
kit/global/               global layer: agents/ (scout, builder, verifier, architect), orchestration-policy.md
                          (the orchestration policy), README.md (what stays yours, codex-task)
kit/common/               files for every repository, with {{PLACEHOLDERS}}
  AGENTS.md DESIGN.md SECURITY.md CONTRIBUTING.md Makefile
  docs/                   skeleton: roadmap, architecture, feature status, ADRs, operations,
                          acceptance journeys
  features/               Gherkin guide
  scripts/                link checker, hygiene check, rule test, pre-commit checks
  .codex/                 hook that attaches the generated rules to Codex sessions
  .githooks/              pre-commit hook, enabled with make hooks
kit/github/repo/.github/  issue template, PR template, tests-on-PR workflow, release image (GHCR)
kit/github/protect.sh     protected main branch with required checks, via gh api
kit/gitlab/repo/          .gitlab-ci.yml with a release job, issue and MR templates
kit/gitlab/protect.sh     protected main branch, "Pipelines must succeed", approvals, via glab api
kit/gitlab/cli.md         every gh command of the process and its glab counterpart
tests/                    test_bootstrap.sh, test_install_global.sh, test_doctor.sh,
                          test_fill_brief.py, test_kit_status.py, test_outcomes.py,
                          test_check_hygiene.py
```

## Placeholders

Kit files carry two kinds of placeholders.

| Kind | Placeholders | Filled by |
| --- | --- | --- |
| Host | `{{HOST}}`, `{{HOST_CLI}}`, `{{HOST_PR}}`, `{{HOST_PR_ABBR}}`, `{{HOST_ISSUE_TEMPLATE}}`, `{{HOST_PR_TEMPLATE}}`, `{{HOST_CI_FILE}}`, `{{HOST_ISSUE_VIEW}}`, `{{HOST_SECURITY_CHANNEL}}`, `{{DEFAULT_BRANCH}}` | `bootstrap.sh`, to match `--host` and the main branch |
| Project | `{{PROJECT_NAME}}`, `{{PROJECT_ONE_LINER}}`, `{{REPO}}`, `{{OWNER}}`, `{{STACK}}`, `{{LICENSE}}`, `{{SOFTWARE_LANGUAGE}}`, `{{TEST_CMD}}`, `{{LINT_CMD}}`, `{{TEST_DB}}`, `{{SUITE_DURATION}}`, `{{LOCK_RULE}}`, `{{UI_EVIDENCE}}`, `{{ACCEPTANCE_ENV}}`, `{{PRODUCTION_TABOOS}}`, `{{BLOCKER_CATEGORIES}}`, `{{CI_IMAGE}}`, `{{DEPLOY_TARGET}}`, `{{PERSONA}}`, `{{SAMPLE_DATA}}`, `{{JOURNEY_TITLE}}` | The onboarding session, from the `/rpa-init` report and the owner |

`{{BLOCKER_CATEGORIES}}` names the finding categories that are still fixed after the scope
freeze, never fixed in passing, never dismissed by a triage run and never merged by a consolidation run. `{{LOCK_RULE}}`, `{{SUITE_DURATION}}`, `{{UI_EVIDENCE}}`
and `{{BLOCKER_CATEGORIES}}` also appear in the session briefs.

### Project keys for the chain and the findings intake

The session briefs also read these keys from the project file
`~/.config/project-kit/briefs/<project>.env`, not from the repository. `fill-brief.py init` writes
the defaults, and a project file that does not name a key with a default gets the default.

| Key | Default | Meaning |
| --- | --- | --- |
| `MILESTONE` | `none` | Title of the milestone the next issue is picked from, or `none`: no milestone filter. It only filters; it does not end the chain (an outcomes project ignores it). `--milestone` on `/kit issue`, `/kit pr` and `fill-brief.py` overrides it for one chain |
| `HANDOVER` | `after merge` | The chain. `after merge`: the relay, one issue in progress at a time; the issue session hands its open PR to a fresh maintainer session, which merges it or ends it without a merge and then starts the session for the next issue. `after PR`: the parallel chain; the issue session starts its successor as soon as its PR is open and reviews and merges its own PR. `none`: no successor; with `MERGE_BY=session` the PR still goes to a maintainer session, which merges it and starts nothing. In the Claude desktop app each start of a successor takes one click of the owner (see [How it works](#how-it-works)). Anything else is an error that names the project file. `--handover` overrides it for one chain |
| `INBOX_ISSUE` | none, must be set | Number of the project's one standing inbox issue, without `#`. Needed by the issue, maintainer, triage and consolidate briefs, except with `MERGE_BY=maintainer`, where nothing is recorded on the tracker |
| `INBOX_LABEL` | `inbox` | Label of the inbox issue |
| `BUNDLE_LABEL` | `bundle` | Label of the bundle issues, one open issue per class of defect |
| `TIER_1_LABEL`, `TIER_2_LABEL`, `TIER_3_LABEL` | `tier:1`, `tier:2`, `tier:3` | The work order: launch blocker, before launch, after launch. The next issue is picked by tier; an issue without one of these labels, and the inbox, are never picked |
| `OUTCOME_LABEL_PREFIX` | `outcome:` | Prefix of the outcome labels: an issue belongs to the outcome `<id>` by the label `<prefix><id>`. Read only in a project whose `docs/roadmap.md` has an `## Outcomes` section ([Outcomes](#outcomes)) |
| `KIT_SYNCED` | none: optional, never written by `init`, never reported by `check` | The full sha of the kit commit whose copied files (`kit/common` and `kit/<host>/repo`) the project carries. `fill-brief.py synced` sets it, once after bootstrapping and again after each [port](#porting-a-change-to-a-bootstrapped-project) (the maintainer session that merges a `/kit update` PR does that); of the briefs only the one `fill-brief.py update` fills uses it, to pin the range it ports. `kit-status.py` then ends the project's block with one line: how many of those files changed in the kit since that commit, or that they are in sync. It is information, not an item of "Needs you" |
| `OUTCOME_EVIDENCE_AUTHORS` | none: the authenticated login only | Further logins, separated by commas or spaces, whose evidence comments count besides the login `gh` or `glab` is authenticated as, e.g. a second maintainer's. Read only by `kit-status.py`, only in a project with an `## Outcomes` section ([Evidence](#evidence)); `fill-brief.py init` does not write it |

`fill-brief.py synced [<project>] [--commit <rev>]` writes `KIT_SYNCED`: the full sha of `<rev>` in the
kit checkout the script lives in (default: its `HEAD`), printed as `old -> new`. Every other line of the
project file stays as it is. It refuses a `<rev>` that is no commit of the kit checkout, a kit
checkout that is not the top of a git checkout, and, without `--commit`, uncommitted changes under
`kit/`, because `HEAD` then does not describe what was copied. A project bootstrapped before the key
existed has no recorded commit: name the kit commit its files were last ported from with `--commit`,
or leave the key unset, and `kit-status.py` says `kit: sync commit not recorded`.

`fill-brief.py update [<project>] [--copy] [--out FILE]` fills [update-session.md](playbook/session-briefs/update-session.md),
the brief of the session that [ports](#porting-a-change-to-a-bootstrapped-project) what changed in the copied files
(`kit/common` and `kit/<host>/repo`) between `KIT_SYNCED` and the kit checkout's `HEAD`. It takes no number and pins the
range when it fills the brief, so the session ports exactly that: `<KIT_SYNCED>` and `<KIT_HEAD>` (both full shas),
`<KIT_HOST>` (`github` or `gitlab`, from `HOST_CLI`; the directory `kit/<KIT_HOST>/repo` and the `--host` of
`bootstrap.sh`) and `<KIT_PATH>` (the kit checkout the script lives in, whatever the project file says). The command
sets them; the project file supplies only the recorded `KIT_SYNCED`. It exits non-zero, with one line, when
`KIT_SYNCED` is not set in the project file (it never guesses: `fill-brief.py synced <project> --commit <rev>` records it),
is no commit of the kit checkout or no ancestor of its `HEAD`; when the kit checkout has uncommitted changes under `kit/`
(as `synced` without `--commit` refuses); when `HOST_CLI` is neither `gh` nor `glab`; and when no file under the copied
paths changed in the range (`nothing to port`). The copied paths are the list `kit-status.py` counts for its `kit:` line.
`MERGE_BY=maintainer` is accepted: the brief then opens its PR without an issue and posts nothing.

`fill-brief.py` derives the keys that select blocks of the briefs and sets them for every command:
`ORDER` (`maintainer`, `outcomes` or `tier`: how the next issue is picked), `MODE` (`implement`,
`reconcile` or `check`, from `issue --mode`), `CHAIN` (`relay` for `MERGE_BY=session` with `HANDOVER`
`after merge` or `none`, else `own`: `after PR` and every `MERGE_BY=maintainer` project),
`NEXT_ISSUE` (`yes` for `MERGE_BY=session` with `after merge`: the session ends by running the
section "Next issue"), `HANDOFF` (`yes` with `maintainer --from-issue --head --base`, in every mode) and
`PREFER` (`yes` with `--outcome`). Blocks may nest. Four placeholders are set only by an option and
appear only in the blocks it selects: `<PREFERRED_OUTCOME>` (`--outcome`), and the hand-over facts
`<HANDOFF_ISSUE>`, `<HANDOFF_SHA>` and `<HANDOFF_BASE>` (`--from-issue`, `--head`, `--base`), which
the relay's issue session passes when it hands its PR over and `/kit pr` passes, read from the host,
once the owner has confirmed that the session that last pushed to the PR has ended.

The one-time setup (create the labels and the inbox issue, set `INBOX_ISSUE`) is step 8 of
[onboarding.md](onboarding.md). `kit-status.py` shows `not set up` where the inbox or the labels
do not exist yet.

Run this in the target repository to list what is still open:

```bash
grep -rn '{{' --exclude-dir=.git .
```

`AGENTS.md` has two variants for "Databases and containers", one for projects with a database and
one without. Keep exactly one. The same file suits web applications, servers, apps and libraries.

## Outcomes

A project works by tier unless its `docs/roadmap.md` has a section `## Outcomes`. With the section
it works by outcome: the backlog is grouped into ordered functional outcomes, each a sentence about
what a user can do afterwards. The reason and the way of working are in
[workflow.md](playbook/workflow.md) ("Working by outcomes"); this part is the technical contract.
Everything here applies to `MERGE_BY=session` only. With `MERGE_BY=maintainer` the section is
ignored, there is no outcome view, and `/kit outcome` and `/kit queue` refuse. A project without the
section behaves exactly as before; so does one whose section holds no `### <id>:` heading (prose
under the title, an empty section), and one whose roadmap is not valid UTF-8 (bad bytes are read as
replacement characters, never as an error).

### The section

The format is the module docstring of [outcomes.py](playbook/session-briefs/outcomes.py), which
parses it and never writes anything. One rule per line:

```markdown
## Outcomes

### checkout: A customer pays for the cart by card and receives a receipt. [release-critical]

- #12 reconcile
- #14 requires #11
- #20 check after #14 #15
- ship together #14 #15
- hold #16 until the payment provider has signed

### wishlist: A customer saves an item and finds it again after signing in.

- hold until the checkout outcome is released
```

- `### <id>: <sentence>` starts an outcome. Ids are lowercase letters, digits and `-`. The order of
  the headings is the work order. `[release-critical]` at the end of the heading marks an outcome
  that must come before every outcome that is not.
- `- #N implement | reconcile | check [after #A #B ...]` sets the mode of issue N, default
  `implement`. `implement` builds it. `reconcile` is for work that probably exists already: the
  session checks it against the acceptance list, ticks what holds, and closes the issue or cuts it
  down to what remains. `check` is a parent whose user check runs only after its children are done;
  `check` without `after` waits for all other issues of the outcome.
- `- #N requires #A [#B ...]`: N starts only after A (and B) are closed.
- `- ship together #A #B [...]`: these issues land in one release, with no release in between.
- `- hold #N [#M ...] [until <condition>]` defers issues; `- hold [until <condition>]` the whole
  outcome. Without `until` the hold lasts until the owner's word. The owner lifts a hold by removing
  its line in a normal change to the roadmap; no session does.
- A line that names an issue first (mode, requires, hold) places that issue under the outcome it
  stands in. Prose, blank lines, HTML comments and fenced code are ignored; any other list line is a
  format problem and is reported as a violation of kind `format`, and so is an issue number that is
  `#0` or has more than nine digits (it is never looked up on the host). The section ends at the next
  heading of level 1 or 2.

Which outcome an issue belongs to is its label `<OUTCOME_LABEL_PREFIX><id>` (default `outcome:`, so
`outcome:checkout`), exactly one per issue. An open issue with no outcome label, with a label that
names no outcome of the section, or with two outcome labels is *unassigned*: it is never picked and
is reported. Issues with the inbox label are exempt. `/kit queue` drafts the section and the labels.

### Evidence

An outcome is done when its issues are closed and a user check has passed for each, so the evidence
is recorded per issue, as one comment on the issue, never as a file in the repository.
The newest record for an outcome id on an issue counts:

```text
Evidence for outcome checkout: passed
- Issue/PR: #14 / PR #41
- Candidate SHA: 1a2b3c4
- Evidence: <link to the acceptance-run comment or the owner's confirmation>
- Observed: the receipt shows "Total 12.50"
- Blocker: none
- Next action: none
```

The first non-empty line is `Evidence for outcome <id>: <status>` (markdown decoration in front and
the case are tolerated), with the status one of `passed`, `failed`, `partially evidenced` and
`blocked`. The field lines are `- <Field>: <value>`; `none`, `-`, `n/a` or nothing means empty, also
with a full stop or other closing punctuation after it (`n/a.`). A `passed` record counts as
`partially evidenced` unless it has an Observed value and its Evidence holds at least one URL
(`http://` or `https://`) that is not a CI run. So it is partial without an Observed value, with an
Evidence that is empty or has no URL (`CI green on abc123`, "the owner confirmed"), and with
Evidence that holds only CI runs: a green build is no user check. A CI run is a URL containing
`/actions/runs/`, `/runs/` (GitHub check runs), `/checks`, `/-/pipelines/` or `/-/jobs/`; the code
knows no other CI system, whose build URL counts as a link. An issue without a user check still gets
a record, with Observed "no user-visible change" and the merged PR as Evidence. Only comments on the
issue itself are read, not those of its PR, and only those by the project's own accounts: the login `gh`
or `glab` is authenticated as, plus the logins in `OUTCOME_EVIDENCE_AUTHORS` ([keys](#project-keys-for-the-chain-and-the-findings-intake)).
A comment in this format by anybody else is ignored, so that a stranger on a public tracker cannot set a
verdict. When `kit-status.py` cannot read its own login, the outcome view is left out with an error line
instead of counting every comment.

The status of an outcome is computed, first match wins: `failed` when the latest record of a member
issue is failed; `blocked` when a member's latest record is blocked, the outcome is held, or it has
open members none of which can be worked and at least one is blocked, waits for an owner answer or
is held; `passed` when it has members, all closed, all with effective evidence `passed`;
`partially evidenced` when some member has a record; otherwise `not started`.

An issue closed as not planned is *dropped*: it never counts as merged, and the outcome ignores it
(it is no member for the status, the evidence or the children of a check). GitHub reports the close
reason (`stateReason`, in the same call that lists the issues, so the number of calls does not
change). A requirement on a dropped issue is not satisfied: the dependent waits and a violation of
kind `requires` asks the owner to remove it from the line. A dropped issue does not make a
ship-together group partly merged. GitLab has no close reason, so there every closed issue counts
as merged, as before; the owner removes a dropped issue's label and lines by hand.

### The pick

`kit-status.py <project> --next` returns a compact JSON decision for one project. Its `next` is
the single candidate with its number and mode, or `null`. `running` identifies an issue claim
without a PR or the first active PR for the chain guard; a PR labelled `parked` is not active (only
the owner releases it), nor is one whose latest marker is "Not merged" or "Merged". A false
`picker_ok` means the data is incomplete. Report the `errors` sample and total count and pause
selection. Diagnostic lists contain up to five entries each, with totals in `counts`.

For tier and maintainer ordering, the picker reads all pages of matching open issues and their
comments. Tier ordering skips the inbox and untiered issues, including when there is no milestone.
Within a tier it uses the references in the registered checkout's milestone lists in
`docs/roadmap.md` and then ascending issue number. Maintainer ordering uses the same roadmap or number order
for the owner's issues regardless of tier. A single project can use `--milestone NAME` to override
its filter, or `--milestone none` for issue-number order within a tier. Outcome ordering ignores
the milestone filter. On a successor call, `--exclude-issue N` removes the current issue from tier
or maintainer ordering and passes it over in outcome ordering. An issue with a branch `issue-N` but
no worktree, the leftover of an aborted session, is passed over in every ordering as well; in
outcome ordering both appear in `skipped` with their reason (the decision of tier and maintainer
ordering has no `skipped`), and in every ordering `counts.leftover_branches` is the number of open
issues of the candidate set with such a branch, for the owner to clean up. The picker deletes nothing.

`--outcome <id>` (only with `--next`) names the outcome the owner prefers. In a project that works
by outcomes the pick is that outcome's first workable issue when it has one, else the normal pick,
and the decision says which in `preferred`: `{"id", "known", "used", "reason"}`, with `known` false
when the id is not in the section (`id` is clipped like the other free text of the decision), and `used` false and a
short `reason` when the id is unknown, the outcome has passed or is on hold, nothing in it can be
worked, or a half-merged ship-together group of another outcome comes first. `preferred` is `null`
without the option and outside outcome order. The pass-over rules above apply to the preferred pick as
well. The decision also carries `outcomes`: `null` without an Outcomes section (a `MERGE_BY=session`
project is then asked to draft one first, `/kit queue`), else the outcomes in the section's order,
at most 25, with the total in `counts.outcomes` and the number of outcomes per `state` over all of
them in `counts.outcome_states` (`passed`, `held`, `in_progress`, `not_started`; absent without a
section), from which "every outcome has passed" is read: `id`, `sentence`, `release_critical`, `status`,
`state`, `open`, `closed`, `next` (an issue number or `null`) and `next_action`. `state` is what the
owner sees: `passed`, `held`, `in_progress` (a member issue is closed or has an evidence record, a
PR or a worktree) or `not_started`; `status` is the computed status (above), so a blocked outcome
that has not begun reads `status: "blocked"`, `state: "not_started"`.

`--json --picker` still returns the complete candidate view for legacy handoffs that compare
file scopes and for the outcome orchestrator. Read just the fields needed from it in bounded
batches. The ordinary status view remains a bounded overview.

`kit-status.py --json` carries, for a project with a section, an object `outcomes` with the list
`outcomes` (per outcome its id, sentence, status, next issue, next action and its issues with mode,
children, requires, hold, tier, evidence and skip reason), `next` (the pick), `skipped`,
`unassigned` and `violations`. A project without a section, with `MERGE_BY=maintainer` or run with
`--no-issues` has no `outcomes` key and its output is unchanged. When a call for the view fails,
`outcomes` is `null`, an error line says why, and nothing is picked by tier instead. The text view has a block
"Outcomes" with the same content, after the PR list and before the issue list. The pick:

1. A ship-together group with at least one closed and at least one open member is finished first:
   its first open member without a skip reason.
2. Otherwise the outcomes in order. A passed outcome is passed over, a held one is skipped. In an
   unfinished outcome the open issues in order of tier (an unknown tier last), then their place in
   the section, then number; the first without a skip reason is the pick.

An open issue is skipped, the first reason that applies: its comments could not be read; it has a
PR; it is in progress (a worktree); it is blocked (a `Blocked:` comment without a later "Owner
decision"); it has an open owner question; it is held; a required issue is not closed; it is a
check and a child is not closed; it belongs to a ship-together group where nobody has merged yet and
another member is held, blocked, waits for an owner answer or does not exist. Every skipped
candidate before the pick is listed with its reason, and with no pick the reasons say why.

`violations` lists what the section and the tracker contradict, each with a kind: `format`,
`label` (an issue placed under one outcome but labelled for another or for none, or two labels),
`requires` (an issue closed or started while what it requires is open; a cycle; a requirement closed
as not planned), `ship_together` (a group half merged, which means no release until it is
complete), `check` (a check closed while a child is open; checks that wait for each other, such as
two plain `check` lines in one outcome, which nothing could start) and `order` (a release-critical
outcome after one that is not, or an outcome before one that it needs). `kit-status.py` shows them under "Needs you" as the kind `rule`, and the
unassigned issues as the kind `unassigned`.

### Commands and sessions

| Command | What it does |
| --- | --- |
| `fill-brief.py issue [<project>] <N> [--milestone T] [--handover "after merge"\|"after PR"\|none] [--mode implement\|reconcile\|check] [--outcome <id>]` | the issue brief for that mode and chain; in a project with a section its order and evidence steps follow the outcome logic, otherwise the brief is the tier brief. `--outcome` carries the owner's preferred outcome along the chain and needs `MERGE_BY=session`, `HANDOVER` `after merge` and an id of the section; without it the brief shows no trace of a preference. The outcome session reads the brief with `--handover "after PR"`, the render in which one session takes its issue from the claim to the merge |
| `fill-brief.py maintainer [<project>] <PR> [--milestone T] [--handover …] [--outcome <id>] [--from-issue <N> --head <sha> --base <branch>]` | the maintainer brief, with the same three options as `issue`. `--from-issue`, `--head` and `--base` (all three or none, with every `MERGE_BY` and handover) add the paragraph that gives this session the PR of issue `<N>` at that head and target branch, and lift its two-hour rule; the session accepts the PR only when its head and target are still exactly these. The relay's issue session passes them, and `/kit pr` passes them, read from the host, for a PR younger than two hours once the user has confirmed that the session that last pushed to it has ended. An `--outcome` id the section does not know only warns and fills the brief without a preference. With `HANDOVER` `after merge` the session ends by running "Next issue", with `after PR` and `none` it starts no successor |
| `fill-brief.py consolidate [<project>]` | the brief of the consolidation session ([consolidate-session.md](playbook/session-briefs/consolidate-session.md)); refuses with `MERGE_BY=maintainer`. `/kit consolidate` starts it, once and on the owner's word: it proposes read-only, changes the tracker only after the owner's yes in its chat, and holds `/tmp/<project>-consolidate.lock` while it applies |
| `fill-brief.py update [<project>]` | the brief of the kit update session ([update-session.md](playbook/session-briefs/update-session.md)), pinned to `KIT_SYNCED..HEAD`; refuses without a recorded `KIT_SYNCED`, with an unknown or unreachable one, with uncommitted changes under `kit/` and when nothing copied changed. `/kit update` starts it: the session ports each hunk by hand, opens one issue (not with `MERGE_BY=maintainer`) and one PR with the table and the line `Kit-Synced: <sha>`, and reviews and merges nothing; `/kit pr <N>` then starts the maintainer session, which records the new `KIT_SYNCED` after the merge |
| `fill-brief.py outcome [<project>] <id>` | the brief of the outcome session ([outcome-session.md](playbook/session-briefs/outcome-session.md)); refuses without a section, for an unknown id and with `MERGE_BY=maintainer` |
| `/kit queue` | a read-only draft of the section and the labels for a backlog; nothing is written before the owner's yes |
| `/kit outcome [<id>]` | starts the outcome session, `outcome-<id>`, one per outcome |
| `/kit next [<outcome-id>]` | runs `kit-status.py --next` (with `--outcome`), reports the outcomes by state, the pick and why a preference was not used, and starts the pick at once as `/kit issue <N> --mode <mode>` (with `--outcome` whenever the user named an outcome the section knows, `preferred.known`, also when this pick did not use it). In a `MERGE_BY=session` project without a section it says so and continues as `/kit queue`; the owner may answer that the work should go by tier |
| `/kit issue <N>`, `/kit pr <N>` | start the chain at that issue or PR; both take `--milestone`, `--handover` and `--outcome`, and `/kit issue` also `--mode`. `/kit issue` names a claim or PR of another running chain (`running`) and starts a second chain only on the user's yes; both say so when a `MERGE_BY=session` project has no Outcomes section and the chain goes by tier. After its merge or an exit without one, a `/kit pr` session starts the next issue unless the handover is `none` or `after PR` |

The outcome session is an orchestrator beside the chain, not a replacement: it works the issues of
one outcome with one fresh subagent per task (build, review, acceptance run), merges them one after
the other under the merge lock, posts the evidence records, and ends when the outcome is `passed` or
nothing in it can be worked. The chain of issue sessions keeps working in the same project; its
sessions pick through the same view.

The outcome session has one task: one outcome. Every build, review round and acceptance run inside
it is a fresh subagent. The rule is in `kit/common/AGENTS.md` ("Context economy") and in
[workflow.md](playbook/workflow.md) ("One session, one task"). The briefs name the project to the
scripts by its file name in
`~/.config/project-kit/briefs/`, `<PROJECT_FILE>`, and `kit-status.py <name>` takes a whole file
name before a part of one, so `shop` is `shop.env` and not `shop-site.env`.

## Working with Codex

Codex is a full host for the kit, not only a worker. The supplement skill in
`playbook/skills/kit-codex/` runs the `/kit` commands as `$kit` and maps the Claude desktop app's
session tools to the Codex app's thread tools. `$kit status` is read-only. `$kit issue N`, `$kit pr N`
and `$kit next` start the same chain as in Claude Code, with threads in place of sessions: a fresh
issue thread opens the PR and hands it to a fresh maintainer thread, which owns independent review,
fixes, acceptance and merge and then starts the next eligible issue in a fresh thread, with or
without a configured milestone. The briefs state the chain; the supplement only maps the tools and
checks the launch. Supply the registered project name outside its checkout. A block or a PR that
ends unmerged leaves its thread visible for recovery, and the chain goes on past it.

A request to stop after the issue or after the PR is carried into every prompt and honored.
`$kit pr N` recovers a PR that has no active owner and continues the chain after its merge, and
`$kit outcome` starts an outcome orchestrator. The project file's `HANDOVER` applies (default
`after merge`), and an explicit `--handover "after PR"` or `none` of the user wins. With
`MERGE_BY=maintainer`, the owner's upstream handover and the maintainer's authority still apply.
Successor launches follow the user's authorization and available tools, and tasks report the
resume command when they cannot launch it. Repository rules still govern every task. For projects
bootstrapped before this change,
port the `Context economy` and push/merge rules in `AGENTS.md` and the matching `CONTRIBUTING.md`
paragraph when adopting the flow.

Codex implements directly and names each thread `<project> #N: …`; a successful Kit task archives its own chat after its report and any required hand-over.
Blocked, failed and interrupted tasks and uncertain launches stay visible for recovery. The supplement reads the Claude skill, so link both:

```bash
ln -s ~/Developer/project-kit/playbook/skills/kit ~/.claude/skills/kit
ln -s ~/Developer/project-kit/playbook/skills/kit-codex ~/.agents/skills/kit
```

The kit checkout carries the same two links relative to itself (`.claude/skills/kit`,
`.agents/skills/kit`), so both commands work in a chat opened in the kit directory right after
cloning. The links in your home directory are what makes them available in a project's chats.

The hook in `kit/common/.codex/` attaches the generated rules to Codex sessions: the always-on
rules at session start, the scoped rules before `apply_patch`, `Edit` or `Write`. It reads the
`.cursor/rules/` tree; approve it once per clone with `/hooks`.
[codex-briefs.md](playbook/codex-briefs.md) lists what every Codex brief states: scope, red-first
tests, prohibitions on push, merge and production, and a short report. They apply to the mixed
setup, where a Claude Code session hands implementation to Codex through `codex-task`.

## Porting a change to a bootstrapped project

`bootstrap.sh` never overwrites, so a change to a copied file reaches a project only when someone
ports it. Briefs, scripts and the `/kit` skill are not copied: `git pull` in the kit checkout
updates them. `/kit update` ports the copied files: its session reads the diff between `KIT_SYNCED`
and the kit's `HEAD`, ports each hunk by hand into the project's own file or skips it with a reason, copies a file
that is new in the kit with `bootstrap.sh` only when its dry run adds that file alone, never deletes
or moves a project file, and opens one PR with the table. What follows is what such a port is, and
the way to do it by hand, for example when the session cannot run. For the findings rules (the small finding fixed in the same PR, the tier threshold of
the triage run, the review scope, the consolidation run) a project does this, in one commit:

1. `AGENTS.md`, section "Work comes from issues": replace the bullet "A finding outside the scope is
   recorded, never extra code ..." by the two bullets of `kit/common/AGENTS.md` that start "A small
   finding outside the scope is fixed ..." and "Every other finding outside the scope is recorded
   ...", add the bullet "A fresh review covers ..." before "Three rounds, then freeze", and add
   ", except for the small finding below" to the scope bullet after "do not refactor neighbours in
   passing". Fill the placeholders as the project's own file does (`{{HOST_PR_ABBR}}`,
   `{{HOST_ISSUE_TEMPLATE}}`).
2. The PR template (`.github/PULL_REQUEST_TEMPLATE.md`, GitLab
   `.gitlab/merge_request_templates/Default.md`): add the section "Fixed in passing" from
   `kit/github/repo/` or `kit/gitlab/repo/` between "Scenarios and tests" and "User check".
3. `CONTRIBUTING.md`, "Opening a pull request" (or merge request): add the sentence on "Fixed in
   passing" from `kit/common/CONTRIBUTING.md`.
4. A project that mirrors these `AGENTS.md` bullets into its own rule files (`.claude/rules/`,
   `.cursor/rules/`) changes both trees in the same commit and runs `make test-agent-rules`.
5. The project file `~/.config/project-kit/briefs/<project>.env` needs no new key. Check with
   `playbook/session-briefs/fill-brief.py check <project>`.

The hygiene check (`scripts/check_hygiene.py`) reaches a project the same way: copy the file from
`kit/common/scripts/`, add the line `python3 scripts/check_hygiene.py --check unicode || status=1`
after the `check_docs.py` line in `scripts/checks.sh`, and add the line
`python3 scripts/check_hygiene.py --check unicode` after `python3 scripts/check_docs.py` in the
`docs-check` target of the `Makefile`, so CI runs it too. Run `python3 scripts/check_hygiene.py` once
before, and fix what it finds or `--exclude` it deliberately.

`git -C <KIT_PATH> diff <old>..HEAD -- kit/common kit/<host>/repo` (`<host>` is `github` or `gitlab`)
shows exactly these copied files, where `<old>` is `KIT_SYNCED` in the project file, the kit commit
the project was last synchronised with; `/kit status` already counts them (`kit: 4 copied files changed
since 1a2b3c4`). The last step of a port is to record the new state:
`playbook/session-briefs/fill-brief.py synced <project> --commit <rev>`, or without `--commit` for the
`HEAD` of a clean kit checkout. The `/kit update` PR carries the line `Kit-Synced: <sha>` in its body, and the maintainer
session that merges it runs that command with the sha (with `MERGE_BY=maintainer` the owner runs it once the
maintainer has merged). A project without `KIT_SYNCED` records it once with `--commit`,
naming the kit commit its files were last ported from. A project with a
grown tier 3 backlog then runs `/kit consolidate` once, in a chat in its checkout; the session
proposes first and changes nothing before the owner's yes.

## Tests

```bash
make test
```

runs seven suites. `tests/test_bootstrap.sh` bootstraps both hosts into a temp directory. It checks
files, the symlink, placeholders, default-branch detection, no overwriting and idempotence, and the
kit commit it prints in a real run and a dry run (for a kit that is not a git checkout, one with
uncommitted changes under `kit/`, and a run that skipped files). On the
result it runs the link checker, the hygiene check (also through `make docs-check`) and the rule test. `tests/test_install_global.sh` runs
`install-global.sh` against temporary home directories. It checks a fresh install, that a second run
changes nothing, that an existing agent file or `CLAUDE.md` content is kept, that `--dry-run`
creates nothing and bad arguments. It never touches your real `~/.claude`.
`tests/test_doctor.sh` runs `doctor.sh` against temporary home directories with fake `gh` and
`glab`. It checks a complete machine, a missing login, the `GITLAB_HOST` hand-over, the fix lines
for a missing global layer, that a run changes nothing and that no output of the host CLI is
printed.
`tests/test_fill_brief.py` covers `fill-brief.py`, including the triage, consolidate and outcome
briefs, the intake keys, the sentences of the findings rules in the briefs, `synced` (against a
throwaway kit checkout: every other line kept, the refusals, the dirty kit) and `update` (against the same
throwaway kit: the pinned range, the host directory, the block for `MERGE_BY=maintainer`, each refusal, and the
maintainer session's rule for the `Kit-Synced:` line).
`tests/test_kit_status.py` covers `kit-status.py` offline, with fake `gh` and `glab`, including the
intake numbers, the outcome view and the `kit:` line (host directories, the cap, each state, git failures). `tests/test_outcomes.py` covers `outcomes.py`: the section
format and its refusals, the evidence records and the pick with its skip reasons.
`tests/test_check_hygiene.py` covers `check_hygiene.py` on strings and throwaway directories: every
code point class, the joiner and byte order mark exceptions, each home path form and the
placeholders, `--check` and `--exclude`, binary files and text files with a stray invalid byte,
symlinks, the git-tracked file set, and that `checks.sh` fails on an invisible character. ShellCheck then runs over the shell scripts, directly if
installed or through Docker, else it is skipped.

```bash
make docs-check
```

checks the relative links in the kit. It skips `kit/github/` and `kit/gitlab/`, whose links resolve
only in a bootstrapped repository; `test_bootstrap.sh` covers those. It then runs
`kit/common/scripts/check_hygiene.py` over every tracked file of the kit, those directories
included. The script has two checks, `--check unicode` and `--check paths` (both by default):

- `unicode` flags invisible and direction-changing code points, the kind that hide an instruction
  from a reader but not from an agent: zero-width characters, a byte order mark anywhere but at the
  start of a file, the soft hyphen, bidirectional controls and the Tag block. Variation selectors
  pass, and so does a zero-width joiner or non-joiner between two visible non-ASCII characters
  (emoji sequences, Indic and Persian text).
- `paths` flags personal home paths (`/Users/<name>/`, `/home/<name>/`, `C:\Users\<name>\`) with a
  concrete name; placeholders such as `<name>` or `$USER` pass.

It reads the files git tracks, or all files when the directory is no repository, skips binary files
(a NUL byte) and symlinks, and takes `--exclude PREFIX` like `check_docs.py`. A text file that is
not valid UTF-8 is still read, so one stray byte does not hide the rest of it. A finding is
`path:line: message` with the code point as `U+XXXX` and its column, never the character itself. The
pre-commit gate `scripts/checks.sh` and the `docs-check` target of a bootstrapped project (what its
CI runs) run the `unicode` check only: a project may keep home paths in fixtures on purpose, and a
new gate must not fail on day one.

## Origin and licenses

`kit/common/.codex/hooks/attach_rules.py` and `.codex/hooks.json` are taken over from
[coddy-agent](https://github.com/coddy-project/coddy-agent) (MIT, Copyright (c) 2026 Pavel Rykov); the license text is in the script. The skills `/rpa-init`
and `/rpa-gen-rules` come from [EvilFreelancer/rpa-skills](https://github.com/EvilFreelancer/rpa-skills) (MIT)
and are not in the kit. The link
checker, the rule test and the templates are generalized from the project where the process
originated. The repository itself is under the [MIT License](LICENSE).

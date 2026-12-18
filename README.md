<p align="center">
  <img src="assets/banner.svg" width="100%"
       alt="keks(k)it: one issue, one session, fresh review, acceptance from the user's side">
</p>

<p align="center">
  <b>An agent skill and a repository kit for Claude Code and Codex.</b><br>
  Coding agents take your issues from the backlog to a merged pull request. You decide, not babysit.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-c4803a"></a>
  <img alt="Agent hosts: Claude Code and Codex" src="https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex-4b2a18">
  <img alt="Code hosts: GitHub and GitLab" src="https://img.shields.io/badge/hosts-GitHub%20%C2%B7%20GitLab-4b2a18">
  <img alt="Skill: /kit" src="https://img.shields.io/badge/skill-%2Fkit-c4803a">
</p>

<p align="center">
  <a href="#how-a-change-travels">How it works</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="#a-sensible-routine">Routine</a> ·
  <a href="#the-commands">Commands</a> ·
  <a href="#getting-started">Getting started</a> ·
  <a href="#read-more">Read more</a>
</p>

You have a software project. You want coding agents to do the work: pick up an issue, implement it,
test it, get it reviewed, merge it, and move on to the next one. You want to decide, not to babysit.

**keks(k)it** (repository `kekskit`) gives your repository the files and the routine for that: a
working contract for agents, the `/kit` skill, a bootstrap script, a playbook and session briefs.
It works with Claude Code or with Codex, on GitHub or GitLab.

| | |
| --- | --- |
| **What it is** | A skill (`/kit` in Claude Code, `$kit` in Codex), a bootstrap script, a playbook and session briefs |
| **Use it when** | Agents should work a backlog issue by issue, with a review by a fresh agent and a check from the user's side before every merge |
| **Agent hosts** | Claude Code, Codex |
| **Code hosts** | GitHub (`gh`) and GitLab (`glab`), self-hosted GitLab included |
| **What it changes** | It copies files into your repository with `bootstrap.sh`. Nothing existing is overwritten, and `--dry-run` shows the result first |
| **License** | MIT |

> [!TIP]
> **Are you an agent?** Read [AGENTS.md](AGENTS.md) first. It holds the rules and where to read, and
> [onboarding.md](onboarding.md) is the recipe for setting up a repository, step by step. In short:
> clone the kit, run `make doctor`, preview both installers with `--dry-run` and show the owner the
> result before the real run. Never overwrite an existing file, and leave every login to the owner.

## How a change travels

```mermaid
flowchart LR
    issue(["Issue with a tier"]) --> work["Issue session<br/>implements and tests"]
    work --> pr(["Pull or merge request"])
    pr --> maint["Maintainer session<br/>owns review through merge"]
    maint --> review["Fresh reviewer<br/>reads the change"]
    maint --> accept["Acceptance agent<br/>never sees the code"]
    review --> merge{{"Merge"}}
    accept --> merge
    merge -- "starts the next issue" --> issue
    review -. "findings outside the scope" .-> inbox[("Inbox and bundles")]
    accept -.-> inbox
    inbox -. "triage files what is urgent" .-> issue
```

By default one issue is in progress at a time, each in a fresh session. What a review or an acceptance run
finds outside the issue's scope is written down once and does not become an issue each time.

## What it does

- **Rules for the agents in your repo.** A working contract (`AGENTS.md`), design rules, a docs
  skeleton, issue and pull request templates, CI, a protected main branch.
- **A fresh task for each issue.** In Claude Code and in Codex, an issue session takes the issue to
  an open pull request or merge request and hands it to a fresh maintainer session, which owns
  review through merge. An independent agent reviews the change. Findings inside scope are fixed in
  rounds.
- **Acceptance from the user's side.** Every issue says what a user does and sees afterwards. An
  agent that never sees the code tries exactly that before the merge. Per milestone, you accept.
- **A backlog that does not flood.** What a review or an acceptance run finds outside the issue's
  scope is fixed on the spot when it is small and in a file the pull request changes anyway, else
  written down once, as one line, instead of becoming an issue each time. A triage run opens an
  issue only for urgent lines and collects the rest in bundles. See
  [Findings, bundles and the inbox](#findings-bundles-and-the-inbox).
- **Agents that do not waste tokens.** A subagent gets one task and is not carried from task to
  task: every step of a resumed agent sends its whole context again. What sessions do by hand
  again and again is recorded, and after your yes it becomes a script that every later session
  runs instead.
- **Work by importance.** Every issue carries a tier: launch blocker, before launch, after launch.
  Sessions take the most urgent free issue, not the lowest number. An issue without a tier is never
  picked.
- **Work by outcome.** A backlog worked by issue number delivers pieces that nobody can use yet. A
  project can instead group its issues into ordered outcomes, each a sentence about what a user can
  do afterwards, with the logic between issues (this one only after that one, these two in one
  release, this one on hold). An outcome counts as done only when a user check has passed, and
  every view of it is computed from the tracker, with no umbrella issues. One session can work a
  whole outcome. Without an Outcomes section in the roadmap, the chain by tier stays as it is, and
  repositories that someone else merges do not use outcomes. See
  [workflow.md](playbook/workflow.md), "Working by outcomes".
- **A chain that keeps going.** After the merge, the maintainer session starts a fresh session for
  the next eligible issue, so one issue is in progress at a time. A block or a pull request that
  ends unmerged stays visible with its reason, and the chain goes on with the next workable issue.
  `/kit next`, `/kit issue N` and `/kit pr N` each start it. The project file can instead start
  the successor as soon as a pull request is open (`HANDOVER=after PR`, parallel) or not at all
  (`none`). In Codex the chain then goes on by itself. The Claude desktop app starts a session only
  on your own turn, so there each hand-over takes one click of yours, on the one question the
  finishing session ends its report with.
- **Repositories that someone else merges.** With `MERGE_BY=maintainer` in the project file, a
  session hands its pull request over to the maintainer instead of merging it, posts no comment on
  their issues or pull requests, and stops when the maintainer pushes to it.
- **`/kit` in Claude Code, `$kit` in Codex.** One skill starts the work, shows where it stands and
  keeps the backlog in shape. See [The commands](#the-commands).

## A sensible routine

You type the commands in a chat inside the checkout of your project, not in the kit (`/kit` in
Claude Code, `$kit` in Codex).

An issue is one piece of work that becomes one pull request. An outcome is one sentence about what a
user can do afterwards. It groups several issues through the `## Outcomes` section of the roadmap
and the label `outcome:<id>`, and it is done only when all its issues are closed and a user check
has passed. See [workflow.md](playbook/workflow.md#working-by-outcomes), "Working by outcomes".

1. **Once per project: `/kit queue`.** Read the drafted Outcomes section and the labels, and say
   yes. From then on every issue belongs to an outcome. This is not for projects with
   `MERGE_BY=maintainer`, and a project without the section keeps working by tier.
2. **Every day: `/kit status`, then `/kit next`.** Deal with "Needs you" first: blocked issues,
   questions for you, pull requests marked "Not merged". `/kit next` then starts the chain at the
   next due issue, and the chain goes on after each merge: by itself in Codex, and in the Claude
   desktop app with your click on the question the finishing session ends its report with.
3. **In between: `/kit bug <text>` or `/kit feat <text>`,** when you notice something. It drafts
   the issue against the code (a bug is reproduced before its cause is named, a feature says
   where it attaches and what exists already), waits for your OK and starts its session.
4. **Now and then: `/kit triage`,** when `/kit status` shows 15 or more open inbox lines or five
   pull requests were merged since the last triage run.
5. **After a kit update: `/kit update`,** when `/kit status` reports that files the project copied
   from the kit changed since it was last synchronised. It ports the changes into the project's own
   files and opens one pull request that lists what was ported and what was skipped and why;
   `/kit pr <N>` then reviews and merges it. Until then the chain pauses: an open pull request
   counts as work in progress.

Everything else (`/kit issue N`, `/kit pr N`, `/kit outcome <id>`, `/kit consolidate`,
`/kit scripts`) is for special cases: when `/kit status` points at it or you want to step in at one
place.

## The commands

| Command | What it does |
| --- | --- |
| `/kit init` | Registers a project. |
| `/kit status` | Shows what is running and what waits for you, how many issues were opened and closed in the last seven days, how full the inbox is, how many issues are open per tier and how many kit files the project copied have changed since it was last synchronised. |
| `/kit next` | Starts the chain at the next eligible issue, by outcome where the project has them. `/kit next <outcome>` prefers one. |
| `/kit issue N`, `/kit pr N` | Start the chain at one issue or one pull request. |
| `/kit bug <text>`, `/kit feat <text>` | Turn a sentence into an issue and start its session. |
| `/kit triage` | Empties the inbox. |
| `/kit consolidate` | Merges a grown tier 3 backlog, once and only after your yes. |
| `/kit update` | Ports the kit's changes of the files a project copied into that project, as one pull request. |
| `/kit scripts` | Lists what sessions keep doing by hand and could be a script. |
| `/kit queue` | Drafts the outcomes of a backlog for your yes. |
| `/kit outcome <id>` | Starts the session that works one outcome. |

In Codex the same commands start with `$kit`. The sessions themselves run as Claude Code sessions or
as Codex threads. Successful Codex tasks archive their own chats after any required hand-over.

## Findings, bundles and the inbox

Reviews and acceptance runs see more than the issue they belong to: a misspelled label two screens
away, a table that is cut off on a phone, an error message in the wrong language. If each of these
becomes an issue the moment it is seen, the backlog grows faster than it is worked, and most of it
is the same defect at another place. The kit therefore separates writing a finding down from filing
an issue.

- **A small finding is fixed in the same pull request.** Only when it is a defect the session
  confirmed, in a file the pull request changes for its own issue; all such fixes of the pull
  request together stay at about 20 changed lines, tests included; it needs no migration, route,
  field, parameter or configuration key and changes no behaviour of an existing route or API
  contract; it is in none of your blocker categories and touches no risky area (migrations,
  permissions, data isolation, money, audit rules, personal data, authentication, backup and
  restore, security, paid external calls). When in doubt it is recorded. The pull request lists
  it under "Fixed in passing".
- **Every other confirmed finding is recorded once.** The session that confirmed it adds one line with the
  place, what was seen and the commit:
  ```text
  - [ ] <class or ?> | <screen or file:line> | <what was seen> | <SHA> | PR #<n>
  ```
  The line goes to the first place that fits: the **bundle** of its class (one open issue per kind
  of defect, label `bundle`), the open issue that already covers it, or the **inbox** (one standing
  issue per project, label `inbox`).
- **An issue is filed at once only when it cannot wait:** a finding in one of the project's blocker
  categories, a security or data-loss problem, or a step of a core journey a user cannot finish.
  Beyond that a session files at most one new issue per pull request.
- **A triage run empties the inbox.** `/kit status` suggests it when the inbox holds 15 or more open
  lines; five merged pull requests since the last run also make it due. It runs on a cheap model and
  changes no code. Every line gets a recorded result and is ticked: a new issue (only for a tier 1
  or tier 2 line), appended to a bundle (three or more lines of one kind open a new bundle),
  covered by an existing issue, or dismissed with a reason. A tier 3 line never becomes an issue
  of its own. A line in a blocker category is never dismissed. Nothing disappears without a trace.
- **A review looks at the change.** The fresh reviewer covers the diff and the code the diff calls or
  whose behaviour it changes. Anything beyond that is reported only in a blocker category, as a
  security or data-loss defect, or as a core-journey step a user cannot finish. A risky change
  (migrations, permissions, money, authentication, backup and restore, security) gets a second,
  independent reviewer in parallel.
- **A grown backlog is consolidated once, with your yes.** `/kit consolidate` starts a session that
  proposes, read-only, where each open tier 3 issue goes: into an existing bundle, into a new collected
  issue (three or more of one class or flow), as a duplicate, kept, or closed as obsolete. You see the
  list and say yes; only then it creates each target, verifies it and closes the members with a
  comment that points to it. Blocker issues, issues with a migration, an open question, a pull
  request or work in progress, issues that belong to an outcome, and the inbox are never merged.
- **What repeats becomes a script, after you said yes.** A session that runs the same procedure of
  several commands by hand that an earlier session already ran records it as a line with the class
  `repeat`. The triage run turns it into an issue and asks you "Build this script?"; `/kit status`
  shows the question. `/kit scripts` searches a project once for such procedures, for example
  right after `/kit init`.
- **A class is closed at its cause.** A bundle is done when the places are fixed and a guard (a
  test, a lint rule, a check) fails as soon as the defect comes back.
- **Questions are asked once.** Before a session puts a question to you, it reads the decisions you
  already recorded and answers on the issue what they settle.

A pull request's merge comment names what was recorded where, so you can follow every finding from
the run that saw it to the issue that fixes it.

## Updating a project that already uses the kit

The briefs, the scripts and the `/kit` skill are read from the kit checkout: `git pull` there is
enough for them. The files the bootstrap copied into a project are never overwritten, so the rules
above reach its `AGENTS.md`, its pull request or merge request template and its `CONTRIBUTING.md`
only when someone ports them. `/kit update` does that: a session reads what changed in the copied
files since the commit the project was last synchronised with, ports each change by hand into the
project's own file (or skips it with a reason), and opens one pull request with the table; after
its merge the new kit commit is recorded in the project file. The steps it follows, and the way to do
it by hand, are in [REFERENCE.md](REFERENCE.md#porting-a-change-to-a-bootstrapped-project).
`/kit status` names the copied files that changed in the kit since the last synchronisation;
`fill-brief.py synced <project>` records a kit commit.

## What you do

You write the roadmap and the issues (or let `/kit bug` and `/kit feat` draft them) and give each
issue its tier. You answer the questions only you can answer, as a comment "Owner decision". You
accept each milestone. You log in to GitHub or GitLab once; agents never handle credentials.
Everything else an agent can do, an agent does.

## What you need

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) or the
  [Codex](https://github.com/openai/codex) app. Both run the whole process; pick one or use both.
- The `gh` or `glab` CLI, logged in.
- The skills `/rpa-init` and `/rpa-gen-rules` from
  [EvilFreelancer/rpa-skills](https://github.com/EvilFreelancer/rpa-skills). They read your project
  and generate its rules. In Claude Code:
  ```text
  /plugin marketplace add EvilFreelancer/rpa-skills
  /plugin install rpa-init@rpa-skills
  /plugin install rpa-gen-rules@rpa-skills
  ```
  In Codex: `codex plugin marketplace add EvilFreelancer/rpa-skills`, then install both from
  `/plugins`.
- With Claude Code only: the agents and the orchestration policy the sessions rely on. The kit
  ships them; after cloning (below), run `./install-global.sh` in the kit directory once. It never
  overwrites a file. Codex needs none of this; it brings its own orchestration.
- With Codex: the kit's hook feeds your project rules into every Codex session. Approve it once per
  clone with `/hooks`.

You do not have to check this list by hand: after cloning, `make doctor` in the kit directory looks
for every item, prints the fix for each gap and changes nothing.

## Getting started

1. Clone the kit and check your machine.
   ```bash
   git clone git@github.com:itskeKs/kekskit.git ~/Developer/project-kit
   ```
   ```bash
   cd ~/Developer/project-kit && make doctor
   ```
2. Copy the files into your repository (nothing existing is overwritten):
   ```bash
   cd ~/Developer/project-kit
   ./bootstrap.sh /path/to/your/repo --host github    # or --host gitlab
   ```
3. Open Claude Code or Codex in your repository and run `/rpa-init`, then `/rpa-gen-rules` (Codex:
   `$rpa-init`, `$rpa-gen-rules`). Fill the remaining `{{PLACEHOLDERS}}` in `AGENTS.md` and
   `DESIGN.md` with your project's facts.
4. Turn your backlog into milestones and issues, using the issue template that is now in your repo.
   Once per project, create the labels `bundle`, `inbox`, `tier:1`, `tier:2` and `tier:3` and the
   inbox issue, put its number into the project file as `INBOX_ISSUE`, and give every issue a tier
   label ([onboarding.md](onboarding.md), step 8, has the commands).
5. Link the `/kit` skill and start the first session. Claude Code:
   ```bash
   ln -s ~/Developer/project-kit/playbook/skills/kit ~/.claude/skills/kit
   ```
   Codex (the supplement reads the Claude skill, so link both):
   ```bash
   ln -s ~/Developer/project-kit/playbook/skills/kit ~/.claude/skills/kit
   ln -s ~/Developer/project-kit/playbook/skills/kit-codex ~/.agents/skills/kit
   ```
   Inside the kit directory the skill is already linked (`.claude/skills/kit`,
   `.agents/skills/kit`); the links above make it available in the chats of your projects.
   In a chat inside your repository: `/kit init`, then `/kit next` (Codex: `$kit init`, `$kit next`).
   For a project that has been running for a while, `/kit scripts` once shows which repeated
   procedures are worth a script.

[onboarding.md](onboarding.md) walks through this in detail, including CI and branch protection.

You can also let an agent do the setup. Open Claude Code or Codex in the kit directory: its
[AGENTS.md](AGENTS.md) is loaded with the first message and gives the agent the rules, the order of
the steps and where to read. Then say which repository to set up, for example "set up
/path/to/your/repo with the kit, host github". The agent previews every installer run, never
overwrites a file and leaves the logins to you.

## Read more

| | |
| --- | --- |
| [onboarding.md](onboarding.md) | Setting up a project, step by step |
| [AGENTS.md](AGENTS.md) | The rules for an agent working in the kit directory itself |
| [playbook/workflow.md](playbook/workflow.md) | The path of a change, from roadmap to merge |
| [playbook/roles.md](playbook/roles.md) | Who does what: owner, sessions, reviewer, acceptance agent, workers |
| [playbook/acceptance.md](playbook/acceptance.md) | The user check and the acceptance run |
| [playbook/session-briefs/triage-session.md](playbook/session-briefs/triage-session.md) | The triage run that empties the inbox |
| [playbook/session-briefs/update-session.md](playbook/session-briefs/update-session.md) | The kit update run that ports the kit's changes into a project |
| [REFERENCE.md](REFERENCE.md) | Everything technical: layout, placeholders, scripts, tests, licenses |

The Codex hook is taken from [coddy-agent](https://github.com/coddy-project/coddy-agent) (MIT).
This repository itself is under the [MIT License](LICENSE).

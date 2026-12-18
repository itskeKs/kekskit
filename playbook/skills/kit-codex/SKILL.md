---
name: kit
description: >-
  Use when the user invokes /kit or $kit, including status, next, issue, pr, outcome, queue,
  bug, feat, triage, consolidate, update, or init, or explicitly asks to use their local Project Kit in Codex.
---

# Project Kit: Codex supplement

Read the original skill at
`~/Developer/project-kit/playbook/skills/kit/SKILL.md` and follow its
command workflows. This file adds only the Codex host integration. Do not modify,
copy, or replace the original skill, the shared scripts, the briefs, or the Claude
symlink. The original remains the source of truth for command meanings and
project selection; the additions below apply only in Codex. Installing this
supplement does not invoke a kit command or authorize project work.

Use the existing project registry at `~/.config/project-kit/briefs/` and the
scripts under `~/Developer/project-kit/playbook/session-briefs/`. Run
them with `env -u USER python3`, in the user's actual checkout or workspace
directory. For example, `/kit status` runs:

```sh
env -u USER python3 "$HOME"/Developer/project-kit/playbook/session-briefs/kit-status.py
```

Keep the original's language and reporting conventions. Surface script errors,
partial results, and capped issue lists; do not describe them as complete.

## Codex task integration

Discover the current `mcp__codex_app__*` tool schemas before using them. Tool
availability and schemas are authoritative; the Claude tool names in the source
are not Codex tools. The mapping:

| Claude (desktop app)          | Codex                                                      |
|-------------------------------|------------------------------------------------------------|
| `start_session`               | `create_thread` (a peer task; non-blocking)                |
| `detach_session`              | nothing; a peer task never wakes its starter               |
| `set_session_title`           | the title at creation, plus the native rename if available |
| `bind_pr`                     | no PR binding; each task archives itself on success        |
| `list_sessions`               | `list_threads`, then `read_thread` for a candidate         |

The chain itself (issue task, hand-over to a fresh maintainer task, merge, "Next issue") is the
briefs'. Wherever a brief starts a session, follow its hand-over and "Next issue" sections with
the tools above, and read `/kit` in the briefs as `$kit`. The briefs' section "A refused start" is
the Claude desktop app's: `create_thread` is not refused on a turn the owner did not begin, so a Codex
task starts its successor itself and ends its report with no closing question for it.

- **List sessions:** match the project path and the issue/PR, not just a number
  in a title. Paginate history when needed; an absent entry on one page is not
  proof of no task. Report running/idle status only when returned explicitly.
  Codex cannot establish the state of Claude sessions; preserve that uncertainty
  and use the original worktree/lock checks as well. Never infer that a foreign
  worktree is abandoned.
- **Start a session:** `/kit issue N`, `/kit pr N`, `/kit triage`, `/kit consolidate`, `/kit update`, `/kit outcome` and `/kit next`
  start the requested work after the original eligibility, `running` and duplicate checks (for `/kit outcome`
  also: no running task for the same outcome; for `/kit update`: no open `chore/kit-update-*` PR/MR). `$kit status` is read-only. Offer `$kit issue N` for
  a chosen issue or `$kit next` for the picker, with the project name outside its checkout. Use
  `list_projects`, match the registered `REPO_PATH` on the current host exactly, and use its
  returned project ID with `create_thread`. Do not choose a similarly named
  project or silently switch host. If the project or tool is unavailable, explain
  the missing prerequisite; do not launch a CLI substitute.
- **Pick the next issue:** `$kit next [<outcome-id>]` uses the original command's compact
  `kit-status.py --next` decision with `env -u USER python3`. Check for active threads in the
  exact registered project and apply the original running-chain rule before launching. Inside
  a chain, the briefs' "Next issue" does the same and excludes only the current thread from the
  active-thread check.
- **Task arguments:** set `target` to
  `{type: "project", projectId: <returned ID>, environment: {type: "local"}}` and
  pass the prepared prompt below. Omit `model` and `thinking` unless the user
  explicitly requested them. Do not use a fork or a collaboration subagent as the
  independent issue/maintainer task.
- **Title:** exactly the original's convention with `PROJECT_NAME` from the project
  file, verbatim: `<PROJECT_NAME> #<N>` at issue creation, and the task renames itself to
  `<PROJECT_NAME> #<N>: <issue title>` after reading it. A maintainer task starts as
  `<PROJECT_NAME> #<issue>: review <PR_ABBR> <N>` (original fallback if there is no linked issue).
  A triage task is named `<PROJECT_NAME>: triage`, a consolidation task `<PROJECT_NAME>: consolidate`, a kit update task
  `<PROJECT_NAME>: kit update` and an outcome task
  `<PROJECT_NAME> outcome <id>` at creation, and each keeps that name. Never substitute the
  product's marketing name, a slogan or a summary of the work; `kit-status.py` and the owner match
  sessions by this prefix.
- **Prepare the prompt:** generate the original brief with `fill-brief.py` as
  documented, with `--handover`, `--milestone` and `--outcome` as the original command passes
  them: the project file's `HANDOVER` (default `after merge`, the relay) applies, and an explicit
  option of the user wins. Use a unique task-owned temporary directory for `--out`. Put the
  user's actual request first, then the full "Codex execution rules" section below, then the
  generated brief under "Session brief". Every task that starts another one prepares its prompt
  the same way. Remove the temporary brief and directory after the call, including on failure.
- **Links:** return only the task identifier/link actually supplied by the tool;
  do not invent a `#<sessionId>` URL or treat a pending `clientThreadId` as
  `threadId`.
- **Draft an issue:** follow the original full-draft approval and separate start
  steps (`/kit queue` creates the issue for its roadmap section the same way).
  Where it names a Claude `builder`, write the draft directly or use the
  applicable Codex orchestration policy; read the local orchestration guide
  before delegating and do not enable `subagent-driven-development`. `/kit init`
  uses the shared script unchanged.
- **Search for repeated procedures (`/kit scripts`):** where the original starts a Claude
  `builder` for the read-only search, do the search directly or under the applicable Codex
  orchestration policy; the list, the owner's choice and the issue drafts stay as written.
- **Draft the outcomes (`/kit queue`):** where the original starts a Claude `builder` for the
  read-only drafting, do it directly or under the applicable Codex orchestration policy; the
  section, the labels, the owner's yes and the issue for the roadmap change stay as written.

## Codex execution rules

This section applies to Codex tasks started by this skill. The hand-over, review, merge and
"Next issue" procedures are those of the shared briefs; the points below are what Codex adds.

1. The target repository's current `AGENTS.md` and the brief apply, in that
   order. Preserve the user's actual request, scope, and the authorization
   boundaries the brief itself draws (owner user checks, "Owner decision", stack
   handling, the merge lock, the review-round limit, the local gates). Do not
   change standing project rules to fit a brief. Follow the user's existing
   authorization and the tools' permission requirements for starting tasks and
   mutating the host. A `$kit issue`, `$kit next` or `$kit pr` request covers the
   fresh tasks of its chain to the extent the current tools accept it. Carry that
   actual request unchanged into the prompt of every task a task starts, including any
   explicit stop (after this issue, after the PR), and honor it: the task it applies to
   starts no further task and reports where the chain stopped and the command that resumes it.
   When authorized, continue without another approval. When a launch is unavailable or
   unauthorized, report how to resume, with the project name where needed. After an
   uncertain launch, look up the exact project and task. Report any pending or unresolved
   launch and stop further attempts until that is resolved. A project with
   `MERGE_BY=maintainer` never merges and posts no comments on issues or PRs.
2. **Starting the next task of the chain.** Where a brief calls `start_session`, call
   `create_thread` as above and verify that it returned a real `threadId` in the intended project
   before the report says the task started. Draft handling, the read-back of the PR and the
   hand-over to the maintainer task are the issue brief's; on a self-managed GitLab pass the full
   repository URL as `-R`. To recover a PR whose previous owner left no "Not merged" comment (a
   hand-over that failed, a task that was aborted), run `$kit pr N`, rule out a pending launch or
   a live owner thread, and within two hours of its latest push or comment ask the user whether
   the previous owner has ended and, on a yes, pass the hand-over facts (`--from-issue`, `--head`,
   `--base`) as the original's `/kit pr` says; a note in the prompt does not lift the two-hour rule.
   A review worktree the previous task left behind is taken over only as the maintainer brief's
   step 1 says; otherwise the new task changes nothing there, names it and ends.
3. Codex is the session. Where the brief delegates implementation to Codex
   (`codex-task`), implement directly in this task. Where it requires an agent
   with fresh context that sees only listed inputs (the `verifier` review of the
   PR, the blind acceptance run), use a separate Codex thread or subagent that
   receives exactly those inputs and nothing from this task's history. The fresh
   maintainer task still needs its own independent verifier. If an independent verifier
   or required blind acceptance run cannot be started, report the missing check
   and take the exit. Never re-enable disabled skills.
4. Worktree: follow the project's claim mechanism from the issue or maintainer
   brief. A task worktree may serve as the claim only if it preserves the project's
   duplicate detection and exclusive ownership. A review worktree follows the maintainer
   brief's step 1 before any writes, including its rule for one that already exists; a
   `git worktree add` that loses a race finds such a worktree. For the handed-off issue
   worktree, use the post-merge cleanup of the maintainer brief only after its checks: the
   worktree holds the PR's head branch, the tree is clean, and nothing is running there.
   Otherwise clean up only resources this task created
   and owns. Preserve the owner's changes, foreign worktrees, branches and locks,
   production, and shared test services. Never follow a generic forced worktree removal or
   compose cleanup from the brief when ownership or project authorization is missing.
   Honor project-specific container, database, lock, and worktree rules. Remove disposable
   task briefs and stop task-started processes before the report; report cleanup briefly.
5. Keep `USER` excluded from child processes. Use supported credential stores;
   never copy or scrape browser/app sessions. Report unsupported or unverified
   operations honestly, including a task launch that has not completed setup.
6. Outcome session (`/kit outcome`): the task orchestrates and does not build. Where the brief has
   a `builder` build or reconcile an issue, use a separate Codex thread or subagent under the
   applicable Codex orchestration policy, one per task and never resumed for another; reviews and
   acceptance runs follow point 3. Its successor is a fresh outcome task for the same outcome
   (`fill-brief.py outcome`, same title convention), started only where the brief says so, never
   one per issue.
7. **Archive on success.** Only a Kit-launched task archives its own Desktop
   thread. Finish the assigned work, required checks and cleanup first. Confirm
   any required successor has a real thread ID in the intended project. An issue
   task is done after a verified hand-over to a real maintainer thread, or, when it ended
   without a PR (a `reconcile` or `check` that passed: evidence posted, issue closed), after its
   "Next issue" is resolved. A maintainer task is done after a verified merge on main and a
   resolved "Next issue". A verified end of the chain (no eligible issue, or a handover of
   `none`) counts as success. For other roles, use the completion conditions of their brief.
   Leave blocked, failed, interrupted or uncertain tasks (a released issue, a PR that ended
   "Not merged", pending owner decisions, uncertain launches) visible and unarchived; the chain
   still goes on past them where the briefs say so. Publish the completion report in a
   user-visible commentary message before archiving. Desktop can end the turn immediately on a
   successful archive. As the last tool action, call `set_thread_archived` with `archived: true`
   for the current thread. Never select a thread by title. If the tool is unavailable or reports
   an error, report the archive status and preserve the completed work and hand-over.

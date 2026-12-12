---
name: kit
description: >-
  Use when the user invokes /kit or $kit, including status, next, issue, pr, outcome, queue,
  bug, feat, triage, consolidate, or init, or explicitly asks to use their local Project Kit in Codex.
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
| `bind_pr`                     | no PR binding; each task archives itself on success             |
| `list_sessions`               | `list_threads`, then `read_thread` for a candidate         |

- **List sessions:** match the project path and the issue/PR, not just a number
  in a title. Paginate history when needed; an absent entry on one page is not
  proof of no task. Report running/idle status only when returned explicitly.
  Codex cannot establish the state of Claude sessions; preserve that uncertainty
  and use the original worktree/lock checks as well. Never infer that a foreign
  worktree is abandoned.
- **Start a session:** `/kit issue N`, `/kit pr N`, `/kit triage`, `/kit consolidate`, `/kit outcome` and `/kit next`
  start the requested work after the original eligibility and duplicate checks (for `/kit outcome`
  also: no running task for the same outcome). `$kit status` is read-only. Offer `$kit issue N` for
  a chosen issue or `$kit next` for the picker, with the project name outside its checkout. Use
  `list_projects`, match the registered `REPO_PATH` on the current host exactly, and use its
  returned project ID with `create_thread`. Do not choose a similarly named
  project or silently switch host. If the project or tool is unavailable, explain
  the missing prerequisite; do not launch a CLI substitute.
- **Pick the next issue:** For `$kit next`, use the original command's compact
  `kit-status.py --next` decision with `env -u USER python3`. Use its `next`
  issue and mode directly. Check for active threads in the exact registered
  project and apply the original running-chain rule before launching.
- **Task arguments:** set `target` to
  `{type: "project", projectId: <returned ID>, environment: {type: "local"}}` and
  pass the prepared prompt below. Omit `model` and `thinking` unless the user
  explicitly requested them. Do not use a fork or a collaboration subagent as the
  independent issue/maintainer task.
- **Title:** exactly the original's convention with `PROJECT_NAME` from the project
  file, verbatim: `<PROJECT_NAME> #<N>` at issue creation, and the task renames itself to
  `<PROJECT_NAME> #<N>: <issue title>` after reading it. A PR task starts as
  `<PROJECT_NAME> #<issue>: review <PR_ABBR> <N>` (original fallback if there is no linked issue).
  A triage task is named `<PROJECT_NAME>: triage`, a consolidation task `<PROJECT_NAME>: consolidate` and an outcome task
  `<PROJECT_NAME> outcome <id>` at creation, and each keeps that name. Never substitute the
  product's marketing name, a slogan or a summary of the work; `kit-status.py` and the owner match
  sessions by this prefix.
- **Prepare the prompt:** generate the original brief with `fill-brief.py` as
  documented, using a unique task-owned temporary directory for `--out`. Put the
  user's actual request first, then the full "Codex execution rules" section below,
  the task's role and any handoff details specified there, then the generated brief
  under "Session brief". For `$kit issue` and `$kit next` with `MERGE_BY=session`,
  pass `--handover "after merge"` even if an older project file says `after PR`.
  An explicit `--handover "after PR"` opts into the original parallel workflow.
  Carry forward any explicit stop after the PR or after this issue. Remove the
  temporary brief and directory after the call, including on failure.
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

This section applies to Codex tasks started by this skill and governs the handoff
points in the shared briefs. In the default issue chain, a fresh issue task opens
the PR or MR, a fresh PR task owns it through review and merge, and that task
starts the next eligible issue after verifying the merge. Each task gets a fresh
prompt in the same project.

1. The target repository's current `AGENTS.md` and the brief apply, in that
   order. Preserve the user's actual request, scope, and the authorization
   boundaries the brief itself draws (owner user checks, "Owner decision", stack
   handling, the merge lock, the review-round limit, the local gates). Do not
   change standing project rules to fit a brief. Follow the user's existing
   authorization and the tools' permission requirements for starting tasks and
   mutating the host. A `$kit issue` or `$kit next` request for the default chain
   covers its fresh issue and PR tasks and successor handoffs to the extent the
   current tools accept it. Carry that actual request unchanged, including any
   stop condition, as authorization. The current task's role and brief specify
   what it works on. When authorized, continue without another approval.
   When a launch is unavailable or unauthorized, report how to resume, with the
   project name where needed. After an uncertain launch, look up the exact
   project and task. Report any pending or unresolved launch and stop further
   attempts until that is resolved. A project with `MERGE_BY=maintainer` never
   merges and posts no comments on issues or PRs.
2. **Handoffs in the default issue chain (`MERGE_BY=session`):**

   - **Issue task.** Use the issue brief through step 10. These handoff rules
     override step 11 wherever the issue brief calls it. Open the PR/MR ready for
     review. Read it back from the registered repository by number and verify
     that it is open and matches this issue, source branch, target branch, and
     head SHA before any draft change or handoff. Check the host's draft flag.
     If this task created it as a draft by mistake, use `gh pr ready <PR_NO> -R <REPO>`
     on GitHub or `glab mr update <PR_NO> --ready -R <REPO>` on GitLab. Use the same verified
     number and registered repository as in the read, including the registered
     host (use the full repository URL with `-R` on self-managed GitLab). Then read
     it back from that repository and confirm the draft flag is clear. Preserve
     any draft requested by the owner or project and report that the chain is
     paused. Finish all branch edits and pushes before the final read. Release
     any locks and clean up task-owned processes before handing off. Leave the
     open PR's worktree under the project's rules. If the user asked to stop at the PR, report that you
     relinquished ownership and end.
     Otherwise start one fresh PR task using `fill-brief.py maintainer <project>
     <PR number>`. Pass only the registered project, issue and PR numbers, the
     verified source branch, target branch, head SHA and absolute issue
     worktree path, and the continuation settings (milestone and any stop
     condition), alongside the actual request and execution rules. Hand over
     post-merge cleanup of that claim and its branch. End without running
     steps 11–17 or making further changes to the PR or branch. If the handoff
     cannot start because initial verification or creation failed, report the
     state of the PR and that you relinquished ownership. If there is no pending
     or live PR thread, give the standalone recovery command below.
   - **PR task.** Read the issue and PR from the host. A direct handoff from the
     issue task gives this PR task ownership and satisfies only the manual brief's
     two-hour freshness check. Confirm the PR is open and matches the handed-off
     issue, source, target and SHA before touching it. Recheck for another owner,
     parked state and other exits. Check draft status before starting review or
     taking the merge lock. Continue with a draft only after the owner releases
     it and the host confirms it is ready. Claim the project's review worktree exclusively
     before any writes. If a review worktree already exists or `git worktree add`
     loses a race, stop and preserve it. Apply the maintainer brief's CI, independent
     review, fixes, acceptance, stack, lock and SHA-matched merge rules. For an
     outcome issue, use the issue brief's "Evidence" step and comment pattern
     after merge or on a qualifying exit. Once the host reports it merged and
     the merge commit is on the fetched main branch, finish the brief's cleanup
     and run the next-issue selection below. This is the exception to the
     maintainer brief's "no successor" rule. If the PR exits unmerged, report
     the reason and the standalone `$kit pr N` recovery command for when the
     blocker clears. Once recovered and merged, `$kit next` resumes the chain.
   - **No PR.** Select the next issue only when a `reconcile` or `check` succeeds
     on main, its evidence is posted, the issue is closed, and cleanup is
     complete. For all other pre-PR or no-PR exits, including an unclaimed issue,
     a block, a failed integrated check, or a failure to open a PR, skip step 11
     and stop the chain. Follow the issue brief's applicable reporting, evidence
     and claim-release steps. Report the reason and `$kit issue N` to retry the
     issue once the blocker clears, with the project name when needed. Leave the
     thread visible.
   - **Next issue.** Honor an explicit stop after the current issue. Use the same
     project and compact decision as `$kit next`: run
     `kit-status.py <project> --next --exclude-issue <current issue>` with
     `env -u USER python3`. Pass any `--milestone` override as one literal argument.
     `none` removes the milestone filter. If `picker_ok` is false, report its
     errors and stop. If `stop` is `current_issue`, the Outcomes picker still
     selects the issue just handled. Report this and stop. If `stop` is
     `leftover_branch`, report the orphaned branch for `stop_issue` and stop.
     Leave these paused selections visible for recovery.
     Honor the `running` guard and keep the eligibility and duplicate checks,
     including active threads, claims and open PRs. Exclude only the current thread
     from the active-thread check. When `next` is empty, report the reasons and
     end. Otherwise start one fresh issue task with
     `fill-brief.py issue <project> <next.number> --handover "after merge"` and
     the returned `next.mode` and `--milestone` (use `--milestone none` for JSON
     `null`).

   A standalone `$kit pr` keeps the original recovery brief and ends with its PR.
   To recover a just-opened PR in the default chain immediately, run `$kit pr N`
   and explicitly confirm that the previous owner ended and relinquished it or
   was aborted. Carry that confirmation into the recovery prompt as the maintainer
   brief's aborted-session exception after ruling out a pending launch or live
   owner. This also covers a requested stop after opening the PR or an early
   exit before initial verification. All other recovery
   checks still apply. `MERGE_BY=maintainer` and
   explicit `--handover "after PR"` retain the shared issue brief's own review,
   handover and successor timing, using the Codex thread tools. Honor any
   explicit stop and start at most one successor issue per task. `$kit outcome`
   keeps its own orchestration (point 7).
3. Codex is the session. Where the brief delegates implementation to Codex
   (`codex-task`), implement directly in this task. Where it requires an agent
   with fresh context that sees only listed inputs (the `verifier` review of the
   PR, the blind acceptance run), use a separate Codex thread or subagent that
   receives exactly those inputs and nothing from this task's history. The fresh
   PR task still needs its own independent verifier. If an independent verifier
   or required blind acceptance run cannot be started, report the missing check
   and take the exit before merging or declaring readiness for the maintainer.
   Never re-enable disabled skills.
4. Tool mapping: `start_session` is `create_thread`; `detach_session` has no
   counterpart and is skipped; `set_session_title` is the native rename, or the
   title was set at creation; `list_sessions` is `list_threads`. None of these requires switching models or starting a nested
   CLI.
5. Worktree: follow the project's claim mechanism from the issue or maintainer
   brief. A task worktree may serve as the claim only if it preserves the project's
   duplicate detection and exclusive ownership. For the handed-off issue worktree,
   use the post-merge cleanup in the project rules only after checking that the
   handoff covers that claim, the tree is clean, and nothing is running there.
   Otherwise clean up only resources this task created and owns. Preserve the
   owner's changes, foreign worktrees, branches and locks, production, and shared test services. Never
   follow a generic forced worktree removal or compose cleanup from the brief when
   ownership or project authorization is missing. Honor project-specific
   container, database, lock, and worktree rules. Remove disposable task briefs
   and stop task-started processes before the report; report cleanup briefly.
6. Keep `USER` excluded from child processes. Use supported credential stores;
   never copy or scrape browser/app sessions. Report unsupported or unverified
   operations honestly, including a task launch that has not completed setup.
7. Outcome session (`/kit outcome`): the task orchestrates and does not build. Where the brief has
   a `builder` build or reconcile an issue, use a separate Codex thread or subagent under the
   applicable Codex orchestration policy, one per task and never resumed for another; reviews and
   acceptance runs follow point 3. Its successor is a fresh outcome task for the same outcome
   (`fill-brief.py outcome`, same title convention), started only where the brief says so, never
   one per issue.

8. **Archive on success.** Only a Kit-launched task archives its own Desktop
   thread. Finish the assigned work, required checks and cleanup first. Confirm
   any required successor has a real thread ID in the intended project. An issue
   task can finish at its verified PR handoff; a chain PR task must verify the
   merge on main and resolve the next-issue selection. A successful no-PR
   reconcile or check must post evidence, close the issue, clean up and resolve
   the next-issue selection. A verified end of the
   chain with no eligible issue is a successful completion. For other roles,
   use the completion conditions of their brief. Leave blocked, failed or
   interrupted tasks, pending owner decisions and uncertain launches visible.
   Publish the completion report in a user-visible commentary message before
   archiving. Desktop can end the turn immediately on a successful archive.
   As the last tool action, call `set_thread_archived` with `archived: true`
   for the current thread. Never select a thread by title. If the tool is
   unavailable or reports an error, report the archive status and preserve the
   completed work and handoff.

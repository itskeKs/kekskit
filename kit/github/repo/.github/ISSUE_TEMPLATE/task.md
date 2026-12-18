---
name: Task
about: A change to build — the issue is the spec, one PR closes it
labels: task
---

## What

<!-- The problem or the capability, in plain words. What does a user see or need? -->

## Why it happens

<!-- Only for defects and gaps. First line: `Reproduced: <what was run> → <what it showed>` or
`Not reproduced: <reason>`. Then the cause, with file references checked against current
{{DEFAULT_BRANCH}} (`path/to/file:120`); mark a cause the reproduction did not confirm as assumed.
Leave out for new capabilities. -->

## Proposed change

<!-- The smallest change that solves it. Reuse what exists; name the files. For a new capability,
start with where it attaches: the existing mechanism it reuses and the routes, commands or screens
it touches (`path/to/file:120`, checked against current {{DEFAULT_BRANCH}}), and which part of it
the code already does. -->

## User check

<!-- What a user does and then sees, in their words, with concrete values worked out from the
domain (law, standard, a calculation by hand), never from the implementation. Who checks: agent,
or owner where an agent cannot go (real device, real mail, real payment). Leave out when no user
notices the change. See docs/acceptance/README.md. -->

Checked by: agent

## Acceptance

<!-- Checkboxes. A PR may say "Closes #N" only when every box is done; otherwise "Refs #N" plus
what remains. Delete lines that do not apply. -->

- [ ] Happy path as a scenario in `features/<name>.feature`, red before the change, green after (or "unit tests only" when the project has no Gherkin)
- [ ] Edge and error cases as unit tests in the area's existing test file, each red without the fix
- [ ] The project's hard invariants hold for every new route or entry point (see `DESIGN.md` / `AGENTS.md`)
- [ ] Docs updated in the same PR: the page that owns the area, `docs/feature-status.md` if a status changed
- [ ] Screenshot in the PR for a visible UI change
- [ ] User check passed on the PR's state: the acceptance comment for `agent`, the owner's answer for `owner`
- [ ] A changed core journey is updated in `docs/acceptance/journeys.md` and its twin in `features/journeys/`
- [ ] A fix for an acceptance finding first fails as a step in the journey's twin
- [ ] `make test` and `make lint` green

## Out of scope

<!-- What this issue deliberately does not do, and where it belongs instead (issue link).
     Name every excluded place with its reason; "other places" or "elsewhere" is not an entry. -->

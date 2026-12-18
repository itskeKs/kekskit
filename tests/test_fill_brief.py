"""Contract test for playbook/session-briefs/fill-brief.py: table placeholders are filled,
run-time placeholders stay, missing values are refused, the conditional blocks (which may nest) keep exactly
the branches a project selects, the findings intake (inbox issue, labels, the triage and consolidate briefs) is
known to init, check and every brief, the Outcomes section of a project's roadmap selects the outcome blocks
(ORDER, MODE) and the outcome brief, and HANDOVER selects the chain (CHAIN, NEXT_ISSUE): the relay hands the
issue session's PR to a maintainer session (HANDOFF) that picks the next issue, with an optional preferred
outcome (PREFER), while the parallel chain and a project whose maintainer merges keep the brief they had. The
optional key KIT_SYNCED (the kit commit a project's copied files come from) is written only by `synced`, which
leaves every other line of the project file alone, and no other command but `update` needs or reports it: `update` pins the
range KIT_SYNCED..HEAD of the kit checkout into its brief and refuses what it cannot port."""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIEFS = ROOT / "playbook" / "session-briefs"
SCRIPT = BRIEFS / "fill-brief.py"
KIT_SKILL = ROOT / "playbook" / "skills" / "kit" / "SKILL.md"
CODEX_SKILL = ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md"
WORKFLOW = ROOT / "playbook" / "workflow.md"
HAND_OVERS = ("after merge", "after PR", "none")
HAND_OVER_FACTS = ("--from-issue", "7", "--head", "abc1234", "--base", "main")


def load_module():
    spec = importlib.util.spec_from_file_location("fill_brief", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fb = load_module()


# the block keys of a project that merges by session in the relay (HANDOVER after merge, the default), picks by tier,
# works an issue by implementing it, and fills a brief without a hand-over or a preferred outcome
SESSION_PROJECT = {"MERGE_BY": "session", "ORDER": "tier", "MODE": "implement",
                   "CHAIN": "relay", "NEXT_ISSUE": "yes", "HANDOFF": "no", "PREFER": "no"}
OWN_CHAIN = {**SESSION_PROJECT, "CHAIN": "own", "NEXT_ISSUE": "no"}  # HANDOVER after PR: the parallel chain
NO_SUCCESSOR = {**SESSION_PROJECT, "NEXT_ISSUE": "no"}  # HANDOVER none: still the relay, no next issue
MAINTAINER_MERGES = {**OWN_CHAIN, "MERGE_BY": "maintainer", "ORDER": "maintainer"}


def without_maintainer_blocks(text, values=SESSION_PROJECT):
    """The body of a brief as a project with these values gets it (by default: the relay, no outcomes), written
    without fill-brief's parser: marker lines dropped, a line kept only when every block around it keeps its branch."""
    keep, taken = [], []
    for line in text.split("\n---\n", 1)[1].splitlines(keepends=True):
        opening = re.fullmatch(r"<!-- if (\w+)=(\w+) -->\n", line)
        if opening:
            taken.append(values[opening.group(1)] == opening.group(2))
        elif line == "<!-- else -->\n":
            taken[-1] = not taken[-1]
        elif line == "<!-- endif -->\n":
            taken.pop()
        elif all(taken):
            keep.append(line)
    return "".join(keep)


def section(text, heading):
    """The lines from `heading` up to the next heading of its level, markers included."""
    start = text.index(heading + "\n")
    rest = text[start + len(heading) + 1:]
    end = re.search(r"^## ", rest, re.M)
    return heading + "\n" + (rest[:end.start()] if end else rest)


def flat(text):
    """The text with every run of whitespace a single space, for a sentence that a file wraps over lines."""
    return " ".join(text.split())


def flat_section(path, heading):
    """The whitespace-normalized text of a file from `heading` up to the next heading of its level."""
    text = flat(path.read_text())
    start = text.index(heading)
    end = text.find(" ## ", start)
    return text[start:end if end != -1 else None]


def line_starting(text, start):
    """The one line of a render that begins with `start`."""
    lines = [line for line in text.splitlines() if line.startswith(start)]
    assert len(lines) == 1, (start, len(lines))
    return lines[0]


ROADMAP_WITH_OUTCOMES = """# Roadmap

Goal: a shop.

## Outcomes

### checkout: A customer pays for the cart by card and receives a receipt. [release-critical]

- #12 reconcile
- #14 requires #11
- #20 check after #14 #15

### wishlist: A customer saves an item and finds it again after signing in.

## Milestones

- M1: #11 #12 #14
"""
ROADMAP_WITHOUT_OUTCOMES = "# Roadmap\n\nGoal: a shop.\n\n## Milestones\n\n- M1: #11 #12 #14\n"


class FillBriefTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.repo = base / "demo-project"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin",
                        "git@github.com:acme/demo-project.git"], check=True)
        (self.repo / "Makefile").write_text("test:\n\ttrue\nlint:\n\ttrue\n")
        (self.repo / ".github/ISSUE_TEMPLATE").mkdir(parents=True)
        (self.repo / ".github/ISSUE_TEMPLATE/task.md").write_text("x")
        (self.repo / ".github/PULL_REQUEST_TEMPLATE.md").write_text("x")
        self.env = {**os.environ, "PROJECT_KIT_CONFIG": str(base / "config")}
        self.config = base / "config" / "briefs" / "demo-project.env"

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args, expect=0):
        proc = subprocess.run([sys.executable, str(SCRIPT), *args], env=self.env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc

    def complete_config(self):
        text = self.config.read_text()
        text = re.sub(r"^(\w+)=TODO$", lambda m: f"{m.group(1)}={'34' if m.group(1) == 'INBOX_ISSUE' else 'value for ' + m.group(1)}", text, flags=re.M)
        self.config.write_text(text)

    def test_codex_skill_follows_the_chain_of_the_briefs_with_thread_tools(self):
        codex = (ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md").read_text()
        issue = (BRIEFS / "issue-session.md").read_text()
        maintainer = (BRIEFS / "maintainer-session.md").read_text()
        for tool in ("start_session", "detach_session", "set_session_title", "bind_pr"):
            self.assertIn(f"`{tool}`", codex)  # the tools the briefs name are mapped to the thread tools
        self.assertIn("hand-over", codex)
        self.assertIn('"Next issue"', codex)  # it points at the briefs' sections instead of stating them again
        self.assertIn("Hand the {{HOST_PR_ABBR}} over", issue)
        for brief in (issue, maintainer):
            self.assertIn("## Next issue", brief)
        self.assertIn("HANDOVER", codex)  # the project file decides the chain, and the user's option wins
        self.assertNotIn('--handover "after merge"', codex)  # the relay is the default, nothing is forced
        for gone in ("override step 11", "**Issue task.**", "**PR task.**", "skip step 11", "ends with its PR"):
            self.assertNotIn(gone, codex)  # no hand-over procedure of its own, no overridden step
        self.assertIn("goes on past", codex)  # a blocked task stays visible, the chain goes on

    def test_the_draft_check_before_a_hand_over_is_the_briefs_and_mapped_for_gitlab(self):
        codex = (ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md").read_text()
        issue = (BRIEFS / "issue-session.md").read_text()
        read_back = issue.index("gh pr view <PR_NO> -R {{REPO}} --json state,isDraft,headRefOid,headRefName,baseRefName,body")
        for command in ("gh pr ready <PR_NO> -R {{REPO}}", "glab mr update <PR_NO> -R {{REPO}} --ready"):
            self.assertGreater(issue.index(command), read_back)  # read it back first, make it ready, read it back again
        self.assertNotIn("pr ready", codex)  # the Codex skill keeps no draft procedure of its own
        cli = (ROOT / "kit" / "gitlab" / "cli.md").read_text()
        for mapping in ("`gh pr ready N -R {{REPO}}`", "`glab mr update N -R {{REPO}} --ready`",
                        "--json state,isDraft,headRefOid,headRefName,baseRefName,body", "`draft`, `sha`"):
            self.assertIn(mapping, cli)

    def test_init_derives_host_and_templates_and_refuses_overwrite(self):
        out = self.run_script("init", str(self.repo)).stdout
        self.assertIn("wrote", out)
        text = self.config.read_text()
        self.assertIn("HOST_CLI=gh", text)
        self.assertIn("HOST_PR_ABBR=PR", text)
        self.assertIn("REPO=acme/demo-project", text)
        self.assertIn("HOST_ISSUE_TEMPLATE=.github/ISSUE_TEMPLATE/task.md", text)
        self.assertIn("TEST_CMD=make test", text)
        self.assertIn("HANDOVER=after merge", text)
        self.assertIn("MERGE_BY=session", text)
        self.run_script("init", str(self.repo), expect=1)

    def test_issue_brief_refuses_todos_then_fills_only_table_placeholders(self):
        self.run_script("init", str(self.repo))
        proc = self.run_script("issue", str(self.repo), "7", expect=1)
        self.assertIn("missing or TODO", proc.stderr)
        self.complete_config()
        text = self.run_script("issue", str(self.repo), "7", "--milestone", "M1",
                               "--handover", "after PR").stdout
        self.assertIn("**Issue #7**", text)
        self.assertIn("after PR", text)
        self.assertIn('kit-status.py demo-project --json --picker --milestone "M1"', text)
        self.assertIn("projects[0].picker_ok", text)
        self.assertNotIn("{{", text)
        for key in ("TASK", "REPO_PATH", "KIT_PATH", "MAIN_BRANCH", "MILESTONE", "HANDOVER",
                    "MERGE_METHOD", "LOCAL_GATE", "LOCK_MAX"):
            self.assertNotIn(f"<{key}>", text)
        # run-time placeholders the session fills stay
        self.assertIn("<PR_NO>", text)
        self.assertIn("<ISSUE_NO>", text)
        self.assertIn("<WORKTREE_PATH>", text)
        self.assertFalse(text.startswith("\n"))
        self.assertNotIn("| Placeholder |", text)

    def test_init_writes_the_intake_keys_with_their_defaults(self):
        self.run_script("init", str(self.repo))
        values = fb.read_config(self.config)
        self.assertEqual((values["INBOX_LABEL"], values["BUNDLE_LABEL"]), ("inbox", "bundle"))
        self.assertEqual((values["TIER_1_LABEL"], values["TIER_2_LABEL"], values["TIER_3_LABEL"]), ("tier:1", "tier:2", "tier:3"))
        self.assertEqual(values["INBOX_ISSUE"], "TODO")  # no default: the project creates its inbox issue
        self.assertIn("fill in:", self.run_script("init", str(self.repo), "--force").stdout)
        self.assertIn("INBOX_ISSUE", self.run_script("init", str(self.repo), "--force").stdout)

    def test_a_project_file_that_predates_the_intake_needs_only_the_inbox_issue(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for key in ("INBOX_LABEL", "BUNDLE_LABEL", "TIER_1_LABEL", "TIER_2_LABEL", "TIER_3_LABEL", "INBOX_ISSUE"):
            self.set_key(key)  # an old file knows none of the keys
        self.assertEqual(self.run_script("check", "demo").stdout.split(": ", 1)[1].strip(), "fill in INBOX_ISSUE")
        self.assertIn("missing or TODO: INBOX_ISSUE", self.run_script("issue", "demo", "7", expect=1).stderr)
        self.set_key("INBOX_ISSUE", "34")
        self.assertIn("complete", self.run_script("check", "demo").stdout)
        text = self.run_script("issue", "demo", "7").stdout
        self.assertIn("issue #34 (label `inbox`)", text)  # the defaults filled the labels
        self.assertIn("`tier:1`", text)
        self.assertIn("--label bundle", text)

    def test_the_inbox_issue_is_a_bare_number(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("INBOX_ISSUE", "#34")
        self.assertIn("INBOX_ISSUE must be the issue number", self.run_script("check", "demo", expect=1).stderr)
        for kind, args in (("issue", ("7",)), ("maintainer", ("42",)), ("triage", ())):
            self.assertIn("INBOX_ISSUE must be the issue number", self.run_script(kind, "demo", *args, expect=1).stderr)

    def test_intake_keys_reach_the_briefs(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("INBOX_ISSUE", "58")
        self.set_key("BUNDLE_LABEL", "class")
        self.set_key("TIER_2_LABEL", "p2")
        for text in (self.render("issue", "7"), self.render("maintainer", "42"), self.run_script("triage", "demo").stdout):
            self.assertIn("#58", text)
            self.assertRegex(text, r"`class`|--label class")
            self.assertNotIn("{{", text)
            self.assertNotIn("<INBOX_ISSUE>", text)
        self.assertIn("`p2`", self.render("issue", "7"))
        self.assertIn("`p2`", self.run_script("triage", "demo").stdout)

    def test_the_issue_brief_orders_by_tier_and_records_findings(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("issue", "demo", "7", "--handover", "after PR").stdout  # the parallel chain picks with the picker data
        for needle in ("The order is the tier, not the issue number", "every issue without one of the labels", "are never picked",
                       "Issues labelled `bundle` are ordinary work items", "## Findings", "you file at most one new issue per", "Finding line"):
            self.assertIn(needle, text)
        self.assertNotIn("the order is the issue number", text)
        self.assertIn("Recorded: <n> line(s)", text)  # the merge comment names what was recorded where
        relay = self.render("issue", "7")  # the relay picks with the compact decision, which applies the same order
        self.assertIn("open issues without a tier label (`counts.untiered`), which are never picked", relay)
        self.assertNotIn("Recorded: <n> line(s)", relay)  # the relay's issue session posts no merge comment
        self.assertIn("Recorded: <n> line(s)", (BRIEFS / "issue-session.md").read_text())  # the maintainer session reads it in the file

    def test_a_project_whose_maintainer_merges_records_findings_in_the_report_and_needs_no_inbox(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "maintainer")
        self.set_key("INBOX_ISSUE", "TODO")
        issue, maintainer = self.render("issue", "7"), self.render("maintainer", "42")
        for text in (issue, maintainer):
            self.assertNotIn("inbox", text.lower().replace("no inbox", ""))
            self.assertIn("Finding line", text)
        self.assertIn("goes into the final report as one line", issue)
        self.assertIn("the order is the issue number", issue)  # no tiers in a tracker that is not ours
        self.assertIn("complete", self.run_script("check", "demo").stdout)
        self.set_key("MERGE_BY", "session")
        self.assertIn("missing or TODO: INBOX_ISSUE", self.run_script("maintainer", "demo", "42", expect=1).stderr)

    def test_triage_brief_is_filled_and_refused_where_the_maintainer_merges(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("triage", "demo").stdout
        self.assertTrue(text.startswith("You are the triage session for demo"))
        self.assertNotIn("| Placeholder |", text)
        self.assertNotIn("<!--", text)
        for key in fb.table_keys(BRIEFS / "triage-session.md"):
            self.assertNotIn(f"<{key}>", text)
            self.assertNotIn(f"{{{{{key}}}}}", text)
        self.assertEqual(text, self.reference_triage())
        self.assertIn("empty the inbox, issue #34", text)
        self.assertIn("/tmp/demo-project-triage.lock", text)
        self.assertIn("A `/tmp/demo-project-consolidate.lock` younger than", text)  # a consolidation run changes the same issues
        self.assertEqual(self.run_script("triage", str(self.repo)).stdout, text)  # a checkout path instead of the name
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("triage needs MERGE_BY=session", self.run_script("triage", "demo", expect=1).stderr)
        self.assertIn("complete", self.run_script("check", "demo").stdout)  # check leaves the unusable brief out

    def test_consolidate_brief_is_filled_and_refused_where_the_maintainer_merges(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("consolidate", "demo").stdout
        self.assertTrue(text.startswith("You are the consolidation session for demo"))
        self.assertNotIn("| Placeholder |", text)
        self.assertNotIn("<!--", text)
        for key in fb.table_keys(BRIEFS / "consolidate-session.md"):
            self.assertNotIn(f"<{key}>", text)
            self.assertNotIn(f"{{{{{key}}}}}", text)
        self.assertIn("open `tier:3` issues", text)  # the default label filled the tier
        self.assertIn("/tmp/demo-project-consolidate.lock", text)
        self.assertIn("a label that starts with `outcome:`", text)
        for needle in ("Only the owner's own answer in this chat is the yes", "Close nothing before this check passes",
                       "A title never decides a placement", "Three or more candidates share a class", "## Never merged",
                       "The comments of every member, that is of each issue the proposal would close",  # also of an issue whose body looks clear
                       'each member number appears in "Members" (a bundle: "Places") and in exactly one acceptance box'):
            self.assertIn(needle, text)
        self.assertNotIn("every member number once", text)  # the template names a number in Members, in its box and in the closing line
        self.assertEqual(self.run_script("consolidate", str(self.repo)).stdout, text)  # a checkout path instead of the name
        self.set_key("INBOX_ISSUE", "#34")
        self.assertIn("INBOX_ISSUE must be the issue number", self.run_script("consolidate", "demo", expect=1).stderr)
        self.set_key("INBOX_ISSUE", "34")
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("consolidate needs MERGE_BY=session", self.run_script("consolidate", "demo", expect=1).stderr)
        self.assertIn("complete", self.run_script("check", "demo").stdout)  # check leaves the unusable brief out

    def test_the_rules_of_the_findings_intake_are_in_every_brief_that_states_them(self):
        """Small finding in the same PR, the tier threshold of the triage run and the review scope."""
        self.run_script("init", str(self.repo))
        self.complete_config()
        issue, maintainer, triage = self.render("issue", "7"), self.render("maintainer", "42"), self.run_script("triage", "demo").stdout
        for text in (issue, maintainer):
            self.assertIn("Fixed in passing", text)
        for needle in ("**Small finding, same PR.**", "all fixes in passing of the PR together stay at about 20 changed lines",
                       "not one touched only to qualify", "not a feature, field or refactoring", "When in doubt, record it",
                       "changes no behaviour of an existing route or API contract", "calls to an external service that cost money",
                       "except for the small finding that the section \"Findings\" lets you fix in passing",
                       "an issue of its own only for a tier 1 or tier 2 line"):
            self.assertIn(needle, issue)
        review_scope = "Scope: the diff of the PR and the code the diff calls or whose behaviour it changes"
        self.assertNotIn(review_scope, issue)  # the relay's issue session starts no fresh review
        self.assertIn(review_scope, self.run_script("issue", "demo", "7", "--handover", "after PR").stdout)
        self.assertNotIn("is never code", issue)
        for needle in ("An issue of its own is opened only for a tier 1 or tier 2 line", "A tier 3 line never becomes an issue of its own",
                       "`dismissed: tier 3, no bundle for <class>`", "`dismissed: tier 3, left for /kit scripts`"):
            self.assertIn(needle, triage)
        self.set_key("MERGE_BY", "maintainer")
        self.set_key("INBOX_ISSUE", "TODO")
        issue, maintainer = self.render("issue", "7"), self.render("maintainer", "42")  # both merge modes carry the exception
        self.assertIn("**Small finding, same PR.**", issue)
        self.assertIn("Fixed in passing", issue)
        self.assertIn("Fixed in passing", maintainer)

    def reference_triage(self):
        values = fb.read_config(self.config)
        body = (BRIEFS / "triage-session.md").read_text().split("\n---\n", 1)[1]
        for key in fb.table_keys(BRIEFS / "triage-session.md"):
            body = body.replace(f"<{key}>", values[key]).replace(f"{{{{{key}}}}}", values[key])
        return body.lstrip("\n")

    def test_placeholder_tables_are_complete(self):
        """Every placeholder a brief uses outside its table is in the table (or filled at run time), and every key of a
        table that the project file supplies is one `init` knows."""
        runtime = {"PR_NO", "ISSUE_NO", "WORKTREE_PATH", "SHA"}
        project_keys = {key for key, _ in fb.PROJECT_KEYS}
        for kind, brief in fb.BRIEFS.items():
            with self.subTest(brief=kind):
                text = brief.read_text()
                table_keys = set(fb.table_keys(brief))
                body = text.split("\n---\n", 1)[1]
                used = {a or b for a, b in re.findall(r"<([A-Z][A-Z0-9_]+)>|\{\{([A-Z][A-Z0-9_]+)\}\}", body)}
                self.assertEqual(used - table_keys - runtime, set())
                self.assertEqual(table_keys - used, set(), "a table row for a placeholder the brief never uses")
                self.assertEqual({k for k in table_keys if k not in project_keys} - {"TASK", "PR_NO", "OUTCOME", "OUTCOME_LABEL", "PROJECT_FILE"}
                                 - set(fb.OPTION_KEYS) - set(fb.UPDATE_KEYS) - {"DEFAULT_BRANCH"}, set())
        for key in ("INBOX_ISSUE", "INBOX_LABEL", "BUNDLE_LABEL", "TIER_1_LABEL", "TIER_2_LABEL", "TIER_3_LABEL"):
            self.assertIn(key, project_keys)
            self.assertIn(key, fb.table_keys(BRIEFS / "issue-session.md"))
            self.assertIn(key, fb.table_keys(BRIEFS / "triage-session.md"))
        self.assertIn("OUTCOME_LABEL_PREFIX", project_keys)
        for kind in ("issue", "outcome"):
            self.assertIn("OUTCOME_LABEL_PREFIX", fb.table_keys(BRIEFS / f"{kind}-session.md"))
        self.assertEqual(set(fb.BRIEFS), {"issue", "maintainer", "triage", "outcome", "consolidate", "update"})

    def test_maintainer_brief_fills_pr_number(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("maintainer", "demo", "42").stdout  # project name instead of path
        here = subprocess.run([sys.executable, str(SCRIPT), "maintainer", "42"], env=self.env, cwd=self.repo,
                              capture_output=True, text=True)  # no project: the checkout of the cwd
        self.assertEqual(here.returncode, 0, here.stderr)
        self.assertEqual(here.stdout, text)
        self.assertIn("#42", text)
        self.assertNotIn("<PR_NO>", text)
        self.assertNotIn("{{", text)
        self.assertNotIn("<HANDOVER>", text)

    def render(self, kind, number):
        return self.run_script(kind, "demo", number).stdout

    def set_key(self, key, value=None):
        """Set `key` in the project file; None removes the line."""
        text = re.sub(rf"^{key}=.*\n", "", self.config.read_text(), flags=re.M)
        self.config.write_text(text if value is None else text + f"{key}={value}\n")

    def reference(self, kind, number, block_values=SESSION_PROJECT, **extra):
        """The brief file without the blocks that `block_values` drop, filled the way a project file fills it
        (plus `extra` values, such as those of an option)."""
        values = {**fb.read_config(self.config), "TASK": f"Issue #{number}", "PR_NO": str(number), "PROJECT_FILE": self.config.stem, **extra}
        body = without_maintainer_blocks((BRIEFS / f"{kind}-session.md").read_text(), block_values)
        for key in fb.table_keys(BRIEFS / f"{kind}-session.md"):
            if key in values:
                body = body.replace(f"<{key}>", values[key]).replace(f"{{{{{key}}}}}", values[key])
        return body.lstrip("\n")

    def test_a_project_that_merges_its_own_prs_gets_the_brief_without_the_blocks(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            with self.subTest(kind=kind):
                expected = self.reference(kind, number)
                self.set_key("MERGE_BY", "session")
                self.assertEqual(self.render(kind, number), expected)
                self.set_key("MERGE_BY")  # a project file that never heard of the key
                self.assertNotIn("MERGE_BY=", self.config.read_text())
                self.assertEqual(self.render(kind, number), expected)
                self.set_key("HANDOVER")  # nor of this one: the relay is the default
                self.assertEqual(self.render(kind, number), expected)
                self.set_key("HANDOVER", "after merge")
                self.assertNotIn("<!--", expected)
                self.assertNotIn("{{", expected)
                # the relay's issue session hands its PR over: the merge is the maintainer session's
                self.assertEqual("Merge under the lock" in expected, kind == "maintainer")
                self.assertIn("## Next issue", expected)

    def test_a_project_whose_maintainer_merges_gets_the_other_branch(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "maintainer")
        issue, maintainer = self.render("issue", "7"), self.render("maintainer", "42")
        for text in (issue, maintainer):
            self.assertNotIn("<!--", text)
            self.assertNotIn("Merge under the lock", text)
            self.assertNotIn("{{", text)
            self.assertIn("Hands off", text)
        self.assertIn("Hand over to the maintainer", issue)
        self.assertIn("## Maintainer mode", issue)
        self.assertNotIn("Merged <after k round(s)", issue)  # the "Merged" and "Not merged" comment patterns are gone
        self.assertIn("Fresh review (prompt for the `verifier`", issue)  # what both modes share stays
        self.assertIn("**Issue #7**", issue)
        self.assertIn("#42", maintainer)
        # the relay never reaches a project whose maintainer merges, whatever HANDOVER says
        for handover in ("after merge", "after PR", "none"):
            with self.subTest(handover=handover):
                self.set_key("HANDOVER", handover)
                text = {kind: self.render(kind, number) for kind, number in (("issue", "7"), ("maintainer", "42"))}
                self.assertEqual(text["issue"], self.reference("issue", "7", MAINTAINER_MERGES))
                self.assertEqual(text["maintainer"], self.reference("maintainer", "42", MAINTAINER_MERGES))
                self.assertEqual(text["maintainer"], maintainer)  # the PR session's brief does not use HANDOVER
                for needle in ("Hand the PR over", "## Next issue", "Handed over", "--from-issue", "--next", "maint-<PR_NO>", "relay chain", "CHAIN="):
                    self.assertNotIn(needle, text["issue"] + text["maintainer"])
                self.assertIn("Start the successor session", text["issue"])
        # the hand-over facts that `/kit pr` passes reach this brief too: they are accepted in every mode
        self.assertIn("**Handed over.**", self.run_script("maintainer", "demo", "42", "--from-issue", "7", "--head", "abc1234", "--base", "main").stdout)

    def test_merge_by_must_name_a_mode(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "owner")
        self.assertIn("MERGE_BY must be session or maintainer", self.run_script("check", "demo", expect=1).stderr)
        self.assertIn("MERGE_BY must be session or maintainer", self.run_script("issue", "demo", "7", expect=1).stderr)
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("complete", self.run_script("check", "demo").stdout)

    def test_merge_only_keys_need_a_value_only_when_a_brief_still_names_them(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_METHOD", "TODO")
        self.assertIn("missing or TODO: MERGE_METHOD", self.run_script("issue", "demo", "7", expect=1).stderr)
        self.assertIn("fill in MERGE_METHOD", self.run_script("check", "demo").stdout)
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("**Issue #7**", self.render("issue", "7"))
        self.assertIn("complete", self.run_script("check", "demo").stdout)
        self.set_key("LOCK_MAX", "TODO")  # the acceptance lock of the maintainer brief still names it
        self.assertIn("missing or TODO: LOCK_MAX", self.run_script("issue", "demo", "7", expect=1).stderr)
        self.assertIn("fill in LOCK_MAX", self.run_script("check", "demo").stdout)

    def test_conditional_blocks(self):
        values = {"MERGE_BY": "maintainer", "OTHER": "x"}
        resolve = fb.resolve_conditionals
        block = "a\n<!-- if MERGE_BY=maintainer -->\nm\n<!-- else -->\ns\n<!-- endif -->\nz\n"
        self.assertEqual(resolve(block, values), "a\nm\nz\n")
        self.assertEqual(resolve(block, {**values, "MERGE_BY": "session"}), "a\ns\nz\n")
        only = "a\n<!-- if MERGE_BY=maintainer -->\nm\n<!-- endif -->\nz\n"
        self.assertEqual(resolve(only, values), "a\nm\nz\n")
        self.assertEqual(resolve(only, {**values, "MERGE_BY": "session"}), "a\nz\n")
        self.assertEqual(resolve("<!-- if OTHER=x -->\n1\n<!-- endif -->\n<!-- if OTHER=y -->\n2\n<!-- else -->\n3\n<!-- endif -->", values), "1\n3\n")
        self.assertEqual(resolve("no markers\n", values), "no markers\n")
        for broken in ("<!-- if MERGE_BY=maintainer -->\nm\n", "m\n<!-- endif -->\n", "<!-- else -->\n"):
            with self.assertRaises(SystemExit, msg=broken):
                resolve(broken, values)
        with self.assertRaises(SystemExit):
            resolve("<!-- if NOPE=1 -->\nm\n<!-- endif -->\n", values)

    def test_conditional_blocks_nest(self):
        resolve = fb.resolve_conditionals
        nested = ("a\n<!-- if A=1 -->\nb\n<!-- if B=1 -->\nc\n<!-- else -->\nd\n<!-- endif -->\ne\n"
                  "<!-- else -->\nf\n<!-- if B=1 -->\ng\n<!-- endif -->\n<!-- endif -->\nz\n")
        for a, b, kept in (("1", "1", "abcez"), ("1", "0", "abdez"), ("0", "1", "afgz"), ("0", "0", "afz")):
            with self.subTest(A=a, B=b):
                self.assertEqual(resolve(nested, {"A": a, "B": b}), "".join(f"{c}\n" for c in kept))
        self.assertEqual(resolve("<!-- if A=1 -->\nx\n<!-- endif -->", {"A": "1"}), "x\n")  # the last marker needs no newline
        for broken in ("<!-- if A=1 -->\n<!-- if B=1 -->\nx\n<!-- endif -->\n",  # an inner block closed, the outer not
                       "<!-- if A=1 -->\nx\n<!-- else -->\ny\n<!-- else -->\nz\n<!-- endif -->\n",  # two else in one block
                       "<!-- if A=1 --> x\n<!-- endif -->\n",  # a marker with text on its line
                       "<!-- if A=1 -->\nx\n<!-- endif -->\n<!-- endif -->\n"):
            with self.subTest(broken=broken), self.assertRaises(SystemExit):
                resolve(broken, {"A": "1", "B": "1"})
        with self.assertRaises(SystemExit):  # an unknown key is refused in a dropped branch as well
            resolve("<!-- if A=0 -->\n<!-- if NOPE=1 -->\nx\n<!-- endif -->\n<!-- endif -->\n", {"A": "1"})

    # --- outcomes: the Outcomes section of the project's roadmap, ORDER, MODE and the outcome brief ---

    def write_roadmap(self, text):
        (self.repo / "docs").mkdir(exist_ok=True)
        (self.repo / "docs" / "roadmap.md").write_text(text)

    def outcomes_project(self, roadmap=ROADMAP_WITH_OUTCOMES):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.write_roadmap(roadmap)

    def test_init_writes_the_outcome_label_prefix_with_its_default(self):
        self.run_script("init", str(self.repo))
        values = fb.read_config(self.config)
        self.assertEqual(values["OUTCOME_LABEL_PREFIX"], "outcome:")
        self.assertIn("# prefix of the label that puts an issue into an outcome", self.config.read_text())
        self.assertNotIn("OUTCOME_LABEL_PREFIX", self.run_script("init", str(self.repo), "--force").stdout)  # not a TODO
        self.complete_config()
        self.set_key("OUTCOME_LABEL_PREFIX")  # a project file that predates the key gets the default
        self.assertIn("complete", self.run_script("check", "demo").stdout)

    def test_order_and_mode_are_derived_for_every_command(self):
        values = {"MERGE_BY": "session", "REPO_PATH": str(self.repo), "MAIN_BRANCH": "main"}
        self.assertEqual(fb.derive_order(values), "tier")  # no roadmap at all
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)
        self.assertEqual(fb.derive_order(values), "tier")
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        self.assertEqual(fb.derive_order(values), "outcomes")
        self.assertEqual(fb.derive_order({**values, "MERGE_BY": "maintainer"}), "maintainer")  # the section is ignored
        self.assertEqual(fb.derive_order({**values, "REPO_PATH": fb.TODO}), "tier")  # a checkout that is not known yet
        # check renders every usable brief for a project whose maintainer merges: no block may meet a key that is not set
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("complete", self.run_script("check", "demo").stdout)
        keys = set()
        for brief in fb.BRIEFS.values():
            keys |= set(re.findall(r"^<!-- if (\w+)=", brief.read_text(), re.M))
        self.assertEqual(keys, {"MERGE_BY", "ORDER", "MODE", "CHAIN", "NEXT_ISSUE", "HANDOFF", "PREFER"})

    def test_issue_mode_takes_the_three_modes_and_refuses_others(self):
        self.outcomes_project()
        for mode in ("implement", "reconcile", "check"):
            self.assertIn("**Issue #7**", self.run_script("issue", "demo", "7", "--mode", mode).stdout)
        proc = self.run_script("issue", "demo", "7", "--mode", "build", expect=2)
        self.assertIn("invalid choice: 'build'", proc.stderr)
        self.assertEqual(self.run_script("issue", "demo", "7", "--mode", "implement").stdout, self.render("issue", "7"))

    def test_the_mode_blocks_appear_only_with_their_mode(self):
        self.outcomes_project()
        marks = {"reconcile": "**Mode: reconcile.**", "check": "**Mode: integrated check.**"}
        for mode in ("implement", "reconcile", "check"):
            with self.subTest(mode=mode):
                text = self.run_script("issue", "demo", "7", "--mode", mode).stdout
                for other, mark in marks.items():
                    self.assertEqual(mark in text, other == mode)
                self.assertNotIn("<!--", text)
                self.assertNotIn("{{", text)
                self.assertEqual(text, self.reference("issue", "7", {**SESSION_PROJECT, "ORDER": "outcomes", "MODE": mode}))
                self.assertTrue(text.startswith("You are the issue session for demo-project"))
        self.assertIn("pattern \"Evidence comment\"", self.run_script("issue", "demo", "7", "--mode", "check").stdout)

    def test_a_mode_other_than_implement_needs_an_outcomes_project(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for roadmap in (None, ROADMAP_WITHOUT_OUTCOMES):
            if roadmap:
                self.write_roadmap(roadmap)
            for mode in ("reconcile", "check"):
                self.assertIn("needs MERGE_BY=session and an Outcomes section", self.run_script("issue", "demo", "7", "--mode", mode, expect=1).stderr)
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("needs MERGE_BY=session and an Outcomes section", self.run_script("issue", "demo", "7", "--mode", "check", expect=1).stderr)
        self.assertIn("**Issue #7**", self.render("issue", "7"))  # implement still works

    def test_a_roadmap_with_an_outcomes_section_gets_the_outcomes_order(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        tier = self.render("issue", "7")
        self.assertIn("`counts.untiered`", tier)
        self.assertNotIn("whether every outcome has passed", tier)
        self.assertNotIn("Evidence for outcome", tier)
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)  # a roadmap without the section is the old order, character for character
        self.assertEqual(self.render("issue", "7"), tier)
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        text = self.run_script("issue", "demo", "7", "--handover", "after PR").stdout  # the parallel chain picks with the picker data
        self.assertIn("The order is the outcomes' order, not the tier", text)
        self.assertIn("projects[0].outcomes.next", text)
        self.assertIn("kit-status.py demo-project --json", text)
        self.assertIn('fill-brief.py issue demo-project <N> --mode <mode> --milestone "none" --handover "after PR" --out <scratch file>', text)
        self.assertIn("Use the brief filled in above to start a new session", text)
        self.assertNotIn("The order is the tier, not the issue number", text)
        self.assertNotIn("and the other values unchanged and use it to start", text)
        self.assertIn("`none` does not filter this pick. If", text)  # MILESTONE=none no longer means "no successor"
        self.assertIn("Evidence for outcome <id>: ", text)
        self.assertIn("`outcome:<id>`", text)
        self.assertEqual(text, self.reference("issue", "7", {**OWN_CHAIN, "ORDER": "outcomes"}, HANDOVER="after PR"))
        relay = self.render("issue", "7")
        self.assertIn('fill-brief.py issue demo-project <next.number> --mode <next.mode> --milestone "none" --handover "after merge" --out <scratch file>', relay)
        self.assertIn("whether every outcome has passed", relay)
        self.assertIn("`counts.unassigned`", relay)
        self.assertNotIn("`counts.untiered`", relay)
        self.assertIn("Evidence for outcome <id>: ", relay)
        self.assertEqual(relay, self.reference("issue", "7", {**SESSION_PROJECT, "ORDER": "outcomes"}))
        self.set_key("OUTCOME_LABEL_PREFIX", "area/")
        self.assertIn("`area/<id>`", self.render("issue", "7"))

    def test_a_project_whose_maintainer_merges_ignores_the_outcomes_section(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "maintainer")
        before = {kind: self.render(kind, number) for kind, number in (("issue", "7"), ("maintainer", "42"))}
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            self.assertEqual(self.render(kind, number), before[kind])
        self.assertIn("the order is the issue number", before["issue"])
        self.assertNotIn("Evidence for outcome", before["issue"])

    def test_a_roadmap_that_is_not_utf8_behaves_as_without_a_section_for_every_command(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        commands = (("check", "demo"), ("issue", "demo", "7"), ("maintainer", "demo", "42"), ("triage", "demo"))
        before = {command: self.run_script(*command).stdout for command in commands}
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "roadmap.md").write_bytes("# Roadmap \u2013 caf\xe9\n\n## Milestones\n".encode("latin-1", "replace"))
        for command in commands:
            self.assertEqual(self.run_script(*command).stdout, before[command], command)  # no traceback, the brief of a tier project
        proc = self.run_script("outcome", "demo", "checkout", expect=1)
        self.assertIn("has no Outcomes section", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        raw = "caf\xe9 notes\n\n".encode("latin-1") + ROADMAP_WITH_OUTCOMES.encode()  # a section next to a stray byte still counts
        (self.repo / "docs" / "roadmap.md").write_bytes(raw)
        self.assertIn("whether every outcome has passed", self.run_script("issue", "demo", "7").stdout)
        self.assertIn("**outcome `checkout`**", self.render_outcome())

    def test_the_briefs_find_the_project_by_its_file_name_whatever_its_project_name(self):
        self.outcomes_project()
        self.set_key("PROJECT_NAME", "Demo Shop")  # PROJECT_NAME is a label; the file, and so what the scripts match, is demo-project.env
        issue, outcome = self.render("issue", "7"), self.render_outcome()
        maintainer = self.render("maintainer", "42")
        kit = fb.read_config(self.config)["KIT_PATH"]
        for text in (issue, maintainer):
            self.assertIn(f"python3 {kit}/playbook/session-briefs/kit-status.py demo-project --next", text)
            self.assertIn("fill-brief.py issue demo-project <next.number> --mode <next.mode>", text)
        self.assertIn(f"python3 {kit}/playbook/session-briefs/fill-brief.py maintainer demo-project <PR_NO> --from-issue N", issue)
        self.assertIn("`title` `Demo Shop #N: review PR <PR_NO>`", issue)  # the name stays the label of the sessions
        self.assertIn("`title` `Demo Shop #<next.number>`", maintainer)
        self.assertIn(f"python3 {kit}/playbook/session-briefs/kit-status.py demo-project --json", outcome)
        self.assertIn("fill-brief.py issue demo-project <N> --mode <mode>", outcome)
        for text in (issue, maintainer, outcome):
            self.assertNotIn("Demo Shop --", text)
            self.assertNotIn("PROJECT_FILE", text)
        self.assertIn("fill-brief.py triage demo-project --out", outcome)
        self.assertTrue(outcome.startswith("## 1. Identity and task\n\nYou are the outcome session for Demo Shop ("))  # the name stays the label
        self.assertNotIn("PROJECT_FILE", self.config.read_text())  # derived from the file name, not a key of the project file

    def render_outcome(self, outcome_id="checkout", *args):
        return self.run_script("outcome", "demo", outcome_id, *args).stdout

    def test_outcome_brief_is_filled(self):
        self.outcomes_project()
        text = self.render_outcome()
        self.assertTrue(text.startswith("## 1. Identity and task\n\nYou are the outcome session for demo-project (acme/demo-project"))
        self.assertNotIn("{{", text)
        self.assertNotIn("<!--", text)
        self.assertNotIn("| Placeholder |", text)
        for key in fb.table_keys(BRIEFS / "outcome-session.md"):
            self.assertNotIn(f"<{key}>", text)
            self.assertNotIn(f"{{{{{key}}}}}", text)
        self.assertIn("**outcome `checkout`** (label `outcome:checkout`)", text)
        self.assertIn("Evidence for outcome checkout: <passed | failed | partially evidenced | blocked>", text)
        self.assertIn("kit-status.py demo-project --json", text)
        self.assertIn("issue #34", text)
        self.assertIn("neither a `triage.lock` nor a `consolidate.lock` is active", text)  # both runs change the inbox's issues
        self.assertIn("<PR_NO>", text)  # run-time placeholders stay
        values = fb.read_config(self.config)
        body = (BRIEFS / "outcome-session.md").read_text().split("\n---\n", 1)[1]
        for key in fb.table_keys(BRIEFS / "outcome-session.md"):
            value = {"OUTCOME": "checkout", "OUTCOME_LABEL": "outcome:checkout", "PROJECT_FILE": "demo-project"}.get(key) or values[key]
            body = body.replace(f"<{key}>", value).replace(f"{{{{{key}}}}}", value)
        self.assertEqual(text, body.lstrip("\n"))
        self.assertIn("**outcome `wishlist`** (label `outcome:wishlist`)", self.render_outcome("wishlist"))
        self.set_key("OUTCOME_LABEL_PREFIX", "area/")
        self.assertIn("(label `area/checkout`)", self.render_outcome())
        out = Path(self.tmp.name) / "outcome-brief.md"
        self.run_script("outcome", "demo", "checkout", "--out", str(out))
        self.assertEqual(out.read_text(), self.render_outcome())

    def test_the_outcome_brief_fills_the_issue_brief_for_one_session_from_claim_to_merge(self):
        self.outcomes_project()
        text = self.render_outcome()
        self.assertIn('fill-brief.py issue demo-project <N> --mode <mode> --handover "after PR" --out <scratch file>', text)
        self.set_key("HANDOVER", "none")  # the project's own chain does not change what the orchestrator reads
        self.assertEqual(self.render_outcome(), text)
        issue = self.run_script("issue", "demo", "7", "--mode", "implement", "--handover", "after PR").stdout
        self.assertIn("11. **Start the successor session.**", issue)  # this render reviews and merges its own PR
        self.assertNotIn("**Hand the PR over.**", issue)
        self.assertIn("**Hand the PR over.**", self.run_script("issue", "demo", "7", "--mode", "implement").stdout)  # `none` still hands the PR over

    def test_outcome_brief_runs_from_any_directory_and_by_checkout_path(self):
        self.outcomes_project()
        text = self.render_outcome()
        for cwd, args in ((self.repo, ("outcome", "checkout")), (self.tmp.name, ("outcome", str(self.repo), "checkout"))):
            proc = subprocess.run([sys.executable, str(SCRIPT), *args], env=self.env, cwd=cwd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, text)

    def test_outcome_brief_is_refused_without_an_outcome_to_work(self):
        self.outcomes_project()
        proc = self.run_script("outcome", "demo", "payments", expect=1)
        self.assertIn("no outcome 'payments'", proc.stderr)
        self.assertIn("outcomes: checkout, wishlist", proc.stderr)
        self.assertEqual(proc.stdout, "")
        for roadmap in (ROADMAP_WITHOUT_OUTCOMES, "# Roadmap\n\n## Outcomes\n\nOnly prose, no outcome heading.\n", None):
            if roadmap:
                self.write_roadmap(roadmap)
            else:
                (self.repo / "docs" / "roadmap.md").unlink()
            proc = self.run_script("outcome", "demo", "checkout", expect=1)
            self.assertIn("has no Outcomes section in docs/roadmap.md", proc.stderr)
            self.assertIn("at least one '### <id>: <sentence>' heading", proc.stderr)
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        self.set_key("MERGE_BY", "maintainer")
        proc = self.run_script("outcome", "demo", "checkout", expect=1)
        self.assertIn("outcome needs MERGE_BY=session", proc.stderr)
        self.assertNotIn("Outcomes section", proc.stderr)
        self.assertIn("complete", self.run_script("check", "demo").stdout)  # check leaves the unusable brief out
        self.assertFalse(fb.usable("outcome", {"MERGE_BY": "maintainer"}))
        self.assertTrue(fb.usable("outcome", {"MERGE_BY": "session"}))
        self.set_key("MERGE_BY", "session")
        self.set_key("INBOX_ISSUE", "TODO")  # the brief names the inbox for its triage rule, as the issue brief does
        self.assertIn("missing or TODO: INBOX_ISSUE", self.run_script("outcome", "demo", "checkout", expect=1).stderr)

    def evidence_block(self, brief):
        match = re.search(r"```text\n(Evidence for outcome .*?)```", (BRIEFS / brief).read_text(), re.S)
        self.assertIsNotNone(match, brief)
        return match.group(1).splitlines()

    def test_the_evidence_comment_reads_the_same_in_both_briefs(self):
        issue, outcome = self.evidence_block("issue-session.md"), self.evidence_block("outcome-session.md")
        self.assertEqual(issue[1:], outcome[1:])
        self.assertEqual(self.evidence_block("maintainer-session.md"), issue)  # the relay's maintainer session posts it after the merge
        self.assertEqual([line.split(":")[0] for line in outcome[1:]],
                         ["- Issue/PR", "- Candidate SHA", "- Evidence", "- Observed", "- Blocker", "- Next action"])
        self.assertTrue(issue[0].startswith("Evidence for outcome <id>: "))
        self.assertTrue(outcome[0].startswith("Evidence for outcome <OUTCOME>: "))

    # --- the chain: HANDOVER, CHAIN, NEXT_ISSUE, the hand-over (HANDOFF) and the preferred outcome (PREFER) ---

    def test_handover_takes_three_values_and_refuses_others(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for value in ("after merge", "after PR", "none"):
            self.set_key("HANDOVER", value)
            self.assertIn("complete", self.run_script("check", "demo").stdout)
            self.assertIn("**Issue #7**", self.render("issue", "7"))
        self.set_key("HANDOVER", "after review")
        for command in (("check", "demo"), ("issue", "demo", "7"), ("maintainer", "demo", "42"), ("triage", "demo")):
            proc = self.run_script(*command, expect=1)
            self.assertEqual(proc.stderr.strip(), f"{self.config}: HANDOVER must be 'after merge', 'after PR' or 'none', is 'after review'")
        self.set_key("HANDOVER", "after merge")
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            self.assertIn("invalid choice: 'later'", self.run_script(kind, "demo", number, "--handover", "later", expect=2).stderr)
        self.assertIn("# 'after merge' (relay, one issue at a time", self.config.read_text())  # init explains the three values
        self.assertIn("or 'none' (no successor)\n", self.config.read_text())

    def test_the_chain_keys_are_derived_from_merge_by_and_handover(self):
        derive = fb.derive_chain
        self.assertEqual(derive({"MERGE_BY": "session", "HANDOVER": "after merge"}), {"CHAIN": "relay", "NEXT_ISSUE": "yes"})
        self.assertEqual(derive({"MERGE_BY": "session", "HANDOVER": "none"}), {"CHAIN": "relay", "NEXT_ISSUE": "no"})
        self.assertEqual(derive({"MERGE_BY": "session", "HANDOVER": "after PR"}), {"CHAIN": "own", "NEXT_ISSUE": "no"})
        for handover in ("after merge", "after PR", "none"):
            self.assertEqual(derive({"MERGE_BY": "maintainer", "HANDOVER": handover}), {"CHAIN": "own", "NEXT_ISSUE": "no"})
        # every command sets them, with HANDOFF and PREFER: check renders the bodies of a project whose maintainer merges
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("complete", self.run_script("check", "demo").stdout)

    def test_the_relay_issue_session_hands_its_pr_over_and_never_merges(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("issue", "demo", "7", "--milestone", "M1").stdout
        self.assertEqual(text, self.reference("issue", "7", SESSION_PROJECT, MILESTONE="M1"))
        kit = fb.read_config(self.config)["KIT_PATH"]
        for needle in ("from claiming to the hand-over of its PR", "11. **Hand the PR over.**",
                       "`gh pr view <PR_NO> -R acme/demo-project --json state,isDraft,headRefOid,headRefName,baseRefName,body,labels`",
                       "`gh pr ready <PR_NO> -R acme/demo-project`", "`glab mr update <PR_NO> -R acme/demo-project --ready`",
                       f'`python3 {kit}/playbook/session-briefs/fill-brief.py maintainer demo-project <PR_NO> --from-issue N --head <sha> --base <target-branch> --milestone "M1" --handover "after merge" --out <scratch file>`',
                       "`name` `maint-<PR_NO>`", "`title` `demo-project #N: review PR <PR_NO>`", "`use_worktree: false` and `cwd` the main checkout",
                       "the chain pauses at this PR", "`/kit pr <PR_NO>` continues the chain", "you post no \"Merged\" or \"Not merged\" comment and start no issue session",
                       "In the relay chain the issue session does not run steps 12 to 17", "## Exit\n\nYou never wait for the owner.",
                       "a worktree `<repo>-issue-N` that you created yourself in step 1 was only your claim",
                       "## Next issue", f'`python3 {kit}/playbook/session-briefs/kit-status.py demo-project --next --exclude-issue N --milestone "M1"`',
                       f'`python3 {kit}/playbook/session-briefs/fill-brief.py issue demo-project <next.number> --mode <next.mode> --milestone "M1" --handover "after merge" --out <scratch file>`',
                       "`name` `issue-<next.number>`", "`title` `demo-project #<next.number>`",
                       "Review or merge your own PR (that is the maintainer session's)"):
            self.assertIn(needle, text)
        for needle in ("Start the successor session", "you merge only it, according to step 17", "--json --picker",
                       "Postpone the handover until after the merge", "Review your own PR alone", "--outcome", "prefer", "Handed over"):
            self.assertNotIn(needle, text)
        for step in ("18. **Clean up.**", "19. **Report and end.**"):  # the numbers stay: 1 to 11, then 18 and 19
            self.assertIn(step, text)
        order = [text.index(mark) for mark in ("11. **Hand the PR over.**", "### Review and merge", "18. **Clean up.**", "## Next issue", "## Patterns")]
        self.assertEqual(order, sorted(order))

    def test_the_parallel_chain_keeps_its_issue_brief(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for roadmap in (None, ROADMAP_WITH_OUTCOMES):
            if roadmap:
                self.write_roadmap(roadmap)
            order = "outcomes" if roadmap else "tier"
            modes = ("implement", "reconcile", "check") if roadmap else ("implement",)
            for mode in modes:
                with self.subTest(order=order, mode=mode):
                    text = self.run_script("issue", "demo", "7", "--handover", "after PR", "--mode", mode).stdout
                    self.assertEqual(text, self.reference("issue", "7", {**OWN_CHAIN, "ORDER": order, "MODE": mode}, HANDOVER="after PR"))
                    self.assertIn("11. **Start the successor session.**", text)
                    self.assertIn("With `after PR` = `none` there is no successor session at all", text)  # HANDOVER=none, not MILESTONE
                    self.assertIn("you merge only it, according to step 17", text)
                    for needle in ("Hand the PR over", "## Next issue", "relay chain", "--from-issue", "--next"):
                        self.assertNotIn(needle, text)
        self.set_key("HANDOVER", "after PR")  # the project file selects it as well
        self.assertIn("11. **Start the successor session.**", self.render("issue", "7"))

    def test_handover_none_hands_the_pr_over_but_starts_no_successor(self):
        self.outcomes_project()
        issue = self.run_script("issue", "demo", "7", "--handover", "none").stdout
        self.assertEqual(issue, self.reference("issue", "7", {**NO_SUCCESSOR, "ORDER": "outcomes"}, HANDOVER="none"))
        self.assertIn("11. **Hand the PR over.**", issue)
        self.assertIn('--handover "none" --out <scratch file>', issue)  # the maintainer session learns it too
        self.assertIn("the chain ends with this issue (`HANDOVER` is `none`)", issue)
        for needle in ("## Next issue", "--next", "the one issue session of \"Next issue\""):
            self.assertNotIn(needle, issue)
        maintainer = self.run_script("maintainer", "demo", "42", "--handover", "none").stdout
        self.assertIn("you start no successor", maintainer)
        self.assertNotIn("## Next issue", maintainer)
        self.assertIn("**Evidence.**", maintainer)  # still the relay: the maintainer session posts the evidence

    def test_the_maintainer_session_starts_the_next_issue_only_with_after_merge(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        before = self.render("maintainer", "42")
        for handover, chain in (("after merge", SESSION_PROJECT), ("after PR", OWN_CHAIN), ("none", NO_SUCCESSOR)):
            with self.subTest(handover=handover):
                text = self.run_script("maintainer", "demo", "42", "--handover", handover, "--milestone", "M1").stdout
                self.assertEqual(text, self.reference("maintainer", "42", chain, HANDOVER=handover, MILESTONE="M1"))
                self.assertEqual("## Next issue" in text, handover == "after merge")
                self.assertEqual("you start no successor" in text, handover != "after merge")
                self.assertEqual("10. **Next issue, report and end.**" in text, handover == "after merge")
                self.assertNotIn("Handed over", text)  # no hand-over without --from-issue
        self.assertEqual(before, self.run_script("maintainer", "demo", "42", "--handover", "after merge").stdout)
        self.set_key("HANDOVER", "after PR")  # the project file decides as well
        self.assertIn("you start no successor", self.render("maintainer", "42"))
        self.assertNotIn("## Next issue", self.render("maintainer", "42"))
        self.set_key("HANDOVER", "after merge")
        text = self.render("maintainer", "42")
        kit = fb.read_config(self.config)["KIT_PATH"]
        for needle in (f'`python3 {kit}/playbook/session-briefs/kit-status.py demo-project --next --exclude-issue N --milestone "none"`',
                       "then you continue the chain with the session for the next issue", "a parked PR you do not touch, and the picker does not count it as a chain at work",
                       "run the section \"Next issue\" and report (step 10): the chain goes on past this PR",
                       "start any session other than the one issue session of \"Next issue\""):
            self.assertIn(needle, text)

    def test_the_hand_over_gives_the_maintainer_session_the_pr(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        plain = self.render("maintainer", "42")
        for handover in ("after merge", "none"):
            with self.subTest(handover=handover):
                text = self.run_script("maintainer", "demo", "42", "--from-issue", "7", "--head", "AbC1234", "--base", "main",
                                       "--handover", handover).stdout
                chain = SESSION_PROJECT if handover == "after merge" else NO_SUCCESSOR
                self.assertEqual(text, self.reference("maintainer", "42", {**chain, "HANDOFF": "yes"}, HANDOVER=handover,
                                                      HANDOFF_ISSUE="7", HANDOFF_SHA="AbC1234", HANDOFF_BASE="main"))
                for needle in ("**Handed over.** The issue session of issue #7 opened this PR and has ended", "came to you at head `AbC1234`",
                               "The two-hour rule there (\"a session is probably still working on it\") does not apply",
                               "targets `main`, and that its head is `AbC1234` itself, not a later commit", "is not a draft",
                               "`Closes #7` or `Refs #7`", "The issue worktree `<repo>-issue-7` holds the branch"):
                    self.assertIn(needle, text)
        self.assertNotIn("Handed over", plain)
        self.assertNotIn("HANDOFF", plain)
        sha40 = "0123456789abcdef0123456789abcdef01234567"
        self.assertIn(f"`{sha40}`", self.run_script("maintainer", "demo", "42", "--from-issue", "07", "--head", sha40, "--base", "main").stdout)
        together = "--from-issue, --head and --base go together: give all three or none"
        for args, error in ((("--from-issue", "7"), together), (("--head", "abc1234"), together), (("--base", "main"), together),
                            (("--from-issue", "7", "--head", "abc1234"), together),
                            (("--from-issue", "7", "--base", "main"), together), (("--head", "abc1234", "--base", "main"), together),
                            (("--from-issue", "0", "--head", "abc1234", "--base", "main"), "--from-issue must be a positive issue number, is '0'"),
                            (("--from-issue", "#7", "--head", "abc1234", "--base", "main"), "--from-issue must be a positive issue number, is '#7'"),
                            (("--from-issue", "-3", "--head", "abc1234", "--base", "main"), "--from-issue must be a positive issue number, is '-3'"),
                            (("--from-issue", "7", "--head", "abc123", "--base", "main"), "--head must be a commit SHA of 7 to 40 hex characters, is 'abc123'"),
                            (("--from-issue", "7", "--head", sha40 + "8", "--base", "main"), f"--head must be a commit SHA of 7 to 40 hex characters, is '{sha40}8'"),
                            (("--from-issue", "7", "--head", "abcdefg", "--base", "main"), "--head must be a commit SHA of 7 to 40 hex characters, is 'abcdefg'"),
                            (("--from-issue", "7", "--head", "abc1234", "--base", ""), "--base must be a branch name, is ''"),
                            (("--from-issue", "7", "--head", "abc1234", "--base=-main"), "--base must be a branch name, is '-main'"),
                            (("--from-issue", "7", "--head", "abc1234", "--base", "my branch"), "--base must be a branch name, is 'my branch'"),
                            (("--from-issue", "7", "--head", "abc1234", "--base", "a`b"), "--base must be a branch name, is 'a`b'")):
            with self.subTest(args=args):
                proc = self.run_script("maintainer", "demo", "42", *args, expect=1)
                self.assertEqual(proc.stderr.strip(), error)
                self.assertEqual(proc.stdout, "")
        for option in ("--from-issue", "--base"):
            self.assertIn(f"unrecognized arguments: {option}", self.run_script("issue", "demo", "7", option, "7", expect=2).stderr)

    def test_the_hand_over_facts_name_the_target_branch(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.run_script("maintainer", "demo", "42", "--from-issue", "7", "--head", "abc1234", "--base", "release/2.0").stdout
        self.assertIn("`release/2.0`", text)
        self.assertNotIn("<HANDOFF_BASE>", text)
        self.assertNotIn("HANDOFF_BASE", self.render("maintainer", "42"))  # without the facts, no trace of them
        self.assertIn("HANDOFF_BASE", fb.OPTION_KEYS)

    def test_the_hand_over_facts_are_accepted_in_every_mode(self):
        """`/kit pr` passes them for every chain once the owner has confirmed that the session that last pushed has ended."""
        self.run_script("init", str(self.repo))
        self.complete_config()
        facts = ("--from-issue", "7", "--head", "abc1234", "--base", "main")
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            for handover in ("after merge", "after PR", "none"):
                with self.subTest(merge_by=merge_by, handover=handover):
                    text = self.run_script("maintainer", "demo", "42", "--handover", handover, *facts).stdout
                    self.assertEqual(text.count("**Handed over.**"), 1)
                    for needle in ("issue #7", "`abc1234`", "`main`"):
                        self.assertIn(needle, text)
                    for needle in ("<HANDOFF_", "<!--", "{{"):
                        self.assertNotIn(needle, text)

    def test_an_unknown_preferred_outcome_warns_and_renders_without_a_preference(self):
        self.outcomes_project()
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            with self.subTest(kind=kind):
                proc = self.run_script(kind, "demo", number, "--outcome", "payments")
                self.assertEqual(proc.stdout, self.render(kind, number))  # PREFER unset: the brief shows no trace of it
                lines = proc.stderr.splitlines()
                self.assertEqual(len(lines), 1, proc.stderr)
                self.assertTrue(lines[0].startswith("warning: no outcome 'payments' in the Outcomes section of "), lines[0])
                self.assertIn("; outcomes: checkout, wishlist", lines[0])
                for handover in ("after PR", "none"):  # the other refusals stay, also for an id the section does not know
                    self.assertEqual(self.run_script(kind, "demo", number, "--outcome", "payments", "--handover", handover, expect=1).stderr.strip(),
                                     f"--outcome needs HANDOVER 'after merge', is '{handover}': only that chain picks a next issue")
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)
        self.assertEqual(self.run_script("issue", "demo", "7", "--outcome", "payments", expect=1).stderr.strip(),
                         "--outcome needs MERGE_BY=session and an Outcomes section in docs/roadmap.md: the outcome ids come from it")

    def test_a_preferred_outcome_is_carried_along_the_chain(self):
        self.outcomes_project()
        issue = self.run_script("issue", "demo", "7", "--outcome", "wishlist").stdout
        maintainer = self.run_script("maintainer", "demo", "42", "--outcome", "wishlist", "--from-issue", "7", "--head", "abc1234", "--base", "main").stdout
        self.assertEqual(issue, self.reference("issue", "7", {**SESSION_PROJECT, "ORDER": "outcomes", "PREFER": "yes"}, PREFERRED_OUTCOME="wishlist"))
        self.assertEqual(maintainer, self.reference("maintainer", "42", {**SESSION_PROJECT, "ORDER": "outcomes", "PREFER": "yes", "HANDOFF": "yes"},
                                                    PREFERRED_OUTCOME="wishlist", HANDOFF_ISSUE="7", HANDOFF_SHA="abc1234", HANDOFF_BASE="main"))
        self.assertIn('--handover "after merge" --outcome wishlist --out <scratch file>`', issue)  # the hand-over to the maintainer session
        for text in (issue, maintainer):
            self.assertIn('--next --exclude-issue N --milestone "none" --outcome wishlist`', text)
            self.assertIn('--mode <next.mode> --milestone "none" --handover "after merge" --outcome wishlist --out <scratch file>`', text)
            self.assertIn("The owner prefers the outcome `wishlist`", text)
            self.assertIn("whether the pick used the preferred outcome `wishlist` (`preferred.used`)", text)
        for kind, number in (("issue", "7"), ("maintainer", "42")):  # without a preference, no trace of one
            text = self.render(kind, number)
            for needle in ("--outcome", "prefer", "PREFER"):
                self.assertNotIn(needle, text)
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            with self.subTest(kind=kind):
                for handover in ("after PR", "none"):
                    self.assertEqual(self.run_script(kind, "demo", number, "--outcome", "wishlist", "--handover", handover, expect=1).stderr.strip(),
                                     f"--outcome needs HANDOVER 'after merge', is '{handover}': only that chain picks a next issue")
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)
        self.assertEqual(self.run_script("issue", "demo", "7", "--outcome", "wishlist", expect=1).stderr.strip(),
                         "--outcome needs MERGE_BY=session and an Outcomes section in docs/roadmap.md: the outcome ids come from it")
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn("--outcome needs MERGE_BY=session", self.run_script("maintainer", "demo", "42", "--outcome", "wishlist", expect=1).stderr)

    def test_next_issue_reads_the_same_in_both_briefs(self):
        def body(kind):
            lines = section((BRIEFS / f"{kind}-session.md").read_text(), "## Next issue").splitlines()
            while lines and (not lines[-1] or lines[-1].startswith("<!--")):
                lines.pop()  # the markers that close the section and open the next one
            return lines
        self.assertEqual(body("issue"), body("maintainer"))
        self.outcomes_project()
        issue = self.run_script("issue", "demo", "7", "--outcome", "checkout").stdout
        maintainer = self.run_script("maintainer", "demo", "42", "--outcome", "checkout").stdout
        self.assertEqual(section(issue, "## Next issue").split("\n## ")[0], section(maintainer, "## Next issue").split("\n## ")[0])

    def test_the_next_issue_step_reads_skipped_only_in_the_outcomes_order(self):
        # kit-status.py --next names the issues it passed over in `skipped` (and lists `violations`) only for a project that works
        # by outcomes; the decision of the tier order has just the counts, among them counts.leftover_branches
        runs = (("issue", "7"), ("maintainer", "42"))
        self.run_script("init", str(self.repo))
        self.complete_config()
        tier = {kind: section(self.render(kind, number), "## Next issue") for kind, number in runs}
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        outcomes = {kind: section(self.render(kind, number), "## Next issue") for kind, number in runs}
        for kind, _ in runs:
            with self.subTest(kind=kind):
                for field in ("`skipped`", "`violations`"):
                    self.assertNotIn(field, tier[kind])
                    self.assertIn(field, outcomes[kind])
                for text in (tier[kind], outcomes[kind]):
                    self.assertIn("when `counts.leftover_branches` is above zero, your report gives that number", text)
                self.assertIn("with the number of open issues without a tier label (`counts.untiered`)", tier[kind])
        self.assertIn("in outcome ordering both appear in `skipped` with their reason (the decision of tier and maintainer ordering has no `skipped`)",
                      flat((ROOT / "REFERENCE.md").read_text()))
        self.assertIn("in the outcomes' order it names them in `skipped`", flat_section(KIT_SKILL, "## `/kit next"))

    def relay_issue_renders(self):
        """The relay issue renders of a project with an Outcomes section: every mode, with and without a successor."""
        self.outcomes_project()
        return {(mode, handover): self.run_script("issue", "demo", "7", "--mode", mode, "--handover", handover).stdout
                for mode in ("implement", "reconcile", "check") for handover in ("after merge", "none")}

    def test_the_relay_issue_render_holds_no_review_or_merge_text(self):
        renders = self.relay_issue_renders()
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)
        renders[("implement", "tier")] = self.render("issue", "7")
        for (mode, handover), text in renders.items():
            with self.subTest(mode=mode, handover=handover):
                for needle in ("-merge.lock", "Merge under the lock", "pr merge", "mr merge", "Merge comment:", "Merged <after k round(s)",
                               "Not merged: <reason", "Fresh review (prompt", "Round <k> of at most 5", "## Exit without merge",
                               "step 11 follows now", "do step 11 if", "12. **", "13. **", "14. **", "16. **", "17. **", "15. **User check.**"):
                    self.assertNotIn(needle, text)
                # no step of 12 to 17 is named outside the sentence that gives them to the maintainer session, except the user
                # check that a reconcile or a check runs itself without a PR (step 15, kept for those modes)
                rest = text.replace("does not run steps 12 to 17", "")
                named = {int(n) for group in re.findall(r"\bsteps? (\d+(?:(?:, | and | to )\d+)*)", rest) for n in re.findall(r"\d+", group)}
                self.assertEqual(named & set(range(12, 18)), set() if mode == "implement" else {15})
                self.assertEqual("15. **User check without a PR.**" in text, mode != "implement")
        # the parallel chain keeps all of steps 12 to 17, and the unfilled file keeps them for the maintainer session
        own = self.run_script("issue", "demo", "7", "--handover", "after PR").stdout
        for needle in ("12. **CI and state.**", "13. **Fresh review.**", "14. **Rework, rounds, freeze.**", "15. **User check.**",
                       "16. **Stack.**", "17. **Merge under the lock.**", "## Exit without merge", "Merge comment:", '"Not merged" (comment on exit):'):
            self.assertIn(needle, own)
            self.assertIn(needle, (BRIEFS / "issue-session.md").read_text())

    def test_the_relay_says_what_is_a_sessions_own_and_leaves_a_trace_for_the_pick(self):
        renders = self.relay_issue_renders()
        maintainer = self.run_script("maintainer", "demo", "42").stdout
        for text in (renders[("implement", "after merge")], maintainer):  # "Next issue" reads the same in both
            self.assertIn("Yours is only what this session created or was given", text)
            self.assertIn("also when it names the issue you could not claim", text)
        for text in renders.values():
            for needle in ("**Not taken.**", "**Leave a trace.**", "you post a comment on it that begins with `Blocked:` and the reason",
                           "If `git worktree add` failed in step 1, you created none", "or leave one open that you did not take"):
                self.assertIn(needle, text)
        self.assertIn("begins with `Blocked:` and names the new issue", renders[("check", "after merge")])  # a failed check with `after`
        self.assertNotIn("names the new issue", renders[("reconcile", "after merge")])
        own = self.run_script("issue", "demo", "7", "--mode", "check", "--handover", "after PR").stdout
        for needle in ("**Leave a trace.**", "**Not taken.**", "names the new issue", "Yours is only"):
            self.assertNotIn(needle, own)  # the parallel chain keeps its brief

    def test_the_maintainer_session_never_runs_the_issue_briefs_step_11(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for handover in ("after merge", "none", "after PR"):
            with self.subTest(handover=handover):
                text = self.run_script("maintainer", "demo", "42", "--handover", handover).stdout
                self.assertIn("You never run step 11 of that brief and never start a session its text names", text)
                self.assertEqual('its step 10 and its section "Next issue"' in text, handover == "after merge")
                self.assertIn("except on a parked PR, which gets nothing", text)  # a parked PR is never touched
        text = self.render("maintainer", "42")
        self.assertIn("touch a parked PR in any way, a comment included", text)
        self.assertNotIn('beyond its "Not merged" comment', text)
        self.set_key("MERGE_BY", "maintainer")
        self.assertNotIn("step 11 of that brief", self.render("maintainer", "42"))

    def test_kit_pr_lifts_the_two_hour_rule_only_with_the_hand_over_facts(self):
        skill = " ".join((ROOT / "playbook" / "skills" / "kit" / "SKILL.md").read_text().split())
        start = skill.index("## `/kit pr <N>")
        section = skill[start:skill.index(" ## ", start)]
        self.assertIn("--from-issue <the issue the PR closes or references> --head <the PR's head SHA>", section)
        self.assertIn("ask the user once whether the session that last pushed to it, usually its issue session, has ended or was aborted", section)
        for gone in ("if there was one, has ended", "never to this command"):
            self.assertNotIn(gone, section)  # the background asserts nothing it has not checked
        issue = " ".join((BRIEFS / "issue-session.md").read_text().split())
        self.assertIn("`/kit pr` asks whoever runs it whether the issue session has ended", issue)
        codex = " ".join((ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md").read_text().split())
        self.assertNotIn("that the previous owner has ended", codex)
        self.assertIn("(`--from-issue`, `--head`, `--base`)", codex)

    def every_issue_and_maintainer_render(self):
        """Yield (settings, text) for every issue and maintainer render the matrix of MERGE_BY, roadmap, HANDOVER, mode
        and options reaches: the briefs a project can be given, with and without hand-over facts and a preferred outcome."""
        self.run_script("init", str(self.repo))
        self.complete_config()
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            for roadmap in (ROADMAP_WITHOUT_OUTCOMES, ROADMAP_WITH_OUTCOMES):
                self.write_roadmap(roadmap)
                outcomes_order = merge_by == "session" and roadmap == ROADMAP_WITH_OUTCOMES
                for handover in HAND_OVERS:
                    runs = [("issue", "7", "--mode", mode) for mode in (("implement", "reconcile", "check") if outcomes_order else ("implement",))]
                    runs += [("maintainer", "42"), ("maintainer", "42", *HAND_OVER_FACTS)]
                    if outcomes_order and handover == "after merge":
                        runs += [("issue", "7", "--outcome", "checkout"),
                                 ("maintainer", "42", "--outcome", "checkout", *HAND_OVER_FACTS)]
                    for kind, number, *args in runs:
                        settings = dict(merge_by=merge_by, outcomes=outcomes_order, handover=handover, kind=kind, args=args)
                        yield settings, self.run_script(kind, "demo", number, "--handover", handover, *args).stdout

    def test_no_marker_or_placeholder_is_left_in_any_render(self):
        keys = {kind: fb.table_keys(BRIEFS / f"{kind}-session.md") for kind in ("issue", "maintainer")}
        for settings, text in self.every_issue_and_maintainer_render():
            with self.subTest(**settings):
                self.assertNotIn("<!--", text)
                self.assertNotIn("{{", text)
                for key in keys[settings["kind"]]:
                    self.assertNotIn(f"<{key}>", text)

    # --- a start that the app refuses ---

    def test_a_refused_start_ends_in_one_closing_question_and_never_in_a_card(self):
        """The Claude desktop app refuses start_session in a session that another session started: every render that
        names a start says what to do then, once, and a render that starts no session says none of it."""
        section_text = {}
        silent = []
        for settings, text in self.every_issue_and_maintainer_render():
            issue = settings["kind"] == "issue"
            own_chain = settings["merge_by"] == "maintainer" or settings["handover"] == "after PR"
            starts = issue or (settings["merge_by"] == "session" and settings["handover"] == "after merge")
            with self.subTest(**settings):
                self.assertEqual("`start_session`" in text, starts)  # which renders start a session at all
                for needle in ("## A refused start", 'initiation: "own_initiative"', "two ways to the same start",
                               "`Start the session for issue #<n>?`", "no `start_session` with"):
                    self.assertEqual(needle in text, starts, needle)
                if not starts:
                    silent.append(settings)
                    self.assertNotIn("closing question", text)
                    continue
                self.assertEqual(text.count("## A refused start"), 1)
                self.assertEqual("Start the maintainer session for PR <PR_NO>?" in text, issue)  # the hand-over of the issue session
                self.assertEqual("the question is for the first of them" in text, issue and own_chain)  # two refusals, one question
                rule = section(text, "## A refused start")
                section_text[settings["kind"]] = flat(rule)
                # every step that starts a session points at the rule, and nothing else in the render names the tool
                for line in text.replace(rule, "").splitlines():
                    if "`start_session`" in line:
                        self.assertIn('the section "A refused start" with this', line)
                # the steps that report, end and forbid name it too
                self.assertIn('its last line is the closing question' if issue else "the closing question is the last line of the report", text)
                self.assertIn('Propose a session as a card' if issue else 'or propose it as a card (section "A refused start")', text)
                if issue:
                    self.assertIn("the owner's yes to the closing question of a refused start", text)  # step 19 answers it
        self.assertEqual({(s["kind"], s["merge_by"], s["handover"]) for s in silent},
                         {("maintainer", "maintainer", h) for h in HAND_OVERS} | {("maintainer", "session", "after PR"), ("maintainer", "session", "none")})
        for kind, rule in section_text.items():
            with self.subTest(kind=kind):
                for needle in ("You do not call `start_session` again and propose no session: no `start_session` with `initiation: \"own_initiative\"` and no other card",
                               "A session started from a card cannot be detached", "wakes it with its whole context",
                               "You delete the scratch brief and finish your remaining steps and your report as usual. That is not waiting for the owner: the turn ends with the report.",
                               "The report says that the app refused the start (it starts sessions only on the owner's own turn), names the",
                               "the closing question and that command are two ways to the same start and the owner uses only one of them",
                               "The report ends with one closing question, alone on its last line and the only question in the report, which the app renders as a button",
                               "If the owner answers yes in this chat (the button sends that answer, and that turn is the owner's, so the app allows the start), you first check that nothing took the",
                               "no worktree `<repo>-issue-<n>` and no branch `issue-<n>` exists", "same command, same options",
                               'start the session with `start_session` as', '(`initiation: "user_asked"`)',
                               "detach it with `detach_session` and its `sessionId`, delete the scratch brief and answer in one or two lines with the session link",
                               "you say in one line what took the", "start nothing.",
                               "On a no, or no answer, you do nothing further. A failure of the start that is not this refusal is handled as"):
                    self.assertIn(needle, rule)
        # the issue session also hands a PR over and checks it before it starts the maintainer session
        for needle in ("for a hand-over `Start the maintainer session for PR <PR_NO>?`", "its head is unchanged since the hand-over",
                       "no review worktree `<repo>-review-<PR_NO>` exists, which is how step 1 of the maintainer session sees another session on it"):
            self.assertIn(needle, section_text["issue"])
        self.assertNotIn("Start the maintainer session", section_text["maintainer"])  # the maintainer session starts only issue sessions

    def test_each_step_that_starts_a_session_names_its_successor_and_the_command_that_resumes_the_chain(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        relay = self.run_script("issue", "demo", "7").stdout
        parallel = self.run_script("issue", "demo", "7", "--handover", "after PR").stdout
        maintainer = self.run_script("maintainer", "demo", "42").stdout
        pointer = 'you follow the section "A refused start" with this %s as the successor (command `%s`)'
        for text, expected in ((relay, [("maintainer session", "/kit pr <PR_NO>"), ("issue session", "/kit next")]),
                               (parallel, [("issue session", "/kit issue N"), ("maintainer session", "/kit pr M")]),
                               (maintainer, [("issue session", "/kit next")])):
            for successor, command in expected:
                self.assertIn(pointer % (successor, command), text)
        self.assertEqual(parallel.count(pointer % ("issue session", "/kit issue N")), 1)
        self.assertNotIn("/kit issue N`)", relay + maintainer)
        # the hand-over facts of `/kit pr` stay for every way that the maintainer session is started
        self.assertIn("In all these cases the report also says that this session has ended, with the issue number, the head SHA and the target branch you read back",
                      flat(relay))
        self.assertIn("If the start fails in any other way, the report says that the PR is open and ready for review, that you gave it up and no session works on it, and that `/kit pr <PR_NO>` continues the chain", flat(relay))
        self.assertIn("If the start fails in any other way, the report names the issue and `/kit next`, which resumes the chain.", flat(relay))
        self.assertNotIn("If the start fails,", relay + parallel + maintainer)

    def test_the_briefs_that_start_no_session_know_nothing_of_a_refused_start(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        for text in (self.run_script("triage", "demo").stdout, self.run_script("consolidate", "demo").stdout):
            self.assertNotIn("`start_session`", text)
            self.assertNotIn("own_initiative", text)
            self.assertNotIn("closing question", text)

    def test_the_outcome_session_that_starts_its_own_continuation_asks_one_closing_question_when_the_start_is_refused(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        text = flat(self.run_script("outcome", "demo", "checkout").stdout)
        for needle in ("If the app refuses that start", 'no `start_session` with `initiation: "own_initiative"` and no other card',
                       "cannot be detached and keeps waking this one", "that is not waiting for the owner, the turn ends with the report",
                       "the closing question and that command are two ways to the same start and the owner uses only one of them",
                       "ends with one closing question, alone on its last line and the only question in the report: `Start the session for outcome <id>?`",
                       "as `/kit outcome` does in its step 2 that nothing took the outcome meanwhile",
                       '(`initiation: "user_asked"`), detach it with `detach_session` and its `sessionId`, delete the scratch brief and answer in one or two lines with the session link',
                       "if the check fails, you say in one line what took the outcome and start nothing", "On a no, or no answer, you do nothing further.",
                       "propose a session as a card instead of the one closing question of section 9"):
            self.assertIn(needle, text)

    def test_the_docs_state_the_one_click_of_the_desktop_app_and_what_codex_does_instead(self):
        workflow = flat(WORKFLOW.read_text())
        for needle in ("the app refuses `start_session` there", "takes one click of the owner in the Claude desktop app; in Codex `create_thread` is not refused, and the chain goes on by itself",
                       "ends its report with a closing question alone on the last line", "two ways to the same start, of which the owner uses one",
                       'A session never proposes the session as a card (`start_session` with `initiation: "own_initiative"`): a session started from a card cannot be detached',
                       "a start that the Claude desktop app refuses is handled as the last paragraph of this section says"):
            self.assertIn(needle, workflow)
        skill = flat(KIT_SKILL.read_text())
        self.assertIn("that goes on by itself in Codex and with one click of the owner per hand-over in the Claude desktop app", skill)
        self.assertNotIn("a chain that goes on by itself", skill)
        self.assertIn("so each hand-over takes one click of the owner", skill)
        self.assertIn("Sessions propose no card for it.", skill)
        codex = flat(CODEX_SKILL.read_text())
        self.assertIn('The briefs\' section "A refused start" is the Claude desktop app\'s: `create_thread` is not refused', codex)
        for path in ("README.md", "REFERENCE.md", "onboarding.md"):
            with self.subTest(path=path):
                self.assertRegex(flat((ROOT / path).read_text()), r"one click|click of")
        template = flat((ROOT / "kit" / "common" / "AGENTS.md").read_text())
        for needle in ("In Codex a session starts its successor itself", "refuses the start in a session that another session started",
                       "proposes no session as a card", "`Start the session for issue #<n>?`", "`Start the maintainer session for {{HOST_PR_ABBR}} <PR_NO>?`"):
            self.assertIn(needle, template)
        # the closing questions read the same in the briefs and in the contract that projects receive
        issue = flat((BRIEFS / "issue-session.md").read_text())
        for question in ("`Start the session for issue #<n>?`", "`Start the maintainer session for {{HOST_PR_ABBR}} <PR_NO>?`"):
            self.assertIn(question, issue)
            self.assertIn(question, template)

    # --- rules that several briefs, the skills and the docs state together ---

    def renders_by_handover(self, kind, number, *args):
        """{HANDOVER: render} for the three values, with the options in `args`."""
        return {handover: self.run_script(kind, "demo", number, "--handover", handover, *args).stdout for handover in HAND_OVERS}

    def test_an_issue_worktree_is_removed_only_when_it_holds_the_prs_branch(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        names_branch = "`git -C <dir> branch --show-current` names `<branch>`, the PR's head branch"
        foreign = "If it names another branch or none, the worktree is another session's claim: you leave it untouched and name it in the report"
        relay = self.render("maintainer", "42")
        after_merge = line_starting(relay, "8. **After the merge.**")
        self.assertIn("the latter only when " + names_branch, after_merge)
        self.assertIn(foreign, after_merge)
        # the relay's last step removes the issue worktree of a PR that was merged or closed without step 8, by the same rule
        self.assertIn("only when " + names_branch, line_starting(relay, "10. **Next issue, report and end.**"))
        parallel = self.run_script("maintainer", "demo", "42", "--handover", "after PR").stdout
        self.assertIn("the latter only when " + names_branch, line_starting(parallel, "8. **After the merge.**"))
        # the issue session's own clean-up of worktrees left by earlier PRs follows the same rule, in every chain and mode
        removal = "but only when `git -C <dir> branch --show-current` names that PR's head branch"
        self.assertIn(removal, self.render("issue", "7"))
        self.assertIn(removal, self.run_script("issue", "demo", "7", "--handover", "after PR").stdout)
        self.set_key("MERGE_BY", "maintainer")
        self.assertIn(removal, self.render("issue", "7"))

    def test_an_existing_review_worktree_is_taken_over_only_under_the_rule_of_step_1(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for handover, text in self.renders_by_handover("maintainer", "42").items():
            with self.subTest(handover=handover):
                for needle in ('most recent marker comment ("Merged" or "Not merged") is "Not merged"',
                               "`git -C ../<repo>-review-42 status --porcelain` prints nothing",
                               "the report names the worktree and which of these does not hold"):
                    self.assertIn(needle, text)
                self.assertNotIn("if it is already there, you bring it up to date", text)
                if handover == "after merge":  # the relay's last step names the ends of step 1 that keep a review worktree
                    self.assertIn("or keeps its review worktree (step 1)", line_starting(text, "10. **Next issue, report and end.**"))
        self.set_key("MERGE_BY", "maintainer")  # no marker comment in this mode: the rule is stated for it apart
        self.assertIn("you take the worktree over when its tree is clean and nothing runs in it", self.render("maintainer", "42"))
        codex = flat(CODEX_SKILL.read_text())
        self.assertNotIn("if it already exists or `git worktree add` loses a race, stop and preserve it", codex)
        self.assertIn("including its rule for one that already exists", codex)  # the brief's rule, not one of its own

    def test_a_review_worktree_is_taken_over_only_when_the_not_merged_comment_is_the_last_thing_on_the_pr(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        newer = 'is "Not merged" and is newer than the PR\'s latest push and its latest round comment, so the session that kept the worktree has ended with it'
        for handover, text in self.renders_by_handover("maintainer", "42").items():
            with self.subTest(handover=handover):
                self.assertIn(newer, line_starting(text, "1. **Check the task and leftovers.**"))  # a pushed round or a round comment since ends the claim
        self.set_key("MERGE_BY", "maintainer")  # no marker comment in this mode: its rule stays as it was
        self.assertIn("you take the worktree over when its tree is clean and nothing runs in it", self.render("maintainer", "42"))
        for skill in (KIT_SKILL, CODEX_SKILL):  # the skills point at step 1 and state no take-over condition of their own
            self.assertNotIn("most recent marker comment", skill.read_text())

    def test_the_receiving_check_asks_for_the_same_head_and_the_same_target(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            for handover, text in self.renders_by_handover("maintainer", "42", *HAND_OVER_FACTS).items():
                with self.subTest(merge_by=merge_by, handover=handover):
                    paragraph = line_starting(text, "**Handed over.**")
                    for needle in ("targets `main`, and that its head is `abc1234` itself, not a later commit", "`/kit pr 42` continues it"):
                        self.assertIn(needle, paragraph)
                    for gone in ("merge-base --is-ancestor", "ancestor of"):
                        self.assertNotIn(gone, paragraph)  # the head must be the one handed over, not a descendant of it
                    # the relay's hand-over comes from the issue session, every other PR from the owner's confirmation
                    relay = merge_by == "session" and handover != "after PR"
                    self.assertIn("has changed since the " + ("hand-over" if relay else "owner's confirmation") + ": you touch nothing", paragraph)
                    self.assertNotIn("has changed since the " + ("owner's confirmation" if relay else "hand-over"), paragraph)
        self.set_key("MERGE_BY", "session")
        for handover in ("after merge", "none"):
            text = self.run_script("issue", "demo", "7", "--handover", handover).stdout
            self.assertEqual(text.count("--from-issue N --head <sha> --base <target-branch>"), 2, handover)  # the fill command and the report's facts

    def test_a_parked_pr_is_touched_by_no_session_and_never_handed_over(self):
        parked = ("If it carries the label `parked`, the owner has parked it: you touch it in no way "
                  "(no ready, no correction, no close, no comment) and do not hand it over")
        renders = self.relay_issue_renders()
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)
        renders[("implement", "tier")] = self.render("issue", "7")
        for (mode, handover), text in renders.items():
            with self.subTest(mode=mode, handover=handover):
                for needle in ("body,labels`", "`description`, `labels`)", parked, '"Read it back" (a parked PR)',
                               'and with a parked PR (step 11, "Read it back"), the worktree stays'):
                    self.assertIn(needle, text)
                self.assertLess(text.index(parked), text.index("A draft you created by mistake"))  # the label is read before a draft is acted on
        for handover, text in self.renders_by_handover("maintainer", "42").items():
            with self.subTest(maintainer=handover):
                self.assertIn("A dependent PR that carries the label `parked` you neither retarget nor comment on, and you do not delete the branch", text)
        cli = (ROOT / "kit" / "gitlab" / "cli.md").read_text()
        for mapping in ("baseRefName,body,labels", "`description` and `labels`"):
            self.assertIn(mapping, cli)

    def test_a_parked_exit_removes_the_sessions_own_review_worktree(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        removes = ("you remove the review worktree this session created or took over (it is detached) once its tree is clean, "
                   "everything committed in it is pushed and nothing runs there")
        for handover, text in self.renders_by_handover("maintainer", "42").items():
            with self.subTest(handover=handover):
                for needle in ("when you end because the PR is parked, " + removes,
                               'A parked PR gets no "Not merged" comment, so a worktree that stayed would be refused by step 1 for good once the owner has unparked it',
                               "A review worktree you found and did not take over stays untouched"):
                    self.assertIn(needle, text)
                # it belongs to step 9, after the rule that keeps the worktree of an open PR and before step 10
                self.assertLess(text.index("If it stays open, the worktree stays too"), text.index(removes))
                self.assertLess(text.index(removes), text.index("10. **"))
                if handover == "after merge":  # the relay's last step says what it leaves of a parked PR
                    self.assertIn("does not count it as a chain at work; only your own review worktree goes, as step 9 says", line_starting(text, "10. **Next issue, report and end.**"))
        self.set_key("MERGE_BY", "maintainer")  # this mode looks for no label `parked`: no such end, so no such rule
        self.assertNotIn(removes, self.render("maintainer", "42"))

    def test_the_parallel_chain_leaves_a_parked_dependent_alone_as_the_maintainer_session_does(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        parked = ("A dependent PR that carries the label `parked` you neither retarget nor comment on, and you do not delete the branch "
                  "(on GitHub that would close the parked one); the report names the parked PR and the branch that stays")
        own = self.run_script("issue", "demo", "7", "--handover", "after PR").stdout
        self.assertIn(parked, own)  # step 17 of the issue brief that merges for itself
        self.assertLess(own.index("on GitLab you check the target of #M afterwards."), own.index(parked))
        self.assertLess(own.index(parked), own.index("You do not push into the branch of #M."))
        self.assertIn(parked, self.run_script("maintainer", "demo", "42", "--handover", "after PR").stdout)  # the same sentence
        for handover in ("after merge", "none"):  # the relay's issue session merges nothing
            self.assertNotIn("neither retarget nor comment on", self.run_script("issue", "demo", "7", "--handover", handover).stdout)

    def test_a_draft_pr_is_refused_in_step_1_of_every_maintainer_session(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            for facts in ((), HAND_OVER_FACTS):
                for handover, text in self.renders_by_handover("maintainer", "42", *facts).items():
                    with self.subTest(merge_by=merge_by, facts=bool(facts), handover=handover):
                        step1 = line_starting(text, "1. **Check the task and leftovers.**")
                        self.assertIn("is a draft (`gh pr view 42 -R acme/demo-project --json isDraft`", step1)
                        self.assertIn("continues once the owner has made it ready", step1)
                        if merge_by == "maintainer":  # this mode reads step 1 for other things, and says so
                            self.assertIn("is no longer open or is a draft", line_starting(text, "In this mode step 1 reads other things"))

    def test_a_gitlab_project_gets_the_note_command_for_issue_comments(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("HOST_CLI", "glab")
        self.set_key("HOST_PR_ABBR", "MR")
        note = '(GitLab: `glab issue note <N> -R acme/demo-project --message "$(cat <file>)"`)'
        renders = []  # (session mode?, kind, text)
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            for roadmap in (ROADMAP_WITHOUT_OUTCOMES, ROADMAP_WITH_OUTCOMES):
                self.write_roadmap(roadmap)
                modes = ("implement", "reconcile", "check") if merge_by == "session" and roadmap == ROADMAP_WITH_OUTCOMES else ("implement",)
                renders += [(merge_by == "session", "issue", self.run_script("issue", "demo", "7", "--mode", mode).stdout) for mode in modes]
            renders += [(merge_by == "session", "maintainer", self.run_script("maintainer", "demo", "42", *facts).stdout) for facts in ((), HAND_OVER_FACTS)]
        self.set_key("MERGE_BY", "session")  # the three briefs that a project whose maintainer merges does not get
        outcome = self.render_outcome()
        renders += [(True, "outcome", outcome), (True, "triage", self.run_script("triage", "demo").stdout),
                    (True, "consolidate", self.run_script("consolidate", "demo").stdout)]
        for session_mode, kind, text in renders:
            self.assertNotIn("glab issue comment", text, kind)  # GitLab has no `issue comment`: a note is how it comments
            if kind == "issue" and session_mode:
                self.assertIn(note, text)
        self.assertIn('`glab issue note <N> -R acme/demo-project --message "$(cat <scratch file>)"`', outcome)
        for brief in sorted(BRIEFS.glob("*.md")):
            self.assertNotIn("{{HOST_CLI}} issue comment", brief.read_text(), brief.name)  # the command is spelled out for both hosts

    def test_no_brief_or_doc_names_a_picker_field_that_does_not_exist(self):
        stale = [re.compile(pattern) for pattern in (r"\bstop_issue\b", r"\bleftover_branch\b", r"\bcurrent_issue\b", r"`stop`")]
        for settings, text in self.every_issue_and_maintainer_render():
            with self.subTest(**settings):
                for pattern in stale:
                    self.assertIsNone(pattern.search(text), pattern.pattern)
                if "## Next issue" in text:
                    self.assertIn("`counts.leftover_branches`", text)
                    if settings["outcomes"]:
                        self.assertIn("`counts.outcome_states`", text)
        for path in (KIT_SKILL, CODEX_SKILL, ROOT / "REFERENCE.md", WORKFLOW):
            for pattern in stale:
                self.assertIsNone(pattern.search(path.read_text()), f"{path.name}: {pattern.pattern}")
        skill = KIT_SKILL.read_text()
        for field in ("`counts.leftover_branches`", "`counts.outcome_states`"):
            self.assertIn(field, skill)

    def test_the_preferred_outcome_ends_with_what_the_picker_reports(self):
        picker = flat_section(KIT_SKILL, "## `/kit next")
        for needle in ("`preferred.known` is true", "also when `preferred.used` is false at this pick",
                       "With `preferred.known` false, report `preferred.reason`"):
            self.assertIn(needle, picker)
        self.assertNotIn("when `preferred.used` is true and", picker)
        workflow = flat(WORKFLOW.read_text())
        self.assertIn("whether or not a later outcome is already in progress", workflow)
        self.assertNotIn("it continues the outcome in progress, else begins the next one", workflow)
        self.outcomes_project()
        ended = "If `fill-brief.py` in step 3 of this section warns that this outcome is not in the Outcomes section any more, the preference has ended"
        for kind, number in (("issue", "7"), ("maintainer", "42")):
            with self.subTest(kind=kind):
                self.assertIn(ended, self.run_script(kind, "demo", number, "--outcome", "checkout").stdout)
                self.assertNotIn("the preference has ended", self.render(kind, number))  # no preference, nothing to end

    def test_the_entry_commands_leave_a_running_chain_alone(self):
        skill = flat(KIT_SKILL.read_text())
        issue = flat_section(KIT_SKILL, "## `/kit issue")
        for needle in ("When `running` names a claim or an active PR that is not issue #N's own",
                       "the project has no outcomes, the chain goes by tier, and `/kit queue` sets them up"):
            self.assertIn(needle, issue)
        self.assertIn("it keeps only the line on outcomes", flat_section(KIT_SKILL, "## `/kit pr"))
        self.assertIn("Its `running` check applies", flat_section(KIT_SKILL, "## `/kit bug"))
        self.assertIn("start a second chain only on the user's explicit yes", skill)
        self.assertNotIn("if a chain is running, say so and leave the issue to the picker", skill)
        self.assertIn("`running` and duplicate checks", flat(CODEX_SKILL.read_text()))  # the Codex skill points at the same checks

    # ---- KIT_SYNCED: the kit commit the project's copied files come from (optional; written only by `synced`)

    def make_kit(self, root="kit", nested_in=None):
        """A throwaway kit checkout holding a copy of fill-brief.py (the script reads the kit checkout it lives in) with two
        commits; returns (first, second) as full shas. `nested_in` makes the kit a plain folder inside that git repository."""
        kit = Path(self.tmp.name) / (nested_in or "") / root
        briefs = kit / "playbook" / "session-briefs"
        briefs.mkdir(parents=True)
        for name in ("fill-brief.py", "outcomes.py"):
            shutil.copy(BRIEFS / name, briefs / name)
        (kit / "kit" / "common").mkdir(parents=True)
        self.kit, self.kit_script = kit, briefs / "fill-brief.py"
        top = Path(self.tmp.name) / nested_in if nested_in else kit
        if root == "plain":  # no git at all
            return None, None
        subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
        shas = []
        for text in ("one", "two"):
            (kit / "kit" / "common" / "AGENTS.md").write_text(text)
            self.kit_git("add", "-A", root=top)
            self.kit_git("commit", "-q", "-m", text, root=top)
            shas.append(self.kit_git("rev-parse", "HEAD", root=top).strip())
        return tuple(shas)

    def kit_git(self, *args, root=None):
        done = subprocess.run(["git", "-C", str(root or self.kit), "-c", "user.name=t", "-c", "user.email=t@t.test", *args],
                              check=True, capture_output=True, text=True)
        return done.stdout

    def run_synced(self, *args, expect=0, cwd=None, script=None):
        proc = subprocess.run([sys.executable, str(script or self.kit_script), "synced", *args], env=self.env, capture_output=True,
                              text=True, cwd=cwd)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc

    def test_init_and_check_neither_write_nor_need_the_optional_kit_key(self):
        self.run_script("init", str(self.repo))
        self.assertNotIn("KIT_SYNCED", self.config.read_text())
        self.assertNotIn("KIT_SYNCED", self.run_script("init", str(self.repo), "--force").stdout)
        self.complete_config()
        for value in (None, "TODO", "", "0" * 40, "not a sha"):  # absent, a TODO, empty, unknown, garbage: nothing is reported or refused
            with self.subTest(value=value):
                self.set_key("KIT_SYNCED", value)
                self.assertEqual(self.run_script("check", "demo").stdout.split(": ", 1)[1].strip(), "complete")
                for text in (self.run_script("issue", "demo", "7").stdout, self.run_script("triage", "demo").stdout):
                    self.assertNotIn("KIT_SYNCED", text)

    def test_synced_records_the_full_sha_and_keeps_every_other_line(self):
        first, second = self.make_kit()
        self.run_script("init", str(self.repo))
        before = self.config.read_text() + "\n# my own note\nSOMETHING_ELSE=1\n"
        self.config.write_text(before)
        out = self.run_synced("demo", "--commit", first[:10]).stdout  # an abbreviation names the commit; the file gets all of it
        self.assertEqual(out, f"{self.config}: KIT_SYNCED not recorded -> {first[:7]}\n")
        recorded = before + f"\n# {fb.KIT_SYNCED_HELP}\nKIT_SYNCED={first}\n"
        self.assertEqual(self.config.read_text(), recorded)
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], first)
        out = self.run_synced("demo", "--commit", second).stdout  # a second run replaces the line where it is
        self.assertEqual(out, f"{self.config}: KIT_SYNCED {first[:7]} -> {second[:7]}\n")
        self.assertEqual(self.config.read_text(), recorded.replace(first, second))
        out = self.run_synced("demo", "--commit", second).stdout  # the same commit again changes nothing
        self.assertEqual(out, f"{self.config}: KIT_SYNCED already {second[:7]}\n")
        self.assertEqual(self.config.read_text(), recorded.replace(first, second))

    def test_synced_without_a_commit_records_the_head_of_the_kit_checkout_and_finds_the_project_three_ways(self):
        first, second = self.make_kit()
        self.run_script("init", str(self.repo))
        self.run_synced("demo")  # by name
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], second)
        self.run_synced("demo", "--commit", first)
        self.run_synced(str(self.repo))  # by checkout path
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], second)
        self.run_synced("demo", "--commit", "HEAD~1")
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], first)
        self.run_synced(cwd=self.repo)  # by the current directory
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], second)
        self.assertEqual(self.config.read_text().count("KIT_SYNCED="), 1)

    def test_synced_refuses_what_is_no_commit_of_the_kit_and_changes_nothing(self):
        first, _ = self.make_kit()
        self.run_script("init", str(self.repo))
        before = self.config.read_text()
        tree = self.kit_git("rev-parse", "HEAD:kit").strip()
        for rev in ("no-such-rev", "0" * 40, tree, "HEAD:kit", "HEAD~5"):
            with self.subTest(rev=rev):
                proc = self.run_synced("demo", "--commit", rev, expect=1)
                self.assertIn(f"{rev!r} is no commit of the kit checkout", proc.stderr)
        for rev in ("--upload-pack=x", ""):
            with self.subTest(rev=rev):
                self.assertIn("--commit must be a commit of the kit checkout", self.run_synced(f"--commit={rev}", "demo", expect=1).stderr)
        self.assertEqual(self.config.read_text(), before)
        self.config.unlink()
        self.assertIn("does not exist; run init", self.run_synced(str(self.repo), "--commit", first, expect=1).stderr)
        self.assertFalse(self.config.exists())

    def test_synced_without_a_commit_refuses_a_kit_checkout_with_uncommitted_changes_under_kit(self):
        first, second = self.make_kit()
        self.run_script("init", str(self.repo))
        before = self.config.read_text()
        tracked = self.kit / "kit" / "common" / "AGENTS.md"
        tracked.write_text("edited")
        untracked = self.kit / "kit" / "common" / "NEW.md"
        untracked.write_text("new")
        refusal = "has uncommitted changes under kit/"
        self.assertIn(refusal, self.run_synced("demo", expect=1).stderr)
        self.assertEqual(self.config.read_text(), before)
        self.kit_git("checkout", "-q", "--", "kit/common/AGENTS.md")
        self.assertIn(refusal, self.run_synced("demo", expect=1).stderr)  # the untracked file alone is enough: bootstrap would copy it
        self.assertIn(f"-> {first[:7]}", self.run_synced("demo", "--commit", first).stdout)  # naming the commit is the way out
        untracked.unlink()
        (self.kit / "notes.txt").write_text("outside kit/")  # not part of what is copied
        (self.kit / "playbook" / "scratch.md").write_text("outside kit/")
        self.assertIn(f"-> {second[:7]}", self.run_synced("demo").stdout)

    def test_synced_needs_the_top_of_a_git_checkout_to_tell_the_commit(self):
        self.make_kit("plain")  # a kit that is no git checkout (a download)
        self.run_script("init", str(self.repo))
        before = self.config.read_text()
        for args in ((), ("--commit", "HEAD")):
            self.assertIn("is not the top of a git checkout", self.run_synced("demo", *args, expect=1).stderr)
        self.make_kit("inner", nested_in="outer")  # a kit folder inside somebody else's repository
        self.assertEqual(self.kit.name, "inner")
        self.assertIn("is not the top of a git checkout", self.run_synced("demo", expect=1).stderr)
        self.assertEqual(self.config.read_text(), before)

    def test_synced_replaces_the_winning_line_in_place_and_keeps_line_endings(self):
        first, _ = self.make_kit()
        self.config.parent.mkdir(parents=True)
        lines = ["PROJECT_NAME=demo-project", f"REPO_PATH={self.repo}", 'KIT_SYNCED="abc"', "# note", "KIT_SYNCED = old", "LAST=1"]
        self.config.write_bytes("\r\n".join(lines).encode())  # CRLF, no newline at the end
        self.run_synced("demo", "--commit", first)
        expected = "\r\n".join(lines[:4] + [f"KIT_SYNCED={first}", "LAST=1"])
        self.assertEqual(self.config.read_bytes().decode(), expected)  # the last line that sets the key is the one that counts
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], first)
        bare = "PROJECT_NAME=demo-project\nREPO_PATH=" + str(self.repo)  # no newline at the end, no key yet
        self.config.write_text(bare)
        self.run_synced("demo", "--commit", first)
        self.assertEqual(self.config.read_text(), f"{bare}\n\n# {fb.KIT_SYNCED_HELP}\nKIT_SYNCED={first}\n")

    # ---- `update`: the brief that ports the kit's changes of the copied files, pinned to KIT_SYNCED..HEAD

    def make_update_kit(self, root="kit", nested_in=None):
        """make_kit() plus what `update` reads next to its script (its brief, kit-status.py); returns (first, second)."""
        shas = self.make_kit(root, nested_in)
        for name in ("update-session.md", "kit-status.py"):
            shutil.copy(BRIEFS / name, self.kit_script.parent / name)
        return shas

    def commit_in_kit(self, path, text):
        """Commit `text` as the file `path` (relative to the kit root) in the kit checkout; returns the new HEAD."""
        target = self.kit / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.kit_git("add", "--", path)
        self.kit_git("commit", "-q", "-m", path)
        return self.kit_git("rev-parse", "HEAD").strip()

    def run_update(self, *args, expect=0):
        proc = subprocess.run([sys.executable, str(self.kit_script), "update", *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc

    def registered_project(self, synced):
        """The demo project with a complete project file on main and KIT_SYNCED `synced` (None leaves the key out)."""
        self.run_script("init", str(self.repo))
        self.complete_config()
        self.set_key("MAIN_BRANCH", "main")
        self.set_key("KIT_SYNCED", synced)

    def test_update_pins_the_range_and_fills_the_brief(self):
        first, second = self.make_update_kit()
        self.registered_project(first[:10])  # an abbreviation is resolved: the brief names both commits in full
        text = self.run_update("demo").stdout
        kit = self.kit.resolve()  # the checkout the commits were checked in, not the KIT_PATH of the project file
        self.assertTrue(text.startswith("You are the kit update session for demo-project"))
        self.assertNotIn("| Placeholder |", text)
        self.assertNotIn("<!--", text)
        self.assertNotRegex(text, r"\{\{[A-Z]")  # no project token is left; `{{…}}` names the kit's tokens in the text
        for key in fb.table_keys(BRIEFS / "update-session.md"):
            self.assertNotIn(f"<{key}>", text)
        self.assertIn(f"between its commits `{first}` and `{second}`", text)
        self.assertIn(f"git -C {kit} diff --stat {first}..{second} -- kit/common kit/github/repo", text)
        self.assertIn(f"git -C {kit} diff {first}..{second} -- <file>", text)
        self.assertIn(f"git -C {kit} show {second}:<path>", text)
        self.assertIn(f"{kit}/bootstrap.sh <worktree> --host github --default-branch main --dry-run", text)
        self.assertIn(f"{kit}/playbook/session-briefs/fill-brief.py synced demo-project --commit {second}", text)  # the project file's name
        self.assertIn("name this session `demo-project: kit update` with `set_session_title`", text)
        self.assertIn("`Kit-Synced: " + second + "`", text)
        for runtime in ("<old7>", "<new7>", "<ISSUE_NO>", "<PR_NO>"):  # the session fills these in
            self.assertIn(runtime, text)
        self.assertIn("Create the issue", text)  # MERGE_BY=session: one issue, `Closes #N`, the maintainer session merges
        self.assertIn("Closes #<ISSUE_NO>", text)
        self.assertIn("The next step is `/kit pr <PR_NO>`", text)
        self.assertNotIn("guest in its tracker", text)
        for refused in ("`start_session`", "own_initiative", "closing question"):  # it starts no session
            self.assertNotIn(refused, text)
        out = Path(self.tmp.name) / "brief.md"
        proc = self.run_update("demo", "--out", str(out))
        self.assertEqual((out.read_text(), proc.stdout), (text, ""))
        self.assertEqual(self.run_update(str(self.repo)).stdout, text)  # a checkout path instead of the name
        self.assertEqual(fb.read_config(self.config)["KIT_SYNCED"], first[:10])  # the project file is never written

    def test_update_reads_the_host_directory_that_matches_host_cli(self):
        first, second = self.make_update_kit()
        self.registered_project(first)
        self.set_key("HOST_CLI", "glab")
        text = self.run_update("demo").stdout  # kit/common/AGENTS.md changed after `first`
        self.assertIn(f"{first}..{second} -- kit/common kit/gitlab/repo", text)
        self.assertIn("--host gitlab --default-branch main --dry-run", text)
        self.assertNotIn("kit/github/repo", text)
        self.commit_in_kit("kit/github/repo/.github/PULL_REQUEST_TEMPLATE.md", "only the other host changed")
        self.set_key("KIT_SYNCED", second)
        self.assertIn("nothing to port: no file under kit/common or kit/gitlab/repo changed", self.run_update("demo", expect=1).stderr)
        self.set_key("HOST_CLI", "gh")
        self.assertIn(f"{second}..{self.kit_git('rev-parse', 'HEAD').strip()} -- kit/common kit/github/repo", self.run_update("demo").stdout)

    def test_update_takes_the_block_of_a_project_whose_maintainer_merges(self):
        first, _ = self.make_update_kit()
        self.registered_project(first)
        session = self.run_update("demo").stdout
        self.set_key("MERGE_BY", "maintainer")
        for key in ("INBOX_ISSUE", "MERGE_METHOD", "LOCK_MAX"):  # keys a maintainer project need not have
            self.set_key(key, "TODO")
        text = self.run_update("demo").stdout  # not refused: the PR is the port, and the maintainer merges it
        self.assertIn("you are a guest in its tracker: you create no issue and post no comment anywhere", text)
        self.assertIn("You create no issue.", text)
        self.assertIn("Once they have merged the PR, the owner records the new state: `python3", text)
        self.assertIn("- Create an issue, or post a comment, label or assignment anywhere in the tracker.", text)
        self.assertIn("`Kit-Synced: ", text)  # both modes: the PR names the commit it ported to
        self.assertNotIn("<!--", text)
        for gone in ("Create the issue", "Closes #<ISSUE_NO>", "The next step is `/kit pr <PR_NO>`"):
            self.assertNotIn(gone, text)
            self.assertIn(gone, session)

    def test_update_refuses_a_project_without_a_recorded_kit_commit_and_never_guesses_one(self):
        self.make_update_kit()
        self.registered_project(None)
        out = Path(self.tmp.name) / "brief.md"
        for value in (None, "TODO", ""):
            with self.subTest(value=value):
                self.set_key("KIT_SYNCED", value)
                before = self.config.read_text()
                proc = self.run_update("demo", "--out", str(out), expect=1)
                self.assertIn(f"KIT_SYNCED is not set in {self.config}", proc.stderr)
                self.assertIn("record it with fill-brief.py synced demo-project --commit <rev>", proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertFalse(out.exists())
                self.assertEqual(self.config.read_text(), before)  # it records nothing

    def test_update_refuses_a_recorded_value_that_is_no_commit_of_the_kit(self):
        first, _ = self.make_update_kit()
        tree = self.kit_git("rev-parse", "HEAD:kit").strip()
        self.registered_project(first)
        for value in ("0" * 40, "abcdef0", "not a sha", "main", "HEAD", tree, "--upload-pack=x"):
            with self.subTest(value=value):
                self.set_key("KIT_SYNCED", value)
                proc = self.run_update("demo", expect=1)
                self.assertIn(f"KIT_SYNCED {value!r} is no commit of the kit checkout", proc.stderr)
                self.assertIn("record the commit the project's copied files come from with fill-brief.py synced demo-project --commit <rev>",
                              proc.stderr)
                self.assertEqual(proc.stdout, "")

    def test_update_refuses_a_kit_checkout_with_uncommitted_changes_under_kit(self):
        first, second = self.make_update_kit()
        self.registered_project(first)
        refusal = "has uncommitted changes under kit/: the update would port, and bootstrap.sh would copy, files that no commit describes"
        (self.kit / "kit" / "common" / "AGENTS.md").write_text("edited")
        self.assertIn(refusal, self.run_update("demo", expect=1).stderr)
        self.kit_git("checkout", "-q", "--", "kit/common/AGENTS.md")
        untracked = self.kit / "kit" / "common" / "NEW.md"
        untracked.write_text("new")  # bootstrap.sh would copy it, and no commit describes it
        self.assertIn(refusal, self.run_update("demo", expect=1).stderr)
        untracked.unlink()
        (self.kit / "notes.txt").write_text("outside kit/")  # not part of what is copied
        (self.kit / "playbook" / "scratch.md").write_text("outside kit/")
        self.assertIn(f"{first}..{second}", self.run_update("demo").stdout)

    def test_update_refuses_when_no_copied_file_changed(self):
        _, second = self.make_update_kit()
        self.registered_project(second)  # nothing since the recorded commit
        refusal = "nothing to port: no file under kit/common or kit/github/repo changed in the kit between "
        self.assertIn(f"{refusal}{second[:7]} and {second[:7]}", self.run_update("demo", expect=1).stderr)
        self.commit_in_kit("playbook/session-briefs/other.md", "outside the copied paths")
        self.commit_in_kit("kit/gitlab/repo/.gitlab-ci.yml", "the other host")  # this project is on GitHub
        head = self.commit_in_kit("kit/global/agents/x.md", "kit/global is never copied")
        proc = self.run_update("demo", expect=1)
        self.assertIn(f"{refusal}{second[:7]} and {head[:7]}", proc.stderr)
        self.assertEqual(proc.stdout, "")
        head = self.commit_in_kit("kit/github/repo/.github/PULL_REQUEST_TEMPLATE.md", "this host")
        self.assertIn(f"{second}..{head} -- kit/common kit/github/repo", self.run_update("demo").stdout)

    def test_update_refuses_a_recorded_commit_the_kit_checkout_has_not_reached(self):
        first, second = self.make_update_kit()
        ahead = self.commit_in_kit("kit/common/AGENTS.md", "three")
        self.registered_project(ahead)
        self.kit_git("checkout", "-q", second)  # the kit checkout is behind the state the project says it carries
        proc = self.run_update("demo", expect=1)
        self.assertIn(f"KIT_SYNCED {ahead[:7]} is not an ancestor of the HEAD {second[:7]} of the kit checkout", proc.stderr)
        self.kit_git("checkout", "-q", "-b", "other", first)  # another branch of the kit
        self.commit_in_kit("kit/common/AGENTS.md", "side")
        self.set_key("KIT_SYNCED", second)
        self.assertIn("is not an ancestor of the HEAD", self.run_update("demo", expect=1).stderr)

    def test_update_needs_a_host_directory_and_the_top_of_a_git_checkout(self):
        first, _ = self.make_update_kit()
        self.registered_project(first)
        for cli, message in (("npm", "update needs HOST_CLI gh or glab, is 'npm'"), ("TODO", "missing or TODO: HOST_CLI")):
            with self.subTest(cli=cli):
                self.set_key("HOST_CLI", cli)
                self.assertIn(message, self.run_update("demo", expect=1).stderr)
        self.set_key("HOST_CLI", "gh")
        self.make_update_kit("plain")  # a kit that is no git checkout (a download): no commit can be told
        self.assertIn("is not the top of a git checkout", self.run_update("demo", expect=1).stderr)
        self.make_update_kit("inner", nested_in="outer")  # a kit folder inside somebody else's repository
        self.assertIn("is not the top of a git checkout", self.run_update("demo", expect=1).stderr)

    def test_check_covers_the_update_brief_and_the_other_briefs_never_name_its_keys(self):
        first, _ = self.make_update_kit()
        self.registered_project(first)
        for merge_by in ("session", "maintainer"):
            self.set_key("MERGE_BY", merge_by)
            self.assertIn("complete", self.run_script("check", "demo").stdout)
        self.set_key("MERGE_BY", "session")
        for text in (self.run_script("issue", "demo", "7").stdout, self.run_script("triage", "demo").stdout,
                     self.run_script("consolidate", "demo").stdout):
            for key in fb.UPDATE_KEYS:
                self.assertNotIn(f"<{key}>", text)
        self.assertIn("fill-brief.py update [<project>]", fb.__doc__)

    def test_the_maintainer_session_records_the_kit_state_after_merging_a_kit_update(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        rule = flat(line_starting(self.render("maintainer", "42"), "    - **Kit update.**"))
        for needle in ("If the PR body has a line `Kit-Synced: <sha>`", "fill-brief.py synced demo-project --commit <sha>",
                       "after the merge and name its `old -> new` line in the report", "The worktree `<repo>-kit-update` that session left"):
            self.assertIn(needle, rule)
        self.assertIn(f"{fb.KIT_PATH}/playbook/session-briefs/fill-brief.py synced", rule)
        self.assertIn("`Kit-Synced: <KIT_HEAD>`", flat((BRIEFS / "update-session.md").read_text()))  # the line the maintainer session reads
        self.set_key("MERGE_BY", "maintainer")
        self.assertNotIn("Kit-Synced", self.render("maintainer", "42"))  # that session never merges: the owner records the state
        self.assertNotIn("Kit-Synced", (BRIEFS / "issue-session.md").read_text())  # an issue session merges only the PR of its own issue

    def test_the_docs_name_the_kit_commit_key_and_its_command(self):
        for path in (ROOT / "REFERENCE.md", ROOT / "onboarding.md", KIT_SKILL):
            with self.subTest(path=path.name):
                text = flat(path.read_text())
                self.assertIn("`KIT_SYNCED`", text)
                self.assertIn("fill-brief.py synced", text)
        self.assertIn("synced", fb.__doc__)


if __name__ == "__main__":
    unittest.main()

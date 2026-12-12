"""Contract test for playbook/session-briefs/fill-brief.py: table placeholders are filled,
run-time placeholders stay, missing values are refused, the conditional blocks of MERGE_BY
leave a project that merges its own PRs with exactly the brief it always had, the findings
intake (inbox issue, labels, the triage and consolidate briefs) is known to init, check and every brief, and the
Outcomes section of a project's roadmap selects the outcome blocks (ORDER, MODE) and the outcome brief."""

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIEFS = ROOT / "playbook" / "session-briefs"
SCRIPT = BRIEFS / "fill-brief.py"


def load_module():
    spec = importlib.util.spec_from_file_location("fill_brief", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fb = load_module()


# the values of a project that merges its own PRs, picks by tier and works an issue by implementing it
SESSION_PROJECT = {"MERGE_BY": "session", "ORDER": "tier", "MODE": "implement"}


def without_maintainer_blocks(text, values=SESSION_PROJECT):
    """The body of a brief as a project with these values gets it (by default: merges its own PRs, no outcomes), written
    without fill-brief's regex: marker lines dropped, the branch of each block that the values select kept, the other dropped."""
    keep, taken = [], True
    for line in text.split("\n---\n", 1)[1].splitlines(keepends=True):
        opening = re.fullmatch(r"<!-- if (\w+)=(\w+) -->\n", line)
        if opening:
            taken = values[opening.group(1)] == opening.group(2)
        elif line == "<!-- else -->\n":
            taken = not taken
        elif line == "<!-- endif -->\n":
            taken = True
        elif taken:
            keep.append(line)
    return "".join(keep)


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

    def test_codex_chain_overrides_the_shared_handoff_on_blocked_or_failed_exits(self):
        codex = (ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md").read_text()
        no_pr = codex.split("**No PR.**", 1)[1].split("**Next issue.**", 1)[0]
        for requirement in ("succeeds", "evidence is posted", "issue is closed", "cleanup is",
                            "failed integrated check", "skip step 11", "Leave the"):
            self.assertIn(requirement, no_pr)
        self.assertIn("override step 11 wherever the issue brief calls it", codex)
        self.assertIn("--next --exclude-issue <current issue>", codex)
        self.assertIn('`--handover "after PR"` retain the shared issue brief', codex)
        issue = (BRIEFS / "issue-session.md").read_text()
        self.assertIn("Then you hand over to the next unblocked issue (step 11)", issue)

    def test_codex_checks_the_target_before_marking_its_draft_ready(self):
        codex = (ROOT / "playbook" / "skills" / "kit-codex" / "SKILL.md").read_text()
        issue_task = codex.split("**Issue task.**", 1)[1].split("**PR task.**", 1)[0]
        verify = issue_task.index("head SHA before any draft change or handoff")
        for command in ("gh pr ready <PR_NO> -R <REPO>", "glab mr update <PR_NO> --ready -R <REPO>"):
            self.assertGreater(issue_task.index(command), verify)
        self.assertIn("confirm the draft flag is clear", issue_task)
        self.assertIn("Preserve\n     any draft requested by the owner or project", issue_task)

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
        self.assertIn("`bundle`", text)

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
            self.assertIn("`class`", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("<INBOX_ISSUE>", text)
        self.assertIn("`p2`", self.render("issue", "7"))
        self.assertIn("`p2`", self.run_script("triage", "demo").stdout)

    def test_the_issue_brief_orders_by_tier_and_records_findings(self):
        self.run_script("init", str(self.repo))
        self.complete_config()
        text = self.render("issue", "7")
        for needle in ("The order is the tier, not the issue number", "every issue without one of the labels", "are never picked",
                       "Issues labelled `bundle` are ordinary work items", "## Findings", "you file at most one new issue per", "Finding line"):
            self.assertIn(needle, text)
        self.assertNotIn("the order is the issue number", text)
        self.assertIn("Recorded: <n> line(s)", text)  # the merge comment names what was recorded where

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
                       "Scope: the diff of the PR and the code the diff calls or whose behaviour it changes",
                       "an issue of its own only for a tier 1 or tier 2 line"):
            self.assertIn(needle, issue)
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
                self.assertEqual({k for k in table_keys if k not in project_keys} - {"TASK", "PR_NO", "OUTCOME", "OUTCOME_LABEL", "PROJECT_FILE"} - {"DEFAULT_BRANCH"}, set())
        for key in ("INBOX_ISSUE", "INBOX_LABEL", "BUNDLE_LABEL", "TIER_1_LABEL", "TIER_2_LABEL", "TIER_3_LABEL"):
            self.assertIn(key, project_keys)
            self.assertIn(key, fb.table_keys(BRIEFS / "issue-session.md"))
            self.assertIn(key, fb.table_keys(BRIEFS / "triage-session.md"))
        self.assertIn("OUTCOME_LABEL_PREFIX", project_keys)
        for kind in ("issue", "outcome"):
            self.assertIn("OUTCOME_LABEL_PREFIX", fb.table_keys(BRIEFS / f"{kind}-session.md"))
        self.assertEqual(set(fb.BRIEFS), {"issue", "maintainer", "triage", "outcome", "consolidate"})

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

    def reference(self, kind, number, block_values=SESSION_PROJECT):
        """The brief file without the blocks that `block_values` drop, filled the way a project file fills it."""
        values = {**fb.read_config(self.config), "TASK": f"Issue #{number}", "PR_NO": str(number), "PROJECT_FILE": self.config.stem}
        body = without_maintainer_blocks((BRIEFS / f"{kind}-session.md").read_text(), block_values)
        for key in fb.table_keys(BRIEFS / f"{kind}-session.md"):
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
                self.assertNotIn("<!--", expected)
                self.assertNotIn("{{", expected)
                self.assertIn("Merge under the lock", expected)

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
        self.assertEqual(keys, {"MERGE_BY", "ORDER", "MODE"})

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
                self.assertEqual(text, self.reference("issue", "7", {"MERGE_BY": "session", "ORDER": "outcomes", "MODE": mode}))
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
        self.assertIn("The order is the tier, not the issue number", tier)
        self.assertNotIn("projects[0].outcomes.next", tier)
        self.assertNotIn("Evidence for outcome", tier)
        self.write_roadmap(ROADMAP_WITHOUT_OUTCOMES)  # a roadmap without the section is the old order, character for character
        self.assertEqual(self.render("issue", "7"), tier)
        self.write_roadmap(ROADMAP_WITH_OUTCOMES)
        text = self.render("issue", "7")
        self.assertIn("The order is the outcomes' order, not the tier", text)
        self.assertIn("projects[0].outcomes.next", text)
        self.assertIn("kit-status.py demo-project --json", text)
        self.assertIn('fill-brief.py issue demo-project <N> --mode <mode> --milestone "none" --handover "after merge" --out <scratch file>', text)
        self.assertIn("Use the brief filled in above to start a new session", text)
        self.assertNotIn("The order is the tier, not the issue number", text)
        self.assertNotIn("and the other values unchanged and use it to start", text)
        self.assertIn("Evidence for outcome <id>: ", text)
        self.assertIn("`outcome:<id>`", text)
        self.assertEqual(text, self.reference("issue", "7", {"MERGE_BY": "session", "ORDER": "outcomes", "MODE": "implement"}))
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
        self.assertIn("The order is the outcomes' order", self.run_script("issue", "demo", "7").stdout)
        self.assertIn("**outcome `checkout`**", self.render_outcome())

    def test_the_briefs_find_the_project_by_its_file_name_whatever_its_project_name(self):
        self.outcomes_project()
        self.set_key("PROJECT_NAME", "Demo Shop")  # PROJECT_NAME is a label; the file, and so what the scripts match, is demo-project.env
        issue, outcome = self.render("issue", "7"), self.render_outcome()
        kit = fb.read_config(self.config)["KIT_PATH"]
        for text in (issue, outcome):
            self.assertIn(f"python3 {kit}/playbook/session-briefs/kit-status.py demo-project --json", text)
            self.assertIn("fill-brief.py issue demo-project <N> --mode <mode>", text)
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
        self.assertEqual([line.split(":")[0] for line in outcome[1:]],
                         ["- Issue/PR", "- Candidate SHA", "- Evidence", "- Observed", "- Blocker", "- Next action"])
        self.assertTrue(issue[0].startswith("Evidence for outcome <id>: "))
        self.assertTrue(outcome[0].startswith("Evidence for outcome <OUTCOME>: "))


if __name__ == "__main__":
    unittest.main()

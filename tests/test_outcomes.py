"""Tests for playbook/session-briefs/outcomes.py. Offline: the parser, the evidence records and the pick run on
small fixtures; read_roadmap runs against throwaway local git repositories (a bare "origin" you push to)."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "playbook" / "session-briefs" / "outcomes.py"


def load_module():
    spec = importlib.util.spec_from_file_location("outcomes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["outcomes"] = module
    spec.loader.exec_module(module)
    return module


oc = load_module()

PROSE = "# Roadmap\n\nSome prose.\n\n"


def roadmap(body):
    """A roadmap text whose Outcomes section holds `body`, with a section after it."""
    return PROSE + "## Outcomes\n\n" + textwrap.dedent(body).strip() + "\n\n## Later\n\n### not-an-outcome: ignored\n\n- #99 requires #98\n"


def parse(body):
    return oc.parse(roadmap(body))


# --- the parser ---------------------------------------------------------------------------------------------

class ParseHeadingsTest(unittest.TestCase):
    def test_no_section_means_no_queue(self):
        self.assertIsNone(oc.parse(""))
        self.assertIsNone(oc.parse(PROSE + "## Milestones\n\n- #11 requires #12\n"))
        self.assertIsNone(oc.parse("### checkout: not in a section\n"))

    def test_a_section_without_an_outcome_heading_means_no_queue(self):
        # a prose section that happens to be called Outcomes, an empty one and one with only malformed headings
        self.assertIsNone(oc.parse("## Outcomes\n"))
        self.assertIsNone(oc.parse(PROSE + "## Outcomes\n\n## Later\n\n### checkout: after the section\n"))
        self.assertIsNone(oc.parse(PROSE + "## Outcomes\n\nWhat we want to achieve, in prose.\n\n- more users\n- fewer bugs\n"))
        self.assertIsNone(oc.parse(PROSE + "## Outcomes\n\n### Customer impact\n\nProse under a heading.\n"))
        self.assertIsNone(oc.parse(PROSE + "## Outcomes\n\n<!-- ### checkout: commented out -->\n\n```\n### checkout: fenced\n```\n"))
        self.assertIsNotNone(oc.parse(PROSE + "## Outcomes\n\n### checkout: One heading is enough.\n"))

    def test_headings_give_ids_sentences_and_the_work_order(self):
        queue = parse("""
            ### checkout: A customer pays for the cart by card and receives a receipt.

            ### wishlist: A customer saves an item.
        """)
        self.assertEqual([o.id for o in queue.outcomes], ["checkout", "wishlist"])
        self.assertEqual(queue.outcomes[0].sentence, "A customer pays for the cart by card and receives a receipt.")
        self.assertFalse(queue.outcomes[0].release_critical)
        self.assertEqual(queue.problems, [])
        self.assertEqual(queue.outcome("wishlist").line, 9)
        self.assertIsNone(queue.outcome("returns"))

    def test_release_critical_marker_is_removed_from_the_sentence(self):
        queue = parse("""
            ### checkout: A customer pays. [release-critical]
            ### wishlist: A customer saves an item. [Release-Critical]
            ### returns: A customer returns an item.
        """)
        self.assertEqual([o.release_critical for o in queue.outcomes], [True, True, False])
        self.assertEqual(queue.outcomes[0].sentence, "A customer pays.")
        self.assertEqual(queue.outcomes[1].sentence, "A customer saves an item.")

    def test_a_bad_heading_is_a_problem_and_its_rules_are_outside_an_outcome(self):
        queue = parse("""
            ### checkout: A customer pays.

            ### Wishlist: capital letters are no id

            - #12 reconcile
        """)
        self.assertEqual([o.id for o in queue.outcomes], ["checkout"])
        self.assertEqual(len(queue.problems), 2)
        self.assertIn("an outcome heading is '### <id>: <sentence>'", queue.problems[0])
        self.assertIn("rule outside an outcome: #12 reconcile", queue.problems[1])

    def test_a_duplicate_outcome_id_is_ignored_with_a_problem(self):
        queue = parse("""
            ### checkout: First.
            - #12 reconcile
            ### checkout: Second.
            - #13 reconcile
        """)
        self.assertEqual([o.sentence for o in queue.outcomes], ["First."])
        self.assertIn("outcome checkout is defined twice; the second is ignored", queue.problems[0])
        self.assertEqual(queue.modes, {12: "reconcile"})
        self.assertIn("rule outside an outcome", queue.problems[1])

    def test_the_section_ends_at_the_next_second_level_heading(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #12 reconcile
        """)
        self.assertEqual(queue.modes, {12: "reconcile"})
        self.assertNotIn(99, queue.requires)  # the rule under "## Later" is not read
        self.assertEqual([o.id for o in queue.outcomes], ["checkout"])
        text = "## Outcomes\n### a: x\n- #11 reconcile\n# Top\n- #12 reconcile\n"
        self.assertEqual(oc.parse(text).modes, {11: "reconcile"})

    def test_fenced_code_and_html_comments_are_ignored(self):
        queue = parse("""
            ### checkout: A customer pays.

            ```
            - #12 reconcile
            ### fake: inside a fence
            ```
            ~~~
            - #13 reconcile
            ~~~
            <!-- - #14 reconcile -->
            <!--
            - #15 reconcile
            ## Not a heading
            -->
            - #16 reconcile
        """)
        self.assertEqual(queue.modes, {16: "reconcile"})
        self.assertEqual([o.id for o in queue.outcomes], ["checkout"])
        self.assertEqual(queue.problems, [])


class ParseRulesTest(unittest.TestCase):
    def test_modes_default_implement_reconcile_and_check(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #11 implement
            - #12 Reconcile
            - #13 check
        """)
        self.assertEqual(queue.modes, {11: "implement", 12: "reconcile", 13: "check"})
        self.assertEqual(queue.placed, {11: "checkout", 12: "checkout", 13: "checkout"})
        self.assertEqual(queue.outcome("checkout").issues, [11, 12, 13])

    def test_requires_takes_comma_and_and_lists_and_accumulates(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #14 requires #11, #12 and #13
            - #14 requires #12 #15
            - #16 requires #11
        """)
        self.assertEqual(queue.requires, {14: [11, 12, 13, 15], 16: [11]})
        self.assertEqual(queue.outcome("checkout").issues, [14, 16])

    def test_check_with_and_without_after(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #20 check after #14 #15
            - #21 check after #14, #15 and #16
            - #22 check
        """)
        self.assertEqual(queue.children, {20: (14, 15), 21: (14, 15, 16), 22: None})
        self.assertEqual(queue.problems, [])

    def test_check_after_needs_numbers_and_not_itself(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #20 check after the others
            - #21 check after #21
        """)
        self.assertIn("'check after' needs issue numbers", queue.problems[0])
        self.assertIn("#21 cannot check after itself", queue.problems[1])
        self.assertEqual(queue.modes, {})

    def test_ship_together_takes_lists_and_needs_two_distinct_issues(self):
        queue = parse("""
            ### checkout: A customer pays.
            - ship together #14 #15
            - ship together: #16, #17 and #18
            - ship together #19
            - ship together #19 #19
        """)
        self.assertEqual(queue.together, [(14, 15), (16, 17, 18)])
        self.assertEqual(len(queue.problems), 2)
        self.assertIn("'ship together' needs two or more issue numbers", queue.problems[0])

    def test_hold_for_issues_with_and_without_until(self):
        queue = parse("""
            ### checkout: A customer pays.
            - hold #16 until the payment provider has signed
            - hold #17 #18
        """)
        self.assertEqual(queue.holds, {16: "the payment provider has signed", 17: oc.OWNERS_WORD, 18: oc.OWNERS_WORD})
        self.assertEqual(queue.outcome("checkout").issues, [16, 17, 18])
        self.assertIsNone(queue.outcome("checkout").hold)

    def test_hold_for_the_outcome_with_and_without_until(self):
        queue = parse("""
            ### checkout: A customer pays.
            - hold until the shop has launched
            ### wishlist: A customer saves an item.
            - hold
            ### returns: A customer returns an item.
        """)
        self.assertEqual([o.hold for o in queue.outcomes], ["the shop has launched", oc.OWNERS_WORD, None])
        self.assertEqual(queue.holds, {})
        self.assertEqual(queue.problems, [])

    def test_an_issue_is_held_or_mode_set_only_once(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #12 reconcile
            - #12 check
            - hold #13
            - hold #13 until later
            - hold
            - hold until later
        """)
        self.assertEqual(queue.modes, {12: "reconcile"})
        self.assertEqual(queue.holds, {13: oc.OWNERS_WORD})
        self.assertEqual([p.split(": ", 1)[1] for p in queue.problems],
                         ["#12 has a mode already (reconcile)", "#13 is held twice", "outcome checkout is held twice"])

    def test_an_issue_placed_under_two_outcomes_keeps_its_first(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #12 reconcile
            ### wishlist: A customer saves an item.
            - #12 requires #11
        """)
        self.assertEqual(queue.placed, {12: "checkout"})
        self.assertEqual(queue.outcome("wishlist").issues, [])
        self.assertIn("#12 is placed under both checkout and wishlist", queue.problems[0])

    def test_unknown_rules_and_list_lines_outside_an_outcome_are_problems(self):
        queue = parse("""
            - #11 requires #12
            ### checkout: A customer pays.
            - #13 frobnicate
            - requires #14
            Some prose is fine.
        """)
        self.assertEqual(len(queue.problems), 3)
        self.assertIn("rule outside an outcome: #11 requires #12", queue.problems[0])
        self.assertIn("unknown rule: #13 frobnicate", queue.problems[1])
        self.assertIn("unknown rule: requires #14", queue.problems[2])

    def test_requires_itself_and_without_numbers(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #14 requires #14
            - #15 requires nothing
        """)
        self.assertIn("#14 cannot require itself", queue.problems[0])
        self.assertIn("'requires' needs issue numbers", queue.problems[1])
        self.assertEqual(queue.requires, {})

    def test_numbers(self):
        self.assertEqual(oc.numbers("#1 #2"), [1, 2])
        self.assertEqual(oc.numbers("#1, #2 and #3"), [1, 2, 3])
        self.assertIsNone(oc.numbers("#1 or #2"))
        self.assertIsNone(oc.numbers(""))
        self.assertIsNone(oc.numbers(None))
        self.assertEqual(oc.numbers("#999999999"), [999999999])

    def test_issue_numbers_run_from_one_to_nine_digits(self):
        self.assertIsNone(oc.numbers("#0"))
        self.assertIsNone(oc.numbers("#1 #000"))
        self.assertIsNone(oc.numbers("#1000000000"))
        self.assertIsNone(oc.numbers("#" + "9" * 5000))  # more digits than int() converts: no exception

    def test_a_number_out_of_range_is_a_format_problem_in_every_rule(self):
        huge = "9" * 5000
        queue = parse(f"""
            ### checkout: A customer pays.
            - #0 reconcile
            - #12 requires #0
            - #12 requires #{huge}
            - #{huge} check
            - #13 check after #1000000000
            - ship together #14 #0
            - hold #0 until later
            - hold #15 #1000000000
            - #16 requires #17
            - hold #18 until #{huge} is closed
        """)
        self.assertEqual(queue.modes, {})
        self.assertEqual(queue.requires, {16: [17]})
        self.assertEqual(queue.together, [])
        self.assertEqual(queue.holds, {18: f"#{huge} is closed"})  # a condition is free text
        self.assertEqual(len(queue.problems), 8)
        for problem in queue.problems:
            self.assertRegex(problem, r"^line \d+: issue numbers run from 1 to 999999999: ")
        self.assertIn("line 8: issue numbers run from 1 to 999999999: #0", queue.problems[0])
        self.assertEqual(queue.placed, {16: "checkout", 18: "checkout"})  # nothing out of range is placed or looked up
        self.assertEqual(queue.outcome("checkout").issues, [16, 18])

    def test_a_number_out_of_range_never_reaches_the_host_lookup(self):
        queue = parse("""
            ### checkout: A customer pays.
            - #0 reconcile
            - #12 requires #1000000000
        """)
        violations = oc.evaluate(queue, {}, [])["violations"]
        self.assertEqual(violations, [
            {"kind": "format", "text": "line 8: issue numbers run from 1 to 999999999: #0"},
            {"kind": "format", "text": "line 9: issue numbers run from 1 to 999999999: #1000000000"}])


# --- reading the roadmap -----------------------------------------------------------------------------------

def git(*args, cwd=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.test", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


class ReadRoadmapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def repo(self, name, text=None, push=False):
        """A work repository on main with docs/roadmap.md committed as `text`; with push=True it has a local
        bare origin the commit was pushed to."""
        work = self.base / name
        work.mkdir()
        git("init", "-q", "-b", "main", str(work))
        if text is not None:
            (work / "docs").mkdir()
            (work / oc.ROADMAP).write_text(text)
            git("add", ".", cwd=work)
        git("commit", "--allow-empty", "-q", "-m", "init", cwd=work)
        if push:
            origin = self.base / f"{name}-origin.git"
            git("init", "-q", "--bare", "-b", "main", str(origin))
            git("remote", "add", "origin", str(origin), cwd=work)
            git("push", "-q", "origin", "main", cwd=work)
        return work

    def test_origin_main_wins_over_the_working_tree_file(self):
        work = self.repo("shop", "## Outcomes\n### published: From origin.\n", push=True)
        (work / oc.ROADMAP).write_text("## Outcomes\n### local: From the working tree.\n")
        text, source = oc.read_roadmap(work, "main")
        self.assertEqual(source, f"origin/main:{oc.ROADMAP}")
        self.assertIn("published", text)
        queue, loaded_from = oc.load(work, "main")
        self.assertEqual([o.id for o in queue.outcomes], ["published"])
        self.assertEqual(loaded_from, source)

    def test_without_a_remote_branch_the_file_in_the_checkout_is_read(self):
        work = self.repo("local", "## Outcomes\n### local: From the working tree.\n")
        for branch in ("main", ""):
            text, source = oc.read_roadmap(work, branch)
            self.assertEqual(source, str(work / oc.ROADMAP))
            self.assertIn("local", text)

    def test_a_remote_without_the_file_falls_back_to_the_checkout_file(self):
        work = self.repo("shop", None, push=True)
        (work / "docs").mkdir()
        (work / oc.ROADMAP).write_text("## Outcomes\n### local: Only here.\n")
        text, source = oc.read_roadmap(work, "main")
        self.assertEqual(source, str(work / oc.ROADMAP))
        self.assertIn("local", text)

    def test_no_roadmap_anywhere(self):
        work = self.repo("empty")
        self.assertEqual(oc.read_roadmap(work, "main"), ("", ""))
        self.assertEqual(oc.load(work, "main"), (None, ""))
        self.assertEqual(oc.read_roadmap(self.base / "missing", "main"), ("", ""))
        self.assertEqual(oc.read_roadmap("", "main"), ("", ""))

    def test_a_roadmap_without_the_section_loads_as_none(self):
        work = self.repo("plain", "# Roadmap\n\n## Milestones\n")
        self.assertEqual(oc.load(work, "main")[0], None)

    def test_a_roadmap_that_is_not_utf8_is_read_with_replacement_characters(self):
        legacy = "# Roadmap – caf\xe9\n\n## Outcomes\n\n### checkout: A customer pays at the caf\xe9.\n\n- #12 reconcile\n".encode("latin-1", "replace")
        plain = "# Roadmap – caf\xe9\n\n## Milestones\n".encode("latin-1", "replace")
        self.assertRaises(UnicodeDecodeError, legacy.decode, "utf-8")
        for name, raw, outcomes in (("legacy", legacy, ["checkout"]), ("plain", plain, None)):
            work = self.repo(name, None, push=True)
            (work / "docs").mkdir()
            (work / oc.ROADMAP).write_bytes(raw)
            for branch in ("", "main"):  # the file of the checkout, then origin/main once the file is pushed
                text, source = oc.read_roadmap(work, branch)
                self.assertEqual(source, str(work / oc.ROADMAP))
                queue, _ = oc.load(work, branch)
                self.assertEqual(None if queue is None else [o.id for o in queue.outcomes], outcomes)
            git("add", ".", cwd=work)
            git("commit", "-q", "-m", "roadmap", cwd=work)
            git("push", "-q", "origin", "main", cwd=work)
            text, source = oc.read_roadmap(work, "main")
            self.assertEqual(source, f"origin/main:{oc.ROADMAP}")
            self.assertIn("�", text)
            queue, _ = oc.load(work, "main")
            self.assertEqual(None if queue is None else [o.id for o in queue.outcomes], outcomes)

    def test_an_empty_repo_path_reads_no_roadmap_from_the_working_directory(self):
        here = self.base / "cwd"
        (here / "docs").mkdir(parents=True)
        (here / oc.ROADMAP).write_text("## Outcomes\n### checkout: Read from the working directory.\n")
        before = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, before)
        for empty in ("", None, "  "):
            self.assertEqual(oc.read_roadmap(empty, "main"), ("", ""), repr(empty))
            self.assertEqual(oc.read_roadmap(empty, ""), ("", ""), repr(empty))
            self.assertEqual(oc.load(empty, "main"), (None, ""), repr(empty))
        self.assertIsNotNone(oc.load(here, "")[0])  # an explicit path still reads it


# --- evidence ---------------------------------------------------------------------------------------------

CI_RUN = "https://github.example.test/acme/shop/actions/runs/123"
ACCEPTANCE = "https://github.example.test/acme/shop/issues/14#issuecomment-1"


EVIDENCE_FIELDS = {"issue_pr": "Issue/PR", "sha": "Candidate SHA", "evidence": "Evidence", "observed": "Observed",
                   "blocker": "Blocker", "next_action": "Next action"}


def evidence(outcome="checkout", status="passed", **fields):
    """The text of an evidence comment; a field passed as None is left out."""
    values = {"issue_pr": "#14 / PR #41", "sha": "1a2b3c4", "evidence": ACCEPTANCE,
              "observed": 'the receipt shows "Total 12.50"', "blocker": "none", "next_action": "none"}
    values.update(fields)
    lines = [f"Evidence for outcome {outcome}: {status}"]
    return "\n".join(lines + [f"- {EVIDENCE_FIELDS[key]}: {value}" for key, value in values.items() if value is not None])


def c(body, url=""):
    return {"body": body, "url": url}


class ParseEvidenceTest(unittest.TestCase):
    def test_no_record(self):
        self.assertIsNone(oc.parse_evidence([], "checkout"))
        self.assertIsNone(oc.parse_evidence(None, "checkout"))
        self.assertIsNone(oc.parse_evidence([c("looks good"), c("Round 1 of at most 5")], "checkout"))

    def test_fields_of_a_complete_record(self):
        record = oc.parse_evidence([c(evidence(), "https://x.test/c/1")], "checkout")
        self.assertEqual(record, {
            "status": "passed", "effective": "passed", "note": "", "issue_pr": "#14 / PR #41", "sha": "1a2b3c4",
            "evidence": ACCEPTANCE, "observed": 'the receipt shows "Total 12.50"', "blocker": "", "next_action": "",
            "url": "https://x.test/c/1"})

    def test_plain_strings_are_comments_without_a_url(self):
        record = oc.parse_evidence([evidence()], "checkout")
        self.assertEqual((record["status"], record["url"]), ("passed", ""))

    def test_the_newest_record_per_outcome_wins_and_other_ids_are_ignored(self):
        comments = [c(evidence(status="failed", blocker="none", next_action="fix the total")),
                    c(evidence(outcome="wishlist", status="blocked")),
                    c(evidence(status="passed")),
                    c("thanks"),
                    c(evidence(outcome="wishlist", status="failed"))]
        self.assertEqual(oc.parse_evidence(comments, "checkout")["status"], "passed")
        self.assertEqual(oc.parse_evidence(comments, "wishlist")["status"], "failed")
        self.assertIsNone(oc.parse_evidence(comments, "returns"))

    def test_none_values_mean_empty(self):
        record = oc.parse_evidence([evidence(status="blocked", blocker="the provider has not signed", next_action="-",
                                             sha="n/a", issue_pr="")], "checkout")
        self.assertEqual(record["blocker"], "the provider has not signed")
        self.assertEqual((record["next_action"], record["sha"], record["issue_pr"]), ("", "", ""))
        again = oc.parse_evidence([evidence(blocker="None", next_action="**none**")], "checkout")
        self.assertEqual((again["blocker"], again["next_action"]), ("", ""))

    def test_a_blocked_or_failed_record_keeps_its_status(self):
        for status in ("failed", "blocked", "partially evidenced"):
            record = oc.parse_evidence([evidence(status=status, observed=None, evidence=None)], "checkout")
            self.assertEqual((record["status"], record["effective"], record["note"]), (status, status, ""))

    def test_passed_without_an_observed_value_is_partially_evidenced(self):
        for observed in (None, "none", "", "n/a.", "N/A.", "None.", "-", "-.", "**none**.", "`n/a`;", "none!"):
            record = oc.parse_evidence([evidence(observed=observed)], "checkout")
            self.assertEqual((record["status"], record["effective"]), ("passed", "partially evidenced"), observed)
            self.assertEqual(record["note"], "no Observed value", observed)
            self.assertEqual(record["observed"], "", observed)

    def test_trailing_punctuation_is_no_value_but_a_real_value_keeps_its_punctuation(self):
        record = oc.parse_evidence([evidence(observed="the receipt shows Total 12.50.", blocker="none.", next_action="n/a.")], "checkout")
        self.assertEqual((record["effective"], record["observed"]), ("passed", "the receipt shows Total 12.50."))
        self.assertEqual((record["blocker"], record["next_action"]), ("", ""))

    def test_passed_without_evidence_is_partially_evidenced(self):
        record = oc.parse_evidence([evidence(evidence="n/a")], "checkout")
        self.assertEqual((record["effective"], record["note"]), ("partially evidenced", "no Evidence"))

    def test_passed_with_only_a_ci_run_is_partially_evidenced(self):
        for url in (CI_RUN, "https://github.example.test/acme/shop/pull/41/checks",
                    "https://git.example.test/acme/shop/-/pipelines/7", "https://git.example.test/acme/shop/-/jobs/9",
                    "https://github.com/acme/shop/runs/123", "https://github.com/acme/shop/runs/123?check_suite_focus=true",
                    f"{CI_RUN} https://github.com/acme/shop/runs/123"):
            record = oc.parse_evidence([evidence(evidence=url)], "checkout")
            self.assertEqual(record["effective"], "partially evidenced", url)
            self.assertIn("a green build is no user check", record["note"])

    def test_passed_without_a_link_in_the_evidence_is_partially_evidenced(self):
        for words in ("CI green on abc123", "the owner confirmed in the review call", "see the comment above", "abc123/runs/9"):
            record = oc.parse_evidence([evidence(evidence=words)], "checkout")
            self.assertEqual((record["status"], record["effective"]), ("passed", "partially evidenced"), words)
            self.assertEqual(record["note"], "no link in the Evidence", words)

    def test_a_link_in_words_stands_when_it_is_not_a_ci_run(self):
        for text in (f"the owner confirmed, see {ACCEPTANCE}", f"{ACCEPTANCE}.", f"<{ACCEPTANCE}>", f"[acceptance run]({ACCEPTANCE})",
                     "https://github.example.test/acme/shop/pull/41", "https://x.test/acceptance/report-7"):
            record = oc.parse_evidence([evidence(evidence=text)], "checkout")
            self.assertEqual((record["effective"], record["note"]), ("passed", ""), text)

    def test_a_ci_run_next_to_a_real_link_stands(self):
        record = oc.parse_evidence([evidence(evidence=f"{CI_RUN} and {ACCEPTANCE}")], "checkout")
        self.assertEqual((record["effective"], record["note"]), ("passed", ""))

    def test_several_reasons_are_all_named(self):
        record = oc.parse_evidence([evidence(observed=None, evidence=CI_RUN)], "checkout")
        self.assertEqual(record["note"], "no Observed value; the Evidence is a CI run only: a green build is no user check")
        record = oc.parse_evidence([evidence(observed="n/a.", evidence="CI green")], "checkout")
        self.assertEqual(record["note"], "no Observed value; no link in the Evidence")

    def test_an_issue_without_a_user_check_still_passes(self):
        record = oc.parse_evidence([evidence(observed="no user-visible change", evidence="https://x.test/pull/41")], "checkout")
        self.assertEqual(record["effective"], "passed")

    def test_an_unknown_status_never_passes(self):
        record = oc.parse_evidence([evidence(status="pass")], "checkout")
        self.assertEqual((record["status"], record["effective"]), ("pass", "partially evidenced"))
        self.assertIn("unknown status 'pass'", record["note"])

    def test_markdown_decoration_case_and_spacing_are_tolerated(self):
        body = "\n\n## **Evidence for outcome checkout: Passed**\n\n* **Issue/PR:** #14 / PR #41\n- **Observed**: the receipt\n" \
               "- `Evidence`: " + ACCEPTANCE + "\n-   next action :  ship it\n- Candidate sha: abc123\n- unknown field: x"
        record = oc.parse_evidence([c(body)], "checkout")
        self.assertEqual(record["status"], "passed")
        self.assertEqual((record["issue_pr"], record["observed"], record["evidence"]), ("#14 / PR #41", "the receipt", ACCEPTANCE))
        self.assertEqual((record["next_action"], record["sha"]), ("ship it", "abc123"))
        self.assertEqual(oc.parse_evidence(["EVIDENCE FOR OUTCOME Checkout: BLOCKED"], "checkout")["status"], "blocked")

    def test_decoration_inside_a_value_is_kept(self):
        record = oc.parse_evidence(["Evidence for outcome checkout: passed\n- Observed: **Total 12.50** on the receipt\n"
                                    "- Evidence: `https://x.test/c/1`\n- **Next action:** `none`"], "checkout")
        self.assertEqual((record["observed"], record["evidence"], record["next_action"]),
                         ("**Total 12.50** on the receipt", "`https://x.test/c/1`", ""))

    def test_only_a_comment_that_opens_with_the_record_counts(self):
        self.assertIsNone(oc.parse_evidence(["See below.\nEvidence for outcome checkout: passed"], "checkout"))
        self.assertIsNone(oc.parse_evidence(["I wrote Evidence for outcome checkout: passed"], "checkout"))
        self.assertIsNone(oc.parse_evidence(["Evidence for outcome checkout-2: passed"], "checkout"))

    def test_a_trailing_period_after_the_status_is_tolerated(self):
        self.assertEqual(oc.parse_evidence(["Evidence for outcome checkout: partially evidenced."], "checkout")["status"],
                         "partially evidenced")


# --- the outcome view and the pick -------------------------------------------------------------------------

QUIET = {"pr": False, "pr_numbers": [], "blocked": False, "question": False, "in_progress": False, "note": ""}


def make(number, outcome="checkout", state="open", tier=None, labels=None, comments=None, flags=None, unchecked=False,
         missing=False, title=None, dropped=False):
    """One issue as the host reports it. Open issues get quiet flags; `flags` overrides single keys,
    `unchecked` means the comments could not be read, `dropped` that it was closed as not planned.
    `comments` may hold evidence texts."""
    label_list = list(labels) if labels is not None else ([f"outcome:{outcome}"] if outcome else [])
    if tier:
        label_list.append(tier)
    issue_flags = None if state != "open" or unchecked else {**QUIET, **(flags or {})}
    issue = {"number": number, "title": title or f"Issue {number}", "url": f"https://x.test/issues/{number}",
             "state": state, "labels": label_list, "comments": [c(t) if isinstance(t, str) else t for t in comments or []],
             "flags": issue_flags}
    if dropped:
        issue.update(state="closed", dropped=True, flags=None)
    if missing:
        issue.update(missing=True, state="", labels=[], comments=None, flags=None)
    return issue


def done(number, outcome="checkout", **kw):
    """A closed issue with a passed evidence record."""
    return make(number, outcome, state="closed", comments=[evidence(outcome=outcome)], **kw)


def run(body, *issues, extra_open=(), **kwargs):
    """evaluate() over a roadmap body and issues; the open issues (not missing) are the project's open issues."""
    queue = oc.parse(roadmap(body))
    open_issues = [{k: i[k] for k in ("number", "title", "url", "labels")} for i in issues if i["state"] == "open"]
    return oc.evaluate(queue, {i["number"]: i for i in issues}, open_issues + list(extra_open), **kwargs)


def outcome_of(result, outcome_id):
    return next(o for o in result["outcomes"] if o["id"] == outcome_id)


def item_of(result, number):
    return next(i for o in result["outcomes"] for i in o["issues"] if i["number"] == number)


def numbers_of(result, outcome_id):
    return [i["number"] for i in outcome_of(result, outcome_id)["issues"]]


ONE = """
    ### checkout: A customer pays.
"""

TWO = """
    ### checkout: A customer pays.
    ### wishlist: A customer saves an item.
"""


class MembershipTest(unittest.TestCase):
    def test_members_come_from_the_label(self):
        result = run(TWO, make(11, "checkout"), make(21, "wishlist"), make(12, "checkout", state="closed"))
        self.assertEqual(numbers_of(result, "checkout"), [11, 12])
        self.assertEqual(numbers_of(result, "wishlist"), [21])
        self.assertEqual(result["unassigned"], [])
        self.assertEqual(result["label_prefix"], "outcome:")
        self.assertEqual(outcome_of(result, "checkout")["label"], "outcome:checkout")

    def test_a_custom_label_prefix_and_source(self):
        result = run(ONE, make(11, labels=["area:checkout"]), make(12, labels=["outcome:checkout"]), label_prefix="area:",
                     source="origin/main:docs/roadmap.md")
        self.assertEqual(numbers_of(result, "checkout"), [11])
        self.assertEqual(result["source"], "origin/main:docs/roadmap.md")
        self.assertEqual(outcome_of(result, "checkout")["label"], "area:checkout")
        self.assertEqual([u["number"] for u in result["unassigned"]], [12])

    def test_an_open_issue_without_a_label_is_unassigned_and_never_picked(self):
        result = run(ONE, make(11, None, title="Stray"))
        self.assertEqual(result["unassigned"], [{"number": 11, "title": "Stray", "url": "https://x.test/issues/11",
                                                 "reason": "no outcome label"}])
        self.assertIsNone(result["next"])
        self.assertEqual(numbers_of(result, "checkout"), [])

    def test_a_label_that_names_no_outcome_is_unassigned(self):
        result = run(ONE, make(11, "returns"))
        self.assertEqual(result["unassigned"][0]["reason"], "label outcome:returns names no outcome in docs/roadmap.md")
        self.assertIsNone(result["next"])

    def test_two_outcome_labels_are_unassigned_and_a_violation(self):
        result = run(TWO, make(11, labels=["outcome:checkout", "outcome:wishlist"]), make(12, "checkout"))
        self.assertEqual(result["unassigned"][0]["reason"], "two outcome labels: outcome:checkout, outcome:wishlist")
        self.assertEqual(numbers_of(result, "checkout"), [12])
        self.assertEqual(numbers_of(result, "wishlist"), [])
        self.assertIn({"kind": "label", "text": "#11 has two outcome labels: outcome:checkout, outcome:wishlist"}, result["violations"])
        self.assertEqual(result["next"]["number"], 12)

    def test_the_inbox_issue_is_never_unassigned(self):
        result = run(ONE, make(11, None, labels=["inbox"]), make(12, None, labels=["inbox", "outcome:other"]), make(13, None))
        self.assertEqual([u["number"] for u in result["unassigned"]], [13])

    def test_unassigned_issues_are_listed_by_number_and_closed_ones_never(self):
        result = run(ONE, make(14, None), make(12, None), make(13, None, state="closed"), make(15, None, labels=["bug"]))
        self.assertEqual([u["number"] for u in result["unassigned"]], [12, 14, 15])

    def test_other_open_issues_of_the_project_are_checked_too(self):
        result = run(ONE, make(11, "checkout"), extra_open=[{"number": 30, "title": "Elsewhere", "url": "u", "labels": ["bug"]}])
        self.assertEqual([u["number"] for u in result["unassigned"]], [30])

    def test_an_outcome_without_issues_is_not_started(self):
        result = run(ONE)
        self.assertEqual((outcome_of(result, "checkout")["status"], outcome_of(result, "checkout")["next_action"]),
                         ("not started", "label issues with outcome:checkout"))
        self.assertIsNone(result["next"])
        self.assertEqual(result["skipped"], [{"outcome": "checkout", "number": None, "title": "",
                                             "reason": "label issues with outcome:checkout"}])


class OrderTest(unittest.TestCase):
    def test_tier_then_written_position_then_number(self):
        body = """
            ### checkout: A customer pays.
            - #24 implement
            - #22 implement
        """
        result = run(body, make(30), make(21, tier="tier:2"), make(22, tier="tier:1"), make(23), make(24, tier="tier:1"),
                     make(29), make(25, tier="tier:3"))
        self.assertEqual(numbers_of(result, "checkout"), [24, 22, 21, 25, 23, 29, 30])
        self.assertEqual(result["next"]["number"], 24)
        self.assertEqual([item_of(result, n)["tier"] for n in (24, 21, 25, 23)], ["tier:1", "tier:2", "tier:3", None])

    def test_the_tier_outranks_the_written_position(self):
        result = run("""
            ### checkout: A customer pays.
            - #24 implement
        """, make(24, tier="tier:2"), make(21, tier="tier:1"), make(23))
        self.assertEqual(numbers_of(result, "checkout"), [21, 24, 23])

    def test_placed_issues_come_before_unplaced_ones_of_the_same_tier(self):
        result = run("""
            ### checkout: A customer pays.
            - #30 implement
        """, make(11), make(30))
        self.assertEqual(numbers_of(result, "checkout"), [30, 11])

    def test_the_most_urgent_tier_label_counts_and_a_custom_tier_list_is_used(self):
        result = run(ONE, make(11, labels=["outcome:checkout", "tier:3", "tier:1"]), make(12, tier="tier:2"))
        self.assertEqual(numbers_of(result, "checkout"), [11, 12])
        result = run(ONE, make(11, tier="p1"), make(12, tier="p0"), tier_labels=("p0", "p1"))
        self.assertEqual(numbers_of(result, "checkout"), [12, 11])

    def test_closed_issues_are_shown_but_never_candidates(self):
        result = run(ONE, make(11, state="closed", tier="tier:1"), make(12, tier="tier:2"))
        self.assertEqual(numbers_of(result, "checkout"), [11, 12])
        self.assertEqual(result["next"]["number"], 12)
        self.assertIsNone(item_of(result, 11)["skip"])
        self.assertEqual(item_of(result, 11)["state"], "closed")


class SkipReasonTest(unittest.TestCase):
    def skip(self, **kw):
        return item_of(run(ONE, make(11, **kw)), 11)["skip"]

    def test_a_quiet_open_issue_is_workable(self):
        result = run(ONE, make(11))
        self.assertIsNone(item_of(result, 11)["skip"])
        self.assertEqual(outcome_of(result, "checkout")["next"], 11)

    def test_comments_not_checked(self):
        self.assertEqual(self.skip(unchecked=True), "comments not checked")

    def test_a_pr_or_mr(self):
        self.assertEqual(self.skip(flags={"pr": True, "pr_numbers": [41]}), "has PR #41")
        self.assertEqual(self.skip(flags={"pr": True, "pr_numbers": [41, 42]}), "has PR #41, #42")
        self.assertEqual(self.skip(flags={"pr": True}), "has PR")
        result = run(ONE, make(11, flags={"pr": True, "pr_numbers": [41]}), pr_abbr="MR")
        self.assertEqual(item_of(result, 11)["skip"], "has MR #41")

    def test_in_progress(self):
        self.assertEqual(self.skip(flags={"in_progress": True}), "in progress (worktree)")

    def test_blocked_with_and_without_a_note(self):
        self.assertEqual(self.skip(flags={"blocked": True, "note": "Blocked: waiting for the provider"}),
                         "blocked: waiting for the provider")
        self.assertEqual(self.skip(flags={"blocked": True, "note": "needs a key"}), "blocked: needs a key")
        self.assertEqual(self.skip(flags={"blocked": True}), "blocked")

    def test_an_open_owner_question(self):
        self.assertEqual(self.skip(flags={"question": True, "note": "Questions before implementation"}), "open owner question")

    def test_a_held_issue(self):
        body = """
            ### checkout: A customer pays.
            - hold #11 until the payment provider has signed
            - hold #12
        """
        result = run(body, make(11), make(12))
        self.assertEqual(item_of(result, 11)["skip"], "held until the payment provider has signed")
        self.assertEqual(item_of(result, 12)["skip"], "held until the owner's word")
        self.assertEqual(item_of(result, 11)["hold"], "the payment provider has signed")
        self.assertEqual(item_of(result, 12)["hold"], "")

    def test_the_first_reason_that_applies_wins(self):
        body = """
            ### checkout: A customer pays.
            - hold #14
            - #14 requires #13
            - #15 check
        """
        every = {"pr": True, "pr_numbers": [41], "in_progress": True, "blocked": True, "question": True}
        order = [("pr", "has PR #41"), ("in_progress", "in progress (worktree)"), ("blocked", "blocked"),
                 ("question", "open owner question")]
        flags = dict(every)
        for key, expected in order:
            result = run(body, make(14, flags=flags), make(13))
            self.assertEqual(item_of(result, 14)["skip"], expected)
            flags.pop(key)
            if key == "pr":
                flags.pop("pr_numbers")
        flags = {}
        self.assertEqual(item_of(run(body, make(14, flags=flags), make(13)), 14)["skip"], "held until the owner's word")
        self.assertEqual(item_of(run(body, make(14, unchecked=True, flags=every), make(13)), 14)["skip"], "comments not checked")

    def test_a_requires_beats_a_check_and_a_check_beats_ship_together(self):
        body = """
            ### checkout: A customer pays.
            - #20 requires #11
            - #20 check after #12
            - ship together #20 #13
            - hold #13
        """
        result = run(body, make(20), make(11), make(12), make(13))
        self.assertEqual(item_of(result, 20)["skip"], "requires #11 (open)")
        result = run(body, make(20), make(11, state="closed"), make(12), make(13))
        self.assertEqual(item_of(result, 20)["skip"], "integrated check waits for #12")
        result = run(body, make(20), make(11, state="closed"), make(12, state="closed"), make(13))
        self.assertEqual(item_of(result, 20)["skip"], "ship together with #13, which is held")


class RequiresTest(unittest.TestCase):
    BODY = """
        ### checkout: A customer pays.
        - #12 requires #11
        ### wishlist: A customer saves an item.
        - #21 requires #12
        - #22 requires #11, #12
        - #23 requires #40
    """

    def test_an_open_required_issue_skips_and_a_closed_one_does_not(self):
        result = run(self.BODY, make(11), make(12, "checkout"))
        self.assertEqual(item_of(result, 12)["skip"], "requires #11 (open)")
        self.assertEqual(item_of(result, 12)["requires"], [11])
        result = run(self.BODY, make(11, state="closed"), make(12, "checkout"))
        self.assertIsNone(item_of(result, 12)["skip"])

    def test_a_required_issue_in_another_outcome(self):
        result = run(self.BODY, make(11, state="closed"), make(12, "checkout"), make(21, "wishlist"))
        self.assertEqual(item_of(result, 21)["skip"], "requires #12 (open)")
        result = run(self.BODY, make(11, state="closed"), make(12, "checkout", state="closed"), make(21, "wishlist"))
        self.assertIsNone(item_of(result, 21)["skip"])

    def test_every_open_required_issue_is_named(self):
        result = run(self.BODY, make(11), make(12, "checkout"), make(22, "wishlist"))
        self.assertEqual(item_of(result, 22)["skip"], "requires #11 (open), #12 (open)")
        result = run(self.BODY, make(11, state="closed"), make(12, "checkout"), make(22, "wishlist"))
        self.assertEqual(item_of(result, 22)["skip"], "requires #12 (open)")

    def test_a_missing_or_unlisted_required_issue_is_unknown(self):
        result = run(self.BODY, make(11, state="closed"), make(12, "checkout", state="closed"), make(40, missing=True),
                     make(23, "wishlist"))
        self.assertEqual(item_of(result, 23)["skip"], "requires #40 (unknown issue)")
        self.assertIn({"kind": "format", "text": "#40 named in the Outcomes section does not exist"}, result["violations"])
        result = run(self.BODY, make(23, "wishlist"))  # #40 was never looked up
        self.assertEqual(item_of(result, 23)["skip"], "requires #40 (unknown issue)")
        self.assertEqual([v for v in result["violations"] if "does not exist" in v["text"]], [])


class DroppedTest(unittest.TestCase):
    """An issue the host reports as closed as not planned was never merged: the work it asked for does not exist."""

    BODY = """
        ### checkout: A customer pays.
        - #12 requires #11
        - #13 check after #11 #12
        - ship together #14 #15
    """

    def test_a_dropped_issue_does_not_satisfy_requires_and_names_the_line_to_fix(self):
        result = run(self.BODY, make(11, dropped=True), make(12))
        self.assertEqual(item_of(result, 12)["skip"], "requires #11 (closed as not planned)")
        self.assertEqual([v["text"] for v in result["violations"] if v["kind"] == "requires"],
                         ["#12 requires #11, which was closed as not planned: remove #11 from its requires line"])
        done_instead = run(self.BODY, make(11), make(12))  # an open one is the ordinary wait, no violation
        self.assertEqual(item_of(done_instead, 12)["skip"], "requires #11 (open)")
        self.assertEqual([v for v in done_instead["violations"] if v["kind"] == "requires"], [])
        merged = run(self.BODY, make(11, state="closed"), make(12))  # closed as completed satisfies it
        self.assertIsNone(item_of(merged, 12)["skip"])
        self.assertEqual([v for v in merged["violations"] if v["kind"] == "requires"], [])

    def test_a_required_dropped_issue_is_named_once_and_only_while_the_dependent_waits(self):
        body = "### checkout: A customer pays.\n- #12 requires #11 #15\n- #16 requires #11"
        result = run(body, make(11, dropped=True), make(12, flags={"pr": True, "pr_numbers": [41]}), make(15), make(16, state="closed"))
        self.assertEqual([v["text"] for v in result["violations"] if v["kind"] == "requires"],
                         ["#12 requires #11, which was closed as not planned: remove #11 from its requires line",
                          "#12 requires #15, but #12 has a PR while #15 is open"])  # nothing is due for the closed #16

    def test_a_dropped_issue_is_ignored_for_the_outcome(self):
        result = run(ONE, make(11, dropped=True, comments=[evidence(status="failed", next_action="fix it")]), done(12))
        self.assertEqual(numbers_of(result, "checkout"), [12])
        self.assertEqual(outcome_of(result, "checkout")["status"], "passed")
        self.assertIsNone(result["next"])
        self.assertEqual(result["skipped"], [])
        alone = run(ONE, make(11, dropped=True))
        self.assertEqual((numbers_of(alone, "checkout"), outcome_of(alone, "checkout")["status"]), ([], "not started"))
        self.assertEqual(alone["unassigned"], [])

    def test_a_dropped_child_does_not_hold_a_check_back(self):
        result = run(self.BODY, make(11, dropped=True), make(12, state="closed"), make(13))
        self.assertIsNone(item_of(result, 13)["skip"])
        implicit = run("### checkout: A customer pays.\n- #13 check", make(11, dropped=True), make(12, state="closed"), make(13))
        self.assertIsNone(item_of(implicit, 13)["skip"])
        self.assertEqual(item_of(implicit, 13)["children"], [12])
        open_child = run(self.BODY, make(11, dropped=True), make(12), make(13))
        self.assertEqual(item_of(open_child, 13)["skip"], "integrated check waits for #12")

    def test_a_dropped_member_does_not_make_a_ship_together_group_partly_merged(self):
        result = run(self.BODY, make(14, dropped=True), make(15), make(11, state="closed"), make(12, state="closed"))
        self.assertEqual([v for v in result["violations"] if v["kind"] == "ship_together"], [])
        self.assertIsNone(item_of(result, 15)["skip"])
        self.assertEqual(result["next"]["reason"], "first workable issue of the first unfinished outcome")
        merged = run(self.BODY, make(14, state="closed"), make(15), make(11, state="closed"), make(12, state="closed"))
        self.assertEqual([v["kind"] for v in merged["violations"]], ["ship_together"])  # closed as completed is merged
        self.assertEqual(merged["next"]["reason"], "finishes ship-together group #14 #15")

    def test_a_dropped_partner_does_not_hold_the_group_back(self):
        body = "### checkout: A customer pays.\n- ship together #14 #15\n- hold #14"
        result = run(body, make(14, dropped=True), make(15))
        self.assertIsNone(item_of(result, 15)["skip"])

    def test_unplanned_and_unknown_requirements_read_differently(self):
        result = run(self.BODY, make(11, missing=True), make(12))
        self.assertEqual(item_of(result, 12)["skip"], "requires #11 (unknown issue)")

    def test_the_result_with_a_dropped_issue_survives_json(self):
        result = run(self.BODY, make(11, dropped=True), make(12), make(13))
        self.assertEqual(json.loads(json.dumps(result)), result)


class HoldTest(unittest.TestCase):
    def test_a_held_outcome_skips_its_issues_and_adds_one_skipped_entry(self):
        body = """
            ### checkout: A customer pays.
            - hold until the shop has launched
            ### wishlist: A customer saves an item.
        """
        result = run(body, make(11), make(12), make(21, "wishlist"))
        checkout = outcome_of(result, "checkout")
        self.assertEqual(checkout["hold"], "the shop has launched")
        self.assertEqual((checkout["status"], checkout["next"]), ("blocked", None))
        self.assertEqual(checkout["next_action"], "held until the shop has launched")
        self.assertEqual(item_of(result, 11)["skip"], "outcome held until the shop has launched")
        self.assertEqual(result["next"]["number"], 21)
        self.assertEqual(result["next"]["reason"], "first workable issue of outcome wishlist")
        self.assertEqual(result["skipped"], [{"outcome": "checkout", "number": None, "title": "",
                                              "reason": "outcome held until the shop has launched"}])

    def test_an_outcome_hold_without_a_condition_lasts_until_the_owners_word(self):
        result = run("""
            ### checkout: A customer pays.
            - hold
        """, make(11))
        self.assertEqual(outcome_of(result, "checkout")["hold"], "")
        self.assertEqual(outcome_of(result, "checkout")["next_action"], "held until the owner's word")
        self.assertEqual(result["skipped"][0]["reason"], "outcome held until the owner's word")
        self.assertIsNone(result["next"])

    def test_a_held_issue_does_not_hold_the_outcome_back(self):
        result = run("""
            ### checkout: A customer pays.
            - hold #11 until the provider has signed
        """, make(11), make(12))
        self.assertEqual(result["next"]["number"], 12)
        self.assertEqual(result["skipped"], [{"outcome": "checkout", "number": 11, "title": "Issue 11",
                                              "reason": "held until the provider has signed"}])
        self.assertIsNone(outcome_of(result, "checkout")["hold"])


class ModeTest(unittest.TestCase):
    def test_implement_is_the_default_and_reconcile_is_named_in_the_pick(self):
        body = """
            ### checkout: A customer pays.
            - #12 reconcile
            - #11 implement
        """
        result = run(body, make(11, tier="tier:2"), make(12, tier="tier:1"), make(13, tier="tier:3"))
        self.assertEqual([item_of(result, n)["mode"] for n in (12, 11, 13)], ["reconcile", "implement", "implement"])
        self.assertEqual(result["next"]["number"], 12)
        self.assertEqual(result["next"]["mode"], "reconcile")
        self.assertEqual(outcome_of(result, "checkout")["next_action"], "#12 reconcile")
        self.assertEqual(result["next"]["children"], [])

    def test_the_pick_carries_title_url_outcome_and_reason(self):
        result = run(ONE, make(11, title="Pay by card"))
        self.assertEqual(result["next"], {"number": 11, "title": "Pay by card", "url": "https://x.test/issues/11",
                                          "outcome": "checkout", "mode": "implement", "children": [],
                                          "reason": "first workable issue of the first unfinished outcome"})

    def test_a_check_with_after_waits_for_exactly_its_children(self):
        body = """
            ### checkout: A customer pays.
            - #20 check after #14 #15
        """
        result = run(body, make(20), make(14), make(15, state="closed"), make(16))
        self.assertEqual(item_of(result, 20)["children"], [14, 15])
        self.assertEqual(item_of(result, 20)["skip"], "integrated check waits for #14")
        result = run(body, make(20), make(14, state="closed"), make(15, state="closed"), make(16))
        self.assertIsNone(item_of(result, 20)["skip"])  # #16 is open but no child
        self.assertEqual(numbers_of(result, "checkout"), [20, 14, 15, 16])
        self.assertEqual(result["next"]["number"], 20)
        self.assertEqual((result["next"]["mode"], result["next"]["children"]), ("check", [14, 15]))

    def test_a_check_without_after_waits_for_all_other_members(self):
        body = """
            ### checkout: A customer pays.
            - #20 check
            - #14 implement
        """
        result = run(body, make(20), make(14), make(15, state="closed"), make(16), make(30, "wishlist"))
        self.assertEqual(item_of(result, 20)["children"], [14, 15, 16])
        self.assertEqual(item_of(result, 20)["skip"], "integrated check waits for #14, #16")
        self.assertEqual(result["next"]["number"], 14)
        result = run(body, make(20), make(14, state="closed"), make(15, state="closed"), make(16, state="closed"))
        self.assertIsNone(item_of(result, 20)["skip"])
        self.assertEqual(result["next"]["number"], 20)
        self.assertEqual(result["next"]["children"], [14, 15, 16])

    def test_a_check_child_that_is_unknown_keeps_it_waiting(self):
        body = """
            ### checkout: A customer pays.
            - #20 check after #40
        """
        result = run(body, make(20))
        self.assertEqual(item_of(result, 20)["skip"], "integrated check waits for #40")


GROUP = """
    ### checkout: A customer pays.
    - #14 implement
    - #15 implement
    - ship together #14 #15
"""


class ShipTogetherTest(unittest.TestCase):
    def test_a_held_blocked_asking_or_missing_partner_blocks_a_group_with_no_member_merged(self):
        cases = [
            (make(15), "- hold #15", "which is held"),
            (make(15, flags={"blocked": True}), "", "which is blocked"),
            (make(15, flags={"question": True}), "", "which has an open owner question"),
            (make(15, missing=True), "", "which is missing"),
        ]
        for partner, hold, expected in cases:
            result = run(GROUP + "\n    " + hold, make(14), partner)
            self.assertEqual(item_of(result, 14)["skip"], f"ship together with #15, {expected}")

    def test_a_partner_in_progress_or_with_a_pr_does_not_block(self):
        result = run(GROUP, make(14), make(15, flags={"pr": True, "pr_numbers": [41]}))
        self.assertIsNone(item_of(result, 14)["skip"])

    def test_a_merged_member_ends_the_wait(self):
        result = run(GROUP + "\n    - hold #15", make(14, state="closed"), make(15))
        self.assertEqual(item_of(result, 15)["skip"], "held until the owner's word")  # only its own hold
        result = run(GROUP, make(14, state="closed", comments=[evidence()]), make(15, flags={"blocked": True}))
        self.assertEqual(item_of(result, 15)["skip"], "blocked")

    def test_an_issue_in_two_groups_names_the_first_blocking_partner(self):
        body = GROUP + "\n    - #16 implement\n    - ship together #14 #16\n    - hold #16"
        result = run(body, make(14), make(15), make(16))
        self.assertEqual(item_of(result, 14)["skip"], "ship together with #16, which is held")

    def test_a_partner_of_a_held_outcome_is_held(self):
        body = """
            ### checkout: A customer pays.
            - #14 implement
            ### wishlist: A customer saves an item.
            - hold
            - #21 implement
            - ship together #14 #21
        """
        result = run(body, make(14), make(21, "wishlist"))
        self.assertEqual(item_of(result, 14)["skip"], "ship together with #21, which is held")

    def test_a_partly_merged_group_is_finished_first_ahead_of_an_earlier_outcome(self):
        body = """
            ### checkout: A customer pays.
            - #11 implement
            ### wishlist: A customer saves an item.
            - #25 implement
            - #26 implement
            - ship together #25 #26
        """
        result = run(body, make(11), make(25, "wishlist", state="closed"), make(26, "wishlist"))
        self.assertEqual(result["next"]["number"], 26)
        self.assertEqual(result["next"]["outcome"], "wishlist")
        self.assertEqual(result["next"]["reason"], "finishes ship-together group #25 #26")
        self.assertEqual(result["skipped"], [])
        # without the merged member the walk starts at the first outcome
        result = run(body, make(11), make(25, "wishlist"), make(26, "wishlist"))
        self.assertEqual(result["next"]["number"], 11)

    def test_the_completion_follows_the_group_order_and_skips_members_that_cannot_work(self):
        body = """
            ### checkout: A customer pays.
            - #11 implement
            - #14 implement
            - #15 implement
            - #16 implement
            - ship together #16 #14 #15
        """
        result = run(body, make(11), make(14), make(15, state="closed"), make(16, flags={"blocked": True}))
        self.assertEqual(result["next"]["number"], 14)
        self.assertEqual(result["next"]["reason"], "finishes ship-together group #16 #14 #15")

    def test_a_group_nobody_can_finish_falls_back_to_the_walk(self):
        result = run(GROUP + "\n    - #11 implement", make(11), make(14, state="closed"), make(15, flags={"question": True}))
        self.assertEqual(result["next"]["number"], 11)
        self.assertEqual(result["next"]["reason"], "first workable issue of the first unfinished outcome")

    def test_completion_ignores_members_that_are_not_in_an_outcome(self):
        result = run(GROUP, make(14, state="closed"), make(15, None))
        self.assertIsNone(result["next"])


class PickTest(unittest.TestCase):
    def test_a_passed_outcome_is_passed_over_silently(self):
        result = run(TWO, done(11), make(21, "wishlist"))
        self.assertEqual(outcome_of(result, "checkout")["status"], "passed")
        self.assertEqual(result["next"]["number"], 21)
        self.assertEqual(result["next"]["reason"], "first workable issue of the first unfinished outcome")
        self.assertEqual(result["skipped"], [])

    def test_the_pick_moves_on_and_the_skipped_list_explains_each_candidate(self):
        body = """
            ### checkout: A customer pays.
            - #11 implement
            - #12 requires #11
            - #13 implement
            ### wishlist: A customer saves an item.
            ### returns: A customer returns an item.
        """
        result = run(body, make(11, flags={"blocked": True, "note": "Blocked: waiting for a key"}),
                     make(12), make(13, flags={"in_progress": True}), make(31, "returns", title="Return an item"))
        self.assertEqual(result["next"]["number"], 31)
        self.assertEqual(result["next"]["reason"], "first workable issue of outcome returns")
        self.assertEqual(result["skipped"], [
            {"outcome": "checkout", "number": 11, "title": "Issue 11", "reason": "blocked: waiting for a key"},
            {"outcome": "checkout", "number": 12, "title": "Issue 12", "reason": "requires #11 (open)"},
            {"outcome": "checkout", "number": 13, "title": "Issue 13", "reason": "in progress (worktree)"},
            {"outcome": "wishlist", "number": None, "title": "", "reason": "label issues with outcome:wishlist"},
        ])

    def test_earlier_skipped_issues_of_the_same_outcome_do_not_change_the_reason(self):
        result = run(ONE, make(11, flags={"question": True}), make(12))
        self.assertEqual(result["next"]["number"], 12)
        self.assertEqual(result["next"]["reason"], "first workable issue of the first unfinished outcome")
        self.assertEqual([s["number"] for s in result["skipped"]], [11])

    def test_an_outcome_with_all_issues_closed_but_no_evidence_is_skipped_with_its_next_action(self):
        result = run(TWO, make(11, state="closed"), make(21, "wishlist"))
        self.assertEqual(result["next"]["number"], 21)
        self.assertEqual(result["skipped"], [{"outcome": "checkout", "number": None, "title": "",
                                              "reason": "evidence missing for #11"}])

    def test_no_pick_gives_none_with_reasons(self):
        result = run(TWO, make(11, flags={"blocked": True}), make(21, "wishlist", flags={"question": True}),
                     make(22, "wishlist", unchecked=True))
        self.assertIsNone(result["next"])
        self.assertEqual([(s["outcome"], s["number"], s["reason"]) for s in result["skipped"]],
                         [("checkout", 11, "blocked"), ("wishlist", 21, "open owner question"),
                          ("wishlist", 22, "comments not checked")])

    def test_all_outcomes_passed_gives_no_pick_and_no_skips(self):
        result = run(TWO, done(11), done(21, "wishlist"))
        self.assertEqual((result["next"], result["skipped"]), (None, []))

    def test_no_outcomes_at_all(self):
        result = oc.evaluate(oc.Queue(), {}, [])
        self.assertEqual((result["outcomes"], result["next"], result["skipped"], result["violations"]), ([], None, [], []))


class EvidenceAuthorTest(unittest.TestCase):
    """Only a comment by one of the project's own accounts is evidence; the rest of the thread is noise."""

    def by(self, author, **fields):
        return {"body": evidence(**fields), "url": "", "author": author}

    def test_a_foreign_comment_in_the_format_is_ignored_even_when_it_is_the_newest(self):
        comments = [self.by("owner", status="failed", next_action="fix the total"), self.by("stranger", status="passed")]
        self.assertEqual(oc.parse_evidence(comments, "checkout", {"owner"})["status"], "failed")
        self.assertIsNone(oc.parse_evidence([self.by("stranger")], "checkout", {"owner"}))

    def test_the_own_account_is_accepted_and_the_login_is_compared_without_regard_to_case(self):
        self.assertEqual(oc.parse_evidence([self.by("Owner")], "checkout", {"owner"})["status"], "passed")
        self.assertEqual(oc.parse_evidence([self.by("owner")], "checkout", {"Owner", "other"})["status"], "passed")
        self.assertEqual(oc.parse_evidence([self.by("other", status="blocked")], "checkout", {"owner", "other"})["status"], "blocked")

    def test_a_comment_without_an_author_is_not_evidence_once_authors_are_named(self):
        self.assertIsNone(oc.parse_evidence([c(evidence())], "checkout", {"owner"}))
        self.assertIsNone(oc.parse_evidence([evidence()], "checkout", {"owner"}))
        self.assertIsNone(oc.parse_evidence([self.by(None), self.by("")], "checkout", {"owner"}))

    def test_no_account_at_all_means_no_evidence(self):
        self.assertIsNone(oc.parse_evidence([self.by("owner")], "checkout", set()))

    def test_without_authors_nothing_is_filtered(self):
        self.assertEqual(oc.parse_evidence([self.by("stranger")], "checkout")["status"], "passed")

    def test_evaluate_counts_only_evidence_of_the_named_accounts(self):
        foreign = make(11, state="closed", comments=[self.by("stranger")])
        own = make(12, state="closed", comments=[self.by("owner")])
        result = run(ONE, foreign, own, evidence_authors={"owner"})
        self.assertIsNone(item_of(result, 11)["evidence"])
        self.assertEqual(item_of(result, 12)["evidence"]["effective"], "passed")
        self.assertEqual(outcome_of(result, "checkout")["status"], "partially evidenced")
        self.assertEqual(outcome_of(run(ONE, make(11, state="closed", comments=[self.by("stranger")]), evidence_authors={"owner"}),
                                    "checkout")["status"], "not started")
        self.assertEqual(outcome_of(run(ONE, make(12, state="closed", comments=[self.by("owner")]), evidence_authors={"owner"}),
                                    "checkout")["status"], "passed")


class StatusTest(unittest.TestCase):
    def status(self, *issues, body=ONE):
        view = outcome_of(run(body, *issues), "checkout")
        return view["status"], view["next_action"]

    def test_not_started(self):
        self.assertEqual(self.status(make(11), make(12)), ("not started", "#11 implement"))
        self.assertEqual(self.status(make(11, state="closed")), ("not started", "evidence missing for #11"))

    def test_failed_names_the_issue_and_its_next_action(self):
        failed = evidence(status="failed", next_action="fix the rounding of the total")
        self.assertEqual(self.status(make(11, state="closed", comments=[failed]), make(12)),
                         ("failed", "fix #11: fix the rounding of the total"))
        bare = evidence(status="failed", next_action="none")
        self.assertEqual(self.status(make(11, state="closed", comments=[bare]))[1], "fix #11: failed")

    def test_failed_beats_blocked_and_passed(self):
        status, _ = self.status(make(11, state="closed", comments=[evidence(status="failed")]),
                                make(12, state="closed", comments=[evidence(status="blocked")]), done(13))
        self.assertEqual(status, "failed")

    def test_blocked_by_evidence(self):
        blocked = evidence(status="blocked", blocker="the provider has not signed", next_action="ask the owner")
        status, action = self.status(make(11, state="closed", comments=[blocked]))
        self.assertEqual((status, action), ("blocked", "unblock #11: the provider has not signed"))
        status, action = self.status(make(11, state="closed", comments=[evidence(status="blocked", next_action="ask the owner")]))
        self.assertEqual((status, action), ("blocked", "unblock #11: ask the owner"))
        status, action = self.status(make(11, state="closed", comments=[blocked]), make(12))
        self.assertEqual((status, action), ("blocked", "#12 implement"))

    def test_blocked_when_every_open_issue_waits_for_a_blocker_an_answer_or_a_hold(self):
        for flags in ({"blocked": True, "note": "Blocked: waiting for a key"}, {"question": True}):
            status, action = self.status(make(11, flags=flags), make(12, flags={"in_progress": True}), make(13, state="closed"))
            self.assertEqual(status, "blocked")
            self.assertTrue(action.startswith("#11: "), action)
        status, action = self.status(make(11), body="""
            ### checkout: A customer pays.
            - hold #11 until the shop has launched
        """)
        self.assertEqual((status, action), ("blocked", "#11: held until the shop has launched"))

    def test_waiting_for_a_pr_or_a_requirement_alone_is_not_blocked(self):
        status, action = self.status(make(11, flags={"pr": True, "pr_numbers": [41]}), make(12, flags={"in_progress": True}))
        self.assertEqual((status, action), ("not started", "#11: has PR #41"))
        status, _ = self.status(make(11), make(12), body="""
            ### checkout: A customer pays.
            - #11 requires #12
            - #12 requires #11
        """)
        self.assertEqual(status, "not started")

    def test_a_workable_issue_keeps_the_outcome_unblocked(self):
        self.assertEqual(self.status(make(11, flags={"blocked": True}), make(12))[0], "not started")

    def test_passed_needs_every_member_closed_with_passed_evidence(self):
        self.assertEqual(self.status(done(11), done(12)), ("passed", "none"))
        self.assertEqual(self.status(done(11), make(12)), ("partially evidenced", "#12 implement"))
        self.assertEqual(self.status(done(11), make(12, state="closed")), ("partially evidenced", "evidence missing for #12"))

    def test_partial_evidence(self):
        partial = make(11, state="closed", comments=[evidence(observed=None)])
        self.assertEqual(self.status(partial), ("partially evidenced", "partial evidence for #11"))
        self.assertEqual(self.status(partial, make(12, state="closed")), ("partially evidenced",
                                                                           "evidence missing for #12; partial evidence for #11"))
        ci_only = make(11, state="closed", comments=[evidence(evidence=CI_RUN)])
        self.assertEqual(self.status(ci_only)[0], "partially evidenced")

    def test_evidence_of_another_outcome_does_not_count(self):
        status, action = self.status(make(11, state="closed", comments=[evidence(outcome="wishlist")]))
        self.assertEqual((status, action), ("not started", "evidence missing for #11"))

    def test_evidence_on_an_issue_whose_comments_were_not_read_is_none(self):
        issue = make(11, state="closed")
        issue["comments"] = None
        self.assertIsNone(item_of(run(ONE, issue), 11)["evidence"])

    def test_the_issue_view_carries_the_parsed_evidence(self):
        result = run(ONE, make(11, state="closed", comments=["noise", c(evidence(), "https://x.test/c/9")]))
        record = item_of(result, 11)["evidence"]
        self.assertEqual((record["effective"], record["url"], record["sha"]), ("passed", "https://x.test/c/9", "1a2b3c4"))

    def test_a_later_evidence_comment_replaces_an_earlier_failed_one(self):
        issue = make(11, state="closed", comments=[evidence(status="failed"), evidence(status="passed")])
        self.assertEqual(self.status(issue), ("passed", "none"))


class ViolationTest(unittest.TestCase):
    def kinds(self, result, kind):
        return [v["text"] for v in result["violations"] if v["kind"] == kind]

    def test_no_violations_in_a_clean_world(self):
        self.assertEqual(run(TWO, make(11), make(21, "wishlist"))["violations"], [])

    def test_format_problems_of_the_section_and_missing_issues(self):
        body = """
            ### checkout: A customer pays.
            - #11 frobnicate
            - #12 requires #40
            - #12 reconcile
            - ship together #12 #41
            - #20 check after #42
        """
        result = run(body, make(12), make(40, missing=True), make(41, missing=True), make(42, missing=True), make(20))
        self.assertEqual(self.kinds(result, "format"), [
            "line 8: unknown rule: #11 frobnicate",
            "#40 named in the Outcomes section does not exist",
            "#41 named in the Outcomes section does not exist",
            "#42 named in the Outcomes section does not exist"])

    def test_two_plain_checks_in_one_outcome_wait_for_each_other(self):
        result = run("### checkout: A customer pays.\n- #1 check\n- #2 check", make(1), make(2), make(3))
        self.assertEqual(self.kinds(result, "check"), ["check cycle: #1 -> #2 -> #1 (each waits for the next, none can start)"])
        self.assertEqual(item_of(result, 1)["skip"], "integrated check waits for #2, #3")  # and nothing in the outcome can start the cycle
        self.assertEqual(result["next"]["number"], 3)

    def test_checks_that_name_each_other_in_after_lists_wait_for_each_other(self):
        result = run("### checkout: A customer pays.\n- #1 check after #2\n- #2 check after #1", make(1), make(2))
        self.assertEqual(self.kinds(result, "check"), ["check cycle: #1 -> #2 -> #1 (each waits for the next, none can start)"])
        self.assertIsNone(result["next"])

    def test_a_cycle_over_three_checks_and_across_outcomes_is_reported_once_from_its_smallest_issue(self):
        body = """
            ### checkout: A customer pays.
            - #3 check after #1
            - #1 check after #2
            ### wishlist: A customer saves an item.
            - #2 check after #3
        """
        result = run(body, make(1), make(2, "wishlist"), make(3))
        self.assertEqual(self.kinds(result, "check"), ["check cycle: #1 -> #2 -> #3 -> #1 (each waits for the next, none can start)"])

    def test_a_check_cycle_is_reported_whatever_the_issue_states(self):
        result = run("### checkout: A customer pays.\n- #1 check\n- #2 check", make(1, state="closed"), make(2, state="closed"))
        self.assertEqual(self.kinds(result, "check"), ["check cycle: #1 -> #2 -> #1 (each waits for the next, none can start)"])

    def test_checks_in_a_chain_or_waiting_for_plain_issues_are_no_cycle(self):
        body = """
            ### checkout: A customer pays.
            - #1 check after #2 #4
            - #2 check after #3 #4
            - #3 check after #4
        """
        result = run(body, make(1), make(2), make(3), make(4))
        self.assertEqual(self.kinds(result, "check"), [])
        self.assertEqual(run("### checkout: A customer pays.\n- #1 check", make(1), make(2), make(3))["violations"], [])
        two = run("### checkout: A customer pays.\n- #1 check\n### wishlist: A customer saves an item.\n- #2 check", make(1), make(2, "wishlist"))
        self.assertEqual(self.kinds(two, "check"), [])  # one check per outcome waits for its own outcome only

    def test_an_issue_listed_under_one_outcome_but_labelled_for_another(self):
        body = """
            ### checkout: A customer pays.
            - #12 reconcile
            - #13 reconcile
            - #14 reconcile
            - #15 reconcile
            ### wishlist: A customer saves an item.
        """
        result = run(body, make(12, "wishlist"), make(13, None), make(14, "returns"),
                     make(15, labels=["outcome:checkout", "outcome:wishlist"]))
        self.assertEqual(self.kinds(result, "label"), [
            "#12 is listed under checkout but labelled outcome:wishlist",
            "#13 is listed under checkout but has no outcome label",
            "#14 is listed under checkout but labelled outcome:returns",
            "#15 is listed under checkout but labelled outcome:checkout, outcome:wishlist"])
        self.assertEqual(numbers_of(result, "wishlist"), [12])  # membership follows the label

    def test_a_closed_issue_under_the_wrong_label_is_reported_too(self):
        result = run("""
            ### checkout: A customer pays.
            - #12 reconcile
            ### wishlist: A customer saves an item.
        """, make(12, "wishlist", state="closed"))
        self.assertEqual(self.kinds(result, "label"), ["#12 is listed under checkout but labelled outcome:wishlist"])
        self.assertEqual(result["unassigned"], [])

    def test_a_required_issue_still_open_while_the_requiring_issue_moved_on(self):
        body = """
            ### checkout: A customer pays.
            - #12 requires #11
            - #13 requires #11
            - #14 requires #11
            - #15 requires #11
        """
        result = run(body, make(11), make(12, state="closed"), make(13, flags={"pr": True, "pr_numbers": [41]}),
                     make(14, flags={"in_progress": True}), make(15))
        self.assertEqual(self.kinds(result, "requires"), [
            "#12 requires #11, but #12 is closed while #11 is open",
            "#13 requires #11, but #13 has a PR while #11 is open",
            "#14 requires #11, but #14 is in progress while #11 is open"])
        result = run(body, make(11, state="closed"), make(12, state="closed"), make(13, flags={"pr": True}))
        self.assertEqual(self.kinds(result, "requires"), [])
        result = run(body, make(11), make(12, "checkout", state="closed"), pr_abbr="MR")
        self.assertEqual(self.kinds(result, "requires"), ["#12 requires #11, but #12 is closed while #11 is open"])

    def test_a_requires_cycle_is_reported_once(self):
        body = """
            ### checkout: A customer pays.
            - #11 requires #13
            - #12 requires #11
            - #13 requires #12
            ### wishlist: A customer saves an item.
            - #21 requires #22
            - #22 requires #21
            - #23 requires #22
        """
        result = run(body, *[make(n, "checkout") for n in (11, 12, 13)], *[make(n, "wishlist") for n in (21, 22, 23)])
        self.assertEqual(self.kinds(result, "requires"), ["requires cycle: #11 -> #13 -> #12 -> #11",
                                                          "requires cycle: #21 -> #22 -> #21"])
        self.assertIsNone(result["next"])

    def test_ship_together_with_a_merged_and_an_open_member(self):
        result = run(GROUP, make(14, state="closed"), make(15))
        self.assertEqual(self.kinds(result, "ship_together"), [
            "ship together #14 #15: #14 is merged, #15 is open: no release until the group is complete"])
        result = run(GROUP + "\n    - hold #15", make(14, state="closed"), make(15))
        self.assertEqual(self.kinds(result, "ship_together"), [
            "ship together #14 #15: #14 is merged, #15 is open: no release until the group is complete, and #15 is held"])
        result = run(GROUP, make(14, state="closed"), make(15, flags={"blocked": True}))
        self.assertTrue(self.kinds(result, "ship_together")[0].endswith(", and #15 is blocked"))
        result = run(GROUP, make(14, state="closed"), make(15, flags={"question": True}))
        self.assertTrue(self.kinds(result, "ship_together")[0].endswith(", and #15 has an open owner question"))

    def test_ship_together_with_several_members_and_complete_or_untouched_groups(self):
        body = """
            ### checkout: A customer pays.
            - ship together #14 #15 #16 #17
        """
        result = run(body, make(14, state="closed"), make(15, state="closed"), make(16), make(17))
        self.assertEqual(self.kinds(result, "ship_together"), [
            "ship together #14 #15 #16 #17: #14, #15 are merged, #16, #17 are open: no release until the group is complete"])
        self.assertEqual(self.kinds(run(body, *[make(n, state="closed") for n in (14, 15, 16, 17)]), "ship_together"), [])
        self.assertEqual(self.kinds(run(body, *[make(n) for n in (14, 15, 16, 17)]), "ship_together"), [])

    def test_a_check_closed_while_a_child_is_open(self):
        body = """
            ### checkout: A customer pays.
            - #20 check after #14 #15
            - #21 check
        """
        result = run(body, make(20, state="closed"), make(14), make(15, state="closed"), make(21, state="closed"), make(16))
        self.assertEqual(self.kinds(result, "check"), ["#20 (check) is closed while #14 is open",
                                                       "#21 (check) is closed while #14 is open",
                                                       "#21 (check) is closed while #16 is open"])
        result = run(body, make(20), make(14), make(21))
        self.assertEqual(self.kinds(result, "check"), [])

    def test_a_release_critical_outcome_after_one_that_is_not(self):
        body = """
            ### wishlist: A customer saves an item.
            ### checkout: A customer pays. [release-critical]
            ### returns: A customer returns an item. [release-critical]
        """
        result = run(body)
        self.assertEqual(self.kinds(result, "order"), [
            "release-critical outcome checkout comes after wishlist, which is not release-critical",
            "release-critical outcome returns comes after wishlist, which is not release-critical"])
        ok = run("""
            ### checkout: A customer pays. [release-critical]
            ### wishlist: A customer saves an item.
        """)
        self.assertEqual(self.kinds(ok, "order"), [])

    def test_an_outcome_that_needs_an_issue_of_a_later_outcome(self):
        body = """
            ### checkout: A customer pays.
            - #12 requires #21
            ### wishlist: A customer saves an item.
            - #21 implement
        """
        result = run(body, make(12), make(21, "wishlist"))
        self.assertEqual(self.kinds(result, "order"), ["outcome checkout comes before wishlist, but #12 requires #21"])
        result = run(body, make(12), make(21, "wishlist", state="closed"))
        self.assertEqual(self.kinds(result, "order"), [])
        reverse = run("""
            ### checkout: A customer pays.
            - #12 implement
            ### wishlist: A customer saves an item.
            - #21 requires #12
        """, make(12), make(21, "wishlist"))
        self.assertEqual(self.kinds(reverse, "order"), [])

    def test_violations_come_in_the_order_of_their_kinds(self):
        body = """
            ### wishlist: A customer saves an item.
            - #21 requires #12
            ### checkout: A customer pays. [release-critical]
            - #12 requires #13
            - #13 requires #12
            - bogus
            - ship together #12 #14
            - #20 check after #12
        """
        result = run(body, make(21, "wishlist", state="closed"), make(12), make(13, state="closed"), make(14, state="closed"),
                     make(20, state="closed"), make(30, "checkout", labels=["outcome:checkout", "outcome:wishlist"]))
        kinds = [v["kind"] for v in result["violations"]]
        self.assertEqual(kinds, sorted(kinds, key=["format", "label", "requires", "ship_together", "check", "order"].index))
        self.assertEqual(set(kinds), {"format", "label", "requires", "ship_together", "check", "order"})


class JsonTest(unittest.TestCase):
    def test_the_result_survives_json(self):
        body = """
            ### checkout: A customer pays. [release-critical]
            - #20 check after #14 #15
            - #14 requires #11
            - ship together #14 #15
            - hold #16 until the provider has signed
            ### wishlist: A customer saves an item.
            - hold until later
            - bogus
        """
        issues = [done(11), make(14), make(15, state="closed", comments=[evidence()]), make(16), make(20),
                  make(21, "wishlist"), make(30, None), make(31, labels=["outcome:x"]), make(40, missing=True)]
        result = run(body, *issues)
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result["next"]["number"], 14)
        self.assertTrue(result["violations"] and result["unassigned"])
        self.assertEqual(result["next"]["reason"], "finishes ship-together group #14 #15")
        walked = run(TWO, make(11, flags={"blocked": True}), make(21, "wishlist"))
        self.assertTrue(walked["skipped"])
        self.assertEqual(json.loads(json.dumps(walked)), walked)
        self.assertEqual(sorted(result), ["label_prefix", "next", "outcomes", "skipped", "source", "unassigned", "violations"])
        self.assertIsInstance(item_of(result, 20)["children"], list)
        self.assertIsInstance(result["next"]["children"], list)


if __name__ == "__main__":
    unittest.main()

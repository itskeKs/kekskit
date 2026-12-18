"""Tests for playbook/session-briefs/kit-status.py. Offline: the classification functions run on small
fixtures, and the end-to-end run uses fake `gh` / `glab` programs on PATH plus real local git repositories."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "playbook" / "session-briefs" / "kit-status.py"


def load_module():
    spec = importlib.util.spec_from_file_location("kit_status", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["kit_status"] = module
    spec.loader.exec_module(module)
    return module


ks = load_module()
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=timezone.utc)


def c(body, **extra):
    return {"body": body, **extra}


class ClassifyPrCommentsTest(unittest.TestCase):
    def kind(self, *bodies):
        return ks.classify_pr_comments([c(b) for b in bodies])

    def test_no_marker_means_no_review_yet(self):
        marker = self.kind()
        self.assertEqual(marker["kind"], "none")
        self.assertEqual(ks.marker_label(marker), "no review yet")
        self.assertEqual(self.kind("looks good", "please rebase")["kind"], "none")

    def test_newest_round_wins_and_keeps_k(self):
        marker = self.kind("Round 1 of at most 5 pushed (`abc`):\n\nFindings", "thanks", "Round 2 of at most 5 pushed (`def`)")
        self.assertEqual((marker["kind"], marker["round"]), ("round", 2))
        self.assertEqual(ks.marker_label(marker), "Round 2")
        self.assertEqual(marker["line"], "Round 2 of at most 5 pushed (`def`)")

    def test_not_merged_keeps_its_first_line(self):
        marker = self.kind("Round 3 of at most 5 pushed", "Not merged: user check pending (owner).\n\nState: CI green")
        self.assertEqual(marker["kind"], "not_merged")
        self.assertEqual(marker["line"], "Not merged: user check pending (owner).")
        self.assertEqual(ks.marker_label(marker), "Not merged: user check pending (owner).")

    def test_a_later_round_supersedes_an_earlier_not_merged(self):
        marker = self.kind("Not merged: parked.", "Round 4 of at most 5 pushed")
        self.assertEqual((marker["kind"], marker["round"]), ("round", 4))

    def test_merged_and_blocked(self):
        self.assertEqual(self.kind("Round 1 of at most 5 pushed", "Merged after 2 rounds (abc123).")["kind"], "merged")
        self.assertEqual(self.kind("Merged as is (abc123).")["kind"], "merged")
        marker = self.kind("Blocked: waiting for the base MR")
        self.assertEqual((marker["kind"], marker["line"]), ("blocked", "Blocked: waiting for the base MR"))

    def test_only_comments_that_start_with_a_marker_count(self):
        self.assertEqual(self.kind("I think round 2 was fine")["kind"], "none")
        self.assertEqual(self.kind("Merged origin/main into the branch")["kind"], "none")
        self.assertEqual(self.kind("Rounding errors in the total")["kind"], "none")
        self.assertEqual(self.kind("See below.\nNot merged: x")["kind"], "none")

    def test_markdown_decoration_and_case_are_tolerated(self):
        self.assertEqual(self.kind("**Round 2** of at most 5 pushed")["round"], 2)
        self.assertEqual(self.kind("## Not merged: red CI")["kind"], "not_merged")
        self.assertEqual(self.kind("  not merged: red CI")["kind"], "not_merged")

    def test_url_of_the_marker_comment_is_kept(self):
        marker = ks.classify_pr_comments([c("Round 1 of at most 5", url="https://x/1"), c("noise", url="https://x/2")])
        self.assertEqual(marker["url"], "https://x/1")


class IssueFlagsTest(unittest.TestCase):
    def flags(self, *bodies, pr=False, wt=False):
        return ks.issue_flags([c(b) for b in bodies], pr, wt)

    def test_plain_issue_has_no_flags(self):
        flags = self.flags("some discussion")
        self.assertEqual({k: v for k, v in flags.items() if k != "note"},
                         {"pr": False, "blocked": False, "question": False, "in_progress": False})

    def test_pr_and_worktree_are_passed_through(self):
        flags = self.flags(pr=True, wt=True)
        self.assertTrue(flags["pr"])
        self.assertTrue(flags["in_progress"])

    def test_blocked_until_an_owner_decision_follows(self):
        self.assertTrue(self.flags("Blocked: spec is wrong")["blocked"])
        self.assertEqual(self.flags("Blocked: spec is wrong")["note"], "Blocked: spec is wrong")
        for decision in ("Owner decision: use option (a)", "## Owner decision\n\nOption B", "**Decision:** (1) a now, follow-up #9",
                         "Owner decision (7 November 2026): approved"):
            with self.subTest(decision=decision):
                self.assertFalse(self.flags("Blocked: x", decision)["blocked"])

    def test_a_decision_before_the_block_does_not_unblock(self):
        self.assertTrue(self.flags("Owner decision: a", "Blocked: new problem")["blocked"])

    def test_other_comments_do_not_unblock(self):
        self.assertTrue(self.flags("Blocked: x", "any news?", "Round 1 of at most 5")["blocked"])

    def test_question_comment_is_a_question_not_blocked(self):
        flags = self.flags("Questions before implementation. The rest is being implemented without them.\n\n1. ...")
        self.assertTrue(flags["question"])
        self.assertFalse(flags["blocked"])
        self.assertTrue(flags["note"].startswith("Questions before implementation"))

    def test_blocked_owner_decision_is_both_and_a_decision_clears_both(self):
        asked = "Blocked: owner decision needed on the questions below.\n\n1. ..."
        flags = self.flags(asked)
        self.assertTrue(flags["blocked"] and flags["question"])
        flags = self.flags(asked, "**Decision:** (1) option (a)")
        self.assertFalse(flags["blocked"] or flags["question"])
        self.assertEqual(flags["note"], "")

    def test_older_owner_decision_needed_is_a_question_not_an_answer(self):
        asked = "**Owner decision needed:** whether the second factor is mandatory."
        self.assertTrue(self.flags(asked)["question"])
        self.assertFalse(self.flags(asked, "## Owner decision — 5 November\n\nMandatory.")["question"])

    def test_question_after_a_resolved_block_is_open_again(self):
        flags = self.flags("Blocked: x", "Owner decision: a", "Questions before implementation.\n\n1. ...")
        self.assertTrue(flags["question"])
        self.assertFalse(flags["blocked"])


class LockStateTest(unittest.TestCase):
    def info(self, pr, minutes_ago):
        return f"{pr} {(NOW - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"

    def test_fresh_lock_is_not_stale(self):
        state = ks.lock_state(self.info(42, 7), NOW, 34)
        self.assertEqual((state["pr"], state["age_minutes"], state["stale"]), (42, 7, False))

    def test_older_than_lock_max_is_stale(self):
        state = ks.lock_state(self.info(42, 35), NOW, 34)
        self.assertTrue(state["stale"])
        self.assertIn("34", state["note"])
        self.assertFalse(ks.lock_state(self.info(42, 34), NOW, 34)["stale"])

    def test_lock_naming_a_closed_pr_is_a_remnant_after_thirty_minutes(self):
        self.assertTrue(ks.lock_state(self.info(42, 31), NOW, 120, open_prs={7})["stale"])
        self.assertFalse(ks.lock_state(self.info(42, 29), NOW, 120, open_prs={7})["stale"])
        self.assertFalse(ks.lock_state(self.info(42, 31), NOW, 120, open_prs={42})["stale"])
        self.assertFalse(ks.lock_state(self.info(42, 31), NOW, 120)["stale"])  # open PRs unknown

    def test_unreadable_info_uses_the_fallback_or_stays_unjudged(self):
        state = ks.lock_state("garbage", NOW, 30, fallback=NOW - timedelta(minutes=50))
        self.assertTrue(state["stale"])
        self.assertEqual(state["age_minutes"], 50)
        state = ks.lock_state("", NOW, 30)
        self.assertEqual((state["age_minutes"], state["stale"]), (None, False))

    def test_lock_max_parsing(self):
        self.assertEqual(ks.parse_lock_max("34 minutes"), 34)
        self.assertEqual(ks.parse_lock_max("34"), 34)
        self.assertEqual(ks.parse_lock_max("2 hours"), 120)
        for bad in (None, "", "TODO", "soon", "0 minutes"):
            self.assertEqual(ks.parse_lock_max(bad), 120)

    def test_collect_locks_reads_both_lock_directories_of_a_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("demo-merge.lock", self.info(5, 90)), ("demo-acceptance.lock", self.info(6, 3))):
                (Path(tmp) / name).mkdir()
                (Path(tmp) / name / "info").write_text(text)
            (Path(tmp) / "demo-merge.lock.stale.5").mkdir()  # moved-away remnant: not a lock
            (Path(tmp) / "other-merge.lock").mkdir()
            project = ks.project_from_env({"PROJECT_NAME": "demo", "LOCK_MAX": "30 minutes"}, "demo")
            locks = {lock["name"]: lock for lock in ks.collect_locks(project, NOW, tmp)}
        self.assertEqual(sorted(locks), ["acceptance.lock", "merge.lock"])
        self.assertTrue(locks["merge.lock"]["stale"])
        self.assertFalse(locks["acceptance.lock"]["stale"])


class SmallParsersTest(unittest.TestCase):
    def test_summarize_checks(self):
        ok = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}
        skipped = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"}
        running = {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}
        failed = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}
        self.assertEqual(ks.summarize_checks([]), "none")
        self.assertEqual(ks.summarize_checks(None), "none")
        self.assertEqual(ks.summarize_checks([skipped]), "none")
        self.assertEqual(ks.summarize_checks([ok, skipped]), "green")
        self.assertEqual(ks.summarize_checks([ok, running]), "pending")
        self.assertEqual(ks.summarize_checks([ok, running, failed]), "red")
        self.assertEqual(ks.summarize_checks([{"__typename": "StatusContext", "state": "SUCCESS"}]), "green")
        self.assertEqual(ks.summarize_checks([{"__typename": "StatusContext", "state": "PENDING"}]), "pending")
        self.assertEqual(ks.summarize_checks([{"__typename": "StatusContext", "state": "ERROR"}]), "red")
        self.assertEqual(ks.summarize_checks([{"status": "COMPLETED", "conclusion": "CANCELLED"}]), "red")

    def test_summarize_pipeline(self):
        for status, expected in (("success", "green"), ("SUCCESS", "green"), ("failed", "red"), ("CANCELED", "red"),
                                 ("running", "pending"), ("PENDING", "pending"), ("manual", "pending"),
                                 (None, "none"), ("skipped", "none")):
            self.assertEqual(ks.summarize_pipeline(status), expected, status)

    def test_parse_worktrees(self):
        text = ("worktree /w/demo\nHEAD aaa\nbranch refs/heads/main\n\n"
                "worktree /w/demo-issue-7\nHEAD bbb\nbranch refs/heads/feat/seven\n\n"
                "worktree /w/demo-review-9\nHEAD ccc\ndetached\n")
        entries = ks.parse_worktrees(text)
        self.assertEqual([e["path"] for e in entries], ["/w/demo", "/w/demo-issue-7", "/w/demo-review-9"])
        self.assertEqual([e["branch"] for e in entries], ["main", "feat/seven", None])
        self.assertEqual(entries[1]["head"], "bbb")

    def test_remote_host(self):
        for url, host in (("git@git.example.org:acme/api.git", "git.example.org"),
                          ("ssh://git@gitlab.example.com:2222/g/p.git", "gitlab.example.com"),
                          ("https://user:tok@gitlab.com/g/p.git", "gitlab.com"),
                          ("https://github.com/o/r", "github.com"), ("", "")):
            self.assertEqual(ks.remote_host(url), host, url)

    def test_issue_refs(self):
        self.assertEqual(ks.issue_refs("feat: x (#12)", "Closes #34\nSee #12 and PR!5", "feat/x"), [12, 34])
        self.assertEqual(ks.issue_refs("t", "", "issue-9"), [9])
        self.assertEqual(ks.issue_refs("t", "", "codex/issue-33-eu-checkout"), [33])
        self.assertEqual(ks.issue_refs("t", "tissue-4 and a#5 and url/#6", "reissue-3"), [])
        self.assertEqual(ks.issue_refs("feat: x (#12)", "Closes #34\nSee #12 and PR!5\nOut of scope: #20", "feat/x"), [12, 34])
        self.assertEqual(ks.issue_refs("t", None, "feat/x"), [])

    def test_issue_refs_count_the_branch_every_number_of_the_title_and_the_keywords_of_the_description(self):
        refs = ks.issue_refs
        self.assertEqual(refs("fix: cart (#12, #13)", "", "feat/x"), [12, 13])  # a title is short: every #N in it
        self.assertEqual(refs("t", "", "feat/issue_21-cart"), [21])
        self.assertEqual(refs("t", "", "issue/5"), [5])
        for keyword in ("close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved", "ref", "refs", "references",
                        "Closes", "FIXES", "Resolved", "References", "REFS"):
            with self.subTest(keyword):
                self.assertEqual(refs("t", f"{keyword} #7", "feat/x"), [7])
                self.assertEqual(refs("t", f"Intro line\n\n{keyword}: #7\nand more", "feat/x"), [7])  # an optional colon

    def test_a_list_after_a_keyword_counts_every_number_on_its_line(self):
        refs = ks.issue_refs
        self.assertEqual(refs("t", "Closes #12, #13 and #14", "b"), [12, 13, 14])
        self.assertEqual(refs("t", "Fixes #12 #13", "b"), [12, 13])
        self.assertEqual(refs("t", "Resolves: #12,#13, and #14.", "b"), [12, 13, 14])
        self.assertEqual(refs("t", "refs #1 and #2 and #3", "b"), [1, 2, 3])
        self.assertEqual(refs("t", "Closes #12, and the rest of #99", "b"), [12])  # the list ends at the first word that is no separator
        self.assertEqual(refs("t", "Closes #12\n#13", "b"), [12])  # a list stays on its line
        self.assertEqual(refs("t", "Closes #12abc and #13", "b"), [])  # not a number

    def test_a_bare_number_in_the_description_is_prose_and_does_not_count(self):
        for body in ("Out of scope: #20", "See #12 and PR!5", "Related to #20, #21", "Not closing #20 here", "prefix #5, disclose #6, href #7",
                     "Closes owner/other#8", "Closes https://h/o/r/issues/9", "Follow-up in #30: closes nothing", "#14 is the reason",
                     "Closed.\n\n#15", "Closes the gap (#16)"):
            with self.subTest(body):
                self.assertEqual(ks.issue_refs("t", body, "feat/x"), [])


class ConfigTest(unittest.TestCase):
    def test_parse_env_ignores_comments_and_quotes(self):
        env = ks.parse_env("# comment\n\nPROJECT_NAME=demo\nREPO = 'acme/demo'\nMILESTONE=\"M 1\"\nnot a pair\n")
        self.assertEqual(env, {"PROJECT_NAME": "demo", "REPO": "acme/demo", "MILESTONE": "M 1"})

    def test_project_from_env_normalizes(self):
        project = ks.project_from_env({"PROJECT_NAME": "demo", "REPO": "acme/demo", "HOST_CLI": "glab", "MILESTONE": "none",
                                       "LOCK_MAX": "TODO", "REPO_PATH": "/x/demo"}, "demo-file")
        self.assertEqual((project.name, project.host_cli, project.pr_abbr, project.milestone, project.lock_max),
                         ("demo", "glab", "MR", "", 120))
        self.assertEqual(ks.project_from_env({"MILESTONE": "M1"}, "stem").milestone, "M1")
        self.assertEqual(ks.project_from_env({}, "stem").name, "stem")

    def test_project_from_env_reads_the_intake_keys_with_defaults(self):
        bare = ks.project_from_env({}, "stem")
        self.assertEqual((bare.inbox_issue, bare.inbox_label, bare.bundle_label, bare.tier_labels),
                         ("", "inbox", "bundle", ("tier:1", "tier:2", "tier:3")))
        project = ks.project_from_env({"INBOX_ISSUE": "34", "INBOX_LABEL": "findings", "BUNDLE_LABEL": "class",
                                       "TIER_1_LABEL": "p0", "TIER_2_LABEL": "TODO"}, "stem")
        self.assertEqual((project.inbox_issue, project.inbox_label, project.bundle_label, project.tier_labels),
                         ("34", "findings", "class", ("p0", "tier:2", "tier:3")))
        self.assertEqual(ks.project_from_env({"INBOX_ISSUE": "TODO"}, "stem").inbox_issue, "")
        self.assertEqual(ks.project_from_env({"INBOX_ISSUE": "#34"}, "stem").inbox_issue, "")  # the number only


class IntakeTest(unittest.TestCase):
    project = ks.project_from_env({}, "demo")

    def test_open_lines_are_the_unticked_checkbox_lines(self):
        comments = [c("- [ ] wrong spelling | Mieter | Mieterr | abc | PR #12\n- [x] done | x | y | def | PR #13 → bundle #40"),
                    c("Triage run 2026-11-01: 1 handled"),
                    c("  - [ ] indented\n* [ ] star bullet\n[ ] no bullet\n- [ ]no space\n- [ ]\ntext - [ ] inside"), "- [ ] plain string"]
        self.assertEqual(ks.count_open_lines(comments), 5)
        self.assertEqual(ks.count_open_lines([]), 0)
        self.assertEqual(ks.count_open_lines(None), 0)

    def test_counts_per_tier_bundles_and_none_without_the_inbox(self):
        issues = [{"number": 1, "labels": ["inbox"]}, {"number": 2, "labels": ["tier:1"]},
                  {"number": 3, "labels": ["tier:2", "bundle", "task"]}, {"number": 4, "labels": ["tier:3", "tier:2"]},
                  {"number": 5, "labels": ["tier:3"]}, {"number": 6, "labels": ["task"]}, {"number": 7, "labels": []}]
        counts = ks.intake_counts(issues, self.project)
        self.assertEqual(counts["bundles"], 1)
        self.assertEqual(counts["tiers"], {"tier:1": 1, "tier:2": 2, "tier:3": 1, "none": 2})
        self.assertEqual(ks.intake_counts([], self.project)["tiers"], {"tier:1": 0, "tier:2": 0, "tier:3": 0, "none": 0})

    def test_lines_say_not_set_up_for_what_the_project_lacks(self):
        full = {"days": 7, "created": 12, "closed": 5, "inbox": {"issue": 34, "open_lines": 7}, "bundles": 3,
                "tiers": {"tier:1": 2, "tier:2": 9, "tier:3": 14, "none": 3}, "not_set_up": []}
        self.assertEqual(ks.intake_lines(full), ["issues created 12, closed 5 in the last 7 days", "inbox #34: 7 open lines",
                                                  "bundles: 3 open", "tiers (open): tier:1 2, tier:2 9, tier:3 14, none 3"])
        bare = {"days": 7, "created": 0, "closed": 0, "inbox": None, "bundles": None, "tiers": None,
                "not_set_up": ["inbox", "bundles", "tiers"]}
        self.assertEqual(ks.intake_lines(bare)[1:], ["inbox: not set up", "bundles: not set up", "tiers: not set up"])
        failed = {**bare, "created": None, "closed": None, "not_set_up": []}
        self.assertEqual(ks.intake_lines(failed), ["issues created ?, closed ? in the last 7 days", "inbox: ?", "bundles: ? open", "tiers: ?"])
        one = {**full, "inbox": {"issue": 34, "open_lines": 1}}
        self.assertIn("inbox #34: 1 open line", ks.intake_lines(one))
        self.assertNotIn("lines", ks.intake_lines(one)[1])

    def test_a_name_that_is_a_whole_file_name_selects_that_project_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            briefs = Path(tmp) / "briefs"
            briefs.mkdir()
            for stem, name in (("shop", "Shop"), ("shop-site", "Shop website"), ("shopping", "kitshopping"), ("billing", "billing")):
                (briefs / f"{stem}.env").write_text(f"PROJECT_NAME={name}\nREPO=acme/{stem}\n")
            stems = lambda *names: [p.stem for p in ks.load_projects(Path(tmp), names)]
            self.assertEqual(stems("shop"), ["shop"])  # not shop-site, not shopping: the file name is the exact one
            self.assertEqual(stems("SHOP"), ["shop"])
            self.assertEqual(stems("shop-site"), ["shop-site"])
            self.assertEqual(stems("shop", "billing"), ["billing", "shop"])
            self.assertEqual(stems("sho"), ["shop-site", "shop", "shopping"])  # a part of a name still matches by part
            self.assertEqual(stems("shop-", "bill"), ["billing", "shop-site"])
            self.assertEqual(stems("shop", "shop-site"), ["shop-site", "shop"])
            self.assertEqual(stems("Shop website"), [])  # PROJECT_NAME is not what is matched
            self.assertEqual(stems("nothing"), [])

    def test_load_projects_filters_by_file_name_and_honors_config_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            briefs = Path(tmp) / "briefs"
            briefs.mkdir()
            for stem in ("acme-web", "acme-api", "billing"):
                (briefs / f"{stem}.env").write_text(f"PROJECT_NAME={stem}\nREPO=acme/{stem}\n")
            (briefs / "notes.txt").write_text("PROJECT_NAME=ignored\n")
            self.assertEqual([p.name for p in ks.load_projects(Path(tmp))], ["acme-api", "acme-web", "billing"])
            self.assertEqual([p.name for p in ks.load_projects(Path(tmp), ["acme"])], ["acme-api", "acme-web"])
            self.assertEqual([p.name for p in ks.load_projects(Path(tmp), ["WEB", "bill"])], ["acme-web", "billing"])
            self.assertEqual(ks.load_projects(Path(tmp), ["nothing"]), [])
            old = os.environ.get("PROJECT_KIT_CONFIG")
            os.environ["PROJECT_KIT_CONFIG"] = tmp
            try:
                self.assertEqual(ks.config_root(), Path(tmp))
            finally:
                if old is None:
                    del os.environ["PROJECT_KIT_CONFIG"]
                else:
                    os.environ["PROJECT_KIT_CONFIG"] = old


class KitCopiesTest(unittest.TestCase):
    """collect_kit and kit_line against a throwaway kit checkout: one commit, then edits in every directory of the kit."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.kit = self.base / "kit"
        self.kit.mkdir()
        git("init", "-q", "-b", "main", str(self.kit))
        self.paths = ("kit/common/AGENTS.md", "kit/common/Makefile", "kit/github/repo/ci.yaml", "kit/gitlab/repo/ci.yml",
                      "kit/github/protect.sh", "kit/gitlab/cli.md", "kit/global/README.md", "README.md")
        for rel in self.paths:
            self.put(rel, "one\n")
        self.first = self.commit("one")

    def put(self, rel, text):
        path = self.kit / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        git("add", "-A", cwd=self.kit)
        git("commit", "-q", "-m", message, cwd=self.kit)
        return subprocess.run(["git", "-C", str(self.kit), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def collect(self, host_cli="gh", synced=None, kit_path=None):
        env = {"HOST_CLI": host_cli}
        if synced is not None:
            env["KIT_SYNCED"] = synced
        notes = []
        return ks.collect_kit(ks.project_from_env(env, "demo"), notes, kit_path=kit_path or self.kit), notes

    def test_a_project_file_without_the_key_has_no_commit_recorded_and_costs_no_git_call(self):
        for synced in (None, "", "TODO"):
            with self.subTest(synced=synced):
                kit, notes = self.collect(synced=synced, kit_path=self.base / "missing")  # git would fail here
                self.assertEqual((kit["state"], kit["synced"], kit["files"], notes), ("not_recorded", "", [], []))
        self.assertEqual(ks.kit_line(kit), "kit: sync commit not recorded (fill-brief.py synced demo --commit <rev>)")

    def test_copies_are_in_sync_when_nothing_they_come_from_changed(self):
        self.put("README.md", "two\n")  # not copied
        self.put("kit/global/README.md", "two\n")  # not copied
        head = self.commit("two")
        for synced in (head, head[:7], head.upper(), self.first):
            with self.subTest(synced=synced):
                kit, notes = self.collect(synced=synced)
                self.assertEqual((kit["state"], kit["files"], notes), ("in_sync", [], []))
                self.assertEqual(ks.kit_line(kit), f"kit: copies in sync with {synced[:7]}")

    def test_only_the_files_a_project_of_that_host_copies_count(self):
        for rel in self.paths:
            self.put(rel, "two\n")
        self.commit("two")
        github, _ = self.collect("gh", self.first)
        self.assertEqual((github["state"], github["paths"]), ("changed", ["kit/common", "kit/github/repo"]))
        self.assertEqual(github["files"], ["kit/common/AGENTS.md", "kit/common/Makefile", "kit/github/repo/ci.yaml"])
        self.assertEqual(ks.kit_line(github), f"kit: 3 copied files changed since {self.first[:7]}: "
                                              "kit/common/AGENTS.md, kit/common/Makefile, kit/github/repo/ci.yaml")
        gitlab, _ = self.collect("glab", self.first)
        self.assertEqual(gitlab["paths"], ["kit/common", "kit/gitlab/repo"])
        self.assertEqual(gitlab["files"], ["kit/common/AGENTS.md", "kit/common/Makefile", "kit/gitlab/repo/ci.yml"])
        other, _ = self.collect("bogus", self.first)  # no host directory to compare
        self.assertEqual((other["paths"], other["files"]), (["kit/common"], ["kit/common/AGENTS.md", "kit/common/Makefile"]))

    def test_the_copied_paths_are_one_list_that_fill_brief_update_reads_too(self):
        self.assertEqual(ks.kit_copy_paths("gh"), ["kit/common", "kit/github/repo"])
        self.assertEqual(ks.kit_copy_paths("glab"), ["kit/common", "kit/gitlab/repo"])
        self.assertEqual(ks.kit_copy_paths("bogus"), ["kit/common"])
        for host_cli in ("gh", "glab", "bogus"):
            with self.subTest(host_cli=host_cli):
                self.assertEqual(self.collect(host_cli, self.first)[0]["paths"], ks.kit_copy_paths(host_cli))
        self.assertEqual(sorted(ks.KIT_HOST_DIRS), ["gh", "glab"])  # `update` needs one of them, and names the host from the directory

    def test_one_file_is_singular_and_only_the_changes_since_the_recorded_commit_count(self):
        self.put("kit/common/AGENTS.md", "two\n")
        second = self.commit("two")
        self.put("kit/common/Makefile", "three\n")
        self.commit("three")
        kit, _ = self.collect(synced=second)
        self.assertEqual(ks.kit_line(kit), f"kit: 1 copied file changed since {second[:7]}: kit/common/Makefile")

    def test_the_text_names_the_first_eight_files_and_counts_the_rest_while_the_json_has_all(self):
        for number in range(12):
            self.put(f"kit/common/docs/f{number:02d}.md", "x\n")
        self.commit("many")
        kit, _ = self.collect(synced=self.first)
        self.assertEqual(len(kit["files"]), 12)
        shown = ", ".join(f"kit/common/docs/f{number:02d}.md" for number in range(8))
        self.assertEqual(ks.kit_line(kit), f"kit: 12 copied files changed since {self.first[:7]}: {shown}, +4 more")

    def test_a_name_with_spaces_or_letters_beyond_ascii_and_a_rename_come_through_whole(self):
        self.put("kit/common/my file \u00e9.md", "x\n")
        git("mv", "kit/common/Makefile", "kit/common/Build.mk", cwd=self.kit)
        self.commit("odd")
        kit, _ = self.collect(synced=self.first)
        self.assertEqual(kit["files"], ["kit/common/Build.mk", "kit/common/Makefile", "kit/common/my file \u00e9.md"])

    def test_uncommitted_edits_of_the_kit_are_not_counted(self):
        self.put("kit/common/AGENTS.md", "edited, not committed\n")
        self.assertEqual(self.collect(synced=self.first)[0]["state"], "in_sync")

    def test_a_commit_the_kit_checkout_does_not_have_is_said_so_without_a_note(self):
        blob = subprocess.run(["git", "-C", str(self.kit), "rev-parse", "HEAD:README.md"], capture_output=True, text=True, check=True).stdout.strip()
        for synced in ("deadbeef", "d" * 40, blob, "main", "HEAD", "../x"):
            with self.subTest(synced=synced):
                kit, notes = self.collect(synced=synced)
                self.assertEqual((kit["state"], kit["files"], notes), ("unknown_commit", [], []))
        kit, _ = self.collect(synced="deadbeef")
        self.assertEqual(ks.kit_line(kit), "kit: sync commit deadbeef not found in the kit checkout (fill-brief.py synced demo --commit <rev>)")

    def test_a_failing_git_is_a_note_and_the_state_unavailable(self):
        kit, notes = self.collect(synced=self.first, kit_path=self.base / "missing")
        self.assertEqual((kit["state"], kit["files"]), ("unavailable", []))
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("kit copies not compared: git:"), notes)
        self.assertEqual(ks.kit_line(kit), "")  # the note says it, not a line of its own
        for failure in (ks.ToolError("git: fatal: not a git repository"), ks.ToolError("git rev-parse --verify timed out after 45s"),
                        ks.ToolError("git not found")):
            with self.subTest(failure=str(failure)), mock.patch.object(ks, "run_cmd", side_effect=failure):
                kit, notes = self.collect(synced=self.first)
                self.assertEqual((kit["state"], notes), ("unavailable", [f"kit copies not compared: {failure}"]))

    def test_the_kit_line_is_information_and_never_something_that_needs_the_owner(self):
        quiet = project_result(prs=[pr(1, "round")], issues=[issue(2)])
        busy = project_result(prs=[pr(1, "not_merged", "Not merged: waiting")], issues=[issue(2, blocked=True)])
        for state in ("not_recorded", "unknown_commit", "in_sync", "changed", "unavailable"):
            kit = {"state": state, "synced": "a" * 40, "paths": ["kit/common"], "files": ["kit/common/AGENTS.md"], "record": "fill-brief.py synced demo --commit <rev>"}
            with self.subTest(state=state):
                self.assertEqual(ks.needs_you([{**quiet, "kit": kit}]), [])
                self.assertEqual(ks.needs_you([{**busy, "kit": kit}]), ks.needs_you([busy]))

    def test_the_line_ends_the_project_block_and_a_missing_or_unavailable_state_has_none(self):
        in_sync = {"state": "in_sync", "synced": "a" * 40, "paths": [], "files": [], "record": ""}
        self.assertTrue(ks.render_text([rendered(kit=in_sync)], []).endswith("  Issues: none open\n  kit: copies in sync with aaaaaaa\n\nNeeds you: nothing\n"))
        for kit in (None, {**in_sync, "state": "unavailable"}):
            self.assertNotIn("kit:", ks.render_text([rendered(kit=kit)], []))
        self.assertNotIn("kit:", ks.render_text([{key: value for key, value in rendered().items() if key != "kit"}], []))  # a result without the key


def project_result(**extra):
    base = {"name": "demo", "pr_abbr": "PR", "milestone": None, "errors": [], "prs": [], "issues": [], "worktrees": [],
            "locks": [], "prs_ok": True, "issues_ok": True}
    base.update(extra)
    return base


def issue(number, title="t", labels=None, **flags):
    merged = {"pr": False, "blocked": False, "question": False, "in_progress": False, "note": ""}
    merged.update(flags)
    return {"number": number, "title": title, "url": f"https://h/i/{number}", "flags": merged, "checked": True,
            "labels": labels or []}


def pr(number, kind="none", line="", **extra):
    base = {"number": number, "title": f"pr {number}", "url": f"https://h/p/{number}", "parked": False,
            "marker": {"kind": kind, "round": None, "line": line, "url": ""}}
    base.update(extra)
    return base


def worktree(number, **extra):
    base = {"name": f"demo-issue-{number}", "path": f"/w/demo-issue-{number}", "kind": "issue", "number": number,
            "pr": None, "idle_hours": 1.0, "commit_age_hours": 1.0}
    base.update(extra)
    return base


class NeedsYouTest(unittest.TestCase):
    def kinds(self, *projects):
        return [(i["project"], i["kind"]) for i in ks.needs_you(projects)]

    def test_quiet_project_needs_nothing(self):
        self.assertEqual(ks.needs_you([project_result(prs=[pr(1, "round")], issues=[issue(2)])]), [])

    def test_blocked_issue_and_open_question_with_urls(self):
        items = ks.needs_you([project_result(issues=[issue(3, "blocked one", blocked=True, question=True, note="Blocked: owner decision needed"),
                                                      issue(4, "asks", question=True), issue(5)])])
        self.assertEqual([(i["kind"], i["url"]) for i in items], [("blocked", "https://h/i/3"), ("question", "https://h/i/4")])
        self.assertIn("Blocked: owner decision needed", items[0]["text"])

    def test_not_merged_with_reason_and_parked_label(self):
        items = ks.needs_you([project_result(prs=[pr(7, "not_merged", "Not merged: user check pending (owner)."),
                                                  pr(8, "round", parked=True), pr(9, "blocked", "Blocked: base missing")])])
        self.assertEqual([i["kind"] for i in items], ["not_merged", "pr_blocked", "parked"])
        self.assertIn("Not merged: user check pending (owner).", items[0]["text"])
        self.assertEqual(items[0]["url"], "https://h/p/7")

    def test_stale_lock_only_when_stale(self):
        lock = {"name": "merge.lock", "path": "/tmp/demo-merge.lock", "info": "5 2026-11-09T09:00:00Z", "age_minutes": 180,
                "stale": True, "note": "older than 120 minutes"}
        items = ks.needs_you([project_result(locks=[lock, {**lock, "name": "acceptance.lock", "stale": False}])])
        self.assertEqual([i["kind"] for i in items], ["stale_lock"])
        self.assertIn("merge.lock", items[0]["text"])

    def test_orphan_claim_needs_old_issue_worktree_without_pr(self):
        projects = project_result(worktrees=[worktree(1, idle_hours=30), worktree(2, idle_hours=30, pr=9), worktree(3, idle_hours=3),
                                             worktree(4, idle_hours=30, kind="review")])
        items = ks.needs_you([projects])
        self.assertEqual([(i["kind"], i["url"]) for i in items], [("orphan", "/w/demo-issue-1")])
        self.assertEqual(ks.needs_you([{**projects, "prs_ok": False}]), [])  # PR list unknown: no verdict

    def test_orphan_uses_idle_time_not_only_the_last_commit(self):
        fresh_claim = worktree(1, idle_hours=0.5, commit_age_hours=300)
        self.assertEqual(ks.needs_you([project_result(worktrees=[fresh_claim])]), [])

    def test_chain_ended_needs_a_milestone_no_pr_no_work_and_a_free_issue(self):
        t3 = ["tier:3"]
        base = dict(milestone="M1", issues=[issue(1, blocked=True, labels=t3), issue(2, "next one", labels=t3), issue(3, labels=t3)])
        items = ks.needs_you([project_result(**base)])
        self.assertEqual([i["kind"] for i in items], ["blocked", "chain_ended"])
        self.assertIn("#2 next one", items[1]["text"])
        self.assertEqual(self.kinds(project_result(**{**base, "milestone": None})), [("demo", "blocked")])
        self.assertNotIn(("demo", "chain_ended"), self.kinds(project_result(**{**base, "prs": [pr(10)]})))
        self.assertNotIn(("demo", "chain_ended"), self.kinds(project_result(**{**base, "worktrees": [worktree(2)]})))
        self.assertNotIn(("demo", "chain_ended"), self.kinds(project_result(**{**base, "issues": [issue(1, blocked=True), issue(2, pr=True)]})))
        self.assertNotIn(("demo", "chain_ended"), self.kinds(project_result(**{**base, "issues_ok": False})))

    def test_the_next_issue_is_picked_by_tier_and_never_the_inbox_or_an_untiered_one(self):
        issues = [issue(1, "inbox", labels=["inbox", "tier:1"]), issue(2, "untiered"), issue(3, "late", labels=["tier:3"]),
                  issue(4, "bundle", labels=["bundle", "tier:2"]), issue(9, "blocker", labels=["tier:2", "tier:1"]),
                  issue(5, "tier two", labels=["tier:2"])]
        (item,) = ks.needs_you([project_result(milestone="M1", issues=issues)])
        self.assertIn("4 open unblocked issue(s), next #9 blocker", item["text"])  # the most urgent label of an issue counts
        later = issues[:2] + [issue(3, "late", labels=["tier:3"]), issue(4, "bundle", labels=["bundle", "tier:2"]), issue(5, "tier two", labels=["tier:2"])]
        (item,) = ks.needs_you([project_result(milestone="M1", issues=later)])
        self.assertIn("next #4 bundle", item["text"])  # a bundle is an ordinary work item; ties go by number

    def test_issues_without_a_tier_end_the_chain_with_a_hint(self):
        (item,) = ks.needs_you([project_result(milestone="M1", issues=[issue(1, "inbox", labels=["inbox"]), issue(2, "plain")])])
        self.assertEqual(item["kind"], "chain_ended")
        self.assertIn("1 open unblocked issue(s) without a tier label, which are never picked", item["text"])
        self.assertIn("#2 plain", item["text"])
        self.assertEqual(ks.needs_you([project_result(milestone="M1", issues=[issue(1, "inbox", labels=["inbox"])])]), [])

    def test_the_tier_labels_of_a_project_file_are_the_ones_that_count(self):
        custom = dict(milestone="M1", tier_labels=["p0", "p1", "p2"], inbox_label="triage")
        issues = [issue(1, "p-one", labels=["p1"]), issue(2, "default name", labels=["tier:1"]), issue(3, "inbox", labels=["triage", "p0"])]
        (item,) = ks.needs_you([project_result(issues=issues, **custom)])
        self.assertIn("next #1 p-one", item["text"])

    def test_errors_are_listed_first_per_project(self):
        items = ks.needs_you([project_result(name="a", errors=["glab: 401 Unauthorized"], issues=[issue(1, blocked=True)]),
                              project_result(name="b", issues=[issue(2, question=True)])])
        self.assertEqual([(i["project"], i["kind"]) for i in items], [("a", "error"), ("a", "blocked"), ("b", "question")])


class MaintainerModeTest(unittest.TestCase):
    """MERGE_BY=maintainer: our open PRs wait for the maintainer and nothing here ever calls a session chain running."""

    def test_merge_by_defaults_to_session_and_only_maintainer_switches(self):
        self.assertEqual(ks.project_from_env({}, "s").merge_by, "session")
        self.assertEqual(ks.project_from_env({"MERGE_BY": "session"}, "s").merge_by, "session")
        self.assertEqual(ks.project_from_env({"MERGE_BY": " Maintainer "}, "s").merge_by, "maintainer")
        self.assertEqual(ks.project_from_env({"MERGE_BY": "TODO"}, "s").merge_by, "session")

    def test_foreign_authors_are_commits_by_anyone_but_us(self):
        own = {"me-login", "me@t.test", "Me"}
        ours = ("me-login", "me@t.test", "Me")
        self.assertEqual(ks.foreign_authors([ours, ours], own), [])
        self.assertEqual(ks.foreign_authors([ours, ("Maint", "m@x.test", "Maintainer"), ("maint", None, None)], own), ["Maint"])
        self.assertEqual(ks.foreign_authors([("", "ME@T.TEST", "other name")], own), [])  # any identifier matching is enough
        self.assertEqual(ks.foreign_authors([("b", None, None), ("A", None, None), ("a", None, None)], own), ["A", "b"])
        self.assertEqual(ks.foreign_authors([(None, "", "  ")], own), [])  # nobody to name: skipped
        self.assertEqual(ks.foreign_authors(None, own), [])

    def test_waiting_label_says_taken_over_before_anything_else(self):
        self.assertEqual(ks.waiting_label({"taken_over": True, "conflicts": True, "review": "APPROVED"}), "taken over by maintainer")
        self.assertEqual(ks.waiting_label({"conflicts": True, "review": "CHANGES_REQUESTED"}), "conflicts, changes requested")
        self.assertEqual(ks.waiting_label({"review": "approved"}), "approved")
        self.assertEqual(ks.waiting_label({"review": "REVIEW_REQUIRED"}), "review required")
        self.assertEqual(ks.waiting_label({"ci": "red", "review": ""}), "waiting")

    def test_an_open_pr_of_ours_is_not_a_running_chain_but_a_worktree_without_pr_is(self):
        base = dict(milestone="M1", merge_by="maintainer", issues=[issue(2, "next one"), issue(3, pr=True)],
                    prs=[pr(10, taken_over=True)], worktrees=[worktree(3, pr=10)])
        items = ks.needs_you([project_result(**base)])
        self.assertEqual([i["kind"] for i in items], ["chain_ended"])
        self.assertIn("nothing in progress, but 1 open unblocked issue(s), next #2 next one", items[0]["text"])
        self.assertNotIn("no open PR", items[0]["text"])
        working = {**base, "worktrees": [worktree(3, pr=10), worktree(2)]}
        self.assertEqual(ks.needs_you([project_result(**working)]), [])
        # the same data in session mode: an open PR is a running chain
        self.assertEqual(ks.needs_you([project_result(**{**base, "merge_by": "session"})]), [])

    def test_maintainer_markers_from_comments_are_never_read(self):
        result = project_result(merge_by="maintainer", prs=[pr(7, marker=None)])
        self.assertEqual(ks.needs_you([result]), [])


# ---------------------------------------------------------------------------------------------
# The outcome view (its evaluation is tested in tests/test_outcomes.py)
# ---------------------------------------------------------------------------------------------

ROADMAP = """## Outcomes

### checkout: A customer pays for the cart by card. [release-critical]

- #11 reconcile
- #12 requires #11 #15

### wishlist: A customer saves an item.

- hold until the checkout is released
"""
QUIET = {"pr": False, "pr_numbers": [], "blocked": False, "question": False, "in_progress": False, "note": ""}


def outcome_issue(number, state="open", labels=("outcome:checkout",), comments=None):
    return {"number": number, "title": f"issue {number}", "url": f"https://h/i/{number}", "state": state, "labels": list(labels),
            "comments": comments or [], "flags": dict(QUIET) if state == "open" else None}


def evaluated(issues, open_issues=(), roadmap=ROADMAP):
    return ks.outcomes.evaluate(ks.outcomes.parse(roadmap), {i["number"]: i for i in issues}, list(open_issues), source="origin/main:docs/roadmap.md")


def rendered(**extra):
    """A result as collect_project builds it (new_result), for render_text."""
    return {**ks.new_result(ks.project_from_env({"REPO": "a/b", "HOST_CLI": "gh", "MAIN_BRANCH": "main"}, "demo")),
            "prs_ok": True, "issues_ok": True, **extra}


def outcome_view(**extra):
    base = {"source": "origin/main:docs/roadmap.md", "label_prefix": "outcome:", "outcomes": [], "next": None, "skipped": [],
            "unassigned": [], "violations": []}
    base.update(extra)
    return base


def pick(number=12, title="Card payment", outcome="checkout", mode="implement"):
    return {"number": number, "title": title, "url": f"https://h/i/{number}", "outcome": outcome, "mode": mode, "children": [],
            "reason": "first workable issue of the first unfinished outcome"}


class OutcomeConfigTest(unittest.TestCase):
    def test_the_label_prefix_defaults_and_is_read_from_the_project_file(self):
        self.assertEqual(ks.project_from_env({}, "stem").outcome_label_prefix, "outcome:")
        self.assertEqual(ks.project_from_env({"OUTCOME_LABEL_PREFIX": "goal/"}, "stem").outcome_label_prefix, "goal/")
        self.assertEqual(ks.project_from_env({"OUTCOME_LABEL_PREFIX": "TODO"}, "stem").outcome_label_prefix, "outcome:")

    def test_the_accounts_whose_evidence_counts_are_listed_in_the_project_file_and_default_to_none(self):
        self.assertEqual(ks.project_from_env({}, "stem").evidence_authors, ())
        self.assertEqual(ks.project_from_env({"OUTCOME_EVIDENCE_AUTHORS": "TODO"}, "stem").evidence_authors, ())
        self.assertEqual(ks.project_from_env({"OUTCOME_EVIDENCE_AUTHORS": "owner"}, "stem").evidence_authors, ("owner",))
        self.assertEqual(ks.project_from_env({"OUTCOME_EVIDENCE_AUTHORS": "owner, Second-Dev  bot"}, "stem").evidence_authors,
                         ("owner", "Second-Dev", "bot"))

    def test_named_issues_are_every_number_the_section_mentions(self):
        queue = ks.outcomes.parse(ROADMAP + "- #20 check after #21 #22\n- ship together #30 #31\n- hold #40\n")
        self.assertEqual(ks.named_issues(queue), {11, 12, 15, 20, 21, 22, 30, 31, 40})
        self.assertEqual(ks.named_issues(ks.outcomes.parse("## Outcomes\n### checkout: x\n")), set())

    def test_states_are_open_or_closed_on_both_hosts(self):
        self.assertEqual([ks.normalize_state(s) for s in ("OPEN", "opened", "CLOSED", "closed", "", None)],
                         ["open", "open", "closed", "closed", "open", "open"])

    def test_a_result_without_a_section_has_no_outcomes_key_and_prints_no_block(self):
        self.assertNotIn("outcomes", ks.new_result(ks.project_from_env({}, "demo")))
        result = rendered(issues=[dict(issue(1), pr_numbers=[])])
        self.assertNotIn("Outcomes", ks.render_text([result], []))
        self.assertNotIn("Outcomes", ks.render_text([{**result, "outcomes": None}], []))


class OutcomeNeedsYouTest(unittest.TestCase):
    def items(self, view, **extra):
        return [(i["kind"], i["text"], i["url"]) for i in ks.needs_you([project_result(outcomes=view, **extra)])]

    def test_each_violation_is_a_rule_item_and_the_unassigned_issues_one_item(self):
        view = outcome_view(violations=[{"kind": "requires", "text": "#12 requires #11, but #12 is closed while #11 is open"},
                                        {"kind": "format", "text": "line 9: rule outside an outcome: x"}],
                            unassigned=[{"number": 30, "title": "Gift cards", "url": "https://h/i/30", "reason": "no outcome label"},
                                        {"number": 31, "title": "Coupons", "url": "https://h/i/31", "reason": "no outcome label"}])
        self.assertEqual(self.items(view), [
            ("rule", "requires: #12 requires #11, but #12 is closed while #11 is open", ""),
            ("rule", "format: line 9: rule outside an outcome: x", ""),
            ("unassigned", "2 open issue(s) without an outcome are never picked: assign them (/kit queue); first #30 Gift cards", "https://h/i/30")])

    def test_the_chain_ended_comes_from_the_pick_and_needs_no_pr_and_no_issue_worktree(self):
        view = outcome_view(next=pick(12, "Card payment", "checkout", "reconcile"))
        self.assertEqual(self.items(view), [("chain_ended", "nothing in progress, but next is #12 Card payment (checkout, reconcile)", "https://h/i/12")])
        self.assertEqual(self.items(view, prs=[pr(5)]), [])
        self.assertEqual(self.items(view, worktrees=[worktree(12)]), [])
        self.assertEqual(self.items(view, prs_ok=False), [])
        self.assertEqual([k for k, _, _ in self.items(view, worktrees=[worktree(4, kind="review")])], ["chain_ended"])  # a review checkout is no claim
        self.assertEqual(self.items({**view, "violations": [{"kind": "label", "text": "x"}]}, prs=[pr(5)]), [("rule", "label: x", "")])

    def test_without_a_pick_the_first_skipped_candidate_is_named(self):
        skipped = [{"outcome": "checkout", "number": 12, "title": "Card payment", "reason": "requires #11 (open)"},
                   {"outcome": "wishlist", "number": None, "title": "", "reason": "outcome held until the owner's word"}]
        self.assertEqual(self.items(outcome_view(skipped=skipped)), [("chain_ended", "nothing workable: checkout: #12 requires #11 (open)", "")])
        self.assertEqual(self.items(outcome_view(skipped=skipped[1:])),
                         [("chain_ended", "nothing workable: wishlist: outcome held until the owner's word", "")])

    def test_without_a_pick_and_nothing_skipped_every_outcome_is_done_and_nothing_is_reported(self):
        self.assertEqual(self.items(outcome_view()), [])

    def test_an_outcome_project_ignores_milestone_and_tiers_and_others_are_unchanged(self):
        free = [issue(1, "tiered", labels=["tier:1"]), issue(2, "plain")]
        self.assertEqual(self.items(outcome_view(), milestone="M1", issues=free), [])
        (item,) = ks.needs_you([project_result(milestone="M1", issues=free)])
        self.assertEqual(item["kind"], "chain_ended")
        self.assertIn("1 open unblocked issue(s), next #1 tiered", item["text"])
        # a project that works by outcomes but whose view failed (None) gets no pick by tier either
        self.assertEqual(ks.needs_you([project_result(milestone="M1", issues=free, outcomes=None)]), [])

    def test_the_new_kinds_sort_after_the_old_ones_and_before_chain_ended(self):
        view = outcome_view(next=pick(), violations=[{"kind": "order", "text": "x"}],
                            unassigned=[{"number": 3, "title": "t", "url": "", "reason": "no outcome label"}])
        items = ks.needs_you([project_result(outcomes=view, issues=[issue(9, blocked=True)], errors=["boom"])])
        self.assertEqual([i["kind"] for i in items], ["error", "blocked", "rule", "unassigned", "chain_ended"])

    def test_a_real_evaluation_feeds_needs_you(self):
        view = evaluated([outcome_issue(11, "closed"), outcome_issue(12), outcome_issue(15, "closed", labels=[])],
                         [{"number": 30, "title": "Gift cards", "url": "u", "labels": []}])
        self.assertEqual([(i["kind"], i["text"]) for i in ks.needs_you([project_result(outcomes=view)])],
                         [("unassigned", "1 open issue(s) without an outcome are never picked: assign them (/kit queue); first #30 Gift cards"),
                          ("chain_ended", "nothing in progress, but next is #12 issue 12 (checkout, implement)")])


class OutcomeTextTest(unittest.TestCase):
    def view(self):
        evidence = "Evidence for outcome checkout: passed\n- Evidence: https://h/c/1\n- Observed: the receipt shows Total 12.50"
        return evaluated([outcome_issue(11, "closed", comments=[{"body": evidence, "url": "u"}]), outcome_issue(12), outcome_issue(15),
                          outcome_issue(20, labels=["outcome:wishlist"])],
                         [{"number": 30, "title": "Gift cards", "url": "u", "labels": ["tier:3"]}])

    def test_the_block_lists_outcomes_their_issues_the_pick_and_what_was_skipped(self):
        self.assertEqual(ks.outcome_lines(self.view()), [
            "1. checkout [release-critical]  partially evidenced  #15 implement",
            "     #11    reconcile closed  evidence passed                               issue 11",
            "     #12    implement open    requires #15 (open)                           issue 12",
            "     #15    implement open    workable                                      issue 15",
            "2. wishlist  blocked  held until the checkout is released",
            "     #20    implement open    outcome held until the checkout is released   issue 20",
            "Next: #15 (checkout, implement)  issue 15",
            "Skipped (1)",
            "  checkout: #12 issue 12: requires #15 (open)",
            "Unassigned (1)",
            "  #30    Gift cards  [no outcome label]"])

    def test_a_passed_outcome_is_one_line_and_no_pick_says_none(self):
        done = "Evidence for outcome checkout: passed\n- Evidence: https://h/c/1\n- Observed: ok"
        view = evaluated([outcome_issue(n, "closed", comments=[{"body": done, "url": "u"}]) for n in (11, 12, 15)],
                         roadmap="## Outcomes\n\n### checkout: A customer pays. [release-critical]\n\n- #11 reconcile\n")
        self.assertEqual(ks.outcome_lines(view), ["1. checkout [release-critical]  passed  none", "Next: none"])

    def test_rules_unassigned_and_skipped_are_capped_at_five_each(self):
        many = [{"number": n, "title": f"t{n}", "url": "", "reason": "no outcome label"} for n in range(30, 37)]
        rules = [{"kind": "format", "text": f"rule {n}"} for n in range(7)]
        skipped = [{"outcome": "checkout", "number": n, "title": f"t{n}", "reason": "blocked"} for n in range(20, 27)]
        lines = ks.outcome_lines(outcome_view(unassigned=many, violations=rules, skipped=skipped))
        self.assertIn("Unassigned (7)", lines)
        self.assertIn("Rules (7)", lines)
        self.assertIn("Skipped (7)", lines)
        self.assertEqual(lines.count("... and 2 more"), 3)
        self.assertEqual(sum(line.startswith("  #3") for line in lines), 5)
        self.assertNotIn("rule 5", "\n".join(lines))

    def test_render_text_puts_the_block_before_the_issues_and_after_the_open_prs(self):
        result = rendered(issues=[dict(issue(12), pr_numbers=[])], prs=[pr(5, "round", ci="green", marker_label="Round 1", draft=False, branch="b")],
                          intake={"days": 7, "created": 1, "closed": 0, "inbox": None, "bundles": 0, "tiers": None,
                                  "not_set_up": ["inbox", "tiers"]}, outcomes=self.view())
        out = ks.render_text([result], [])
        self.assertLess(out.index("  PRs (1)"), out.index("  Outcomes (origin/main:docs/roadmap.md)\n"))
        self.assertLess(out.index("  Outcomes ("), out.index("  Issues (1)"))
        self.assertLess(out.index("  Issues (1)"), out.index("  Intake\n"))
        self.assertIn("    Next: #15 (checkout, implement)  issue 15\n", out)
        self.assertIn("    1. checkout [release-critical]  partially evidenced  #15 implement\n", out)


# ---------------------------------------------------------------------------------------------
# The compact decision of --next: the outcomes list and the preferred outcome
# ---------------------------------------------------------------------------------------------

TRIO = """## Outcomes

### checkout: A customer pays for the cart by card. [release-critical]

- #12 requires #11

### wishlist: A customer saves an item.

- #20 reconcile

### gifts: A customer sends a gift card.

- hold until the owner is back

### profile: A customer edits the profile.

### search: A customer finds an item.
"""
PROFILE_PASSED = [{"body": "Evidence for outcome profile: passed\n- Evidence: https://h/c/1\n- Observed: the profile shows the new name", "url": "u"}]
TOGETHER = """## Outcomes

### checkout: A customer pays.

- ship together #12 #13

### wishlist: A customer saves an item.
"""


def member(number, outcome, state="open", comments=None, **flags):
    """An issue of an outcome as the outcome view gets it; `flags` (blocked=True, ...) change an open issue's flags."""
    found = outcome_issue(number, state, labels=(f"outcome:{outcome}",), comments=comments)
    if state == "open":
        found["flags"] = {**QUIET, **flags}
    return found


def trio():
    return [member(11, "checkout", "closed"), member(12, "checkout"), member(20, "wishlist"), member(25, "gifts"),
            member(30, "profile", "closed", comments=PROFILE_PASSED), member(40, "search", blocked=True, note="Blocked: waiting for the index")]


EXCLUDED = "excluded: the issue just handled (--exclude-issue)"  # why --next passes over the issue given with --exclude-issue


def leftover_reason(number):
    """Why --next passes over an issue that has a branch `issue-N` and no worktree."""
    return f"leftover branch issue-{number} without a worktree"


def skipped_of(decision):
    return [(row["number"], row["outcome"], row["reason"]) for row in decision["skipped"]]


class NextDecisionTest(unittest.TestCase):
    def decide(self, issues, roadmap=TRIO, prefer=None, exclude=None, branches="", **extra):
        """compact_next over an evaluated outcome view; `branches`: what `git for-each-ref` answers."""
        project = ks.project_from_env({"REPO": "a/b", "HOST_CLI": "gh", "MAIN_BRANCH": "main"}, "demo")
        result = rendered(outcomes=evaluated(issues, roadmap=roadmap), picker_ok=True, **extra)
        with mock.patch.object(ks, "run_cmd", return_value=branches):
            return ks.compact_next(project, result, None, exclude, prefer)

    def test_the_outcomes_come_in_the_sections_order_with_state_counts_and_next_action(self):
        decision = self.decide(trio())
        self.assertEqual([(o["id"], o["status"], o["state"]) for o in decision["outcomes"]],
                         [("checkout", "not started", "in_progress"), ("wishlist", "not started", "not_started"), ("gifts", "blocked", "held"),
                          ("profile", "passed", "passed"), ("search", "blocked", "not_started")])
        self.assertEqual(decision["counts"]["outcomes"], 5)
        rows = {o["id"]: o for o in decision["outcomes"]}
        self.assertEqual(rows["checkout"], {"id": "checkout", "sentence": "A customer pays for the cart by card.", "release_critical": True,
                                            "status": "not started", "state": "in_progress", "open": 1, "closed": 1, "next": 12,
                                            "next_action": "#12 implement"})  # in progress because #11 is closed, though the status is still "not started"
        self.assertEqual((rows["wishlist"]["next"], rows["wishlist"]["next_action"], rows["wishlist"]["release_critical"]), (20, "#20 reconcile", False))
        self.assertEqual((rows["gifts"]["next"], rows["gifts"]["next_action"], rows["gifts"]["open"]), (None, "held until the owner is back", 1))
        self.assertEqual((rows["profile"]["open"], rows["profile"]["closed"], rows["profile"]["next_action"]), (0, 1, "none"))
        self.assertEqual((rows["search"]["next"], rows["search"]["next_action"]), (None, "#40: blocked: waiting for the index"))  # blocked stays in the status

    def test_an_open_pr_a_worktree_a_closed_issue_or_an_evidence_record_begin_an_outcome(self):
        def states(issues=None, **extra):
            return {o["id"]: o["state"] for o in self.decide(issues or trio(), **extra)["outcomes"]}

        self.assertEqual(states()["wishlist"], "not_started")
        self.assertEqual(states(prs=[pr(5, "round", refs=[99])])["wishlist"], "not_started")  # a PR that names no issue of the outcome
        self.assertEqual(states(prs=[pr(5, "round", refs=[20])])["wishlist"], "in_progress")
        self.assertEqual(states(worktrees=[worktree(20)])["wishlist"], "in_progress")
        self.assertEqual(states(worktrees=[worktree(20, kind="review")])["wishlist"], "not_started")  # a review checkout is no claim
        failed = "Evidence for outcome wishlist: failed\n- Blocker: none\n- Next action: none"
        issues = [member(20, "wishlist", comments=[{"body": failed, "url": "u"}])]
        self.assertEqual(self.decide(issues)["outcomes"][1]["state"], "in_progress")
        self.assertEqual(self.decide(issues)["outcomes"][1]["status"], "failed")
        self.assertEqual(states(prs=[pr(5, "round", refs=[25])])["gifts"], "held")  # a hold shows as held, begun or not

    def test_a_parked_pr_is_no_running_chain_but_an_unmarked_open_pr_is(self):
        parked = self.decide(trio(), prs=[pr(7, "none", refs=[], parked=True)])
        self.assertIsNone(parked["running"])  # only the owner releases it: no chain is at work on it
        self.assertEqual(parked["next"]["number"], 12)  # so the chain goes on past it
        self.assertEqual(self.decide(trio(), prs=[pr(7, "none", refs=[])])["running"], {"kind": "pr", "number": 7})
        both = self.decide(trio(), prs=[pr(6, "none", refs=[], parked=True), pr(7, "none", refs=[])])
        self.assertEqual(both["running"], {"kind": "pr", "number": 7})  # the parked one is passed over, not the other
        for kind in ("not_merged", "merged"):
            self.assertIsNone(self.decide(trio(), prs=[pr(7, kind, refs=[])])["running"])  # the markers of an ended session
        self.assertEqual(ks.running_chain(rendered(prs=[pr(7, "none", parked=True)], worktrees=[worktree(5)])), {"kind": "issue", "number": 5})  # a claim still counts

    def test_a_preferred_outcome_with_a_workable_issue_gives_the_pick(self):
        normal = self.decide(trio())
        self.assertEqual((normal["next"]["number"], normal["next"]["outcome"], normal["preferred"]), (12, "checkout", None))
        decision = self.decide(trio(), prefer="wishlist")
        self.assertEqual(decision["preferred"], {"id": "wishlist", "known": True, "used": True, "reason": ""})
        self.assertEqual(decision["next"], {"number": 20, "title": "issue 20", "url": "https://h/i/20", "mode": "reconcile", "outcome": "wishlist",
                                            "reason": "first workable issue of the preferred outcome wishlist"})
        self.assertEqual(set(decision["next"]), set(normal["next"]))  # the keys of the normal pick
        self.assertNotIn("stop", decision)
        self.assertNotIn("stop_issue", decision)
        again = self.decide(trio(), prefer="checkout")  # the outcome that is next anyway
        self.assertEqual((again["preferred"]["used"], again["next"]["number"]), (True, 12))

    def test_an_outcome_that_cannot_be_used_leaves_the_normal_pick_and_says_why(self):
        normal = self.decide(trio())["next"]
        for outcome_id, reason in (("nope", "no outcome nope in the Outcomes section"), ("profile", "the outcome has passed"),
                                   ("gifts", "the outcome is on hold until the owner is back"),
                                   ("search", "nothing workable: #40: blocked: waiting for the index")):
            with self.subTest(outcome_id):
                decision = self.decide(trio(), prefer=outcome_id)
                self.assertEqual(decision["preferred"], {"id": outcome_id, "known": outcome_id != "nope", "used": False, "reason": reason})
                self.assertEqual(decision["next"], normal)
        word = self.decide(trio(), TRIO.replace("- hold until the owner is back", "- hold"), prefer="gifts")  # a hold without a condition
        self.assertEqual(word["preferred"]["reason"], "the outcome is on hold until the owner's word")

    def test_a_leftover_branch_and_the_excluded_issue_are_passed_over_for_a_preferred_pick_too(self):
        # #20 is the preferred outcome's only workable issue: it is passed over, the preference cannot be used, the normal pick stands
        excluded = self.decide(trio(), prefer="wishlist", exclude=20)
        self.assertEqual((excluded["next"]["number"], excluded["next"]["outcome"]), (12, "checkout"))
        self.assertEqual(excluded["preferred"], {"id": "wishlist", "known": True, "used": False, "reason": "nothing workable: #20: " + EXCLUDED})
        self.assertEqual(skipped_of(excluded), [(20, "wishlist", EXCLUDED)])
        leftover = self.decide(trio(), prefer="wishlist", branches="issue-20\nissue-3\nfeature/x")
        self.assertEqual((leftover["next"]["number"], leftover["preferred"]["used"]), (12, False))
        self.assertEqual(leftover["preferred"]["reason"], "nothing workable: #20: " + leftover_reason(20))
        self.assertEqual(skipped_of(leftover), [(20, "wishlist", leftover_reason(20))])
        self.assertEqual(leftover["counts"]["leftover_branches"], 1)
        for decision in (excluded, leftover):
            self.assertNotIn("stop", decision)
            self.assertNotIn("stop_issue", decision)
        # a second workable issue in the preferred outcome: the pick goes on to it and names the one it passed over
        two = trio() + [member(21, "wishlist")]
        goes_on = self.decide(two, prefer="wishlist", branches="issue-20")
        self.assertEqual((goes_on["preferred"], goes_on["next"]["number"], goes_on["next"]["reason"]),
                         ({"id": "wishlist", "known": True, "used": True, "reason": ""}, 21, "first workable issue of the preferred outcome wishlist"))
        self.assertEqual(skipped_of(goes_on), [(20, "wishlist", leftover_reason(20))])
        goes_on = self.decide(two, prefer="wishlist", exclude=20)
        self.assertEqual((goes_on["next"]["number"], skipped_of(goes_on)), (21, [(20, "wishlist", EXCLUDED)]))
        # neither the excluded nor the leftover issue is the pick: the normal pick of the preferred outcome stands, the excluded one is named
        elsewhere = self.decide(trio(), prefer="wishlist", exclude=12, branches="issue-12")
        self.assertEqual((elsewhere["next"]["number"], elsewhere["preferred"]["used"]), (20, True))
        self.assertEqual(skipped_of(elsewhere), [(12, "checkout", EXCLUDED)])  # the excluded issue is also a leftover: it counts once
        # the preference fails (an outcome on hold), the normal pick passes over the issue just handled
        fallback = self.decide(trio(), prefer="gifts", exclude=12)
        self.assertEqual((fallback["preferred"]["used"], fallback["next"]["number"]), (False, 20))
        self.assertEqual(skipped_of(fallback), [(12, "checkout", EXCLUDED)])

    def test_the_pick_passes_over_a_leftover_branch_like_a_blocked_issue_and_goes_on(self):
        decision = self.decide(trio(), branches="issue-12\nissue-3\nfeature/x")  # #12 would be the pick
        self.assertTrue(decision["picker_ok"])
        self.assertEqual((decision["next"]["number"], decision["next"]["outcome"], decision["next"]["reason"]),
                         (20, "wishlist", "first workable issue of outcome wishlist"))
        self.assertEqual(skipped_of(decision), [(12, "checkout", leftover_reason(12))])
        self.assertEqual((decision["counts"]["skipped"], decision["counts"]["leftover_branches"]), (1, 1))
        self.assertNotIn("stop", decision)
        self.assertNotIn("stop_issue", decision)
        behind = self.decide(trio(), branches="issue-20")  # a leftover branch behind the pick is no skip
        self.assertEqual((behind["next"]["number"], skipped_of(behind), behind["counts"]["leftover_branches"]), (12, [], 1))

    def test_the_pick_passes_over_the_issue_just_handled_and_names_it(self):
        decision = self.decide(trio(), exclude=12)
        self.assertEqual(decision["next"]["number"], 20)
        self.assertEqual(skipped_of(decision), [(12, "checkout", EXCLUDED)])
        self.assertEqual((decision["counts"]["skipped"], decision["counts"]["leftover_branches"]), (1, 0))
        both = self.decide(trio(), exclude=12, branches="issue-12")  # the exclusion is the reason that is named, the branch is still counted
        self.assertEqual((both["next"]["number"], skipped_of(both), both["counts"]["leftover_branches"]), (20, [(12, "checkout", EXCLUDED)], 1))
        self.assertEqual(self.decide(trio(), exclude=99)["next"]["number"], 12)  # an issue that is no candidate changes nothing

    def test_with_nothing_workable_left_there_is_no_pick_and_the_reasons_are_named(self):
        decision = self.decide(trio(), exclude=12, branches="issue-20")
        self.assertTrue(decision["picker_ok"])
        self.assertIsNone(decision["next"])
        self.assertEqual(skipped_of(decision), [(12, "checkout", EXCLUDED), (20, "wishlist", leftover_reason(20)),
                                                (None, "gifts", "outcome held until the owner is back"),
                                                (40, "search", "blocked: waiting for the index")])
        self.assertEqual(decision["counts"]["skipped"], 4)
        self.assertNotIn("stop", decision)

    def test_a_ship_together_pick_that_is_passed_over_is_named_and_the_pick_goes_on(self):
        issues = [member(12, "checkout", "closed"), member(13, "checkout"), member(20, "wishlist")]
        decision = self.decide(issues, TOGETHER, branches="issue-13")  # #13 finishes the group and has a leftover branch
        self.assertEqual(decision["next"]["number"], 20)
        self.assertEqual(skipped_of(decision), [(13, "checkout", leftover_reason(13))])
        self.assertEqual(self.decide(issues, TOGETHER, exclude=13)["next"]["number"], 20)

    def test_leftover_branches_are_counted_among_the_open_issues_of_the_outcomes(self):
        branches = "issue-12\nissue-20\nissue-11\nissue-25\nissue-999\nissue-12x\nfeature/issue-40\nmain"  # 11 is closed, 999 is no issue
        self.assertEqual(self.decide(trio(), branches=branches)["counts"]["leftover_branches"], 3)
        claimed = self.decide(trio(), branches=branches, worktrees=[worktree(20)])  # a branch with a worktree is a claim
        self.assertEqual(claimed["counts"]["leftover_branches"], 2)
        self.assertEqual(self.decide(trio())["counts"]["leftover_branches"], 0)

    def test_the_outcome_states_of_all_outcomes_are_counted_not_only_the_listed_ones(self):
        self.assertEqual(self.decide(trio())["counts"]["outcome_states"], {"passed": 1, "held": 1, "in_progress": 1, "not_started": 2})
        total = ks.NEXT_OUTCOMES + 1
        roadmap = "## Outcomes\n\n" + "".join(f"### o{n:02d}: Sentence {n}.\n\n" for n in range(1, total + 1))
        done = "Evidence for outcome o{:02d}: passed\n- Evidence: https://h/c/1\n- Observed: it works"
        issues = [member(n, f"o{n:02d}", "closed", comments=[{"body": done.format(n), "url": "u"}]) for n in range(1, total)]
        decision = self.decide(issues + [member(total, f"o{total:02d}")], roadmap)  # only the last outcome is unfinished
        self.assertEqual(len(decision["outcomes"]), ks.NEXT_OUTCOMES)
        self.assertEqual({o["state"] for o in decision["outcomes"]}, {"passed"})  # the listed rows say "every outcome has passed" ...
        self.assertEqual(decision["counts"]["outcome_states"], {"passed": total - 1, "held": 0, "in_progress": 0, "not_started": 1})  # ... the counts do not
        self.assertEqual(decision["next"]["number"], total)
        self.assertEqual(self.decide(issues, roadmap.rsplit("### ", 1)[0])["counts"]["outcome_states"],
                         {"passed": total - 1, "held": 0, "in_progress": 0, "not_started": 0})

    def test_preferred_says_whether_the_id_is_in_the_outcomes_section(self):
        for outcome_id, known in (("wishlist", True), ("profile", True), ("gifts", True), ("search", True), ("nope", False)):
            with self.subTest(outcome_id):
                preferred = self.decide(trio(), prefer=outcome_id)["preferred"]
                self.assertIs(preferred["known"], known)
        self.assertIsNone(self.decide(trio())["preferred"])

    def test_an_over_long_preferred_id_is_clipped_and_the_decision_stays_small(self):
        decision = self.decide(trio(), prefer="x" * 30000)
        self.assertEqual((decision["preferred"]["known"], decision["preferred"]["used"]), (False, False))
        self.assertEqual((len(decision["preferred"]["id"]), len(decision["preferred"]["reason"])), (ks.NEXT_TEXT, ks.NEXT_TEXT))
        self.assertTrue(decision["preferred"]["id"].startswith("xxx"))
        self.assertLess(len(json.dumps(decision)), 4000)
        known = self.decide(trio(), prefer="wishlist")
        self.assertEqual(known["preferred"]["id"], "wishlist")  # a real id is not changed

    def test_an_outcome_that_a_pr_description_only_mentions_is_not_started(self):
        def states(body, title="docs: tidy"):
            prs = [pr(5, "round", refs=ks.issue_refs(title, body, "docs/tidy"))]
            return {o["id"]: o["state"] for o in self.decide(trio(), prs=prs)["outcomes"]}

        self.assertEqual(states("Out of scope: #20")["wishlist"], "not_started")
        self.assertEqual(states("Closes #20")["wishlist"], "in_progress")
        self.assertEqual(states("", "feat: wishlist (#20)")["wishlist"], "in_progress")

    def test_a_partly_merged_ship_together_group_comes_before_a_preference(self):
        issues = [member(12, "checkout", "closed"), member(13, "checkout"), member(20, "wishlist")]
        normal = self.decide(issues, TOGETHER)["next"]
        self.assertEqual((normal["number"], normal["reason"]), (13, "finishes ship-together group #12 #13"))
        away = self.decide(issues, TOGETHER, prefer="wishlist")
        self.assertEqual(away["next"], normal)
        self.assertEqual(away["preferred"], {"id": "wishlist", "known": True, "used": False,
                                             "reason": "#13 finishes ship-together group #12 #13, which comes first"})
        own = self.decide(issues, TOGETHER, prefer="checkout")  # the group is the preferred outcome's own
        self.assertEqual((own["preferred"], own["next"]), ({"id": "checkout", "known": True, "used": True, "reason": ""}, normal))

    def test_the_skip_rules_of_the_outcome_view_hold_for_a_preferred_outcome(self):
        issues = [member(12, "checkout"), member(13, "checkout", blocked=True, note="Blocked: waiting for a key"), member(20, "wishlist")]
        decision = self.decide(issues, TOGETHER, prefer="checkout")  # #12 ships with #13, which is blocked: neither can be picked
        self.assertEqual((decision["preferred"]["used"], decision["next"]["number"]), (False, 20))
        self.assertTrue(decision["preferred"]["reason"].startswith("nothing workable: #12: ship together with #13, which is blocked"))
        required = [member(11, "checkout"), member(12, "checkout"), member(20, "wishlist")]
        picked = self.decide(required, TRIO, prefer="checkout")  # #12 requires #11 (open): the first workable issue is #11
        self.assertEqual((picked["preferred"]["used"], picked["next"]["number"]), (True, 11))

    def test_the_list_is_capped_clipped_and_counted(self):
        total = ks.NEXT_OUTCOMES + 7
        roadmap = "## Outcomes\n\n" + "".join(f"### o{n:02d}: {'A very long sentence. ' * 40}\n\n" for n in range(1, total + 1))
        issues = [member(n, f"o{n:02d}") for n in range(1, total + 1)]
        decision = self.decide(issues, roadmap)
        self.assertEqual(len(decision["outcomes"]), ks.NEXT_OUTCOMES)
        self.assertEqual(decision["counts"]["outcomes"], total)
        self.assertEqual((decision["outcomes"][0]["id"], decision["outcomes"][-1]["id"]), ("o01", f"o{ks.NEXT_OUTCOMES:02d}"))
        self.assertTrue(all(len(o["sentence"]) <= ks.NEXT_TEXT and len(o["next_action"]) <= ks.NEXT_TEXT for o in decision["outcomes"]))
        self.assertLess(len(json.dumps(decision)), 12000)
        last = self.decide(issues, roadmap, prefer=f"o{total:02d}")  # an outcome past the cap can still be preferred
        self.assertEqual((last["preferred"]["used"], last["next"]["number"]), (True, total))

    def test_a_preferred_reason_is_clipped(self):
        issues = [member(20, "wishlist", blocked=True, note="Blocked: " + "very long reason " * 40)]
        decision = self.decide(issues, TRIO, prefer="wishlist")
        self.assertFalse(decision["preferred"]["used"])
        self.assertLessEqual(len(decision["preferred"]["reason"]), ks.NEXT_TEXT)

    def test_a_project_that_does_not_work_by_outcomes_has_neither_list_nor_preference(self):
        for merge_by in ("session", "maintainer"):
            with self.subTest(merge_by=merge_by):
                project = ks.project_from_env({"REPO": "a/b", "HOST_CLI": "gh", "MAIN_BRANCH": "main", "MERGE_BY": merge_by}, "demo")
                result = rendered(picker_ok=True, merge_by=merge_by, issues=[dict(issue(3, labels=["tier:1"]), pr_numbers=[])])
                with mock.patch.object(ks, "run_cmd", return_value=""):
                    decision = ks.compact_next(project, result, None, None, "checkout")
                self.assertEqual((decision["order"], decision["next"]["number"]), ("tier" if merge_by == "session" else "maintainer", 3))
                self.assertEqual((decision["preferred"], decision["outcomes"]), (None, None))
                self.assertNotIn("outcomes", decision["counts"])
                self.assertNotIn("outcome_states", decision["counts"])
                self.assertNotIn("stop", decision)
                self.assertEqual(decision["counts"]["leftover_branches"], 0)

    def test_the_tier_pick_passes_over_a_leftover_branch_and_counts_it(self):
        project = ks.project_from_env({"REPO": "a/b", "HOST_CLI": "gh", "MAIN_BRANCH": "main"}, "demo")
        result = rendered(picker_ok=True, issues=[dict(issue(3, labels=["tier:1"]), pr_numbers=[]), dict(issue(4, labels=["tier:2"]), pr_numbers=[])])
        with mock.patch.object(ks, "run_cmd", return_value="issue-3\nissue-77\nfeature/x"):  # 77 is no candidate
            decision = ks.compact_next(project, result, None, None)
        self.assertEqual((decision["next"]["number"], decision["counts"]["leftover_branch"], decision["counts"]["leftover_branches"]), (4, 1, 1))
        self.assertNotIn("stop", decision)
        with mock.patch.object(ks, "run_cmd", return_value="issue-3"):
            decision = ks.compact_next(project, result, None, 4)  # the other candidate is the issue just handled
        self.assertEqual((decision["next"], decision["counts"]["leftover_branches"]), (None, 1))

    def test_without_an_outcome_view_the_preference_is_reported_as_unused(self):
        project = ks.project_from_env({"REPO": "a/b", "HOST_CLI": "gh", "MAIN_BRANCH": "main"}, "demo")
        result = rendered(outcomes=None, picker_ok=False, errors=["outcome issue list: gh: boom"])
        unused = {"id": "wishlist", "known": True, "used": False, "reason": "the outcome view is not available (see errors)"}  # not known to be wrong
        with mock.patch.object(ks, "run_cmd", return_value=""):
            decision = ks.compact_next(project, result, None, None, "wishlist")
            self.assertEqual((decision["order"], decision["picker_ok"], decision["next"], decision["outcomes"], decision["preferred"]),
                             ("outcomes", False, None, None, unused))
            self.assertIsNone(ks.compact_next(project, result, None, None)["preferred"])
        failing = rendered(outcomes=evaluated(trio()), picker_ok=True)  # the issue branches cannot be listed
        with mock.patch.object(ks, "run_cmd", side_effect=ks.ToolError("git: boom")):
            decision = ks.compact_next(project, failing, None, None, "wishlist")
        self.assertEqual((decision["picker_ok"], decision["next"], decision["outcomes"], decision["preferred"], decision["counts"]["errors"]),
                         (False, None, None, unused, 1))


class OutcomeOptionTest(unittest.TestCase):
    def test_outcome_needs_next_and_an_id(self):
        with tempfile.TemporaryDirectory() as config:
            env = {**os.environ, "PROJECT_KIT_CONFIG": config}
            for args in (("--outcome", "checkout"), ("--json", "--outcome", "checkout"), ("--picker", "--outcome", "checkout"),
                         ("--next", "--outcome", ""), ("--next", "--outcome", "  ")):
                with self.subTest(args=args):
                    proc = subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn("--outcome requires --next", proc.stderr)
                    self.assertEqual(proc.stdout, "")


class FakeOutcomeHost:
    """The host side of the outcome view without gh or glab: lists by label, lookups, notes, open issues."""

    def __init__(self, by_label, known=(), open_issues=(), notes=None, fail=()):
        self.by_label, self.known, self.open, self.notes, self.fail = by_label, {i["number"]: i for i in known}, list(open_issues), notes or {}, set(fail)
        self.looked_up, self.fetched = [], []

    def label_issues(self, label):
        if label in self.fail:
            raise ks.ToolError(f"gh: no answer for {label}")
        return [dict(i) for i in self.by_label.get(label, [])]

    def open_issues(self):
        if "open" in self.fail:
            raise ks.ToolError("gh: no open list")
        return self.open

    def find_issue(self, number):
        self.looked_up.append(number)
        if number in self.fail:
            raise ks.ToolError("gh: timed out")
        return dict(self.known[number]) if number in self.known else None

    def issue_comments(self, number):
        self.fetched.append(number)
        if ("notes", number) in self.fail:
            raise ks.ToolError("glab: 500")
        return self.notes[number]


class DroppedIssueTest(unittest.TestCase):
    RAW = {"number": 7, "title": "Gift wrap", "url": "https://h/i/7", "labels": [], "comments": []}

    def test_github_marks_an_issue_closed_as_not_planned_as_dropped_and_no_other(self):
        self.assertIn("stateReason", ks.GitHub.OUTCOME_FIELDS.split(","))
        host = ks.GitHub(ks.project_from_env({"REPO": "a/b"}, "demo"))
        for state, reason, dropped in (("CLOSED", "NOT_PLANNED", True), ("CLOSED", "not_planned", True), ("CLOSED", "COMPLETED", False),
                                       ("CLOSED", "", False), ("CLOSED", None, False), ("OPEN", "REOPENED", False), ("OPEN", "NOT_PLANNED", False)):
            found = host._outcome_issue({**self.RAW, "state": state, "stateReason": reason})
            self.assertEqual((found["state"], found["dropped"]), (ks.normalize_state(state), dropped), (state, reason))
        self.assertFalse(host._outcome_issue({**self.RAW, "state": "CLOSED"})["dropped"])  # an older answer without the field

    def test_gitlab_has_no_close_reason_so_a_closed_issue_stays_merged(self):
        found = ks.GitLab._outcome_issue({"iid": 7, "title": "Gift wrap", "web_url": "https://h/i/7", "state": "closed", "labels": [], "user_notes_count": 0})
        self.assertEqual(found["state"], "closed")
        self.assertFalse(found.get("dropped", False))


class CommentAuthorTest(unittest.TestCase):
    """The author of a comment is carried through on both hosts: only the project's own accounts write evidence."""

    def test_github_comments_carry_the_login_and_gitlab_notes_the_username(self):
        found = ks.GitHub._comments([{"body": "x", "createdAt": "2026-11-09T10:00:00Z", "url": "u", "author": {"login": "owner"}},
                                     {"body": "y", "createdAt": "2026-11-09T11:00:00Z", "url": "v", "author": None}])
        self.assertEqual([comment["author"] for comment in found], ["owner", ""])
        note = ks.GitLab._note({"id": 4, "body": "x", "created_at": "2026-11-09T10:00:00Z", "author": {"username": "owner"}})
        self.assertEqual((note["author"], note["url"]), ("owner", "#note_4"))
        self.assertEqual(ks.GitLab._note({"id": 5, "body": "x", "created_at": ""})["author"], "")

    def test_the_authenticated_login_comes_from_the_host_and_an_empty_answer_is_an_error(self):
        self.assertEqual(ks._login({"login": "owner"}, "login", "gh"), "owner")
        for answer in ({}, {"login": ""}, {"login": None}, None):
            with self.assertRaises(ks.ToolError, msg=repr(answer)):
                ks._login(answer, "login", "gh")

    def test_the_accepted_accounts_are_the_login_and_the_listed_ones_and_an_unknown_login_is_an_error_line(self):
        project = ks.project_from_env({"OUTCOME_EVIDENCE_AUTHORS": "second"}, "demo")

        class Host:
            def __init__(self, login):
                self.answer = login

            def login(self):
                if self.answer is None:
                    raise ks.ToolError("gh: not logged in")
                return self.answer

        errors = []
        self.assertEqual(ks.evidence_authors(Host("owner"), project, errors), {"owner", "second"})
        self.assertEqual(errors, [])
        self.assertIsNone(ks.evidence_authors(Host(None), project, errors))
        self.assertEqual(errors, ["outcome evidence authors: gh: not logged in"])


class OutcomeFetchTest(unittest.TestCase):
    project = ks.project_from_env({}, "demo")

    def fetch(self, host, roadmap=ROADMAP, picker=False):
        queue = ks.outcomes.parse(roadmap)
        errors, notes = [], []
        with ks.concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            started = ks.start_outcome_fetch(pool, host, self.project, queue)
            found = ks.finish_outcome_fetch(pool, host, queue, started, errors, notes, picker)
        return found, errors, notes

    def test_every_outcome_label_is_listed_and_only_what_no_list_holds_is_looked_up(self):
        host = FakeOutcomeHost({"outcome:checkout": [outcome_issue(11, "closed"), outcome_issue(12)],
                                "outcome:wishlist": [outcome_issue(20, labels=["outcome:wishlist"])]},
                               known=[outcome_issue(15, "closed", labels=[])], open_issues=[{"number": 12}])
        (issues, open_issues), errors, notes = self.fetch(host)
        self.assertEqual((errors, notes), ([], []))
        self.assertEqual(sorted(issues), [11, 12, 15, 20])
        self.assertEqual(host.looked_up, [15])  # #11 and #12 came with their label
        self.assertEqual(open_issues, [{"number": 12}])

    def test_an_unknown_number_is_a_missing_issue(self):
        (issues, _), errors, _ = self.fetch(FakeOutcomeHost({"outcome:checkout": [outcome_issue(11, "closed"), outcome_issue(12)]}))
        self.assertEqual(errors, [])
        self.assertEqual(issues[15]["missing"], True)
        self.assertNotIn("missing", issues[11])

    def test_picker_rejects_an_outcome_candidate_list_at_its_limit(self):
        issues = [outcome_issue(n) for n in range(1, ks.OUTCOME_LIMIT + 1)]
        found, errors, _ = self.fetch(FakeOutcomeHost({"outcome:checkout": issues}), picker=True)
        self.assertIsNone(found)
        self.assertEqual(len(errors), 1)
        self.assertIn("outcome issues outcome:checkout: may be incomplete", errors[0])

    def test_a_failed_call_is_an_error_line_and_leaves_the_view_out(self):
        for failing, line in (("outcome:wishlist", "outcome issues outcome:wishlist: gh: no answer for outcome:wishlist"),
                              ("open", "open issue list: gh: no open list"), (15, "outcome issue #15: gh: timed out")):
            with self.subTest(failing=failing):
                host = FakeOutcomeHost({"outcome:checkout": [outcome_issue(11, "closed")]}, known=[outcome_issue(15, "closed")], fail=[failing])
                found, errors, _ = self.fetch(host)
                self.assertIsNone(found)
                self.assertEqual(errors, [line])

    def test_a_malformed_answer_is_an_error_line_not_a_crash(self):
        class Odd(FakeOutcomeHost):
            def open_issues(self):
                return {}["title"]
        found, errors, _ = self.fetch(Odd({}))
        self.assertIsNone(found)
        self.assertEqual(errors, ["open issue list: KeyError: 'title'"])

    def test_notes_are_fetched_for_issues_that_have_some_open_ones_first_and_capped(self):
        listed = [dict(outcome_issue(n, "open" if n % 2 else "closed"), comments=None) for n in (11, 12, 13, 14)]
        host = FakeOutcomeHost({"outcome:checkout": listed}, known=[outcome_issue(15, "closed", labels=[])],
                               notes={n: [{"body": f"note {n}", "created": "", "url": ""}] for n in (11, 12, 13, 14)})
        original, ks.OUTCOME_NOTES_CAP = ks.OUTCOME_NOTES_CAP, 3
        try:
            (issues, _), errors, notes = self.fetch(host)
        finally:
            ks.OUTCOME_NOTES_CAP = original
        self.assertEqual(sorted(host.fetched), [11, 13, 14])  # the open ones (13, 11) first, then the newest closed one (14)
        self.assertIsNone(issues[12]["comments"])
        self.assertEqual(issues[11]["comments"][0]["body"], "note 11")
        self.assertEqual(notes, ["outcome issues: comments fetched for 3 of 4 issues that have some (capped)"])
        self.assertEqual(errors, [])

    def test_a_failed_notes_call_is_an_error_line_and_leaves_that_issue_unchecked(self):
        listed = [dict(outcome_issue(n), comments=None) for n in (11, 12)]
        host = FakeOutcomeHost({"outcome:checkout": listed}, known=[outcome_issue(15, "closed")],
                               notes={11: [], 12: []}, fail=[("notes", 12)])
        (issues, _), errors, _ = self.fetch(host)
        self.assertEqual(errors, ["outcome issue #12: glab: 500"])
        self.assertEqual((issues[11]["comments"], issues[12]["comments"]), ([], None))

    def test_flags_link_open_prs_and_issue_worktrees_and_stay_empty_where_nothing_is_known(self):
        issues = {11: outcome_issue(11, "closed"), 12: outcome_issue(12), 13: dict(outcome_issue(13), comments=None),
                  14: outcome_issue(14), 15: outcome_issue(15, comments=[{"body": "Blocked: spec is wrong"}])}
        prs = [{"number": 7, "refs": [12]}, {"number": 8, "refs": [11, 99]}]
        worktrees = [worktree(14, pr=9), worktree(15), {**worktree(13), "kind": "review"}]
        ks.outcome_flags(issues, prs, worktrees)
        self.assertIsNone(issues[11]["flags"])  # closed
        self.assertIsNone(issues[13]["flags"])  # comments not read
        self.assertEqual((issues[12]["flags"]["pr"], issues[12]["flags"]["pr_numbers"], issues[12]["flags"]["in_progress"]), (True, [7], False))
        self.assertEqual((issues[14]["flags"]["pr_numbers"], issues[14]["flags"]["in_progress"]), ([9], True))  # PR 9 comes from the worktree
        self.assertEqual((issues[15]["flags"]["pr"], issues[15]["flags"]["blocked"], issues[15]["flags"]["in_progress"]), (False, True, True))


# ---------------------------------------------------------------------------------------------
# End to end with fake CLIs
# ---------------------------------------------------------------------------------------------

FAKE_GH = '''#!{python}
import json, os, sys
args = sys.argv[1:]
repo = args[args.index("-R") + 1] if "-R" in args else ""
if os.environ.get("FAKE_CALL_LOG"):
    with open(os.environ["FAKE_CALL_LOG"], "a") as log:
        log.write(" ".join(args) + "\\n")
NOW = {now!r}
def ago(minutes):
    import datetime
    return (datetime.datetime.strptime(NOW, "%Y-%m-%dT%H:%M:%SZ") - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
ok = {{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}}
bad = {{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}}
def comment(body, minutes, author="me-login"):
    return {{"body": body, "createdAt": ago(minutes), "url": "https://gh/c", "author": {{"login": author}}}}
DATA = {{
  "acme/demo": {{
    "pr": [
      {{"number": 20, "title": "feat: eight", "headRefName": "feat/eight", "isDraft": False, "labels": [], "url": "https://gh/pull/20",
        "body": "Closes #8", "statusCheckRollup": [ok],
        "comments": [comment("Round 2 of at most 5 pushed (`abc`)", 5), comment("Round 1 of at most 5 pushed (`abb`)", 50)]}},
      {{"number": 21, "title": "fix: parked", "headRefName": "fix/parked", "isDraft": True, "labels": [{{"name": "parked"}}],
        "url": "https://gh/pull/21", "body": "", "statusCheckRollup": [ok, bad],
        "comments": [comment("Not merged: CI red for reasons outside the diff.\\n\\nState: CI red", 10)]}},
    ],
    "issue": [
      {{"number": 5, "title": "blocked issue", "labels": [{{"name": "tier:1"}}], "url": "https://gh/issues/5",
        "comments": [comment("Blocked: owner decision needed on the questions below.\\n\\n1. ...", 30)]}},
      {{"number": 6, "title": "asks a question", "labels": [{{"name": "tier:2"}}, {{"name": "bundle"}}], "url": "https://gh/issues/6",
        "comments": [comment("Questions before implementation. The rest is being implemented without them.", 30)]}},
      {{"number": 7, "title": "claimed long ago", "labels": [{{"name": "tier:3"}}], "url": "https://gh/issues/7", "comments": []}},
      {{"number": 8, "title": "has a pr", "labels": [{{"name": "tier:3"}}, {{"name": "task"}}], "url": "https://gh/issues/8", "comments": []}},
      {{"number": 9, "title": "answered", "labels": [], "url": "https://gh/issues/9",
        "comments": [comment("Blocked: x", 90), comment("## Owner decision\\n\\nGo ahead.", 60)]}},
      {{"number": 34, "title": "Findings inbox", "labels": [{{"name": "inbox"}}], "url": "https://gh/issues/34",
        "comments": [comment("- [ ] wrong spelling | Mieter | Mieterr | abc | PR #12\\n- [x] raw code | x | y | def | PR #13 -> bundle #40", 300),
                     comment("Triage run 2026-11-01: 2 open lines handled", 200),
                     comment("- [ ] ? | file:1 | z | 123 | PR #14\\n- [ ] flaky test | t | f | 124 | PR #14", 100)]}},
    ],
    "label_names": ["task", "bundle", "inbox", "tier:1", "tier:2", "tier:3"],
    "created": [{{"number": 41}}, {{"number": 40}}, {{"number": 39}}, {{"number": 34}}],
    "closed": [{{"number": 12}}, {{"number": 11}}],
  }},
  "acme/up": {{
    "pr": [
      {{"number": 30, "title": "feat: ours and approved", "headRefName": "feat/ours", "isDraft": False, "labels": [], "url": "https://gh/pull/30",
        "body": "Refs #11", "statusCheckRollup": [ok], "reviewDecision": "APPROVED", "mergeable": "MERGEABLE",
        "author": {{"login": "me-login", "name": "Me"}},
        "commits": [{{"authors": [{{"login": "me-login", "email": "me@t.test", "name": "Me"}}]}}]}},
      {{"number": 31, "title": "fix: ours, taken over", "headRefName": "fix/taken", "isDraft": False, "labels": [], "url": "https://gh/pull/31",
        "body": "", "statusCheckRollup": [ok, bad], "reviewDecision": "CHANGES_REQUESTED", "mergeable": "CONFLICTING",
        "author": {{"login": "me-login", "name": "Me"}},
        "commits": [{{"authors": [{{"login": "me-login", "email": "me@t.test", "name": "Me"}}]}},
                    {{"authors": [{{"login": "maint", "email": "maint@x.test", "name": "Maintainer"}}]}}]}},
      {{"number": 32, "title": "feat: somebody else's", "headRefName": "feat/else", "isDraft": False, "labels": [], "url": "https://gh/pull/32",
        "body": "", "statusCheckRollup": [ok], "reviewDecision": "", "mergeable": "MERGEABLE",
        "author": {{"login": "other", "name": "Other"}}, "commits": []}},
    ],
    "issue": [
      {{"number": 11, "title": "assigned to me", "labels": [], "url": "https://gh/issues/11", "comments": [],
        "assignees": [{{"login": "me-login"}}], "author": {{"login": "maint"}}}},
      {{"number": 12, "title": "opened by me, nobody assigned", "labels": [], "url": "https://gh/issues/12", "comments": [],
        "assignees": [], "author": {{"login": "me-login"}}}},
      {{"number": 13, "title": "opened by me, assigned to the maintainer", "labels": [], "url": "https://gh/issues/13", "comments": [],
        "assignees": [{{"login": "maint"}}], "author": {{"login": "me-login"}}}},
      {{"number": 14, "title": "somebody else's", "labels": [], "url": "https://gh/issues/14", "comments": [],
        "assignees": [], "author": {{"login": "other"}}}},
    ],
  }},
  "acme/empty": {{"pr": [], "issue": [
      {{"number": 1, "title": "next in line", "labels": [], "url": "https://gh/issues/1", "comments": []}}]}},
  "acme/shop": {{
    "pr": [{{"number": 50, "title": "docs: tidy" if os.environ.get("FAKE_SHOP_PR_BODY") else "feat: wishlist page (#20)",
             "headRefName": "feat/wishlist", "isDraft": False, "labels": [],
             "url": "https://gh/pull/50", "body": os.environ.get("FAKE_SHOP_PR_BODY", ""), "statusCheckRollup": [ok], "comments": []}}]
           if os.environ.get("FAKE_SHOP_PR") or os.environ.get("FAKE_SHOP_PR_BODY") else [],
    "issue": [
      {{"number": 10, "title": "Receipt page", "state": "OPEN", "labels": [{{"name": "outcome:checkout"}}, {{"name": "tier:1"}}],
        "url": "https://gh/issues/10", "comments": [comment("Questions before implementation. Which currency is shown?", 20)]}},
      {{"number": 11, "title": "Cart totals", "state": "CLOSED", "stateReason": "COMPLETED",
        "labels": [{{"name": "outcome:checkout"}}, {{"name": "tier:1"}}], "url": "https://gh/issues/11",
        "comments": [comment("Evidence for outcome checkout: passed\\n- Issue/PR: #11 / PR #41\\n- Candidate SHA: 1a2b3c4\\n"
                             "- Evidence: https://gh/issues/11#issuecomment-5\\n- Observed: the cart shows Total 12.50\\n"
                             "- Blocker: none\\n- Next action: none", 90),
                     comment("Evidence for outcome checkout: failed\\n- Blocker: none\\n- Next action: none", 10, author="stranger")]}},
      {{"number": 12, "title": "Card payment", "state": "OPEN", "labels": [{{"name": "outcome:checkout"}}, {{"name": "tier:2"}}],
        "url": "https://gh/issues/12", "comments": []}},
      {{"number": 13, "title": "Payment provider", "state": "OPEN", "labels": [{{"name": "outcome:checkout"}}, {{"name": "tier:2"}}],
        "url": "https://gh/issues/13", "comments": []}},
      {{"number": 16, "title": "Currency table", "state": "CLOSED", "labels": [], "url": "https://gh/issues/16", "comments": []}},
      {{"number": 17, "title": "Gift wrap", "state": "CLOSED", "stateReason": "NOT_PLANNED", "labels": [{{"name": "outcome:checkout"}}, {{"name": "tier:2"}}],
        "url": "https://gh/issues/17", "comments": []}},
      {{"number": 20, "title": "Save an item", "state": "OPEN", "labels": [{{"name": "outcome:wishlist"}}, {{"name": "tier:3"}}],
        "url": "https://gh/issues/20", "comments": []}},
      {{"number": 21, "title": "Share a wishlist", "state": "OPEN", "labels": [{{"name": "outcome:wishlist"}}],
        "url": "https://gh/issues/21", "comments": []}},
      {{"number": 30, "title": "Gift cards", "state": "OPEN", "labels": [{{"name": "tier:3"}}], "url": "https://gh/issues/30", "comments": []}},
      {{"number": 31, "title": "Findings inbox", "state": "OPEN", "labels": [{{"name": "inbox"}}], "url": "https://gh/issues/31", "comments": []}},
      {{"number": 40, "title": "Order status", "state": "CLOSED", "labels": [{{"name": "outcome:tracking"}}], "url": "https://gh/issues/40",
        "comments": [comment("Evidence for outcome tracking: passed\\n- Issue/PR: #40\\n- Evidence: https://gh/pull/45\\n"
                             "- Observed: no user-visible change", 80)]}},
    ]}},
}}
if os.environ.get("FAKE_FAIL") and os.environ["FAKE_FAIL"] in " ".join(args):
    sys.stderr.write("boom\\n")
    sys.exit(1)
if args[:2] == ["api", "user"]:
    print(json.dumps({{"login": "me-login"}}))
    sys.exit(0)
if args[:2] == ["api", "repos/acme/empty/milestones?state=all&per_page=100"]:
    print(json.dumps([[{{"number": 7, "title": "M1"}}]]))
    sys.exit(0)
if args[:2] in (
    ["api", "repos/acme/empty/issues?state=open&per_page=100"],
    ["api", "repos/acme/empty/issues?state=open&per_page=100&milestone=7"],
):
    assert "--paginate" in args and "--slurp" in args, args
    data = lambda n, labels, notes=0: {{"number": n, "title": f"issue {{n}}",
        "labels": [{{"name": l}} for l in labels], "comments": notes}}
    extra = {{103: ["tier:2"], 102: ["tier:1", "inbox"], 101: ["tier:1", "bundle"]}}
    print(json.dumps([[data(n, extra.get(n, [])) for n in range(103, 3, -1)],
                      [data(3, ["tier:1"], 101), data(2, ["tier:1"]),
                       {{**data(1, ["tier:1"]), "pull_request": {{}}}}]]))
    sys.exit(0)
if args[:2] == ["api", "repos/acme/empty/issues/3/comments?per_page=100"]:
    assert "--paginate" in args and "--slurp" in args, args
    print(json.dumps([[{{"body": "ordinary note", "created_at": ago(40)}}] * 100,
                      [{{"body": "Blocked: needs a decision", "created_at": ago(30)}}]]))
    sys.exit(0)
if args[:2] == ["api", "repos/acme/up/milestones?state=all&per_page=100"]:
    assert "--paginate" in args and "--slurp" in args, args
    print(json.dumps([[{{"number": 7, "title": "M1"}}]]))
    sys.exit(0)
if args[:2] == ["api", "repos/acme/up/issues?state=open&per_page=100&milestone=7"]:
    data = lambda n, author, assignees: {{"number": n, "title": f"issue {{n}}", "comments": 0,
        "labels": [], "user": {{"login": author}}, "assignees": [{{"login": a}} for a in assignees]}}
    print(json.dumps([[data(11, "stranger", ["me-login"]), data(12, "me-login", [])],
                      [data(1, "me-login", ["stranger"]), data(2, "stranger", [])]]))
    sys.exit(0)
if repo not in DATA:
    sys.stderr.write("GraphQL: Could not resolve to a Repository with the name '" + repo + "'. (repository)\\n")
    sys.exit(1)
def option(name):
    return args[args.index(name) + 1] if name in args else None
if args[:2] == ["pr", "list"]:
    found = DATA[repo]["pr"]
    if option("--author") == "@me":
        found = [d for d in found if d["author"]["login"] == "me-login"]
    print(json.dumps(found))
elif args[:2] == ["label", "list"]:
    print(json.dumps([{{"name": n}} for n in DATA[repo].get("label_names", [])]))
elif args[:2] == ["issue", "view"]:
    found = [d for d in DATA[repo]["issue"] if d["number"] == int(args[2])]
    if not found:
        sys.stderr.write("Could not resolve to an Issue with the number of " + args[2] + ".\\n")
        sys.exit(1)
    print(json.dumps(found[0]))
elif args[:2] == ["issue", "list"] and (option("--search") or "").startswith(("created:>=", "closed:>=")):
    print(json.dumps(DATA[repo].get(option("--search").split(":")[0], [])))
elif args[:2] == ["issue", "list"]:
    milestone = option("--milestone") or "M1"
    if milestone not in ("M1", "M2"):
        sys.stderr.write("no milestone found with the title or number '" + milestone + "'\\n")
        sys.exit(1)
    found = DATA[repo]["issue"] if milestone == "M1" else []
    if option("--state") != "all":
        found = [d for d in found if d.get("state", "OPEN").lower() == (option("--state") or "open")]
    if option("--label"):
        found = [d for d in found if option("--label") in [label["name"] for label in d["labels"]]]
    if option("--assignee") == "@me":
        found = [d for d in found if any(a["login"] == "me-login" for a in d.get("assignees", []))]
    if option("--author") == "@me":
        found = [d for d in found if d.get("author", {{}}).get("login") == "me-login" and not d.get("assignees")] if option("--search") == "no:assignee" else []
    print(json.dumps(found))
else:
    sys.stderr.write("fake gh: unexpected " + " ".join(args) + "\\n")
    sys.exit(2)
'''

FAKE_GLAB = '''#!{python}
import json, os, sys
from urllib.parse import parse_qs, urlsplit
args = sys.argv[1:]
if args[0] != "api" or os.environ.get("GITLAB_HOST") != "gitlab.example.test":
    sys.stderr.write("401 Unauthorized (GITLAB_HOST=%s)\\n" % os.environ.get("GITLAB_HOST"))
    sys.exit(1)
path = args[1]
if os.environ.get("FAKE_CALL_LOG"):
    with open(os.environ["FAKE_CALL_LOG"], "a") as log:
        log.write(" ".join(args) + "\\n")
if os.environ.get("FAKE_FAIL") and os.environ["FAKE_FAIL"] in path:
    sys.stderr.write("boom\\n")
    sys.exit(1)
def note(body, created, system=False, id=1, author="me"):
    return {{"id": id, "body": body, "created_at": created, "system": system, "author": {{"username": author}}}}
if path == "user":
    print(json.dumps({{"username": "me"}}))
elif path == "graphql":
    print(json.dumps({{"data": {{"project": {{"mergeRequests": {{"nodes": [
        {{"iid": "3", "headPipeline": {{"status": "FAILED"}}}}, {{"iid": "4", "headPipeline": None}}]}}}}}}}}))
elif path.startswith("projects/acme%2Fgl/merge_requests?"):
    found = [
        {{"iid": 3, "title": "Draft: fix: three", "source_branch": "fix/three", "draft": True, "labels": ["parked"],
          "web_url": "https://gl/mr/3", "description": "Refs #2", "user_notes_count": 2}},
        {{"iid": 4, "title": "feat: four", "source_branch": "feat/four", "draft": False, "labels": [],
          "web_url": "https://gl/mr/4", "description": "", "user_notes_count": 0}}]
    print(json.dumps(found[:1] if os.environ.get("FAKE_ONLY_NOTED_MR") else found))
elif path.startswith("projects/acme%2Fgl/merge_requests/3/notes?"):
    marker = note("Not merged: waiting for the owner.", "2026-11-09T11:00:00.000Z", id=3)
    if os.environ.get("FAKE_MR_HISTORY"):
        system = [note("added a commit", "2026-11-09T12:00:00.000Z", True, n) for n in range(4, 105)]
        if "sort=desc" in path:
            print(json.dumps(system[:100]))
        elif parse_qs(urlsplit(path).query)["page"] == ["1"]:
            print(json.dumps([marker, *system[:99]]))
        else:
            print(json.dumps(system[99:]))
    else:
        print(json.dumps([marker, note("added 1 commit", "2026-11-09T10:30:00.000Z", True, 2),
                          note("Round 1 of at most 5 pushed", "2026-11-09T10:00:00.000Z", id=1)]))
elif path.startswith("projects/acme%2Fgl/labels?"):
    print(json.dumps([{{"name": "inbox"}}, {{"name": "tier:1"}}, {{"name": "bundle"}}]))
elif path.startswith("projects/acme%2Fgl/issues?") and "created_after=" in path:
    print(json.dumps([{{"iid": 7}}, {{"iid": 6}}, {{"iid": 2}}]))
elif path.startswith("projects/acme%2Fgl/issues?") and "updated_after=" in path:
    import datetime
    stamp = lambda days: (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(json.dumps([{{"iid": 5, "closed_at": stamp(1)}}, {{"iid": 4, "closed_at": stamp(30)}}, {{"iid": 3, "closed_at": stamp(6)}}]))
elif path.startswith("projects/acme%2Fgl/issues/1/notes?"):
    print(json.dumps([note("- [ ] raw code | Mahnung | 400 | abc | MR #3\\n- [ ] ? | file:2 | z | def | MR #3", "2026-11-09T08:00:00.000Z", id=7),
                      note("added label", "2026-11-09T08:30:00.000Z", True, 8),
                      note("Triage run 2026-11-09: 1 handled", "2026-11-09T09:00:00.000Z", id=9)]))
elif path.startswith("projects/acme%2Fgl/issues?") and "milestone=" in path:
    query = parse_qs(urlsplit(path).query)
    assert query["milestone"] == ["Large & ready"] and query["state"] == ["opened"], query
    assert query["per_page"] == ["100"] and query["scope"] == ["all"], query
    page = query.get("page", ["1"])[0]
    numbers = range(102, 2, -1) if page == "1" else (2, 1)
    print(json.dumps([{{"iid": n, "title": f"issue {{n}}", "labels": ["tier:1"], "user_notes_count": 1}}
                      for n in numbers]))
elif path.startswith("projects/acme%2Fgl/issues?"):
    print(json.dumps([{{"iid": 2, "title": "gl blocked", "labels": ["tier:1", "bundle"], "web_url": "https://gl/issues/2", "user_notes_count": 1}},
                      {{"iid": 1, "title": "gl quiet", "labels": ["inbox"], "web_url": "https://gl/issues/1", "user_notes_count": 0}}]))
elif path.startswith("projects/acme%2Fgl/issues/2/notes?"):
    print(json.dumps([note("Blocked: spec is wrong", "2026-11-09T09:00:00.000Z")]))
elif path.startswith("projects/acme%2Fgl/issues/") and "/notes?" in path:
    number = int(path.split("/")[3])
    if number == 1:
        print(json.dumps([note("Owner decision: go ahead", "2026-11-09T10:00:00.000Z")]))
    else:
        print(json.dumps([note("Blocked: waiting", "2026-11-09T10:00:00.000Z")]))
elif path.startswith("projects/acme%2Fglo/"):
    rest = path[len("projects/acme%2Fglo/"):]
    glo = {{1: ("closed", ["outcome:ship"], 1), 2: ("opened", ["outcome:ship"], 1), 3: ("opened", ["outcome:ship"], 0), 4: ("opened", [], 0)}}
    def glo_issue(iid):
        state, labels, notes = glo[iid]
        return {{"iid": iid, "title": "glo issue %d" % iid, "state": state, "labels": labels, "web_url": "https://gl/glo/%d" % iid,
                "user_notes_count": notes}}
    if rest.startswith("merge_requests?"):
        print("[]")
    elif rest.startswith("labels?"):
        print(json.dumps([{{"name": "outcome:ship"}}]))
    elif rest.startswith("issues?") and ("created_after=" in rest or "updated_after=" in rest):
        print("[]")
    elif rest.startswith("issues?") and "labels=outcome%3Aship&state=all" in rest:
        print(json.dumps([glo_issue(n) for n in (3, 2, 1)]))
    elif rest.startswith("issues?") and "state=opened" in rest:
        print(json.dumps([glo_issue(n) for n in (4, 3, 2)]))
    elif rest.startswith("issues/1/notes?"):
        print(json.dumps([note("Evidence for outcome ship: passed\\n- Issue/PR: #1 / MR #5\\n- Evidence: https://gl/glo/1#note_9\\n"
                               "- Observed: the shipping notice names the carrier", "2026-11-09T09:00:00.000Z", id=9),
                      note("Evidence for outcome ship: failed\\n- Blocker: none\\n- Next action: none", "2026-11-09T10:00:00.000Z",
                           id=10, author="stranger")]))
    elif rest.startswith("issues/2/notes?"):
        print(json.dumps([note("Blocked: spec is wrong", "2026-11-09T09:00:00.000Z")]))
    elif rest == "issues/9":
        sys.stderr.write("404 Not Found\\n")
        sys.exit(1)
    else:
        sys.stderr.write("fake glab: unexpected " + path + "\\n")
        sys.exit(2)
elif path.startswith("projects/acme%2Fglm/merge_requests?"):
    if "scope=created_by_me" not in path:
        sys.stderr.write("fake glab: an unfiltered MR list\\n")
        sys.exit(2)
    print(json.dumps([{{"iid": 8, "title": "feat: eight", "source_branch": "feat/eight", "draft": False, "labels": [],
                       "web_url": "https://gl/mr/8", "description": "Refs #5", "user_notes_count": 4,
                       "author": {{"username": "me", "name": "Me"}}, "has_conflicts": True}}]))
elif path == "projects/acme%2Fglm/merge_requests/8":
    print(json.dumps({{"head_pipeline": {{"status": "failed"}}}}))
elif path.startswith("projects/acme%2Fglm/merge_requests/8/commits"):
    print(json.dumps([{{"author_name": "Me", "author_email": "me@t.test"}}, {{"author_name": "Maint", "author_email": "maint@x.test"}}]))
elif path.startswith("projects/acme%2Fglm/merge_requests/8/approvals"):
    print(json.dumps({{"approved": True}}))
elif path.startswith("projects/acme%2Fglm/issues?"):
    if "scope=assigned_to_me" in path:
        print(json.dumps([{{"iid": 5, "title": "gl assigned to me", "labels": [], "web_url": "https://gl/issues/5", "user_notes_count": 0}}]))
    elif "scope=created_by_me" in path and "assignee_id=None" in path:
        print(json.dumps([{{"iid": 6, "title": "gl opened by me", "labels": [], "web_url": "https://gl/issues/6", "user_notes_count": 0}}]))
    else:
        sys.stderr.write("fake glab: an unfiltered issue list\\n")
        sys.exit(2)
else:
    sys.stderr.write("fake glab: unexpected " + path + "\\n")
    sys.exit(2)
'''


SHOP_ROADMAP = """# Roadmap

Prose before the section.

## Outcomes

### checkout: A customer pays for the cart by card and receives a receipt. [release-critical]

- #10 reconcile
- #12 requires #13 #16

### wishlist: A customer saves an item and finds it again after signing in.

- hold #21 until the payment provider has signed
- #99 reconcile

### tracking: A customer sees where an order is.

- #40 implement

## Later

Nothing.
"""

GLO_ROADMAP = """## Outcomes

### ship: A customer receives a shipping notice.

- #2 requires #1
- #3 reconcile
- #9 reconcile
"""


def git(*args, cwd=None, env=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.test", *args], cwd=cwd, check=True,
                   capture_output=True, env={**os.environ, **(env or {})})


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.base = Path(self.tmp.name)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.now = now
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")

        bin_dir = base / "bin"
        bin_dir.mkdir()
        for name, template in (("gh", FAKE_GH), ("glab", FAKE_GLAB)):
            program = bin_dir / name
            program.write_text(template.format(python=sys.executable, now=stamp))
            program.chmod(0o755)

        # demo: a repository with an old orphan claim (issue 7), a fresh claim with a PR (issue 8), a review checkout
        demo = base / "demo"
        demo.mkdir()
        git("init", "-q", "-b", "main", str(demo))
        old = {"GIT_AUTHOR_DATE": "2020-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"}
        git("commit", "--allow-empty", "-q", "-m", "init", cwd=demo, env=old)
        git("worktree", "add", "-q", "../demo-issue-7", "-b", "issue-7", cwd=demo)
        git("worktree", "add", "-q", "../demo-issue-8", "-b", "feat/eight", cwd=demo)
        git("worktree", "add", "-q", "--detach", "../demo-review-21", cwd=demo)
        # issue 7 was claimed five days ago: its git admin files are old too; issue 8 and the review checkout stay fresh
        for name in ("demo-issue-7", "demo-review-21"):
            for part in ("index", "HEAD"):
                target = demo / ".git" / "worktrees" / name / part
                if target.exists():
                    os.utime(target, (0, 0))
        self.demo = demo

        empty = self.empty = base / "empty"
        empty.mkdir()
        git("init", "-q", "-b", "main", str(empty))
        gl = base / "gl"
        gl.mkdir()
        git("init", "-q", "-b", "main", str(gl))
        git("remote", "add", "origin", "git@gitlab.example.test:acme/gl.git", cwd=gl)

        # up: a repository whose maintainer merges; its issue 11 has our PR 30 and a worktree
        up = base / "up"
        up.mkdir()
        git("init", "-q", "-b", "main", str(up))
        git("config", "user.name", "Me", cwd=up)
        git("config", "user.email", "me@t.test", cwd=up)
        git("commit", "--allow-empty", "-q", "-m", "init", cwd=up)
        git("worktree", "add", "-q", "../up-issue-11", "-b", "issue-11", cwd=up)
        glm = base / "glm"
        glm.mkdir()
        git("init", "-q", "-b", "main", str(glm))
        git("config", "user.name", "Someone", cwd=glm)
        git("remote", "add", "origin", "git@gitlab.example.test:acme/glm.git", cwd=glm)

        # shop: works by outcomes; its roadmap is committed and pushed, so that origin/main has it (and the checkout's copy is not read)
        shop = base / "shop"
        shop.mkdir()
        git("init", "-q", "-b", "main", str(shop))
        (shop / "docs").mkdir()
        (shop / "docs" / "roadmap.md").write_text(SHOP_ROADMAP)
        git("add", "docs/roadmap.md", cwd=shop)
        git("commit", "-q", "-m", "roadmap", cwd=shop)
        git("init", "-q", "--bare", "-b", "main", str(base / "shop-origin.git"))
        git("remote", "add", "origin", str(base / "shop-origin.git"), cwd=shop)
        git("push", "-q", "-u", "origin", "main", cwd=shop)
        self.shop = shop
        # glo: a GitLab project whose roadmap is only in the checkout
        glo = base / "glo"
        (glo / "docs").mkdir(parents=True)
        git("init", "-q", "-b", "main", str(glo))
        git("remote", "add", "origin", "git@gitlab.example.test:acme/glo.git", cwd=glo)
        (glo / "docs" / "roadmap.md").write_text(GLO_ROADMAP)
        self.glo = glo

        self.lock_dir = base / "locks"
        self.lock_dir.mkdir()
        for name, minutes, pr_no in (("kitdemo-merge.lock", 100, 20), ("kitdemo-acceptance.lock", 5, 21)):
            (self.lock_dir / name).mkdir()
            (self.lock_dir / name / "info").write_text(f"{pr_no} {(now - timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')}\n")

        briefs = base / "config" / "briefs"
        briefs.mkdir(parents=True)
        projects = {
            "demo": f"PROJECT_NAME=kitdemo\nREPO=acme/demo\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={demo}\nMAIN_BRANCH=main\nMILESTONE=M1\nLOCK_MAX=30 minutes\nINBOX_ISSUE=34\n",
            "empty": f"PROJECT_NAME=kitempty\nREPO=acme/empty\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={empty}\nMAIN_BRANCH=main\nMILESTONE=M1\nLOCK_MAX=TODO\n",
            "gitlab": f"PROJECT_NAME=kitgl\nREPO=acme/gl\nHOST_CLI=glab\nHOST_PR_ABBR=MR\nREPO_PATH={gl}\nMAIN_BRANCH=main\nMILESTONE=none\nLOCK_MAX=TODO\nINBOX_ISSUE=1\n",
            "upstream": f"PROJECT_NAME=kitup\nREPO=acme/up\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={up}\nMAIN_BRANCH=main\nMILESTONE=M1\nLOCK_MAX=TODO\nMERGE_BY=maintainer\n",
            "glm": f"PROJECT_NAME=kitglm\nREPO=acme/glm\nHOST_CLI=glab\nHOST_PR_ABBR=MR\nREPO_PATH={glm}\nMAIN_BRANCH=main\nMILESTONE=none\nLOCK_MAX=TODO\nMERGE_BY=maintainer\n",
            "shop": f"PROJECT_NAME=kitshop\nREPO=acme/shop\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={shop}\nMAIN_BRANCH=main\nMILESTONE=none\nLOCK_MAX=TODO\n",
            "glo": f"PROJECT_NAME=kitglo\nREPO=acme/glo\nHOST_CLI=glab\nHOST_PR_ABBR=MR\nREPO_PATH={glo}\nMAIN_BRANCH=main\nMILESTONE=none\nLOCK_MAX=TODO\n",
            "broken": f"PROJECT_NAME=kitbroken\nREPO=acme/nowhere\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={base / 'missing'}\nMAIN_BRANCH=main\nMILESTONE=none\nLOCK_MAX=TODO\n",
        }
        for stem, text in projects.items():
            (briefs / f"{stem}.env").write_text(text)
        self.call_log = base / "calls.log"
        self.env = {**os.environ, "PROJECT_KIT_CONFIG": str(base / "config"), "PROJECT_KIT_LOCK_DIR": str(self.lock_dir),
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_CALL_LOG": str(self.call_log)}
        self.env.pop("FAKE_FAIL", None)
        self.env.pop("FAKE_SHOP_PR", None)
        self.env.pop("FAKE_SHOP_PR_BODY", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args, env=None, expect=0, cwd=None, script=None):
        proc = subprocess.run([sys.executable, str(script or SCRIPT), *args], env=env or self.env, capture_output=True, text=True, timeout=60, cwd=cwd)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc

    def document(self, *args, script=None, env=None):
        return json.loads(self.run_script("--json", *args, script=script, env=env).stdout)

    def kit_copy(self):
        """A copy of kit-status.py inside a throwaway kit checkout (a git repository of its own), with the commit before and
        the commit after a change of every directory that a project of either host may copy from. Returns (script, first, second)."""
        kit = self.base / "kit"
        briefs = kit / "playbook" / "session-briefs"
        briefs.mkdir(parents=True)
        for name in ("kit-status.py", "outcomes.py"):
            shutil.copy(SCRIPT.parent / name, briefs / name)
        files = ("kit/common/AGENTS.md", "kit/github/repo/ci.yaml", "kit/gitlab/repo/ci.yml", "kit/github/protect.sh", "kit/global/README.md")
        git("init", "-q", "-b", "main", str(kit))
        commits = []
        for text in ("one\n", "two\n"):
            for rel in files:
                (kit / rel).parent.mkdir(parents=True, exist_ok=True)
                (kit / rel).write_text(text)
            git("add", "-A", cwd=kit)
            git("commit", "-q", "-m", text.strip(), cwd=kit)
            commits.append(subprocess.run(["git", "-C", str(kit), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip())
        return briefs / "kit-status.py", commits[0], commits[1]

    def record_sync(self, stem, commit):
        briefs = self.base / "config" / "briefs"
        (briefs / f"{stem}.env").write_text((briefs / f"{stem}.env").read_text() + f"KIT_SYNCED={commit}\n")

    def test_github_project_end_to_end(self):
        doc = self.document("demo")
        self.assertEqual([p["name"] for p in doc["projects"]], ["kitdemo"])
        project = doc["projects"][0]
        self.assertEqual(project["errors"], [])
        prs = {p["number"]: p for p in project["prs"]}
        self.assertEqual((prs[20]["ci"], prs[20]["marker_label"], prs[20]["draft"], prs[20]["parked"]), ("green", "Round 2", False, False))
        self.assertEqual((prs[21]["ci"], prs[21]["marker"]["kind"], prs[21]["draft"], prs[21]["parked"]), ("red", "not_merged", True, True))
        issues = {i["number"]: i for i in project["issues"]}
        self.assertTrue(issues[5]["flags"]["blocked"] and issues[5]["flags"]["question"])
        self.assertTrue(issues[6]["flags"]["question"] and not issues[6]["flags"]["blocked"])
        self.assertTrue(issues[7]["flags"]["in_progress"] and not issues[7]["flags"]["pr"])
        self.assertTrue(issues[8]["flags"]["pr"] and issues[8]["flags"]["in_progress"])
        self.assertEqual(issues[8]["pr_numbers"], [20])
        self.assertFalse(issues[9]["flags"]["blocked"])
        worktrees = {w["name"]: w for w in project["worktrees"]}
        self.assertEqual(sorted(worktrees), ["demo-issue-7", "demo-issue-8", "demo-review-21"])
        self.assertEqual(worktrees["demo-issue-8"]["pr"], 20)
        self.assertIsNone(worktrees["demo-issue-7"]["pr"])
        self.assertEqual(worktrees["demo-review-21"]["pr"], 21)
        self.assertGreater(worktrees["demo-issue-7"]["idle_hours"], 24)
        self.assertLess(worktrees["demo-issue-8"]["idle_hours"], 2)  # fresh claim although the commit is from 2020
        self.assertGreater(worktrees["demo-issue-8"]["commit_age_hours"], 24)
        locks = {lock["name"]: lock for lock in project["locks"]}
        self.assertTrue(locks["merge.lock"]["stale"])  # 100 minutes > LOCK_MAX 30
        self.assertFalse(locks["acceptance.lock"]["stale"])
        self.assertEqual(locks["merge.lock"]["pr"], 20)
        kinds = [item["kind"] for item in doc["needs_you"]]
        self.assertEqual(kinds, ["stale_lock", "blocked", "question", "not_merged", "parked", "orphan"])
        urls = {item["kind"]: item["url"] for item in doc["needs_you"]}
        self.assertEqual((urls["blocked"], urls["not_merged"]), ("https://gh/issues/5", "https://gh/pull/21"))

    def test_intake_numbers_of_a_github_project(self):
        project = self.document("demo")["projects"][0]
        self.assertEqual(project["notes"], [])
        self.assertEqual(project["intake"], {"days": 7, "created": 4, "closed": 2, "inbox": {"issue": 34, "open_lines": 3},
                                             "bundles": 1, "tiers": {"tier:1": 1, "tier:2": 1, "tier:3": 2, "none": 1}, "not_set_up": []})
        out = self.run_script("demo").stdout
        block = out.split("  Intake\n")[1].split("  Worktrees")[0]
        self.assertEqual(block.splitlines(), ["    issues created 4, closed 2 in the last 7 days", "    inbox #34: 3 open lines",
                                              "    bundles: 1 open", "    tiers (open): tier:1 1, tier:2 1, tier:3 2, none 1"])

    def test_a_project_without_inbox_and_labels_shows_not_set_up(self):
        project = self.document("empty")["projects"][0]
        self.assertEqual(project["errors"], [])
        self.assertEqual((project["intake"]["not_set_up"], project["intake"]["inbox"], project["intake"]["bundles"], project["intake"]["tiers"]),
                         (["inbox", "bundles", "tiers"], None, None, None))
        self.assertEqual((project["intake"]["created"], project["intake"]["closed"]), (0, 0))
        out = self.run_script("empty").stdout
        for line in ("inbox: not set up", "bundles: not set up", "tiers: not set up"):
            self.assertIn(f"    {line}\n", out)

    def test_intake_numbers_of_a_gitlab_project(self):
        project = self.document("gitlab")["projects"][0]
        self.assertEqual(project["notes"], [])
        # created: 3 in the window; closed: 3 asked for, one of them closed 30 days ago; inbox: 2 unticked lines in the notes, a system note skipped
        self.assertEqual(project["intake"], {"days": 7, "created": 3, "closed": 2, "inbox": {"issue": 1, "open_lines": 2},
                                             "bundles": 1, "tiers": {"tier:1": 1, "tier:2": 0, "tier:3": 0, "none": 0}, "not_set_up": []})

    def test_a_project_whose_maintainer_merges_has_no_intake(self):
        project = self.document("upstream")["projects"][0]
        self.assertIsNone(project["intake"])
        self.assertNotIn("Intake", self.run_script("upstream").stdout)

    def test_a_project_file_without_the_key_says_so_and_needs_nothing(self):
        doc = self.document("demo")
        project = doc["projects"][0]
        self.assertEqual((project["kit"]["state"], project["kit"]["synced"], project["kit"]["files"]), ("not_recorded", "", []))
        self.assertEqual((project["errors"], project["notes"]), ([], []))
        self.assertEqual([item["kind"] for item in doc["needs_you"]], ["stale_lock", "blocked", "question", "not_merged", "parked", "orphan"])
        block = self.run_script("demo").stdout.split("\n\nNeeds you")[0]
        self.assertEqual(block.splitlines()[-1], "  kit: sync commit not recorded (fill-brief.py synced demo --commit <rev>)")

    def test_the_kit_line_counts_the_copied_files_that_changed_since_the_recorded_commit(self):
        script, first, second = self.kit_copy()
        self.record_sync("demo", first)  # a GitHub project
        self.record_sync("gitlab", first)  # a GitLab project
        doc = self.document("demo", "gitlab", script=script)
        demo, gitlab = doc["projects"]
        self.assertEqual((demo["kit"]["state"], demo["kit"]["synced"], demo["kit"]["files"]),
                         ("changed", first, ["kit/common/AGENTS.md", "kit/github/repo/ci.yaml"]))
        self.assertEqual(gitlab["kit"]["files"], ["kit/common/AGENTS.md", "kit/gitlab/repo/ci.yml"])
        self.assertEqual(demo["notes"], [])
        self.assertEqual([note for note in gitlab["notes"] if "kit" in note], [])
        self.assertEqual([item for item in doc["needs_you"] if "kit" in item["text"]], [])
        self.assertEqual([item["kind"] for item in doc["needs_you"] if item["project"] == "kitdemo"],
                         ["stale_lock", "blocked", "question", "not_merged", "parked", "orphan"])
        out = self.run_script("demo", script=script).stdout
        self.assertIn(f"\n  kit: 2 copied files changed since {first[:7]}: kit/common/AGENTS.md, kit/github/repo/ci.yaml\n\nNeeds you", out)
        self.record_sync("demo", second)  # the later line of the file wins
        self.assertEqual(self.document("demo", script=script)["projects"][0]["kit"]["state"], "in_sync")
        self.assertIn(f"\n  kit: copies in sync with {second[:7]}\n\nNeeds you", self.run_script("demo", script=script).stdout)

    def test_an_unknown_recorded_commit_is_said_so_and_a_kit_that_is_no_checkout_is_a_note(self):
        script, first, _ = self.kit_copy()
        self.record_sync("demo", "f" * 40)
        project = self.document("demo", script=script)["projects"][0]
        self.assertEqual((project["kit"]["state"], project["notes"], project["errors"]), ("unknown_commit", [], []))
        self.assertIn(f"  kit: sync commit {'f' * 19}\u2026 not found in the kit checkout (fill-brief.py synced demo --commit <rev>)\n", self.run_script("demo", script=script).stdout)
        self.record_sync("demo", first)
        shutil.rmtree(self.base / "kit" / ".git")
        env = {**self.env, "GIT_CEILING_DIRECTORIES": str(self.base)}  # no repository above the throwaway kit either
        doc = self.document("demo", script=script, env=env)
        project = doc["projects"][0]
        self.assertEqual((project["kit"]["state"], project["errors"]), ("unavailable", []))
        self.assertEqual(len(project["notes"]), 1)
        self.assertTrue(project["notes"][0].startswith("kit copies not compared: git: fatal: not a git repository"), project["notes"])
        self.assertEqual([item["kind"] for item in doc["needs_you"]], ["stale_lock", "blocked", "question", "not_merged", "parked", "orphan"])
        out = self.run_script("demo", script=script, env=env).stdout
        self.assertNotIn("\n  kit:", out)
        self.assertIn("  note: kit copies not compared: git: fatal: not a git repository", out)

    def test_a_failing_intake_call_is_a_note_and_leaves_the_rest(self):
        briefs = self.base / "config" / "briefs"
        text = (briefs / "demo.env").read_text().replace("INBOX_ISSUE=34", "INBOX_ISSUE=99")  # no such issue
        (briefs / "demo.env").write_text(text)
        project = self.document("demo")["projects"][0]
        self.assertEqual(project["errors"], [])
        self.assertEqual(len(project["notes"]), 1)
        self.assertIn("intake inbox #99", project["notes"][0])
        self.assertIsNone(project["intake"]["inbox"])
        self.assertEqual((project["intake"]["created"], project["intake"]["bundles"]), (4, 1))
        self.assertIn("    inbox: ?\n", self.run_script("demo").stdout)

    def test_a_triage_or_consolidate_lock_names_the_inbox_not_a_pr_and_goes_stale_by_age_only(self):
        stamp = (self.now - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ")  # LOCK_MAX of this project: the default, 120 minutes
        for name in ("kitempty-triage.lock", "kitempty-consolidate.lock", "kitempty-merge.lock"):
            (self.lock_dir / name).mkdir()
            (self.lock_dir / name / "info").write_text(f"34 {stamp}\n")
        locks = {item["name"]: item for item in self.document("empty")["projects"][0]["locks"]}
        self.assertTrue(locks["merge.lock"]["stale"])  # names #34, which is no open PR, and is older than 30 minutes
        self.assertFalse(locks["triage.lock"]["stale"])
        self.assertFalse(locks["consolidate.lock"]["stale"])
        self.assertEqual(locks["triage.lock"]["pr"], 34)
        for name in ("triage", "consolidate"):
            (self.lock_dir / f"kitempty-{name}.lock" / "info").write_text(f"34 {(self.now - timedelta(minutes=130)).strftime('%Y-%m-%dT%H:%M:%SZ')}\n")
        locks = {item["name"]: item for item in self.document("empty")["projects"][0]["locks"]}
        self.assertTrue(locks["triage.lock"]["stale"])
        self.assertTrue(locks["consolidate.lock"]["stale"])

    def test_text_output_has_blocks_and_a_needs_you_section(self):
        out = self.run_script("demo").stdout
        self.assertIn("== kitdemo", out)
        self.assertIn("Round 2", out)
        self.assertIn("PARKED", out)
        self.assertIn("demo-issue-7", out)
        self.assertIn("STALE", out)
        needs = out.split("Needs you")[-1]
        self.assertIn("[kitdemo] not_merged:", needs)
        self.assertIn("Not merged: CI red for reasons outside the diff.", needs)
        self.assertIn("https://gh/issues/5", needs)

    def test_chain_that_looks_ended_is_reported(self):
        doc = self.document("empty")
        self.assertEqual([i["kind"] for i in doc["needs_you"]], ["chain_ended"])
        self.assertIn("#1 next in line", doc["needs_you"][0]["text"])
        self.assertIn("without a tier label, which are never picked", doc["needs_you"][0]["text"])  # the fixture has no tier labels

    def test_picker_reads_older_github_issues_and_their_complete_comment_history(self):
        project = self.document("empty", "--picker", "--milestone", "none")["projects"][0]
        self.assertTrue(project["picker_ok"], project["errors"])
        self.assertIsNone(project["milestone"])
        issues = {i["number"]: i for i in project["issues"]}
        self.assertEqual(len(issues), 102)
        self.assertNotIn(1, issues)  # the Issues API also lists PRs
        self.assertTrue(issues[3]["flags"]["blocked"])
        self.assertTrue(issues[2]["checked"])
        self.assertFalse(issues[2]["flags"]["blocked"])

    def test_next_is_bounded_and_uses_roadmap_then_issue_number_inside_a_tier(self):
        docs = self.empty / "docs"
        docs.mkdir()
        roadmap = docs / "roadmap.md"
        roadmap.write_text("# Roadmap\n\n## Milestones\n\n- M1: #2 #101\n")
        git("add", "docs/roadmap.md", cwd=self.empty)
        git("commit", "-qm", "Old roadmap", cwd=self.empty)
        git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=self.empty)
        roadmap.write_text(
            "# Roadmap\n\n## Milestones\n\n### Previous\n\n- #2\n\n"
            "### 1 M1: gates and specs\n\n1. #103\n2. #102\n3. [#101](https://gh/issues/101)\n\n"
            "## Open decisions\n\n- #2\n"
        )
        for args, expected in (((), 101), (("--milestone", "7"), 101),
                               (("--milestone", "none"), 2), (("--exclude-issue", "101"), 2)):
            with self.subTest(args=args):
                proc = self.run_script("--next", *args, cwd=self.empty)
                self.assertLess(len(proc.stdout), 2000)
                result = json.loads(proc.stdout)
                self.assertTrue(result["picker_ok"], result["errors"])
                self.assertEqual(result["next"]["number"], expected)
                self.assertEqual(result["next"]["mode"], "implement")
                self.assertEqual(result["counts"]["untiered"], 97)
                self.assertNotIn("issues", result)

    def test_next_skips_a_leftover_claim_branch(self):
        git("branch", "issue-2", cwd=self.demo)
        config = Path(self.env["PROJECT_KIT_CONFIG"]) / "briefs" / "empty.env"
        config.write_text(config.read_text().replace(str(self.empty), str(self.demo)))
        result = json.loads(self.run_script("empty", "--next", "--milestone", "none").stdout)
        self.assertEqual(result["next"]["number"], 101)
        self.assertEqual(result["counts"]["leftover_branch"], 1)
        self.assertEqual(result["counts"]["leftover_branches"], 1)
        self.assertNotIn("stop", result)
        self.assertEqual(result["running"], {"kind": "issue", "number": 7})

    def test_next_preserves_gitlab_milestone_running_guard_and_eligibility(self):
        args = ("gitlab", "--next", "--milestone", "Large & ready")
        for extra_env, running in (({}, {"kind": "pr", "number": 4}), ({"FAKE_ONLY_NOTED_MR": "1", "FAKE_MR_HISTORY": "1"}, None)):
            with self.subTest(running=running):
                proc = self.run_script(*args, env={**self.env, **extra_env})
                self.assertLess(len(proc.stdout), 2000)
                result = json.loads(proc.stdout)
                self.assertTrue(result["picker_ok"], result["errors"])
                self.assertEqual(result["milestone"], "Large & ready")
                self.assertEqual(result["running"], running)
                self.assertEqual(result["next"]["number"], 1)
                self.assertEqual(result["counts"]["blocked"], 101)
        result = json.loads(self.run_script(*args, "--exclude-issue", "1").stdout)
        self.assertIsNone(result["next"])

    def test_next_maintainer_picks_only_the_owners_issues_and_waiting_prs_are_not_running(self):
        for stem, expected in (("upstream", 12), ("glm", 6)):
            with self.subTest(stem=stem):
                result = json.loads(self.run_script(stem, "--next").stdout)
                self.assertTrue(result["picker_ok"], result["errors"])
                self.assertIsNone(result["running"])
                self.assertEqual(result["next"]["number"], expected)
                self.assertEqual((result["order"], result["preferred"], result["outcomes"]), ("maintainer", None, None))

    def test_next_projects_outcomes_and_passes_over_the_current_issue(self):
        args = ("glo", "--next", "--milestone", "Unrelated")
        result = json.loads(self.run_script(*args).stdout)
        self.assertTrue(result["picker_ok"], result["errors"])
        self.assertEqual((result["next"]["number"], result["next"]["outcome"], result["next"]["mode"]),
                         (3, "ship", "reconcile"))
        self.assertEqual(result["counts"]["unassigned"], 1)
        self.assertEqual((result["preferred"], [o["id"] for o in result["outcomes"]], result["counts"]["outcomes"]), (None, ["ship"], 1))
        result = json.loads(self.run_script(*args, "--exclude-issue", "3").stdout)
        self.assertTrue(result["picker_ok"], result["errors"])
        self.assertIsNone(result["next"])  # #2 is blocked, #3 was just handled: nothing workable is left
        self.assertNotIn("stop", result)
        self.assertNotIn("stop_issue", result)
        self.assertEqual(skipped_of(result), [(2, "ship", "blocked: spec is wrong"), (3, "ship", EXCLUDED)])
        self.assertEqual((result["counts"]["skipped"], result["counts"]["leftover_branches"]), (2, 0))

    def next_decision(self, *args, env=None):
        proc = self.run_script("shop", "--next", *args, env=env)
        self.assertLess(len(proc.stdout), 4000)
        return json.loads(proc.stdout)

    def test_next_lists_the_outcomes_of_an_outcome_project_and_prefers_one(self):
        normal = self.next_decision()
        self.assertTrue(normal["picker_ok"], normal["errors"])
        self.assertEqual((normal["order"], normal["preferred"], normal["counts"]["outcomes"]), ("outcomes", None, 3))
        self.assertEqual((normal["next"]["number"], normal["next"]["outcome"]), (13, "checkout"))
        self.assertEqual([(o["id"], o["status"], o["state"], o["open"], o["closed"], o["next"], o["next_action"]) for o in normal["outcomes"]],
                         [("checkout", "partially evidenced", "in_progress", 3, 1, 13, "#13 implement"),  # #17 was closed as not planned: no issue of it
                          ("wishlist", "not started", "not_started", 2, 0, 20, "#20 implement"),
                          ("tracking", "passed", "passed", 0, 1, None, "none")])
        self.assertEqual([o["release_critical"] for o in normal["outcomes"]], [True, False, False])
        preferred = self.next_decision("--outcome", "wishlist")
        self.assertEqual(preferred["preferred"], {"id": "wishlist", "known": True, "used": True, "reason": ""})
        self.assertEqual((preferred["next"]["number"], preferred["next"]["outcome"], preferred["next"]["mode"], preferred["next"]["url"]),
                         (20, "wishlist", "implement", "https://gh/issues/20"))
        self.assertEqual(set(preferred["next"]), set(normal["next"]))
        self.assertEqual(preferred["outcomes"], normal["outcomes"])
        passed = self.next_decision("--outcome", "tracking")
        self.assertEqual((passed["preferred"], passed["next"]["number"]),
                         ({"id": "tracking", "known": True, "used": False, "reason": "the outcome has passed"}, 13))
        unknown = self.next_decision("--outcome", "nothing")
        self.assertEqual((unknown["preferred"]["known"], unknown["preferred"]["reason"]), (False, "no outcome nothing in the Outcomes section"))
        self.assertEqual(normal["counts"]["outcome_states"], {"passed": 1, "held": 0, "in_progress": 1, "not_started": 1})
        self.assertEqual(normal["counts"]["leftover_branches"], 0)
        # #20 is the only workable issue of the preferred outcome (#21 is held): excluded or leftover, it is passed over and named
        excluded = self.next_decision("--outcome", "wishlist", "--exclude-issue", "20")
        self.assertEqual((excluded["preferred"]["used"], excluded["preferred"]["reason"], excluded["next"]["number"]),
                         (False, "nothing workable: #20: " + EXCLUDED, 13))
        self.assertEqual(skipped_of(excluded), [(10, "checkout", "open owner question"), (12, "checkout", "requires #13 (open)"), (20, "wishlist", EXCLUDED)])
        git("branch", "issue-20", cwd=self.shop)
        leftover = self.next_decision("--outcome", "wishlist")
        self.assertEqual((leftover["preferred"]["used"], leftover["preferred"]["reason"], leftover["next"]["number"]),
                         (False, "nothing workable: #20: " + leftover_reason(20), 13))
        self.assertEqual(skipped_of(leftover)[-1], (20, "wishlist", leftover_reason(20)))
        self.assertEqual(leftover["counts"]["leftover_branches"], 1)
        for decision in (excluded, leftover):
            self.assertNotIn("stop", decision)
            self.assertNotIn("stop_issue", decision)

    def test_next_passes_over_a_leftover_branch_in_the_outcomes_order(self):
        git("branch", "issue-13", cwd=self.shop)  # #13 would be the pick
        result = self.next_decision()
        self.assertTrue(result["picker_ok"], result["errors"])
        self.assertEqual((result["next"]["number"], result["next"]["outcome"], result["next"]["reason"]),
                         (20, "wishlist", "first workable issue of outcome wishlist"))
        self.assertEqual(skipped_of(result), [(10, "checkout", "open owner question"), (12, "checkout", "requires #13 (open)"),
                                              (13, "checkout", leftover_reason(13))])
        self.assertEqual((result["counts"]["leftover_branches"], result["counts"]["skipped"]), (1, 3))
        self.assertNotIn("stop", result)
        self.assertEqual(self.next_decision("--exclude-issue", "13")["next"]["number"], 20)  # the same for the issue just handled

    def test_next_bounds_an_over_long_outcome_id_and_reports_it_as_unknown(self):
        result = self.next_decision("--outcome", "x" * 30000)  # next_decision asserts the size of the output
        self.assertEqual((result["preferred"]["known"], result["preferred"]["used"]), (False, False))
        self.assertEqual((len(result["preferred"]["id"]), len(result["preferred"]["reason"])), (ks.NEXT_TEXT, ks.NEXT_TEXT))
        self.assertEqual(result["next"]["number"], 13)

    def test_next_does_not_begin_an_outcome_for_a_pr_that_only_mentions_its_issue(self):
        mention = self.next_decision("--outcome", "wishlist", env={**self.env, "FAKE_SHOP_PR_BODY": "Out of scope for this change: #20 and #21."})
        self.assertEqual(mention["running"], {"kind": "pr", "number": 50})  # the PR is an active one, it names no issue
        self.assertEqual({o["id"]: o["state"] for o in mention["outcomes"]}, {"checkout": "in_progress", "wishlist": "not_started", "tracking": "passed"})
        self.assertEqual(mention["counts"]["outcome_states"], {"passed": 1, "held": 0, "in_progress": 1, "not_started": 1})
        self.assertEqual((mention["preferred"], mention["next"]["number"]), ({"id": "wishlist", "known": True, "used": True, "reason": ""}, 20))
        closing = self.next_decision("--outcome", "wishlist", env={**self.env, "FAKE_SHOP_PR_BODY": "Closes #20"})
        self.assertEqual({o["id"]: o["state"] for o in closing["outcomes"]}["wishlist"], "in_progress")
        self.assertEqual((closing["preferred"]["used"], closing["preferred"]["reason"], closing["next"]["number"]),
                         (False, "nothing workable: #20: has PR #50", 13))

    def test_next_with_an_open_pr_shows_the_outcome_begun_and_a_preference_that_cannot_be_used(self):
        decision = self.next_decision("--outcome", "wishlist", env={**self.env, "FAKE_SHOP_PR": "1"})  # PR 50 names #20
        self.assertEqual(decision["running"], {"kind": "pr", "number": 50})
        self.assertEqual({o["id"]: o["state"] for o in decision["outcomes"]}, {"checkout": "in_progress", "wishlist": "in_progress", "tracking": "passed"})
        self.assertEqual(decision["preferred"], {"id": "wishlist", "known": True, "used": False, "reason": "nothing workable: #20: has PR #50"})
        self.assertEqual(decision["next"]["number"], 13)

    def test_next_of_a_project_without_outcomes_ignores_a_preference(self):
        decision = json.loads(self.run_script("empty", "--next", "--milestone", "none", "--outcome", "checkout").stdout)
        self.assertTrue(decision["picker_ok"], decision["errors"])
        self.assertEqual((decision["order"], decision["preferred"], decision["outcomes"]), ("tier", None, None))
        self.assertEqual(decision["next"]["number"], 2)
        self.run_script("shop", "--json", "--outcome", "wishlist", expect=2)

    def test_next_stops_with_bounded_diagnostics_when_candidate_data_is_incomplete(self):
        proc = self.run_script("gitlab", "--next", "--milestone", "Large & ready",
                               env={**self.env, "FAKE_FAIL": "/notes"})
        self.assertLess(len(proc.stdout), 2000)
        result = json.loads(proc.stdout)
        self.assertFalse(result["picker_ok"])
        self.assertIsNone(result["next"])
        self.assertGreater(result["counts"]["errors"], len(result["errors"]))
        self.assertTrue(any("boom" in error for error in result["errors"]))

    def test_picker_reads_an_overridden_gitlab_milestone_and_all_candidate_notes(self):
        project = self.document("gitlab", "--picker", "--milestone", "Large & ready")["projects"][0]
        self.assertTrue(project["picker_ok"], project["errors"])
        self.assertEqual(project["milestone"], "Large & ready")
        issues = project["issues"]
        self.assertEqual(len(issues), 102)
        self.assertTrue(all(i["checked"] for i in issues))
        self.assertEqual([i["number"] for i in issues if not i["flags"]["blocked"]], [1])
        self.assertEqual(len(self.document("gitlab")["projects"][0]["issues"]), 2)

    def test_picker_preserves_maintainer_ownership_on_both_hosts(self):
        for stem, linked, unassigned in (("upstream", 11, 12), ("glm", 5, 6)):
            with self.subTest(stem=stem):
                project = self.document(stem, "--picker")["projects"][0]
                self.assertTrue(project["picker_ok"], project["errors"])
                self.assertEqual([i["number"] for i in project["issues"]], [linked, unassigned])
                self.assertTrue(project["issues"][0]["flags"]["pr"])
                self.assertFalse(project["issues"][1]["flags"]["pr"])

    def test_outcome_picker_ignores_the_milestone_override(self):
        project = self.document("glo", "--picker", "--milestone", "Unrelated")["projects"][0]
        self.assertTrue(project["picker_ok"], project["errors"])
        self.assertEqual(project["outcomes"]["next"]["number"], 3)

    def test_picker_checks_gitlab_mr_markers_past_the_normal_status_window(self):
        proc = self.run_script("gitlab", "--json", "--picker", env={**self.env, "FAKE_MR_HISTORY": "1"})
        project = json.loads(proc.stdout)["projects"][0]
        self.assertTrue(project["picker_ok"], project["errors"])
        self.assertEqual(project["prs"][0]["marker"]["kind"], "not_merged")

    def test_picker_marks_a_failed_later_page_or_candidate_comment_incomplete(self):
        for failure, reason in (("page=2", "issue list"), ("/issues/102/notes", "issue #102")):
            with self.subTest(failure=failure):
                proc = self.run_script("gitlab", "--json", "--picker", "--milestone", "Large & ready",
                                       env={**self.env, "FAKE_FAIL": failure})
                doc = json.loads(proc.stdout)
                project = doc["projects"][0]
                self.assertFalse(project["picker_ok"])
                self.assertTrue(any(error.startswith(reason + ":") for error in project["errors"]))
                self.assertNotIn("chain_ended", [item["kind"] for item in doc["needs_you"]])

    def test_gitlab_project_uses_note_counts_graphql_ci_and_remote_host(self):
        project = self.document("gitlab")["projects"][0]
        self.assertEqual(project["errors"], [])
        mrs = {m["number"]: m for m in project["prs"]}
        self.assertEqual((mrs[3]["ci"], mrs[3]["marker"]["kind"], mrs[3]["draft"], mrs[3]["parked"]), ("red", "not_merged", True, True))
        self.assertEqual((mrs[4]["ci"], mrs[4]["marker_label"]), ("none", "no review yet"))  # no notes, none requested
        issues = {i["number"]: i for i in project["issues"]}
        self.assertTrue(issues[2]["flags"]["blocked"])
        self.assertEqual(issues[2]["pr_numbers"], [3])  # MR 3 says "Refs #2"
        self.assertFalse(issues[1]["flags"]["blocked"])

    def test_github_project_whose_maintainer_merges_lists_only_ours_as_waiting(self):
        doc = self.document("upstream")
        project = doc["projects"][0]
        self.assertEqual((project["errors"], project["merge_by"], project["waiting"]), ([], "maintainer", [30, 31]))
        prs = {p["number"]: p for p in project["prs"]}
        self.assertEqual(sorted(prs), [30, 31])  # 32 is somebody else's
        self.assertEqual((prs[30]["ci"], prs[30]["review"], prs[30]["taken_over"], prs[30]["marker_label"]), ("green", "APPROVED", False, "approved"))
        self.assertEqual((prs[31]["ci"], prs[31]["review"], prs[31]["conflicts"]), ("red", "CHANGES_REQUESTED", True))
        self.assertEqual((prs[31]["taken_over"], prs[31]["foreign_authors"], prs[31]["marker_label"]), (True, ["maint"], "taken over by maintainer"))
        self.assertIsNone(prs[31]["marker"])
        self.assertEqual({i["number"] for i in project["issues"]}, {11, 12})  # assigned to us, or opened by us and unassigned
        self.assertEqual(project["issues"][0]["pr_numbers"], [30])
        # our open PR is no running chain: 12 is free, the worktree of 11 belongs to PR 30
        self.assertEqual([(i["kind"], i["url"]) for i in doc["needs_you"]], [("chain_ended", "https://gh/issues/12")])
        self.assertIn("nothing in progress, but 1 open unblocked issue(s), next #12", doc["needs_you"][0]["text"])

    def test_waiting_section_in_the_text_output(self):
        out = self.run_script("upstream").stdout
        self.assertIn("maintainer merges)", out)
        self.assertIn("  Waiting for maintainer (2)", out)
        self.assertNotIn("PRs (", out)
        waiting = out.split("Waiting for maintainer")[1].split("Issues")[0]
        self.assertRegex(waiting, r"#30 .*ci green\s+approved")
        self.assertRegex(waiting, r"#31 .*ci red\s+taken over by maintainer \(maint\)")
        self.assertNotIn("#32", out)

    def test_gitlab_project_whose_maintainer_merges_reads_commits_and_approval_per_mr(self):
        project = self.document("glm")["projects"][0]
        self.assertEqual(project["errors"], [])
        (mr,) = project["prs"]
        self.assertEqual((mr["number"], mr["ci"], mr["review"], mr["conflicts"]), (8, "red", "APPROVED", True))
        self.assertEqual((mr["taken_over"], mr["foreign_authors"]), (True, ["Maint"]))  # "Someone" is the checkout's git name, not "Me"
        self.assertEqual(project["waiting"], [8])
        self.assertEqual({i["number"] for i in project["issues"]}, {5, 6})

    def test_session_projects_are_not_changed_by_the_new_mode(self):
        project = self.document("demo")["projects"][0]
        self.assertEqual((project["merge_by"], project["waiting"]), ("session", []))
        self.assertTrue(all("taken_over" not in p for p in project["prs"]))
        self.assertNotIn("Waiting for maintainer", self.run_script("demo").stdout)

    def test_errors_stay_in_their_project_and_do_not_stop_the_run(self):
        doc = self.document("broken", "demo")
        broken = next(p for p in doc["projects"] if p["name"] == "kitbroken")
        demo = next(p for p in doc["projects"] if p["name"] == "kitdemo")
        self.assertTrue(any("is not a directory" in e for e in broken["errors"]))
        self.assertTrue(any("acme/nowhere" in e for e in broken["errors"]))
        self.assertEqual(demo["errors"], [])
        self.assertIn(("kitbroken", "error"), [(i["project"], i["kind"]) for i in doc["needs_you"]])
        text = self.run_script("broken").stdout
        self.assertIn("  ! ", text)

    def test_missing_cli_is_an_error_not_a_crash(self):
        only_git = self.base / "only-git"
        only_git.mkdir()
        (only_git / "git").write_text(f'#!/bin/sh\nexec "{shutil.which("git")}" "$@"\n')
        (only_git / "git").chmod(0o755)
        env = {**self.env, "PATH": str(only_git)}
        doc = json.loads(self.run_script("--json", "demo", env=env).stdout)
        project = doc["projects"][0]
        self.assertTrue(any("gh not found" in e for e in project["errors"]))
        self.assertEqual(len(project["worktrees"]), 3)  # the local part still works

    def with_milestone(self, milestone):
        briefs = self.base / "config" / "briefs"
        text = re.sub(r"^MILESTONE=.*$", f"MILESTONE={milestone}", (briefs / "empty.env").read_text(), flags=re.M)
        (briefs / "empty.env").write_text(text)
        return self.document("empty")["projects"][0]

    def test_milestone_without_open_issues_is_noted_and_unknown_one_is_an_error(self):
        project = self.with_milestone("M2")
        self.assertEqual(project["issues"], [])
        self.assertTrue(any("'M2' has no open issues" in n for n in project["notes"]))
        project = self.with_milestone("M9")
        self.assertTrue(any("no milestone found" in e for e in project["errors"]))

    def test_no_issues_skips_the_issue_list(self):
        project = self.document("demo", "--no-issues")["projects"][0]
        self.assertEqual(project["issues"], [])
        self.assertEqual(len(project["prs"]), 2)
        self.assertNotIn("chain_ended", [i["kind"] for i in self.document("empty", "--no-issues")["needs_you"]])

    # --- the outcome view ---

    def calls(self):
        return self.call_log.read_text().splitlines() if self.call_log.exists() else []

    def outcome_project(self, name="shop", env=None):
        return json.loads(self.run_script("--json", name, env=env).stdout)["projects"][0]

    def test_github_outcome_view_end_to_end(self):
        doc = self.document("shop")
        project = doc["projects"][0]
        self.assertEqual(project["errors"], [])
        view = project["outcomes"]
        self.assertEqual((view["source"], view["label_prefix"]), ("origin/main:docs/roadmap.md", "outcome:"))  # the pushed roadmap, not the checkout's
        self.assertEqual([(o["id"], o["status"], o["next_action"]) for o in view["outcomes"]],
                         [("checkout", "partially evidenced", "#13 implement"), ("wishlist", "not started", "#20 implement"), ("tracking", "passed", "none")])
        checkout = {i["number"]: i for i in view["outcomes"][0]["issues"]}
        self.assertEqual(list(checkout), [10, 11, 12, 13])  # tier first, then the written order; #17 was closed as not planned and is no issue of it
        self.assertEqual((checkout[10]["mode"], checkout[10]["skip"]), ("reconcile", "open owner question"))
        self.assertEqual((checkout[11]["state"], checkout[11]["evidence"]["effective"]), ("closed", "passed"))
        self.assertEqual((checkout[12]["requires"], checkout[12]["skip"]), ([13, 16], "requires #13 (open)"))  # #16 is closed: found by its number
        self.assertEqual({i["number"]: i["skip"] for i in view["outcomes"][1]["issues"]}, {20: None, 21: "held until the payment provider has signed"})
        self.assertEqual((view["next"]["number"], view["next"]["outcome"], view["next"]["mode"]), (13, "checkout", "implement"))
        self.assertEqual([(e["number"], e["reason"]) for e in view["skipped"]], [(10, "open owner question"), (12, "requires #13 (open)")])
        self.assertEqual([(i["number"], i["reason"]) for i in view["unassigned"]], [(30, "no outcome label")])  # the inbox issue is none
        self.assertEqual(view["violations"], [{"kind": "format", "text": "#99 named in the Outcomes section does not exist"}])
        self.assertEqual([(i["kind"], i["url"]) for i in doc["needs_you"]],
                         [("question", "https://gh/issues/10"), ("rule", ""), ("unassigned", "https://gh/issues/30"), ("chain_ended", "https://gh/issues/13")])
        self.assertEqual(doc["needs_you"][3]["text"], "nothing in progress, but next is #13 Payment provider (checkout, implement)")

    def test_a_foreign_comment_in_the_evidence_format_does_not_override_the_own_record(self):
        project = self.outcome_project()  # #11: its own `passed`, then a newer `failed` from a stranger
        done = next(i for i in project["outcomes"]["outcomes"][0]["issues"] if i["number"] == 11)
        self.assertEqual((done["evidence"]["effective"], done["evidence"]["observed"]), ("passed", "the cart shows Total 12.50"))
        self.assertEqual(project["outcomes"]["outcomes"][0]["status"], "partially evidenced")  # not `failed`
        self.assertIn("api user", self.calls())

    def test_the_project_file_can_add_accounts_whose_evidence_counts(self):
        briefs = self.base / "config" / "briefs"
        (briefs / "shop.env").write_text((briefs / "shop.env").read_text() + "OUTCOME_EVIDENCE_AUTHORS=Stranger\n")
        checkout = self.outcome_project()["outcomes"]["outcomes"][0]
        self.assertEqual(checkout["status"], "failed")  # the newest record of #11 is the stranger's, now one of ours
        self.assertEqual(next(i for i in checkout["issues"] if i["number"] == 11)["evidence"]["status"], "failed")

    def test_an_unknown_login_is_an_error_line_and_leaves_only_the_outcome_view_out(self):
        project = self.outcome_project(env={**self.env, "FAKE_FAIL": "api user"})
        self.assertEqual(project["errors"], ["outcome evidence authors: gh: boom"])
        self.assertIsNone(project["outcomes"])
        self.assertEqual((len(project["issues"]), project["prs_ok"]), (7, True))

    def test_the_calls_per_outcome_project_are_one_list_per_label_one_lookup_per_unlisted_number_and_the_open_issues(self):
        self.outcome_project()
        calls = self.calls()
        listed = sorted(call.split("--label ")[1].split()[0] for call in calls if "--label" in call)
        self.assertEqual(listed, ["outcome:checkout", "outcome:tracking", "outcome:wishlist"])
        self.assertTrue(all("--state all" in call and "--json number,title,state,labels,url,comments,stateReason" in call
                            for call in calls if "--label" in call))  # the close reason comes with the same call
        self.assertEqual(sorted(call.split()[2] for call in calls if call.startswith("issue view")), ["16", "99"])  # named, not labelled
        self.assertEqual(sum("--state open --limit 1000 --json number,title,labels,url" in call for call in calls), 1)

    def test_a_project_whose_file_name_is_part_of_another_is_selected_alone(self):
        site = f"PROJECT_NAME=kitshopsite\nREPO=acme/shopsite\nHOST_CLI=gh\nHOST_PR_ABBR=PR\nREPO_PATH={self.base / 'shop-site'}\nMAIN_BRANCH=main\nMILESTONE=none\n"
        (self.base / "config" / "briefs" / "shop-site.env").write_text(site)
        self.assertEqual([p["name"] for p in self.document("shop")["projects"]], ["kitshop"])  # `projects[0]` of a brief is this project
        self.assertEqual([p["name"] for p in self.document("shop-site")["projects"]], ["kitshopsite"])
        inside = json.loads(self.run_script("--json", cwd=self.shop).stdout)  # no argument: the project of the checkout
        self.assertEqual([p["name"] for p in inside["projects"]], ["kitshop"])
        self.assertEqual([p["name"] for p in self.document("sho")["projects"]], ["kitshopsite", "kitshop"])  # a part of a name still matches by part

    def test_the_script_finds_outcomes_py_from_any_working_directory(self):
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        doc = json.loads(self.run_script("--json", "shop", cwd=elsewhere).stdout)
        self.assertEqual(doc["projects"][0]["errors"], [])
        self.assertEqual(doc["projects"][0]["outcomes"]["next"]["number"], 13)

    def test_the_text_output_shows_the_block_before_the_issues(self):
        out = self.run_script("shop").stdout
        block = out.split("  Outcomes (")[1].split("  Issues (")[0]
        self.assertEqual(block.splitlines(), [
            "origin/main:docs/roadmap.md)",
            "    1. checkout [release-critical]  partially evidenced  #13 implement",
            "         #10    reconcile open    open owner question                           Receipt page",
            "         #11    implement closed  evidence passed                               Cart totals",
            "         #12    implement open    requires #13 (open)                           Card payment",
            "         #13    implement open    workable                                      Payment provider",
            "    2. wishlist  not started  #20 implement",
            "         #20    implement open    workable                                      Save an item",
            "         #21    implement open    held until the payment provider has signed    Share a wishlist",
            "    3. tracking  passed  none",
            "    Next: #13 (checkout, implement)  Payment provider",
            "    Skipped (2)",
            "      checkout: #10 Receipt page: open owner question",
            "      checkout: #12 Card payment: requires #13 (open)",
            "    Unassigned (1)",
            "      #30    Gift cards  [no outcome label]",
            "    Rules (1)",
            "      format: #99 named in the Outcomes section does not exist"])
        self.assertLess(out.index("  PRs: none open"), out.index("  Outcomes ("))
        self.assertLess(out.index("  Outcomes ("), out.index("  Issues (7)"))
        self.assertLess(out.index("  Issues (7)"), out.index("  Intake\n"))
        needs = out.split("Needs you")[-1]
        self.assertIn("[kitshop] rule: format: #99 named in the Outcomes section does not exist\n", needs)
        self.assertIn("[kitshop] chain_ended: nothing in progress, but next is #13 Payment provider (checkout, implement)", needs)

    def test_an_open_pr_and_an_issue_worktree_move_the_pick_and_end_no_chain(self):
        with_pr = self.outcome_project(env={**self.env, "FAKE_SHOP_PR": "1"})
        wishlist = {i["number"]: i["skip"] for i in with_pr["outcomes"]["outcomes"][1]["issues"]}
        self.assertEqual(wishlist[20], "has PR #50")  # the PR names #20 in its title
        self.assertEqual(with_pr["outcomes"]["next"]["number"], 13)
        doc = json.loads(self.run_script("--json", "shop", env={**self.env, "FAKE_SHOP_PR": "1"}).stdout)
        self.assertNotIn("chain_ended", [i["kind"] for i in doc["needs_you"]])
        git("worktree", "add", "-q", "../shop-issue-13", "-b", "issue-13", cwd=self.shop)
        doc = self.document("shop")
        view = doc["projects"][0]["outcomes"]
        self.assertEqual((view["next"]["number"], view["next"]["outcome"]), (20, "wishlist"))
        self.assertEqual([(e["number"], e["reason"]) for e in view["skipped"]],
                         [(10, "open owner question"), (12, "requires #13 (open)"), (13, "in progress (worktree)")])
        self.assertEqual(view["next"]["reason"], "first workable issue of outcome wishlist")
        self.assertNotIn("chain_ended", [i["kind"] for i in doc["needs_you"]])

    def test_gitlab_outcome_view_reads_issue_notes_and_looks_up_a_missing_number(self):
        project = self.document("glo")["projects"][0]
        self.assertEqual(project["errors"], [])
        view = project["outcomes"]
        self.assertEqual(view["source"], str(self.glo / "docs" / "roadmap.md"))  # no origin/main yet: the checkout's file
        (ship,) = view["outcomes"]
        self.assertEqual((ship["status"], ship["next"], ship["next_action"]), ("partially evidenced", 3, "#3 reconcile"))
        items = {i["number"]: i for i in ship["issues"]}
        self.assertEqual(list(items), [2, 3, 1])
        self.assertEqual((items[2]["skip"], items[3]["mode"], items[3]["skip"]), ("blocked: spec is wrong", "reconcile", None))
        self.assertEqual((items[1]["state"], items[1]["evidence"]["effective"], items[1]["evidence"]["issue_pr"]), ("closed", "passed", "#1 / MR #5"))  # a stranger's newer `failed` note is no evidence
        self.assertEqual((view["next"]["number"], view["next"]["mode"]), (3, "reconcile"))
        self.assertEqual([(e["number"], e["reason"]) for e in view["skipped"]], [(2, "blocked: spec is wrong")])
        self.assertEqual([(i["number"], i["reason"]) for i in view["unassigned"]], [(4, "no outcome label")])
        self.assertEqual(view["violations"], [{"kind": "format", "text": "#9 named in the Outcomes section does not exist"}])  # glab answered 404
        self.assertEqual([i["kind"] for i in self.document("glo")["needs_you"]], ["blocked", "rule", "unassigned", "chain_ended"])

    def test_a_roadmap_that_is_not_utf8_is_no_error_and_a_section_in_it_still_counts(self):
        plain = self.document("demo")["projects"][0]
        (self.demo / "docs").mkdir()
        (self.demo / "docs" / "roadmap.md").write_bytes("# Roadmap of the caf\xe9\n".encode("latin-1"))
        again = self.document("demo")["projects"][0]
        self.assertEqual((again["errors"], "outcomes" in again), (plain["errors"], False))  # as without the file
        self.assertNotIn("Outcomes", self.run_script("demo").stdout)
        (self.glo / "docs" / "roadmap.md").write_bytes("Caf\xe9 notes\n\n".encode("latin-1") + GLO_ROADMAP.encode())
        project = self.document("glo")["projects"][0]
        self.assertEqual(project["errors"], [])
        self.assertEqual(project["outcomes"]["next"]["number"], 3)

    def test_a_project_file_without_a_checkout_path_reads_no_roadmap_from_the_working_directory(self):
        (self.base / "config" / "briefs" / "norepo.env").write_text("PROJECT_NAME=kitnorepo\nREPO=acme/shop\nHOST_CLI=gh\nHOST_PR_ABBR=PR\n"
                                                                    "REPO_PATH=\nMAIN_BRANCH=main\nMILESTONE=none\n")
        self.assertTrue((self.shop / "docs" / "roadmap.md").exists())
        project = json.loads(self.run_script("--json", "norepo", cwd=self.shop).stdout)["projects"][0]
        self.assertNotIn("outcomes", project)

    def test_a_failed_outcome_call_is_an_error_line_and_leaves_only_the_outcome_view_out(self):
        project = self.outcome_project(env={**self.env, "FAKE_FAIL": "--label outcome:wishlist"})
        self.assertEqual(project["errors"], ["outcome issues outcome:wishlist: gh: boom"])
        self.assertIsNone(project["outcomes"])
        self.assertEqual((len(project["issues"]), project["prs_ok"], project["intake"]["created"]), (7, True, 0))
        out = self.run_script("shop", env={**self.env, "FAKE_FAIL": "--label outcome:wishlist"}).stdout
        self.assertIn("  ! outcome issues outcome:wishlist: gh: boom\n", out)
        self.assertNotIn("Outcomes (", out)
        doc = json.loads(self.run_script("--json", "shop", env={**self.env, "FAKE_FAIL": "issue view 99"}).stdout)
        self.assertEqual(doc["projects"][0]["errors"], ["outcome issue #99: gh: boom"])

    def test_without_the_pr_list_the_outcomes_are_not_evaluated(self):
        project = self.outcome_project(env={**self.env, "FAKE_FAIL": "pr list"})
        self.assertIsNone(project["outcomes"])
        self.assertEqual(project["errors"], ["PR list: gh: boom"])
        self.assertEqual(project["notes"], ["outcomes not evaluated: the PR list is unknown"])

    def test_projects_without_an_outcomes_section_get_no_outcome_output_and_no_outcome_call(self):
        (self.empty / "docs").mkdir()
        (self.empty / "docs" / "roadmap.md").write_text("# Roadmap\n\n## Milestone 1\n\n- one thing\n")  # a roadmap without the section
        names = ("demo", "empty", "gitlab", "upstream", "glm", "broken")
        doc = json.loads(self.run_script("--json", *names).stdout)
        self.assertEqual(len(doc["projects"]), 6)
        for project in doc["projects"]:
            self.assertNotIn("outcomes", project, project["name"])
        out = self.run_script(*names).stdout
        self.assertNotIn("Outcomes", out)
        self.assertNotIn("rule:", out)
        self.assertEqual([c for c in self.calls() if "--label" in c or "outcome" in c], [])
        self.assertTrue(all(c.endswith("--json comments") for c in self.calls() if c.startswith("issue view")))  # the inbox issue only

    def test_a_project_with_a_section_is_left_alone_when_the_maintainer_merges_or_issues_are_skipped(self):
        briefs = self.base / "config" / "briefs"
        original = (briefs / "shop.env").read_text()
        for extra, args in (("MERGE_BY=maintainer\n", ("shop",)), ("", ("shop", "--no-issues"))):
            (briefs / "shop.env").write_text(original + extra)
            self.call_log.unlink(missing_ok=True)
            project = json.loads(self.run_script("--json", *args).stdout)["projects"][0]
            self.assertEqual(project["errors"], [])
            self.assertNotIn("outcomes", project)
            self.assertEqual([c for c in self.calls() if "--label" in c], [])
            self.assertNotIn("Outcomes (", self.run_script(*args).stdout)
        (briefs / "shop.env").write_text(original)
        self.assertIn("outcomes", self.outcome_project())  # the same project with neither: the view is there

    def test_the_label_prefix_of_the_project_file_names_the_labels_that_are_listed(self):
        briefs = self.base / "config" / "briefs"
        (briefs / "shop.env").write_text((briefs / "shop.env").read_text() + "OUTCOME_LABEL_PREFIX=goal/\n")
        project = self.outcome_project()
        self.assertEqual(project["outcomes"]["label_prefix"], "goal/")
        self.assertEqual(sorted(c.split("--label ")[1].split()[0] for c in self.calls() if "--label" in c), ["goal/checkout", "goal/tracking", "goal/wishlist"])
        self.assertEqual(len(project["outcomes"]["unassigned"]), 7 - 1)  # nothing carries a goal/ label: every open issue but the inbox is unassigned

    def test_unknown_project_exits_one(self):
        proc = self.run_script("nothing-like-this", expect=1)
        self.assertIn("no project file matches", proc.stderr)


if __name__ == "__main__":
    unittest.main()

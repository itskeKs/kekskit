"""Tests for kit/common/scripts/check_hygiene.py. Offline: the two finders run on strings, the command line
runs against throwaway directories and git repositories under a temporary HOME. Every invisible character and
every personal path is built at run time, so this file passes the check it tests."""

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
SCRIPTS = ROOT / "kit" / "common" / "scripts"
SCRIPT = SCRIPTS / "check_hygiene.py"


def load_module():
    spec = importlib.util.spec_from_file_location("check_hygiene", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_hygiene"] = module
    spec.loader.exec_module(module)
    return module


ch = load_module()

ZWSP, ZWNJ, ZWJ = "\u200b", "\u200c", "\u200d"
BOM, VS16, E_ACUTE = "\ufeff", "\ufe0f", "\u00e9"
# Home paths, assembled so that no line of this file contains one.
MAC = "/" + "Users" + "/"
LINUX = "/" + "home" + "/"
WIN = "C:" + "\\" + "Users" + "\\"


def codes(text):
    return [(line, column) for line, column, _ in ch.unicode_findings(text)]


def named(text):
    return [message for _, _, message in ch.path_findings(text)]


class UnicodeFlaggedTest(unittest.TestCase):
    FLAGGED = (
        [0x00AD, 0x061C, 0x200B, 0x200C, 0x200D, 0xFEFF]
        + list(range(0x200E, 0x2010))      # LRM, RLM
        + list(range(0x202A, 0x202F))      # embeddings and overrides
        + list(range(0x2060, 0x2065))      # word joiner .. invisible plus
        + list(range(0x2066, 0x206A))      # isolates
        + [0xE0000, 0xE0001, 0xE0020, 0xE0041, 0xE007E, 0xE007F]
    )

    def test_each_code_point_is_flagged_between_ascii_letters(self):
        for code in self.FLAGGED:
            with self.subTest(code=f"U+{code:04X}"):
                found = ch.unicode_findings("a" + chr(code) + "b")
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0][:2], (1, 2))
                self.assertTrue(found[0][2].startswith(f"U+{code:04X} "), found[0][2])
                self.assertTrue(found[0][2].endswith("at column 2"), found[0][2])

    def test_the_whole_tag_block_is_flagged(self):
        text = "".join(chr(code) for code in range(0xE0000, 0xE0080))
        self.assertEqual(len(ch.unicode_findings(text)), 128)

    def test_neighbours_of_the_ranges_are_not_flagged(self):
        for code in (0xAC, 0xAE, 0x61B, 0x61D, 0x200A, 0x2010, 0x202F, 0x205F, 0x2065, 0xE0080, 0xFFFD):
            with self.subTest(code=f"U+{code:04X}"):
                self.assertEqual(ch.unicode_findings("a" + chr(code) + "b"), [])

    def test_variation_selectors_are_not_flagged(self):
        for code in list(range(0xFE00, 0xFE10)) + [0xE0100, 0xE01EF]:
            with self.subTest(code=f"U+{code:04X}"):
                self.assertEqual(ch.unicode_findings("a" + chr(code)), [])
        self.assertEqual(ch.unicode_findings("\u2764" + VS16 + " ok " + "\u2601" + "\ufe0e"), [])

    def test_plain_non_ascii_text_is_not_flagged(self):
        text = "caf\u00e9 \u2014 na\u00efve \u00fc\u00df \u4e2d\u6587 \U0001f600 \u0645\u0631\u062d\u0628\u0627\n"
        self.assertEqual(ch.unicode_findings(text), [])

    def test_the_message_names_the_code_point_and_never_contains_it(self):
        for code in (0x200B, 0xE0041, 0x202E):
            message = ch.unicode_findings("x" + chr(code))[0][2]
            self.assertTrue(message.isascii(), message)
            self.assertIn(f"U+{code:04X}", message)


class JoinerTest(unittest.TestCase):
    def test_joiners_between_visible_non_ascii_characters_are_fine(self):
        for name, text in (
            ("family emoji", "\U0001f469" + ZWJ + "\U0001f469" + ZWJ + "\U0001f467"),
            ("emoji with variation selector", "\u2764" + VS16 + ZWJ + "\U0001f525"),
            ("emoji with skin tone", "\U0001f9d1\U0001f3fd" + ZWJ + "\U0001f4bb"),
            ("devanagari ZWJ", "\u0915\u094d" + ZWJ + "\u0937"),
            ("persian ZWNJ", "\u0645\u06cc" + ZWNJ + "\u062e\u0648\u0627\u0647\u0645"),
            ("ZWNJ between accented letters", E_ACUTE + ZWNJ + E_ACUTE),
        ):
            with self.subTest(name):
                self.assertEqual(ch.unicode_findings(text), [])

    def test_joiners_next_to_ascii_are_flagged(self):
        for name, text in (
            ("ASCII before", "a" + ZWJ + E_ACUTE),
            ("ASCII after", E_ACUTE + ZWJ + "a"),
            ("space after", E_ACUTE + ZWJ + " "),
            ("end of line", E_ACUTE + ZWJ + "\n" + E_ACUTE),
            ("start of file", ZWJ + E_ACUTE),
            ("end of file", E_ACUTE + ZWJ),
            ("start of a line", E_ACUTE + "\n" + ZWNJ + E_ACUTE),
            ("non-ASCII space after", E_ACUTE + ZWJ + "\u00a0"),
            ("ideographic space before", "\u3000" + ZWNJ + E_ACUTE),
        ):
            with self.subTest(name):
                self.assertEqual(len(ch.unicode_findings(text)), 1)

    def test_a_run_of_joiners_is_flagged_even_between_visible_characters(self):
        # zero-width characters can carry bits; two or more in a row are never an emoji sequence
        for text in (E_ACUTE + ZWJ + ZWJ + E_ACUTE, E_ACUTE + ZWNJ + ZWJ + E_ACUTE, E_ACUTE + ZWJ + ZWNJ + ZWJ + E_ACUTE):
            with self.subTest(len(text)):
                self.assertEqual(len(ch.unicode_findings(text)), len(text) - 2)

    def test_a_joiner_next_to_another_flagged_character_is_flagged_with_it(self):
        found = ch.unicode_findings(E_ACUTE + ZWJ + ZWSP + E_ACUTE)
        self.assertEqual([item[2][:6] for item in found], ["U+200D", "U+200B"])
        found = ch.unicode_findings(E_ACUTE + "\u202e" + ZWNJ + E_ACUTE)
        self.assertEqual([item[2][:6] for item in found], ["U+202E", "U+200C"])

    def test_zero_width_space_is_never_excused(self):
        self.assertEqual(len(ch.unicode_findings(E_ACUTE + ZWSP + E_ACUTE)), 1)


class ByteOrderMarkTest(unittest.TestCase):
    def test_a_bom_as_the_first_character_is_fine(self):
        self.assertEqual(ch.unicode_findings(BOM + "text\n"), [])
        self.assertEqual(ch.unicode_findings(BOM), [])

    def test_a_bom_anywhere_else_is_flagged(self):
        self.assertEqual(codes("a" + BOM + "b"), [(1, 2)])
        self.assertEqual(codes("text\n" + BOM + "more"), [(2, 1)])
        self.assertEqual(codes(BOM + BOM), [(1, 2)])
        self.assertEqual(codes(BOM + "a\n" + BOM), [(2, 1)])
        self.assertEqual(codes("\n" + BOM), [(2, 1)])

    def test_a_bom_in_a_file_is_flagged_after_the_first_one_only(self):
        found = ch.unicode_findings(BOM + "a" + BOM + "b")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0][2].startswith("U+FEFF "))


class PositionTest(unittest.TestCase):
    def test_lines_count_from_1_with_unix_and_windows_line_endings(self):
        self.assertEqual(codes("ok\nsecond" + ZWSP + " line\n\n" + chr(0x200E)), [(2, 7), (4, 1)])
        self.assertEqual(codes("ok\r\nsecond" + ZWSP + " line\r\n" + chr(0x200E)), [(2, 7), (3, 1)])

    def test_other_line_separators_do_not_start_a_line(self):
        # U+2028 and the form feed split lines for str.splitlines but not for an editor or git
        self.assertEqual(codes("a\u2028b\x0cc" + ZWSP), [(1, 6)])

    def test_columns_count_characters_not_bytes(self):
        self.assertEqual(codes(E_ACUTE + "\U0001f600" + ZWSP), [(1, 3)])

    def test_every_occurrence_on_a_line_is_reported_in_order(self):
        self.assertEqual(codes("a" + ZWSP + "b" + chr(0x202E) + "c" + ZWSP), [(1, 2), (1, 4), (1, 6)])

    def test_a_long_run_is_reported_character_by_character(self):
        text = "x " + "".join(chr(0xE0041 + n) for n in range(5))
        self.assertEqual(codes(text), [(1, 3), (1, 4), (1, 5), (1, 6), (1, 7)])


class PathFlaggedTest(unittest.TestCase):
    def test_each_form_with_a_concrete_name_is_flagged(self):
        for name, text, shown in (
            ("macOS", "cd " + MAC + "jdoe/project", MAC + "jdoe"),
            ("Linux", "cd " + LINUX + "jdoe/project", LINUX + "jdoe"),
            ("Windows", "cd " + WIN + "jdoe\\project", WIN + "jdoe"),
            ("Windows with forward slashes", "C:/" + "Users" + "/jdoe/project", "C:/" + "Users" + "/jdoe"),
            ("Windows, escaped for JSON", "C:" + "\\\\" + "Users" + "\\\\" + "jdoe" + "\\\\x", "C:" + "\\\\" + "Users" + "\\\\" + "jdoe"),
            ("other drive letter", "D:" + "\\" + "Users" + "\\jdoe", "D:" + "\\" + "Users" + "\\jdoe"),
            ("Windows in lower case", "c:" + "\\" + "users" + "\\jdoe", "c:" + "\\" + "users" + "\\jdoe"),
            ("file URL", "file://" + MAC + "jdoe/x.md", MAC + "jdoe"),
            ("no path below the name", "home is " + LINUX + "jdoe", LINUX + "jdoe"),
            ("in a PATH list", "PATH=/usr/bin:" + LINUX + "jdoe/bin", LINUX + "jdoe"),
            ("inside quotes", '"' + MAC + 'jdoe/x"', MAC + "jdoe"),
            ("in a link", "[x](" + MAC + "jdoe/x.md)", MAC + "jdoe"),
        ):
            with self.subTest(name):
                found = named(text)
                self.assertEqual(len(found), 1, found)
                self.assertIn("'" + shown + "'", found[0])

    def test_names_with_dots_hyphens_digits_and_accents_are_flagged_whole(self):
        for name in ("j.doe", "jane-doe", "jdoe42", "jos\u00e9", "_svc"):
            with self.subTest(name):
                found = named(MAC + name + "/x")
                self.assertEqual(len(found), 1)
                self.assertIn("'" + MAC + name + "'", found[0])

    def test_trailing_punctuation_is_not_part_of_the_name(self):
        self.assertIn("'" + LINUX + "jdoe'", named("See " + LINUX + "jdoe.")[0])
        self.assertIn("'" + LINUX + "jdoe'", named("(" + LINUX + "jdoe)")[0])

    def test_the_column_points_at_the_start_of_the_path(self):
        self.assertTrue(named("ab " + MAC + "jdoe")[0].endswith("at column 4"))
        self.assertEqual([line for line, _, _ in ch.path_findings("x\n\n  " + LINUX + "jdoe")], [3])

    def test_several_paths_on_one_line_are_all_reported(self):
        self.assertEqual(len(named(MAC + "jdoe/a " + LINUX + "jane/b " + WIN + "joe")), 3)


class PathAllowedTest(unittest.TestCase):
    def test_placeholders_are_not_flagged(self):
        for text in (
            MAC + "<name>/x", MAC + "<user>/x", LINUX + "<you>/x", WIN + "<name>" + "\\x",
            MAC + "{user}/x", LINUX + "{{USER}}/x", MAC + "$USER/x", LINUX + "${USER}/x",
            WIN + "%USERNAME%" + "\\x", MAC + "*/x", LINUX + "[name]/x",
            LINUX + "you/x", LINUX + "user/x", LINUX + "username/x", LINUX + "name/x", MAC + "me/x",
            MAC + "USER/x", MAC + "You/x", LINUX + "you.", WIN + "USERNAME" + "\\x", WIN + "Public" + "\\x",
            MAC + "Shared/x", MAC + "Shared",
        ):
            with self.subTest(text):
                self.assertEqual(named(text), [])

    def test_a_directory_without_a_name_is_not_flagged(self):
        for text in (MAC.rstrip("/"), MAC, "the " + LINUX + " directory", LINUX + "\n", WIN, "see " + MAC + " and more"):
            with self.subTest(text):
                self.assertEqual(named(text), [])

    def test_relative_paths_and_urls_are_not_flagged(self):
        for text in (
            "." + LINUX + "jdoe/x", ".." + MAC + "jdoe/x", "~" + MAC + "jdoe", "src" + LINUX + "jdoe/x",
            "https://example.com" + LINUX + "jdoe/x", "api" + MAC + "jdoe", "xC:" + "\\" + "Users" + "\\jdoe",
            "/users/jdoe", "/HOME/jdoe",
        ):
            with self.subTest(text):
                self.assertEqual(named(text), [])

    def test_the_allow_list_is_short_and_lower_case(self):
        self.assertLessEqual(len(ch.PLACEHOLDER_NAMES), 10)
        self.assertTrue(all(name == name.lower() for name in ch.PLACEHOLDER_NAMES))


def clean_env(home):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", PYTHONIOENCODING="utf-8")
    return env


class TreeTest(unittest.TestCase):
    """A temporary directory with a `repo` inside it, plus a `home` that stands in for the real one."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        (self.base / "home").mkdir()
        self.env = clean_env(self.base / "home")

    def write(self, rel, content, root=None):
        path = (root or self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return path

    def git(self, *args, root=None):
        subprocess.run(["git", *args], cwd=root or self.root, env=self.env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def init(self, *tracked):
        self.git("init", "-q")
        if tracked:
            self.git("add", "--", *tracked)

    def run_script(self, *args, root=None, script=SCRIPT, cwd=None):
        command = [sys.executable, "-B", str(script)]
        if root is not False:
            command += ["--root", str(root or self.root)]
        done = subprocess.run(command + list(args), cwd=cwd, env=self.env, capture_output=True)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def findings(self, *args, **kwargs):
        code, out, err = self.run_script(*args, **kwargs)
        return code, [line for line in out.splitlines() if not line.startswith("check_hygiene:")], out, err


class OutputTest(TreeTest):
    def test_a_clean_tree_exits_0_and_says_so(self):
        self.write("a.md", "# Title\n\nPlain text, caf\u00e9, \U0001f600.\n")
        self.write("src/b.py", "print('hello')\n")
        code, out, err = self.run_script()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "check_hygiene: OK (2 text files, unicode, paths)\n")

    def test_a_finding_exits_1_with_path_line_and_message(self):
        self.write("docs/guide/a.md", "ok\nab" + ZWSP + "c\n")
        code, lines, out, err = self.findings()
        self.assertEqual(code, 1)
        self.assertEqual(lines, ["docs/guide/a.md:2: U+200B zero-width character at column 3"])
        self.assertIn("1 finding", err)
        self.assertNotIn("OK", out)

    def test_the_output_never_contains_an_invisible_character(self):
        self.write("a.md", "x" + ZWSP + chr(0xE0041) + chr(0x202E) + chr(0xAD) + "\n")
        _, out, err = self.run_script()
        self.assertTrue(out.isascii() and err.isascii(), out + err)
        self.assertEqual(out.count("U+"), 4)

    def test_findings_come_sorted_by_path_then_line_then_column(self):
        self.write("b.md", "a\n" + ZWSP + "\n")
        self.write("a.md", "x\ny\n" + MAC + "jdoe " + ZWSP + "\n")
        _, lines, _, _ = self.findings()
        self.assertEqual([line.split(": ")[0] for line in lines], ["a.md:3", "a.md:3", "b.md:2"])
        self.assertIn("personal home path", lines[0])
        self.assertIn("U+200B", lines[1])

    def test_usage_errors_exit_2(self):
        self.write("a.md", "ok\n")
        self.assertEqual(self.run_script("--check", "everything")[0], 2)
        self.assertEqual(self.run_script(root=self.base / "missing")[0], 2)
        self.assertEqual(self.run_script(root=self.root / "a.md")[0], 2)
        self.assertEqual(self.run_script("--no-such-flag")[0], 2)

    def test_the_default_root_is_the_parent_of_the_scripts_directory(self):
        self.write("scripts/check_hygiene.py", SCRIPT.read_bytes())
        self.write("a.md", "x" + ZWSP + "\n")
        code, out, _ = self.run_script(root=False, script=self.root / "scripts" / "check_hygiene.py", cwd=self.base)
        self.assertEqual(code, 1)
        self.assertIn("a.md:1: U+200B", out)


class CheckSelectionTest(TreeTest):
    def setUp(self):
        super().setUp()
        self.write("both.md", "x" + ZWSP + "\ncd " + LINUX + "jdoe\n")

    def kinds(self, *args):
        code, lines, _, _ = self.findings(*args)
        return code, sorted("unicode" if "U+" in line else "paths" for line in lines)

    def test_both_checks_run_by_default(self):
        self.assertEqual(self.kinds(), (1, ["paths", "unicode"]))

    def test_unicode_only(self):
        self.assertEqual(self.kinds("--check", "unicode"), (1, ["unicode"]))

    def test_paths_only(self):
        self.assertEqual(self.kinds("--check", "paths"), (1, ["paths"]))

    def test_the_option_is_repeatable(self):
        self.assertEqual(self.kinds("--check", "unicode", "--check", "paths"), (1, ["paths", "unicode"]))
        self.assertEqual(self.kinds("--check", "paths", "--check", "paths"), (1, ["paths"]))

    def test_a_check_that_finds_nothing_exits_0_and_names_the_checks_that_ran(self):
        self.write("both.md", "clean\n")
        code, out, _ = self.run_script("--check", "paths")
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, paths)\n"))

    def test_the_other_check_is_not_run(self):
        self.write("both.md", "x" + ZWSP + "\n")
        self.assertEqual(self.run_script("--check", "paths")[0], 0)
        self.write("both.md", "cd " + LINUX + "jdoe\n")
        self.assertEqual(self.run_script("--check", "unicode")[0], 0)


class ExcludeTest(TreeTest):
    def setUp(self):
        super().setUp()
        for rel in ("docs/a.md", "docs/deep/b.md", "docs2/c.md", "src/d.md", "top.md"):
            self.write(rel, "x" + ZWSP + "\n")

    def flagged(self, *args):
        _, lines, _, _ = self.findings(*args)
        return sorted(line.split(":")[0] for line in lines)

    def test_without_exclude_everything_is_checked(self):
        self.assertEqual(self.flagged(), ["docs/a.md", "docs/deep/b.md", "docs2/c.md", "src/d.md", "top.md"])

    def test_a_prefix_skips_what_starts_with_it(self):
        self.assertEqual(self.flagged("--exclude", "docs/"), ["docs2/c.md", "src/d.md", "top.md"])
        self.assertEqual(self.flagged("--exclude", "docs/deep/"), ["docs/a.md", "docs2/c.md", "src/d.md", "top.md"])
        self.assertEqual(self.flagged("--exclude", "top.md"), ["docs/a.md", "docs/deep/b.md", "docs2/c.md", "src/d.md"])

    def test_the_option_is_repeatable_and_ignores_a_leading_dot_slash(self):
        self.assertEqual(self.flagged("--exclude", "docs/", "--exclude", "./src/", "--exclude", "top.md"), ["docs2/c.md"])

    def test_excluding_everything_is_clean(self):
        code, out, _ = self.run_script("--exclude", "docs", "--exclude", "src/", "--exclude", "top.md")
        self.assertEqual((code, out), (0, "check_hygiene: OK (0 text files, unicode, paths)\n"))

    def test_an_empty_prefix_excludes_nothing(self):
        self.assertEqual(len(self.flagged("--exclude", "")), 5)

    def test_exclude_applies_to_both_checks(self):
        self.write("docs/p.md", MAC + "jdoe\n")
        self.assertEqual(self.flagged("--check", "paths", "--exclude", "docs/"), [])


class FileSetTest(TreeTest):
    def test_binary_files_are_skipped(self):
        self.write("image.png", b"\x89PNG\r\n\x1a\n\x00" + ZWSP.encode() + b"\xff" + LINUX.encode() + b"jdoe")
        self.write("utf16.txt", b"\xff\xfe" + ("x" + ZWSP).encode("utf-16-le"))
        self.write("text.md", "fine\n")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_a_file_with_a_nul_byte_is_binary_even_when_it_is_valid_utf8(self):
        self.write("blob.dat", b"ab\x00" + ZWSP.encode() + b"\n")
        self.write("text.md", "fine\n")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_a_stray_invalid_byte_does_not_hide_the_rest_of_a_text_file(self):
        self.write("notes.md", b"caf\xff ok\n" + b"ab" + ZWSP.encode() + b"\n" + LINUX.encode() + b"jdoe\n")
        code, lines, out, _ = self.findings()
        self.assertEqual(code, 1)
        self.assertEqual(lines[0], "notes.md:2: U+200B zero-width character at column 3")
        self.assertEqual(len(lines), 2)
        self.assertIn("personal home path", lines[1])

    def test_a_latin_1_file_without_a_nul_byte_counts_as_text(self):
        self.write("latin1.txt", b"caf\xe9 \xff\xfe\n")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_the_replacement_character_itself_is_not_a_finding(self):
        self.write("a.md", "caf\ufffd\n")
        self.assertEqual(self.run_script()[0], 0)

    def test_a_text_file_next_to_binary_files_is_still_checked(self):
        self.write("image.png", b"\x89PNG\r\n\x1a\n\xff\xfe")
        self.write("text.md", "x" + ZWSP)
        self.assertEqual(self.findings()[1], ["text.md:1: U+200B zero-width character at column 2"])

    def test_any_extension_counts_as_text_without_a_nul_byte(self):
        self.write("Makefile", "x" + ZWSP + "\n")
        self.write("noext", "x" + chr(0xE0041) + "\n")
        self.write(".hidden/env", "x" + chr(0x202E) + "\n")
        self.assertEqual(len(self.findings()[1]), 3)

    def test_an_unreadable_file_is_a_finding(self):
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        path = self.write("locked.md", "ok\n")
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        code, lines, _, _ = self.findings()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("locked.md: cannot read file"), lines[0])


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class GitFilesTest(TreeTest):
    def test_only_tracked_files_are_read(self):
        self.write("tracked.md", "x" + ZWSP + "\n")
        self.write("untracked.md", "x" + ZWSP + "\n")
        self.write("ignored/data.md", "x" + ZWSP + "\n")
        self.write(".gitignore", "ignored/\n")
        self.init("tracked.md", ".gitignore")
        code, lines, _, _ = self.findings()
        self.assertEqual((code, [line.split(":")[0] for line in lines]), (1, ["tracked.md"]))

    def test_untracked_files_alone_leave_the_check_clean(self):
        self.write("untracked.md", "x" + ZWSP + "\n" + MAC + "jdoe\n")
        self.write("tracked.md", "clean\n")
        self.init("tracked.md")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_the_working_tree_is_what_gets_read(self):
        self.write("a.md", "clean\n")
        self.init("a.md")
        self.write("a.md", "x" + ZWSP + "\n")
        self.assertEqual(self.findings()[0], 1)

    def test_a_tracked_file_that_was_deleted_is_ignored(self):
        self.write("gone.md", "x" + ZWSP + "\n")
        self.write("here.md", "clean\n")
        self.init("gone.md", "here.md")
        (self.root / "gone.md").unlink()
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_a_directory_below_the_top_level_is_walked_in_full(self):
        # a root that is not the top of the repository must never silently check nothing
        self.write("sub/untracked.md", "x" + ZWSP + "\n")
        self.write("top.md", "clean\n")
        self.init("top.md")
        code, lines, _, _ = self.findings(root=self.root / "sub")
        self.assertEqual((code, lines), (1, ["untracked.md:1: U+200B zero-width character at column 2"]))

    def test_file_names_with_spaces_and_non_ascii_letters_work(self):
        self.write("my notes/caf\u00e9 menu.md", "x" + ZWSP + "\n")
        self.init("my notes/caf\u00e9 menu.md")
        self.assertEqual(self.findings()[1], ["my notes/caf\u00e9 menu.md:1: U+200B zero-width character at column 2"])

    def test_exclude_works_in_a_repository(self):
        self.write("kit/a.md", "x" + ZWSP + "\n")
        self.write("b.md", "x" + ZWSP + "\n")
        self.init("kit/a.md", "b.md")
        self.assertEqual([line.split(":")[0] for line in self.findings("--exclude", "kit/")[1]], ["b.md"])

    def test_git_files_in_a_linked_worktree_are_found(self):
        self.write("a.md", "x" + ZWSP + "\n")
        self.init("a.md")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"],
                       cwd=self.root, env=self.env, check=True, stdout=subprocess.DEVNULL)
        linked = self.base / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked))
        self.assertEqual(self.findings(root=linked)[1], ["a.md:1: U+200B zero-width character at column 2"])


class WalkFilesTest(TreeTest):
    def test_a_directory_that_is_no_repository_is_walked_in_full(self):
        self.write("a.md", "x" + ZWSP + "\n")
        self.write("deep/er/b.md", "x" + chr(0xE0041) + "\n")
        self.write("c/.d/e.txt", MAC + "jdoe\n")
        code, lines, _, _ = self.findings()
        self.assertEqual(code, 1)
        self.assertEqual(sorted(line.split(":")[0] for line in lines), ["a.md", "c/.d/e.txt", "deep/er/b.md"])

    def test_the_dot_git_directory_is_never_entered(self):
        self.write(".git/hooks/sample.md", "x" + ZWSP + "\n")
        self.write(".git/config", "path = " + MAC + "jdoe\n")
        self.write("a.md", "clean\n")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_a_dot_git_file_is_skipped_too(self):
        self.write("sub/.git", "gitdir: " + MAC + "jdoe/repo.git\n")
        self.write("sub/a.md", "clean\n")
        self.assertEqual(self.run_script()[0], 0)


@unittest.skipUnless(hasattr(os, "symlink"), "no symlinks on this platform")
class SymlinkTest(TreeTest):
    def build(self):
        outside = self.base / "outside"
        self.write("bad.md", "x" + ZWSP + "\n", root=outside)
        self.write("dir/bad.md", "x" + ZWSP + "\n" + MAC + "jdoe\n", root=outside)
        self.write("real.md", "clean\n")
        os.symlink(outside / "bad.md", self.root / "file-link.md")
        os.symlink(outside / "dir", self.root / "dir-link")
        os.symlink("real.md", self.root / "inside-link.md")
        os.symlink(self.base / "missing", self.root / "dangling.md")

    def test_symlinks_are_skipped_when_walking(self):
        self.build()
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_symlinks_are_skipped_in_a_repository(self):
        self.build()
        self.init()
        self.git("add", "-A")
        code, out, _ = self.run_script()
        self.assertEqual((code, out), (0, "check_hygiene: OK (1 text files, unicode, paths)\n"))

    def test_a_root_that_is_a_symlink_to_a_directory_is_checked(self):
        self.write("a.md", "x" + ZWSP + "\n")
        os.symlink(self.root, self.base / "alias")
        code, lines, _, _ = self.findings(root=self.base / "alias")
        self.assertEqual((code, lines), (1, ["a.md:1: U+200B zero-width character at column 2"]))


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git and bash are needed")
class ChecksShTest(TreeTest):
    """kit/common/scripts/checks.sh, the pre-commit gate of a project, runs the unicode check only."""

    def setUp(self):
        super().setUp()
        (self.root / "scripts").mkdir()
        for name in ("checks.sh", "check_docs.py", "check_hygiene.py"):
            shutil.copy(SCRIPTS / name, self.root / "scripts" / name)
        self.write("README.md", "# Project\n")
        self.init()

    def checks(self):
        self.git("add", "-A")
        done = subprocess.run(["bash", "scripts/checks.sh"], cwd=self.root, env=self.env, capture_output=True)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def test_a_clean_repository_passes(self):
        code, out, err = self.checks()
        self.assertEqual(code, 0, out + err)
        self.assertIn("checks: PASS", err)

    def test_an_invisible_character_fails_the_gate(self):
        self.write("notes.md", "x" + ZWSP + "\n")
        code, out, err = self.checks()
        self.assertEqual(code, 1)
        self.assertIn("notes.md:1: U+200B", out)
        self.assertIn("checks: FAIL", err)

    def test_a_home_path_does_not_fail_the_gate(self):
        self.write("fixture.json", '{"cwd": "' + MAC + 'jdoe/x"}\n')
        code, out, err = self.checks()
        self.assertEqual(code, 0, out + err)

    def test_a_broken_link_still_fails_the_gate(self):
        self.write("notes.md", "[x](missing.md)\n")
        self.assertEqual(self.checks()[0], 1)


class SelfCheckTest(unittest.TestCase):
    def test_the_script_and_this_test_pass_their_own_check(self):
        for path in (SCRIPT, Path(__file__)):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path.name):
                self.assertEqual(ch.unicode_findings(text), [])
                self.assertEqual(ch.path_findings(text), [])


if __name__ == "__main__":
    unittest.main()

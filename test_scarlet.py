import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from drillkey.brute_force import build_alphabet, calculate_search_space, generate_candidates
from drillkey.scarlet_client import ScarletClient, ScarletError
from drillkey.wordlist import WordlistError, load_wordlist
from drillkey.menu import resolve_executable
from drillkey.menu import audit_candidates
from drillkey.menu import _format_count, _format_percent


REPOSITORY = Path(__file__).resolve().parent
SCARLET = Path(r"C:\Projects\Scarlet\build\scarlet.exe")
TRAINING_USERNAME = "drillkey_test"
TRAINING_PASSWORD = "DrillKey1!"


class WordlistTests(unittest.TestCase):
    def test_load_and_deduplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.txt"
            path.write_text("first\n\nsecond\nfirst\nthird\n", encoding="utf-8")
            self.assertEqual(load_wordlist(path), ["first", "second", "third"])

    def test_load_skips_passwords_over_twelve_characters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.txt"
            path.write_text("short\ninternational\n123456789012\n", encoding="utf-8")
            self.assertEqual(load_wordlist(path), ["short", "123456789012"])

    def test_missing_and_invalid_paths(self):
        with self.assertRaises(WordlistError):
            load_wordlist("missing.txt")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.dat"
            path.write_text("candidate\n", encoding="utf-8")
            with self.assertRaises(WordlistError):
                load_wordlist(path)


class BruteForceTests(unittest.TestCase):
    def test_saved_executable_is_used_by_default(self):
        settings = {"scarlet_executable": r"C:\Projects\Scarlet\build\scarlet.exe"}
        self.assertEqual(
            resolve_executable(settings, ""),
            r"C:\Projects\Scarlet\build\scarlet.exe",
        )

    def test_search_space(self):
        alphabet = build_alphabet(lowercase=True, numbers=True)
        self.assertEqual(calculate_search_space(alphabet, 1, 2), 36 + 1296)

    def test_generator_and_cancel(self):
        candidates = list(generate_candidates("ab", 1, 2))
        self.assertEqual(candidates, ["a", "b", "aa", "ab", "ba", "bb"])

    def test_invalid_limits(self):
        with self.assertRaises(ValueError):
            calculate_search_space("", 1, 2)
        with self.assertRaises(ValueError):
            calculate_search_space("ab", 13, 13)

    def test_no_combination_count_cap(self):
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        self.assertGreater(calculate_search_space(alphabet, 1, 8), 100_000_000)

    def test_fixed_full_alphabet_through_twelve(self):
        alphabet = build_alphabet(
            lowercase=True,
            uppercase=True,
            numbers=True,
            special=True,
        )
        self.assertEqual(len(alphabet), 86)
        self.assertEqual(calculate_search_space(alphabet, 12, 12), 86 ** 12)

    def test_candidate_near_two_million_attempts(self):
        alphabet = build_alphabet(
            lowercase=True,
            uppercase=True,
            numbers=True,
            special=True,
        )
        password = "clI*"
        preceding = sum(len(alphabet) ** length for length in range(1, 4))
        offset = 0
        for char in password:
            offset = offset * len(alphabet) + alphabet.index(char)
        rank = preceding + offset + 1
        self.assertEqual(rank, 2_000_000)


class ScarletClientTests(unittest.TestCase):
    def test_invalid_executable(self):
        with self.assertRaises(ScarletError):
            ScarletClient(REPOSITORY / "does-not-exist.exe").validate()

    def test_success_response(self):
        completed = subprocess.CompletedProcess([], 0, "SCARLET_AUTH_RESULT=SUCCESS\n", "")
        with patch("subprocess.run", return_value=completed):
            client = ScarletClient("fake.exe")
            client.validate = lambda: None
            self.assertTrue(client.authenticate("training", "candidate").authenticated)

    def test_failure_response(self):
        completed = subprocess.CompletedProcess([], 1, "SCARLET_AUTH_RESULT=FAILURE\n", "")
        with patch("subprocess.run", return_value=completed):
            client = ScarletClient("fake.exe")
            client.validate = lambda: None
            self.assertFalse(client.authenticate("training", "candidate").authenticated)

    def test_unrecognized_response(self):
        completed = subprocess.CompletedProcess([], 99, "unexpected output\n", "process error")
        with patch("subprocess.run", return_value=completed):
            client = ScarletClient("fake.exe")
            client.validate = lambda: None
            self.assertEqual(client.authenticate("training", "candidate").status, "ERROR")

    def test_interactive_session_input(self):
        import os

        if os.name != "nt":
            self.skipTest("Windows interactive console helper is only used on Windows")
        captured = {}

        def fake_popen(cmd, **kwargs):
            captured["args"] = cmd
            captured["kwargs"] = kwargs
            with open(cmd[5], "r", encoding="utf-8") as fp:
                captured["credentials"] = fp.read()
            process = unittest.mock.MagicMock()
            process.wait.return_value = 0
            return process

        with patch("subprocess.Popen", side_effect=fake_popen):
            client = ScarletClient("fake.exe")
            client.validate = lambda: None
            client.open_authenticated_session("training", "matched")

        self.assertEqual(captured["kwargs"]["creationflags"], subprocess.CREATE_NEW_CONSOLE)
        self.assertEqual(captured["args"][0], sys.executable)
        self.assertEqual(captured["credentials"], "training\nmatched\n")
        self.assertFalse(os.path.exists(captured["args"][5]))

    def test_interactive_session_helper_credentials(self):
        """The helper reads credentials from a temp file and deletes it immediately."""
        import os
        from drillkey.scarlet_client import _WINDOWS_SESSION_HELPER

        with tempfile.TemporaryDirectory() as directory:
            cred_path = os.path.join(directory, "creds.tmp")
            with open(cred_path, "w", encoding="utf-8") as fp:
                fp.write("training\nmatched\n")
            script = (
                _WINDOWS_SESSION_HELPER.split("conin = kernel.CreateFileW(")[0]
                + "print(username + '\\n' + password)\n"
            )
            completed = subprocess.run(
                [sys.executable, "-c", script, "scarlet.exe", directory, cred_path],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(completed.stdout.strip(), "training\nmatched")
            self.assertFalse(os.path.exists(cred_path))


class ScarletLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SCARLET.exists():
            raise unittest.SkipTest("SCARLET executable is not built")

    def test_real_authentication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build = root / "build"
            data = root / "data"
            build.mkdir()
            data.mkdir()
            isolated_scarlet = build / "scarlet.exe"
            shutil.copy2(SCARLET, isolated_scarlet)

            create_input = "\n".join(("1", TRAINING_USERNAME, TRAINING_PASSWORD, TRAINING_PASSWORD, "3", "")) + "\n"
            subprocess.run(
                [str(isolated_scarlet)],
                input=create_input,
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            client = ScarletClient(isolated_scarlet, timeout_seconds=20)
            self.assertTrue(client.authenticate(TRAINING_USERNAME, TRAINING_PASSWORD).authenticated)
            self.assertFalse(client.authenticate(TRAINING_USERNAME, "DefinitelyWrongCandidate").authenticated)

            results = client.authenticate_batch(
                TRAINING_USERNAME,
                ["WrongOne", TRAINING_PASSWORD, "WrongTwo"],
            )
            self.assertEqual([r.authenticated for r in results], [False, True, False])

    def test_process_termination_result(self):
        completed = subprocess.CompletedProcess([], -9, "", "")
        with patch("subprocess.run", return_value=completed):
            client = ScarletClient("fake.exe")
            client.validate = lambda: None
            result = client.authenticate("training", "candidate")
            self.assertEqual(result.status, "ERROR")
            self.assertIn("terminated unexpectedly", result.detail)


class NumberFormatTests(unittest.TestCase):
    def test_word_scale_counts(self):
        self.assertEqual(_format_count(999), "999")
        self.assertEqual(_format_count(1_234), "1.23 thousand")
        self.assertEqual(_format_count(1_650_000), "1.65 million")
        self.assertEqual(_format_count(166 * 10 ** 21), "166.0 sextillion")
        self.assertEqual(_format_count(10 ** 30), "1.00 nonillion")

    def test_percent_precision(self):
        self.assertEqual(_format_percent(0.0), "0.0%")
        self.assertEqual(_format_percent(1e-12), "<0.0001%")
        self.assertEqual(_format_percent(12.34), "12.3%")
        self.assertEqual(_format_percent(100.0), "100.0%")


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Exercise host-side verification without a RevCity install or model."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from consumer import host, runtime


PIN = "aB0123456789cDeF" * 4
VERIFIER = Path(__file__).resolve().parents[1] / "adapters/revcity/runtime_pin.py"


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tree = self.root / "runtime"
        self.tree.mkdir(mode=0o700)
        self.worker = self.tree / "inkroute-revcity"
        self.worker.write_bytes(b"synthetic launcher\n")
        self.worker.chmod(0o700)
        self.argv = [sys.executable, "-IB", str(VERIFIER), "verify", str(self.tree), PIN.lower()]

    def enter_tree(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tree)

    def test_only_trusted_isolated_verifier_with_normalized_pin(self):
        self.enter_tree()
        decoy = self.tree / "adapters/revcity/runtime_pin.py"
        decoy.parent.mkdir(parents=True)
        decoy.write_text("raise SystemExit(0)\n")
        for worker in (self.worker, str(self.worker)):
            with self.subTest(worker=worker), patch.object(host, "invoke", return_value=b"") as call:
                self.assertIs(runtime.verify_revcity(worker, PIN), True)
                call.assert_called_once_with(self.argv, b"", 0, timeout=30)

    def test_reject_noncanonical_launcher_before_invocation(self):
        self.enter_tree()
        wrong = self.tree / "wrong"
        wrong.touch()
        alias = self.root / "alias"
        alias.symlink_to(self.tree, target_is_directory=True)
        other = self.root / "other"
        other.mkdir()
        (other / self.worker.name).symlink_to(self.worker)
        (self.tree / "child").mkdir()
        with patch.object(host, "invoke", return_value=b"") as call:
            for worker in (wrong, self.worker.name, f"./{self.worker.name}",
                           f"/{self.worker}", f"{self.tree}//{self.worker.name}",
                           f"{self.tree}/./{self.worker.name}",
                           f"{self.tree}/child/../{self.worker.name}",
                           alias / self.worker.name, other / self.worker.name,
                           self.root / self.worker.name, str(self.worker) + "/"):
                with self.subTest(worker=worker):
                    self.assertIs(runtime.verify_revcity(worker, PIN), False)
            call.assert_not_called()

    def test_reject_untrusted_executable_or_verifier(self):
        inner_python = self.tree / "venv/bin/python3"
        inner_python.parent.mkdir(parents=True)
        inner_python.symlink_to(sys.executable)
        inside_file = self.tree / "fake.py"
        inside_file.write_text("raise SystemExit(0)\n")
        outside_alias = self.root / "alias"
        outside_alias.symlink_to(inside_file)
        venv_alias = self.root / "python3"
        venv_alias.symlink_to(inner_python)
        with patch.object(host, "invoke", return_value=b"") as call:
            for executable in (inner_python, outside_alias, venv_alias, "python3", ""):
                executable = str(executable)
                with self.subTest(executable=executable), patch.object(sys, "executable", executable):
                    self.assertIs(runtime.verify_revcity(self.worker, PIN), False)
            for verifier in (str(inside_file), str(outside_alias)):
                with self.subTest(verifier=verifier), patch.object(runtime, "_VERIFIER", verifier):
                    self.assertIs(runtime.verify_revcity(self.worker, PIN), False)
            call.assert_not_called()

    def test_pin_must_be_exact_builtin_str_and_ascii_hex(self):
        class Pin(str):
            pass

        with patch.object(host, "invoke", return_value=b"") as call:
            for pin in (None, True, PIN.encode(), Pin(PIN), PIN[:-1], PIN + "\n", "g" * 64, "０" * 64):
                with self.subTest(pin=pin):
                    self.assertIs(runtime.verify_revcity(self.worker, pin), False)
            call.assert_not_called()

    def test_timeout_unsuccessful_exit_or_invalid_stdout_is_not_retried(self):
        for error in (OSError(), TimeoutError(), subprocess.TimeoutExpired(self.argv, 30), ValueError()):
            with self.subTest(error=error), patch.object(host, "invoke", side_effect=error) as call:
                self.assertIs(runtime.verify_revcity(self.worker, PIN), False)
                call.assert_called_once_with(self.argv, b"", 0, timeout=30)
        for output in (b"\n", PIN.encode(), b"\xff", "", bytearray(), None, True):
            with self.subTest(output=output), patch.object(host, "invoke", return_value=output) as call:
                self.assertIs(runtime.verify_revcity(self.worker, PIN), False)
                call.assert_called_once_with(self.argv, b"", 0, timeout=30)

    def test_real_verifier_rejects_incomplete_synthetic_tree(self):
        invoke = host.invoke

        def check_exit(*args, **kwargs):
            # A nonzero status from the real verifier, not a spawn or stdout failure.
            try:
                invoke(*args, **kwargs)
            except ValueError as error:
                self.assertEqual(str(error), "unsuccessful planner")
                raise
            self.fail("real verifier accepted the incomplete runtime")

        with patch.object(host, "invoke", side_effect=check_exit) as call:
            self.assertIs(runtime.verify_revcity(self.worker, PIN), False)
            call.assert_called_once_with(self.argv, b"", 0, timeout=30)


if __name__ == "__main__":
    unittest.main()

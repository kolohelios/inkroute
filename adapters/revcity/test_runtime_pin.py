"""Synthetic offline pin checks: no actual venv, model, or Nix store needed."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import runtime_pin as pin


class RuntimePinTests(unittest.TestCase):
    def setUp(self):
        # Match provisioning regardless of the runner's default group permissions.
        self.addCleanup(os.umask, os.umask(0o077))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = base / "runtime"
        self.root.mkdir(mode=0o700)
        checkout = base / "checkout"
        checkout.mkdir()
        for name in pin.MATCH:
            (checkout / name).write_bytes(b"synthetic checkout asset\n")
            (self.root / name).write_bytes((checkout / name).read_bytes())
        (self.root / pin.MATCH[0]).chmod(0o700)
        self.guard = self.root / pin.GUARD
        # Thin little-endian arm64 MH_EXECUTE header, followed by mock bytes.
        self.guard.write_bytes(bytes.fromhex("cffaedfe 0c000001 00000000 02000000")
                               + bytes(16) + b"mock guard")
        self.guard.chmod(0o700)
        self.model = self.root / pin.MODEL
        self.model.write_bytes(b"synthetic model")
        (self.root / "venv/bin").mkdir(parents=True)
        (self.root / "venv/pyvenv.cfg").write_bytes(b"include-system-site-packages = false\n")
        self.package = self.root / "venv/package.py"
        self.package.write_bytes(b"raise SystemExit(99)\n")
        store = base / "store"
        self.nix = store / ("a" * 32 + "-python3-3.11.14")
        self.exe = self.nix / "bin/python3.11"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(pin.ARM64_EXEC + b"synthetic executable, never run")
        self.exe.chmod(0o555)
        self.exe.parent.chmod(0o555)
        self.nix.chmod(0o555)
        for name in pin.LINKS:
            (self.root / name).symlink_to(self.exe if name == pin.LINKS[-1] else "python3.11")
        data = self.model.read_bytes()
        self.enterContext(patch.multiple(pin, CHECKOUT=str(checkout), NIX_STORE=str(store),
                                        NIX_UID=os.geteuid(),
                                        MODEL_PIN=(len(data), hashlib.sha256(data).hexdigest())))
        self.enterContext(patch.object(pin.os, "uname", return_value=SimpleNamespace(
            sysname="Darwin", machine="arm64")))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pin.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self):
        self.assertEqual(self.cli("inspect", self.root), (3, "", ""))

    def test_cli_and_measured_tree(self):
        code, output, err = self.cli("inspect", self.root)
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(output, r"\A[0-9a-f]{64}\n\Z")
        expected = output.strip()
        self.assertEqual(self.cli("inspect", self.root), (0, output, ""))
        self.assertEqual(self.cli("verify", self.root, expected), (0, "", ""))
        self.assertEqual(self.cli("verify", self.root, "not-hex"), (2, "", ""))
        self.assertEqual(self.cli("inspect", "runtime"), (3, "", ""))

        def differs():
            self.assertEqual(self.cli("verify", self.root, expected), (3, "", ""))
            self.assertEqual(self.cli("inspect", self.root)[0], 0)
        os.utime(self.package, (0, 0))
        self.assertEqual(self.cli("verify", self.root, expected), (0, "", ""))
        original = self.package.read_bytes()
        self.package.write_bytes(original.replace(b"99", b"98"))
        differs()
        self.package.write_bytes(original)
        mode = self.package.stat().st_mode & 0o777
        self.package.chmod(mode ^ 0o100)
        differs()
        self.package.chmod(mode)
        renamed = self.package.with_name("renamed.py")
        self.package.rename(renamed)
        differs()
        renamed.rename(self.package)
        (self.package.parent / "empty").mkdir()
        differs()

    def test_required_assets(self):
        for name in (*pin.MATCH, pin.GUARD, pin.MODEL, "venv/pyvenv.cfg", *pin.LINKS):
            with self.subTest(name=name):
                path = self.root / name
                missing = self.root.parent / "missing"
                path.rename(missing)
                self.assert_refused()
                missing.rename(path)
        for name in (*pin.MATCH, pin.MODEL):
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                path.write_bytes(b"!" + original[1:])
                self.assert_refused()
                path.write_bytes(original)

    def test_guard_validation_and_pin(self):
        code, output, _ = self.cli("inspect", self.root)
        self.assertEqual(code, 0)
        expected = output.strip()
        original = self.guard.read_bytes()
        self.guard.write_bytes(original[:-1] + b"!")
        self.assertEqual(self.cli("verify", self.root, expected), (3, "", ""))
        code, changed, _ = self.cli("inspect", self.root)
        self.assertEqual(code, 0)
        self.assertNotEqual(changed, output)

        for unsafe in (0o600, 0o720, 0o702):
            with self.subTest(mode=oct(unsafe)):
                self.guard.chmod(unsafe)
                self.assert_refused()
        self.guard.chmod(0o700)
        for malformed in (b"#!xx" + original[4:],
                          original[:4] + b"\x07" + original[5:],  # not arm64
                          original[:12] + b"\x06" + original[13:],  # not MH_EXECUTE
                          original[:31]):
            with self.subTest(header=malformed):
                self.guard.write_bytes(malformed)
                self.assert_refused()
        self.guard.write_bytes(original)
        with patch.object(pin, "MAX_GUARD", len(original) - 1):
            self.assert_refused()
        self.guard.unlink()
        self.guard.symlink_to(self.root / pin.MATCH[0])
        self.assert_refused()

    def test_dedicated_safe_tree(self):
        extra = self.root / ".extra"
        extra.touch()
        self.assert_refused()
        extra.unlink()
        mode = self.package.stat().st_mode & 0o777
        for unsafe in (0o666, 0o6755):
            self.package.chmod(unsafe)
            self.assert_refused()
        self.package.chmod(mode)
        self.root.chmod(0o755)
        self.assert_refused()
        self.root.chmod(0o700)
        with patch.object(pin.os, "geteuid", return_value=os.geteuid() + 1):
            self.assert_refused()
        extra = self.package.with_name("extra")
        for make in (lambda: extra.symlink_to(self.package), lambda: os.mkfifo(extra),
                     lambda: os.link(self.package, extra)):
            make()
            self.assert_refused()
            extra.unlink()
        for limit in ("MAX_FILE", "MAX_BYTES", "MAX_DEPTH", "MAX_ENTRIES"):
            with patch.object(pin, limit, 1):
                self.assert_refused()

    def test_interpreter_validation_and_pin(self):
        expected = self.cli("inspect", self.root)[1].strip()
        self.exe.chmod(0o755)
        self.assert_refused()
        self.exe.chmod(0o555)
        with patch.object(pin, "NIX_UID", os.geteuid() + 1):
            self.assert_refused()
        alias = self.root / pin.LINKS[0]
        alias.unlink()
        alias.symlink_to("python3")
        self.assert_refused()
        alias.unlink()
        alias.symlink_to("python3.11")
        with patch.object(pin.os, "uname", return_value=SimpleNamespace(
                sysname="Darwin", machine="x86_64")):
            self.assert_refused()
        self.exe.chmod(0o755)
        self.exe.write_bytes(b"wrong format")
        self.exe.chmod(0o555)
        self.assert_refused()
        self.exe.chmod(0o755)
        self.exe.write_bytes(pin.ARM64_EXEC + b"different synthetic executable")
        self.exe.chmod(0o555)
        self.assertEqual(self.cli("verify", self.root, expected), (3, "", ""))
        code, output, _ = self.cli("inspect", self.root)
        self.assertEqual(code, 0)
        link = self.root / pin.LINKS[-1]
        link.unlink()
        link.symlink_to(self.package)
        self.assert_refused()
        moved = self.nix.with_name("b" * 32 + "-python3-3.11.14")
        self.nix.rename(moved)
        link.unlink()
        link.symlink_to(moved / "bin/python3.11")
        code, moved_output, _ = self.cli("inspect", self.root)
        self.assertEqual(code, 0)
        self.assertNotEqual(output, moved_output)


if __name__ == "__main__":
    unittest.main()

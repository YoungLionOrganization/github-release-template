from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "releases/stage_pacman.py"
TOOLS = ("bsdtar", "repo-add", "gpg", "gpgv")


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "Arch repository tools required")
class PacmanStagingTest(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run(args, check=True, capture_output=True, text=True).stdout

    def test_signs_packages_and_repository_and_keeps_previous_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyring = root / "gnupg"
            keyring.mkdir(mode=0o700)
            gpg = ("gpg", "--batch", "--homedir", str(keyring))
            self.run_tool(*gpg, "--passphrase", "", "--quick-gen-key",
                          "YoungLion Pacman test <test@example.org>", "ed25519", "sign", "1d")
            listing = self.run_tool(*gpg, "--with-colons", "--list-secret-keys")
            fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
            pool = root / "pool"
            pool.mkdir()
            metadata = root / ".PKGINFO"

            def package(version, architecture="x86_64"):
                metadata.write_text(
                    f"pkgname = example\npkgbase = example\npkgver = {version}\n"
                    f"pkgdesc = Fixture\nsize = 0\narch = {architecture}\n"
                )
                filename = f"example-{version}-{architecture}.pkg.tar.zst"
                self.run_tool("bsdtar", "--zstd", "-cf", pool / filename, "-C", root, ".PKGINFO")
                return filename

            previous = package("2-1")
            latest = package("10-1")
            output = root / "snapshot"
            command = (sys.executable, SCRIPT, "--pool", pool, "--repository", "younglion",
                       "--architecture", "x86_64", "--gnupg-home", keyring, "--fingerprint", fingerprint)
            self.run_tool(*command, "--output", output)
            trust = root / "trust.gpg"
            self.run_tool(*gpg, "--output", trust, "--export", fingerprint)
            for name in (previous, latest, "younglion.db", "younglion.files"):
                artifact = output / name
                self.assertFalse(artifact.is_symlink())
                self.run_tool("gpgv", "--keyring", trust, output / (name + ".sig"), artifact)
            index = self.run_tool("bsdtar", "-tf", output / "younglion.db")
            self.assertIn("example-10-1/desc", index)
            self.assertNotIn("example-2-1/desc", index)
            package("3-1", architecture="aarch64")
            rejected = subprocess.run((*command, "--output", root / "bad"), capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("architecture", rejected.stderr)
            self.assertFalse((root / "bad").exists())
            self.run_tool("gpgconf", "--homedir", str(keyring), "--kill", "gpg-agent")

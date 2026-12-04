from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "releases/stage_flatpak.py"
TOOLS = ("flatpak", "ostree", "gpg", "gpgconf")


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "Flatpak and OSTree tools required")
class FlatpakStagingTest(unittest.TestCase):
    def run_tool(self, *args):
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_signed_history_can_be_pulled_against_approved_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyring = root / "keyring"
            keyring.mkdir(mode=0o700)
            gpg = ("gpg", "--batch", "--homedir", str(keyring))
            self.run_tool(*gpg, "--passphrase", "", "--quick-gen-key",
                          "YoungLion Flatpak test <test@example.org>", "ed25519", "sign", "1d")
            listing = self.run_tool(*gpg, "--with-colons", "--list-secret-keys")
            fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
            public_key = root / "public.gpg"
            self.run_tool(*gpg, "--output", public_key, "--export", fingerprint)
            build = root / "build"
            program = build / "files/bin/fixture"
            program.parent.mkdir(parents=True)
            (build / "metadata").write_text(
                "[Application]\nname=xyz.younglion.OfflineFixture\n"
                "runtime=org.freedesktop.Platform/x86_64/25.08\n"
                "sdk=org.freedesktop.Sdk/x86_64/25.08\ncommand=fixture\n"
            )
            program.write_text("#!/bin/sh\necho first\n")
            program.chmod(0o755)
            self.run_tool("flatpak", "build-finish", "--command=fixture", build)
            ref = "app/xyz.younglion.OfflineFixture/x86_64/stable"
            source = root / "source"
            self.run_tool("flatpak", "build-export", "--arch=x86_64", source, build, "stable")
            previous = self.run_tool("ostree", f"--repo={source}", "rev-parse", ref).strip()
            command = (sys.executable, SCRIPT, "--ref", ref, "--gnupg-home", keyring, "--fingerprint", fingerprint)
            first = root / "first"
            self.run_tool(*command, "--source", source, "--output", first)
            old_signature = first / "objects" / previous[:2] / (previous[2:] + ".commitmeta")
            program.write_text("#!/bin/sh\necho second\n")
            self.run_tool("flatpak", "build-export", "--arch=x86_64", first, build, "stable")
            second = root / "second"
            self.run_tool(*command, "--source", first, "--output", second)
            self.assertEqual(old_signature.read_bytes(), (second / old_signature.relative_to(first)).read_bytes())

            client = root / "client"
            ostree = ("ostree", f"--repo={client}")
            self.run_tool(*ostree, "init", "--mode=archive")
            self.run_tool(*ostree, "remote", "add", f"--gpg-import={public_key}", "--set=gpg-verify=true",
                          "--set=gpg-verify-summary=true", "staging", second.as_uri())
            summary = self.run_tool(*ostree, "remote", "summary", "staging")
            self.assertIn(ref, summary)
            self.run_tool(*ostree, "pull", "--depth=-1", "staging", ref)
            self.assertIn("echo first", self.run_tool(*ostree, "cat", previous, "/files/bin/fixture"))
            self.assertIn("echo second", self.run_tool(*ostree, "cat", f"staging:{ref}", "/files/bin/fixture"))
            (second / "summary.sig").write_bytes(b"invalid summary signature")
            rejected = subprocess.run((*ostree, "remote", "summary", "staging"), text=True, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.run_tool("gpgconf", "--homedir", str(keyring), "--kill", "gpg-agent")

import gzip
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


SCRIPT = Path(__file__).resolve().parents[1] / "releases/stage_rpm.py"
TOOLS = ("createrepo_c", "rpm", "rpmbuild", "rpmkeys", "rpmsign", "gpg", "gpgv")


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "RPM 6 and repository tools required")
class RpmStagingTest(unittest.TestCase):
    def run_tool(self, *args):
        result = subprocess.run(args, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_signed_v4_packages_and_retained_bytes(self):
        if not self.run_tool("rpm", "--version").startswith("RPM version 6."):
            self.skipTest("This staging tool uses RPM 6 to sign v4 packages")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keys = root / "keys"
            keys.mkdir(mode=0o700)
            gpg = ("gpg", "--batch", "--homedir", str(keys))
            self.run_tool(*gpg, "--passphrase", "", "--quick-gen-key",
                          "YoungLion RPM test <test@example.org>", "rsa2048", "sign", "1d")
            listing = self.run_tool(*gpg, "--with-colons", "--list-secret-keys")
            fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
            pool = root / "pool"
            pool.mkdir()
            top = root / "build"
            top.mkdir()
            spec = top / "fixture.spec"

            def build(version, rpm_format=4):
                spec.write_text(
                    "Name: younglion-rpm-fixture\n"
                    f"Version: {version}\n"
                    "Release: 1\nSummary: Test fixture\nLicense: MIT\nBuildArch: noarch\n"
                    "%description\nFixture for RPM signature checks.\n"
                    "%install\nmkdir -p %{buildroot}/usr/share/younglion-rpm\n"
                    "echo fixture > %{buildroot}/usr/share/younglion-rpm/version\n"
                    "%files\n/usr/share/younglion-rpm/version\n"
                )
                self.run_tool("rpmbuild", "--define", f"_topdir {top}", "--define", f"_rpmformat {rpm_format}",
                              "--define", "__os_install_post %{nil}", "-bb", spec)
                output = top / "RPMS/noarch" / f"younglion-rpm-fixture-{version}-1.noarch.rpm"
                shutil.copyfile(output, pool / output.name)
                return output.name

            old = build("1")
            first = root / "first"
            command = (sys.executable, SCRIPT, "--pool", pool, "--architecture", "x86_64",
                       "--gnupg-home", keys, "--fingerprint", fingerprint)
            self.run_tool(*command, "--output", first)
            signed = first / "Packages" / old
            self.assertNotEqual(signed.read_bytes(), (pool / old).read_bytes())
            self.assertEqual(self.run_tool("rpm", "-qp", "--qf", "%{RPMFORMAT}", signed), "4")
            shutil.copyfile(signed, pool / old)
            new = build("2")
            second = root / "second"
            self.run_tool(*command, "--output", second)
            self.assertEqual(signed.read_bytes(), (second / "Packages" / old).read_bytes())
            trust = root / "trust.gpg"
            self.run_tool(*gpg, "--output", trust, "--export", fingerprint)
            repomd = second / "repodata/repomd.xml"
            self.run_tool("gpgv", "--keyring", trust, str(repomd) + ".asc", repomd)
            metadata = ET.parse(repomd).getroot()
            primary = next(item for item in metadata if item.get("type") == "primary")
            location = primary.find("{*}location").get("href")
            with gzip.open(second / location, "rt") as stream:
                text = stream.read()
            self.assertIn(old, text)
            self.assertIn(new, text)
            corrupted = pool / old
            corrupted.write_bytes(corrupted.read_bytes()[:-16] + b"invalid payload!")
            rejected = subprocess.run((*command, "--output", root / "corrupted"), capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("rpmkeys", rejected.stderr)
            self.assertFalse((root / "corrupted").exists())
            shutil.copyfile(signed, corrupted)
            build("3", rpm_format=6)
            rejected = subprocess.run((*command, "--output", root / "bad"), capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("RPM v4", rejected.stderr)
            self.assertFalse((root / "bad").exists())
            self.run_tool("gpgconf", "--homedir", str(keys), "--kill", "gpg-agent")

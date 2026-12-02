from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "releases"))
from apt_pilot import exercise, LocalStore  # noqa: E402


@unittest.skipUnless(all(shutil.which(tool) for tool in ("dpkg-deb", "dpkg-scanpackages", "apt-ftparchive", "gpg", "gpgv")),
                     "APT and GPG tools required")
class AptPilotTest(unittest.TestCase):
    def test_interruption_retry_and_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(Path(directory) / "http")
            phases = []

            def client(phase, version, head):
                phases.append((phase, version))

            try:
                evidence = exercise(store, Path(directory), "pilot-test", client)
            finally:
                subprocess.run(("gpgconf", "--homedir", Path(directory) / "keyring", "--kill", "gpg-agent"), check=False)
            self.assertEqual(phases, [("initial", "1.0"), ("interrupted", "1.0"),
                                      ("upgrade", "2.0"), ("rollback", "1.0")])
            self.assertEqual(evidence["inrelease"]["initial"], evidence["inrelease"]["rollback"])
            self.assertNotEqual(evidence["inrelease"]["initial"], evidence["inrelease"]["upgrade"])
            self.assertEqual(set(evidence["packages"]), {"1.0", "2.0"})

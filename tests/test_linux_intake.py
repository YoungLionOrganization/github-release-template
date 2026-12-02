import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "releases"))
import intake_linux


class LinuxIntakeTest(unittest.TestCase):
    def setUp(self):
        self.source = intake_linux.load_sources()["sources"]["YoungLionOrganization/Calendar"]
        self.sha = "a" * 40
        self.run_id = 57
        self.run = {
            "id": self.run_id, "head_sha": self.sha, "head_branch": "main",
            "head_repository": {"id": self.source["repository_id"]},
            "path": self.source["workflow"], "event": "workflow_dispatch",
            "status": "completed", "conclusion": "success",
        }

    def test_run_rejects_fork_branch_and_wrong_head(self):
        intake_linux.verify_run(self.source, self.run, self.run_id, self.sha, self.sha)
        self.run["head_repository"]["id"] = 999
        with self.assertRaisesRegex(ValueError, "source repository"):
            intake_linux.verify_run(self.source, self.run, self.run_id, self.sha, self.sha)
        self.run["head_repository"]["id"] = self.source["repository_id"]
        with self.assertRaisesRegex(ValueError, "branch head"):
            intake_linux.verify_run(self.source, self.run, self.run_id, self.sha, "b" * 40)

    def test_zip_requires_verified_commit_and_exact_safe_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "artifact.zip"
            entries = {
                "younglion-calendar-0.2.2-r0-nuraos-alpine-3.23-aarch64.apk": b"sample APK",
                "builder-fixture.rsa.pub": b"public key fixture",
                "BUILD-INFO.txt": f"commit={self.sha}\n".encode(),
            }
            checksums = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in entries.items())
            with zipfile.ZipFile(path, "w") as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
                archive.writestr("SHA256SUMS", checksums)
            intake_linux.verify_archive(path, self.source, self.sha)
            with self.assertRaisesRegex(ValueError, "build commit"):
                intake_linux.verify_archive(path, self.source, "b" * 40)
            with zipfile.ZipFile(path, "a") as archive:
                archive.writestr("../unsafe", "rejected")
            with self.assertRaisesRegex(ValueError, "allowlist"):
                intake_linux.verify_archive(path, self.source, self.sha)

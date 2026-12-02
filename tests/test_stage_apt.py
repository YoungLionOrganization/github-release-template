import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "releases/stage_apt.py"
TOOLS = ("dpkg-deb", "dpkg-scanpackages", "apt-ftparchive", "gpg", "gpgv")

sys.path.insert(0, str(SCRIPT.parent))


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "APT and GPG tools required")
class AptStagingTest(unittest.TestCase):
    def run_tool(self, *args, **kwargs):
        return subprocess.run(args, text=True, capture_output=True, check=True, **kwargs).stdout

    def test_signed_snapshot_preserves_versions_and_rejects_wrong_architecture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            keyring = root / "gnupg"
            keyring.mkdir(mode=0o700)
            gpg = ("gpg", "--batch", "--homedir", str(keyring))
            self.run_tool(*gpg, "--passphrase", "", "--quick-gen-key",
                          "YoungLion staging test <test@example.org>", "ed25519", "sign", "1d")
            listing = self.run_tool(*gpg, "--with-colons", "--list-secret-keys")
            fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
            pool = root / "pool"
            pool.mkdir()
            build = root / "build"
            control = build / "DEBIAN/control"
            control.parent.mkdir(parents=True)

            def build_package(version, arch, suffix=None):
                control.write_text(
                    f"Package: example\nVersion: {version}\nArchitecture: {arch}\n"
                    "Maintainer: YoungLion <test@example.org>\nDescription: Test fixture\n"
                )
                path = pool / f"example_{version}_{suffix or arch}.deb"
                self.run_tool("dpkg-deb", "--build", str(build), str(path))
                return path

            command = (sys.executable, str(SCRIPT), "--pool", str(pool), "--suite", "stable",
                       "--gnupg-home", str(keyring), "--fingerprint", fingerprint)
            old = build_package("1.0", "amd64")
            first = root / "first"
            self.run_tool(*command, "--output", str(first))
            build_package("2.0", "amd64")
            build_package("2.0", "arm64")
            second = root / "second"
            self.run_tool(*command, "--output", str(second))
            self.assertEqual(old.read_bytes(), (second / "pool" / old.name).read_bytes())
            self.assertIn("Version: 1.0", (second / "dists/stable/main/binary-amd64/Packages").read_text())
            self.assertIn("Version: 2.0", (second / "dists/stable/main/binary-amd64/Packages").read_text())
            self.assertNotIn("Version: 1.0", (second / "dists/stable/main/binary-arm64/Packages").read_text())
            distro = second / "dists/stable"
            release = distro / "Release"
            self.assertIn("Acquire-By-Hash: yes", release.read_text())
            self.assertNotRegex(release.read_text(), r"(?m)^ +[a-f0-9]+ +[0-9]+ +Release$")
            trust = root / "test-key.gpg"
            self.run_tool(*gpg, "--output", str(trust), "--export", fingerprint)
            self.run_tool("gpgv", "--keyring", str(trust), str(distro / "InRelease"))
            self.run_tool("gpgv", "--keyring", str(trust), str(distro / "Release.gpg"), str(release))
            package_list = distro / "main/binary-amd64/Packages.gz"
            digest = hashlib.sha256(package_list.read_bytes()).hexdigest()
            self.assertEqual(package_list.read_bytes(), (package_list.parent / "by-hash/SHA256" / digest).read_bytes())
            planner = (sys.executable, str(SCRIPT.with_name("plan_apt_publish.py")),
                       "--snapshot", str(second), "--suite", "stable", "--namespace", "debian-13",
                       "--trusted-keyring", str(trust))
            plan = json.loads(self.run_tool(*planner))["operations"]
            self.assertEqual(plan[-1]["key"], "apt/debian-13/dists/stable/InRelease")
            self.assertIn("if-match", plan[-1]["precondition"])
            self.assertTrue(any(item["key"].endswith("/pool/" + old.name) for item in plan))
            phase_order = {"immutable": 0, "index": 1, "release": 2}
            phases = [phase_order[item["phase"]] for item in plan]
            self.assertEqual(phases, sorted(phases))
            self.assertFalse(any(item["key"].endswith(("/Release", "/Release.gpg")) for item in plan))
            from apply_apt_publish import apply_plan, rollback
            from plan_apt_publish import build_plan

            class MemoryStore:
                def __init__(self):
                    self.objects = {}
                    self.order = []
                    self.interrupt_head = True

                def get(self, key):
                    if key not in self.objects:
                        return None
                    data, etag = self.objects[key]
                    return io.BytesIO(data), len(data), etag

                def put(self, key, stream, cache, *, create=False, etag=None):
                    if key.endswith("/InRelease") and self.interrupt_head:
                        raise RuntimeError("interrupted")
                    if create and key in self.objects:
                        return False
                    if etag is not None and self.objects.get(key, (None, None))[1] != etag:
                        return False
                    data = stream.read()
                    self.objects[key] = data, hashlib.sha256(data).hexdigest()
                    self.order.append(key)
                    return True

            store = MemoryStore()
            first_plan = build_plan(first, trust, "debian-13", "stable")
            second_plan = build_plan(second, trust, "debian-13", "stable")
            head = first_plan["operations"][-1]
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                apply_plan(first_plan, first, store, "absent", trust)
            self.assertNotIn(head["key"], store.objects)
            self.assertTrue(any(key.endswith("/pool/" + old.name) for key in store.objects))
            store.interrupt_head = False
            apply_plan(first_plan, first, store, "absent", trust)
            apply_plan(second_plan, second, store, head["sha256"], trust)
            self.assertEqual(store.order[-1], head["key"])
            self.assertEqual(store.objects[head["key"]][0], (second / head["path"]).read_bytes())
            before = list(store.order)
            apply_plan(second_plan, second, store, head["sha256"], trust)
            self.assertEqual(before, store.order)
            with self.assertRaisesRegex(ValueError, "previous package"):
                apply_plan(first_plan, first, store, second_plan["operations"][-1]["sha256"], trust)
            rollback(store, "debian-13", "stable", second_plan["operations"][-1]["sha256"], head["sha256"], trust)
            self.assertEqual(store.objects[head["key"]][0], (first / head["path"]).read_bytes())
            self.assertTrue(any(key.endswith("/example_2.0_amd64.deb") for key in store.objects))
            (second / "pool" / old.name).write_bytes(b"tampered")
            rejected = subprocess.run(planner, capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("SHA-256 or size mismatch", rejected.stderr)
            build_package("3.0", "amd64", "arm64")
            bad = root / "bad"
            result = subprocess.run((*command, "--output", str(bad)), capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("does not match its filename", result.stderr)
            self.assertFalse(bad.exists())
            self.run_tool("gpgconf", "--homedir", str(keyring), "--kill", "gpg-agent")

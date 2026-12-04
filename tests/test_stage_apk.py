import gzip
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "releases/stage_apk.py"
TOOLS = ("apk", "abuild-sign", "abuild-tar", "openssl")


@unittest.skipUnless(all(shutil.which(tool) for tool in TOOLS), "Alpine APK tools required")
class ApkStagingTest(unittest.TestCase):
    def run_tool(self, *args, cwd=None):
        result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_signed_index_supports_clean_install_upgrade_and_remove(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pool = root / "pool"
            pool.mkdir()
            control = root / "control"
            control.mkdir()
            key = root / "test.rsa"
            pub = root / "test.rsa.pub"
            self.run_tool("openssl", "genrsa", "-out", key, "2048")
            self.run_tool("openssl", "rsa", "-in", key, "-pubout", "-out", pub)
            der = subprocess.check_output(["openssl", "pkey", "-pubin", "-in", pub, "-outform", "DER"])
            fingerprint = hashlib.sha256(der).hexdigest()

            def tar_bytes(name, content, with_pax=False):
                stream = io.BytesIO()
                tar_format = tarfile.PAX_FORMAT if with_pax else tarfile.USTAR_FORMAT
                with tarfile.open(fileobj=stream, mode="w", format=tar_format) as archive:
                    if with_pax:
                        for parent in ("usr", "usr/share"):
                            directory = tarfile.TarInfo(parent)
                            directory.type = tarfile.DIRTYPE
                            directory.mode = 0o755
                            archive.addfile(directory)
                    entry = tarfile.TarInfo(name)
                    entry.size = len(content)
                    if with_pax:
                        entry.pax_headers = {"atime": "0", "ctime": "0"}
                    archive.addfile(entry, io.BytesIO(content))
                return stream.getvalue()

            def build(version, arch="x86_64"):
                payload = f"{version}\n".encode()
                data_tar = tar_bytes("usr/share/younglion-apk-version", payload, with_pax=True)
                raw = subprocess.run(["abuild-tar", "--hash"], input=data_tar,
                                     capture_output=True).stdout
                self.assertTrue(raw)
                data = gzip.compress(raw, mtime=0)
                metadata = (
                    f"pkgname = younglion-apk-fixture\npkgver = {version}-r0\n"
                    "pkgdesc = Test package\nurl = https://example.org\nbuilddate = 1\n"
                    f"size = {len(payload)}\narch = {arch}\nlicense = MIT\n"
                    f"datahash = {hashlib.sha256(data).hexdigest()}\n"
                )
                header = subprocess.check_output(["abuild-tar", "--cut"], input=tar_bytes(".PKGINFO", metadata.encode()))
                archive = control / "control.tar.gz"
                archive.write_bytes(gzip.compress(header, mtime=0))
                self.run_tool("abuild-sign", "-t", "RSA256", "-k", key, "-p", pub, archive.name, cwd=control)
                target = pool / f"younglion-apk-fixture-{version}-r0.apk"
                target.write_bytes(archive.read_bytes() + data)
                return target

            apk_root = root / "client"
            key_dir = apk_root / "etc/apk/keys"
            key_dir.mkdir(parents=True)
            shutil.copyfile(pub, key_dir / pub.name)
            repositories = key_dir.parent / "repositories"
            apk = ("apk", "--root", apk_root, "--keys-dir", "etc/apk/keys", "--arch", "x86_64", "--no-cache")
            command = (sys.executable, SCRIPT, "--pool", pool, "--architecture", "x86_64",
                       "--public-key", pub, "--private-key", key, "--fingerprint", fingerprint)
            first_package = build(1)
            first = root / "first"
            self.run_tool(*command, "--output", first)
            repositories.write_text(str(first) + "\n")
            usermode = ("--usermode",) if os.geteuid() else ()
            self.run_tool(*apk, "add", *usermode, "--initdb", "--no-scripts", "younglion-apk-fixture")
            installed = apk_root / "usr/share/younglion-apk-version"
            self.assertEqual(installed.read_text(), "1\n")
            build(2)
            second = root / "second"
            self.run_tool(*command, "--output", second)
            repositories.write_text(str(second) + "\n")
            self.run_tool(*apk, "upgrade", "--no-scripts")
            self.assertEqual(installed.read_text(), "2\n")
            self.run_tool(*apk, "del", "--no-scripts", "younglion-apk-fixture")
            self.assertFalse(installed.exists())
            self.assertEqual(first_package.read_bytes(), (second / "x86_64" / first_package.name).read_bytes())
            original = first_package.read_bytes()
            first_package.write_bytes(original[:-12] + b"invalid APK!")
            rejected = subprocess.run((*command, "--output", root / "corrupted"), text=True, capture_output=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("APK verification", rejected.stderr)
            self.assertFalse((root / "corrupted").exists())
            first_package.write_bytes(original)
            build(3, arch="aarch64")
            failure = subprocess.run((*command, "--output", root / "wrong-arch"), text=True, capture_output=True)
            self.assertEqual(failure.returncode, 1)
            self.assertIn("architecture", failure.stderr)
            self.assertFalse((root / "wrong-arch").exists())

import gzip
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / ".github/actions/linux-package-validation/validate.py"
SPEC = importlib.util.spec_from_file_location("linux_package", SCRIPT)
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)


class LinuxPackageTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def make_zip(self, machine=62, member="app/bin/app"):
        archive = self.root / "app.zip"
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[16:20] = bytes((3, 0, machine, 0))
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr(member, header)
        return archive

    def test_zip_checks_architecture(self):
        validator.validate_zip(self.make_zip(), "app/bin/app", "x86_64")
        with self.assertRaisesRegex(ValueError, "ELF machine"):
            validator.validate_zip(self.make_zip(), "app/bin/app", "aarch64")
        validator.validate_zip(self.make_zip(183), "app/bin/app", "aarch64")

    def test_zip_requires_exact_member(self):
        with self.assertRaisesRegex(ValueError, "Expected one regular"):
            validator.validate_zip(self.make_zip(member="wrong/bin/app"), "app/bin/app", "x86_64")

    @unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb is required")
    def test_deb_reads_embedded_architecture(self):
        control = self.root / "deb/DEBIAN/control"
        control.parent.mkdir(parents=True)
        control.write_text(
            "Package: younglion-test\nVersion: 1.0\nArchitecture: amd64\n"
            "Maintainer: YoungLion <test@example.com>\nDescription: Test fixture\n"
        )
        package = self.root / "test.deb"
        subprocess.run(["dpkg-deb", "--build", str(control.parents[1]), package], check=True, capture_output=True)
        validator.validate_native(package, "deb", "x86_64")
        with self.assertRaisesRegex(ValueError, "expected arm64"):
            validator.validate_native(package, "deb", "aarch64")

    def tar_member(self, name, content):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
        return stream.getvalue()

    def test_apk_reads_control_after_signature(self):
        package = self.root / "test.apk"
        package.write_bytes(
            gzip.compress(self.tar_member(".SIGN.RSA.test.rsa.pub", b"signature"))
            + gzip.compress(self.tar_member(".PKGINFO", b"pkgname = test\narch = aarch64\n"))
            + gzip.compress(self.tar_member("usr/bin/test", b"payload"))
        )
        validator.validate_native(package, "apk", "aarch64")
        with self.assertRaisesRegex(ValueError, "expected x86_64"):
            validator.validate_native(package, "apk", "x86_64")

    @unittest.skipUnless(shutil.which("bsdtar"), "bsdtar is required")
    def test_arch_reads_embedded_architecture(self):
        info = self.root / ".PKGINFO"
        info.write_text("pkgname = test\narch = x86_64\n")
        package = self.root / "test.pkg.tar.zst"
        subprocess.run(
            ["bsdtar", "--zstd", "-cf", package, "-C", self.root, ".PKGINFO"],
            check=True,
        )
        validator.validate_native(package, "arch", "x86_64")
        with self.assertRaisesRegex(ValueError, "expected aarch64"):
            validator.validate_native(package, "arch", "aarch64")

    def test_tar_checks_exact_binary_and_architecture(self):
        package = self.root / "app.tar.gz"
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[16:20] = bytes((3, 0, 62, 0))
        package.write_bytes(gzip.compress(self.tar_member("app/bin/app", header)))
        with package.open("rb") as contents:
            validator.validate_tar(contents, "app/bin/app", "x86_64")
        with package.open("rb") as contents, self.assertRaisesRegex(ValueError, "ELF machine"):
            validator.validate_tar(contents, "app/bin/app", "aarch64")

    def test_appimage_requires_type_two_magic(self):
        package = self.root / "app.AppImage"
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[16:20] = bytes((3, 0, 62, 0))
        package.write_bytes(header)
        with self.assertRaisesRegex(ValueError, "type 2"):
            validator.validate_appimage(package, "x86_64")
        header[8:11] = b"AI\x02"
        package.write_bytes(header)
        validator.validate_appimage(package, "x86_64")
        with self.assertRaisesRegex(ValueError, "ELF machine"):
            validator.validate_appimage(package, "aarch64")

    @unittest.skipUnless(shutil.which("zstd"), "zstd is required")
    def test_zstd_tar_checks_exact_binary(self):
        package = self.root / "app.tar.zst"
        header = bytearray(64)
        header[:7] = b"\x7fELF\x02\x01\x01"
        header[16:20] = bytes((3, 0, 183, 0))
        package.write_bytes(subprocess.check_output(
            ["zstd", "--quiet", "--stdout"], input=self.tar_member("app/bin/app", header)))
        validator.validate_zstd_tar(package, "app/bin/app", "aarch64")
        with self.assertRaisesRegex(ValueError, "Expected one regular tar member"):
            validator.validate_zstd_tar(package, "missing", "aarch64")

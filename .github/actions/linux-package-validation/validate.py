"""Check the architecture embedded in a Linux package before uploading it."""

import argparse
import gzip
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import zipfile

MACHINE = {"x86_64": 62, "aarch64": 183}
DEB_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}
MAX_METADATA = 64 * 1024


def validate_zip(path, executable, architecture):
    with zipfile.ZipFile(path) as package:
        members = [member for member in package.infolist() if member.filename == executable]
        if len(members) != 1 or members[0].is_dir() or stat.S_ISLNK(members[0].external_attr >> 16):
            raise ValueError(f"Expected one regular ZIP member at {executable}")
        with package.open(members[0]) as binary:
            header = binary.read(64)
    if len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01":
        raise ValueError("Expected a 64-bit little-endian ELF executable")
    if int.from_bytes(header[16:18], "little") not in {2, 3}:
        raise ValueError("Expected an ELF executable or position-independent executable")
    if int.from_bytes(header[18:20], "little") != MACHINE[architecture]:
        raise ValueError(f"ELF machine does not match {architecture}")


def pkginfo_arch(metadata):
    if len(metadata) > MAX_METADATA:
        raise ValueError("Package metadata exceeds 64 KiB")
    architectures = []
    for line in metadata.decode("utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "arch":
            architectures.append(value.strip())
    if len(architectures) != 1:
        raise ValueError("Expected exactly one .PKGINFO architecture")
    return architectures[0]


def query(*args):
    result = subprocess.run(args, check=True, capture_output=True, timeout=30)
    return result.stdout


def apk_arch(path):
    # APK v2 concatenates the gzip-compressed signature, control and data archives.
    # Ignoring end markers lets us reach the control archive after the signature.
    with gzip.open(path, "rb") as stream:
        with tarfile.open(fileobj=stream, mode="r|", ignore_zeros=True) as package:
            for member in package:
                if member.name in {".PKGINFO", "./.PKGINFO"}:
                    if not member.isfile() or member.size > MAX_METADATA:
                        raise ValueError("Expected regular APK v2 package metadata")
                    with package.extractfile(member) as metadata:
                        return pkginfo_arch(metadata.read())
                if not member.name.startswith(".SIGN."):
                    break
    raise ValueError("Expected .PKGINFO in the APK v2 control archive")


def validate_native(path, package_format, architecture):
    expected = architecture
    match package_format:
        case "deb":
            expected = DEB_ARCH[architecture]
            actual = query("dpkg-deb", "-f", path, "Architecture").decode("utf-8").strip()
        case "rpm":
            actual = query("rpm", "-qp", "--queryformat", "%{ARCH}", path).decode("utf-8")
        case "arch":
            actual = pkginfo_arch(query("bsdtar", "-xOf", path, ".PKGINFO"))
        case "apk":
            actual = apk_arch(path)
    if actual != expected:
        raise ValueError(f"{path.name} declares {actual!r}, expected {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--format", required=True, choices=("zip", "deb", "rpm", "arch", "apk"))
    parser.add_argument("--architecture", required=True, choices=MACHINE)
    parser.add_argument("--zip-executable", help="exact ZIP member path for the ELF executable")
    args = parser.parse_args()
    if (args.format == "zip") != bool(args.zip_executable):
        parser.error("--zip-executable is required only for ZIP packages")
    path = args.package.absolute()
    try:
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Expected a nonempty regular package: {path}")
        if args.format == "zip":
            validate_zip(path, args.zip_executable, args.architecture)
        else:
            validate_native(path, args.format, args.architecture)
    except (OSError, EOFError, ValueError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        sys.exit(f"Linux package validation failed: {error}")
    print(f"Verified {args.format} architecture {args.architecture} for {path.name}")


if __name__ == "__main__":
    main()

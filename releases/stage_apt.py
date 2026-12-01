"""Build a signed APT snapshot in a new local directory."""

import argparse
import gzip
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ARCHITECTURES = ("amd64", "arm64")
PATH_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_~%-]*")


def run(*args, cwd=None, stdout=subprocess.PIPE):
    return subprocess.run(args, cwd=cwd, check=True, stdout=stdout, stderr=subprocess.PIPE).stdout


def copy_pool(source, destination):
    seen = set()
    for entry in sorted(source.rglob("*")):
        relative = entry.relative_to(source)
        if entry.is_symlink() or not all(PATH_COMPONENT.fullmatch(part) for part in relative.parts):
            raise ValueError(f"Unsafe APT pool path: {relative}")
        if entry.is_dir():
            continue
        if not entry.is_file() or entry.suffix != ".deb":
            raise ValueError(f"Expected a regular DEB in the package pool: {relative}")
        package, version, arch = (
            run("dpkg-deb", "-f", entry, field).decode("utf-8").strip()
            for field in ("Package", "Version", "Architecture")
        )
        identity = (package, version, arch)
        filename = f"{package}_{version.partition(':')[2] or version}_{arch}.deb"
        if entry.name != filename or arch not in (*ARCHITECTURES, "all"):
            raise ValueError(f"Package metadata does not match its filename or supported architectures: {relative}")
        if identity in seen:
            raise ValueError(f"Duplicate APT package, version and architecture: {relative}")
        seen.add(identity)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, target)
    if not seen:
        raise ValueError("The APT pool must contain at least one DEB")


def indexes(snapshot, distribution, suite):
    paths = []
    for arch in ARCHITECTURES:
        directory = distribution / "main" / f"binary-{arch}"
        directory.mkdir(parents=True)
        raw = directory / "Packages"
        with raw.open("wb") as stream:
            run("dpkg-scanpackages", "--multiversion", "--arch", arch, "pool", cwd=snapshot, stdout=stream)
        compressed = directory / "Packages.gz"
        with raw.open("rb") as source, compressed.open("wb") as output:
            with gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0) as gzip_output:
                shutil.copyfileobj(source, gzip_output)
        paths.extend((raw, compressed))
    with (distribution / "Release").open("wb") as stream:
        run(
            "apt-ftparchive", "-o", "APT::FTPArchive::Release::Origin=YoungLion",
            "-o", f"APT::FTPArchive::Release::Suite={suite}",
            "-o", f"APT::FTPArchive::Release::Codename={suite}",
            "-o", f"APT::FTPArchive::Release::Architectures={' '.join(ARCHITECTURES)}",
            "-o", "APT::FTPArchive::Release::Components=main",
            "-o", "APT::FTPArchive::Release::Acquire-By-Hash=yes",
            "release", distribution, stdout=stream,
        )
    for path in paths:
        for algorithm in ("SHA256", "SHA512"):
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, algorithm.lower()).hexdigest()
            target = path.parent / "by-hash" / algorithm / digest
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


def sign(distribution, keyring, fingerprint):
    gpg = ("gpg", "--no-options", "--batch", "--no-tty", "--homedir", keyring)
    release = distribution / "Release"
    inline = distribution / "InRelease"
    detached = distribution / "Release.gpg"
    signing = (*gpg, "--local-user", fingerprint, "--digest-algo", "SHA256")
    run(*signing, "--output", inline, "--clearsign", release)
    run(*signing, "--armor", "--output", detached, "--detach-sign", release)
    with tempfile.TemporaryDirectory() as temp:
        trust = Path(temp) / "publisher.gpg"
        run(*gpg, "--output", trust, "--export", fingerprint)
        run("gpgv", "--keyring", trust, inline)
        run("gpgv", "--keyring", trust, detached, release)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", type=Path, required=True, help="full pool, including retained versions")
    parser.add_argument("--output", type=Path, required=True, help="new snapshot directory")
    parser.add_argument("--suite", required=True, help="release-specific distribution and channel slug")
    parser.add_argument("--gnupg-home", type=Path, required=True, help="preconfigured isolated signing keyring")
    parser.add_argument("--fingerprint", required=True, type=str.upper)
    args = parser.parse_args()
    output = args.output.absolute()
    try:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.suite):
            raise ValueError("Invalid APT suite")
        if not re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", args.fingerprint):
            raise ValueError("Provide the full fingerprint of the signing key")
        if args.pool.is_symlink() or not args.pool.is_dir() or not args.gnupg_home.is_dir():
            raise ValueError("The package pool and isolated signing keyring must already exist")
        if output.exists() or output.is_symlink() or output.resolve().is_relative_to(args.pool.resolve()):
            raise ValueError("The output must be a new directory outside the input pool")
        with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
            snapshot = Path(temporary) / "snapshot"
            snapshot.mkdir()
            copy_pool(args.pool.absolute(), snapshot / "pool")
            distribution = snapshot / "dists" / args.suite
            indexes(snapshot, distribution, args.suite)
            sign(distribution, args.gnupg_home.absolute(), args.fingerprint)
            snapshot.rename(output)
    except subprocess.CalledProcessError as error:
        sys.exit(f"APT staging failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"APT staging failed: {error}")
    print(f"Signed APT snapshot staged at {output}")


if __name__ == "__main__":
    main()

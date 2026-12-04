"""Build a signed Pacman snapshot in a new local directory."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from stage_apt import PATH_COMPONENT, run


def packages(pool, architecture):
    result = sorted(pool.iterdir())
    if not result:
        raise ValueError("The Pacman pool must contain at least one package")
    for path in result:
        if path.is_symlink() or not path.is_file() or not PATH_COMPONENT.fullmatch(path.name):
            raise ValueError(f"Expected a regular package file: {path.name}")
        if not path.name.endswith(".pkg.tar.zst"):
            raise ValueError(f"Expected a .pkg.tar.zst package: {path.name}")
        fields = {}
        for line in run("bsdtar", "-xOf", path, ".PKGINFO").decode("utf-8").splitlines():
            key, separator, value = line.partition(" = ")
            if separator and key in {"pkgname", "pkgver", "arch"}:
                if key in fields:
                    raise ValueError(f"Duplicate {key} metadata in {path.name}")
                fields[key] = value
        if fields.keys() != {"pkgname", "pkgver", "arch"} or fields["arch"] not in {architecture, "any"}:
            raise ValueError(f"Missing package metadata or wrong architecture for {path.name}")
        version = fields["pkgver"].partition(":")[2] or fields["pkgver"]
        if path.name != f"{fields['pkgname']}-{version}-{fields['arch']}.pkg.tar.zst":
            raise ValueError(f"Package metadata does not match its filename: {path.name}")
    return result


def stage(output, repository, pool, architecture, keyring, fingerprint):
    gpg = ("gpg", "--no-options", "--batch", "--no-tty", "--homedir", keyring)
    signing = (*gpg, "--local-user", fingerprint, "--digest-algo", "SHA256")
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        snapshot = Path(temporary) / "snapshot"
        snapshot.mkdir()
        trust = Path(temporary) / "publisher.gpg"
        run(*gpg, "--output", trust, "--export", fingerprint)
        entries = []
        for package in packages(pool, architecture):
            target = snapshot / package.name
            shutil.copyfile(package, target)
            run(*signing, "--detach-sign", target)
            run("gpgv", "--keyring", trust, target.with_name(target.name + ".sig"), target)
            entries.append(package.name)
        subprocess.run(
            ["repo-add", "--nocolor", "--sign", "--key", fingerprint, "--prevent-downgrade",
             f"{repository}.db.tar.gz", *entries],
            cwd=snapshot, env={**os.environ, "GNUPGHOME": str(keyring)}, check=True, capture_output=True,
        )
        for suffix in ("db", "files"):
            archive = snapshot / f"{repository}.{suffix}.tar.gz"
            signature = archive.with_name(archive.name + ".sig")
            run("gpgv", "--keyring", trust, signature, archive)
            for path, name in ((archive, f"{repository}.{suffix}"), (signature, f"{repository}.{suffix}.sig")):
                alias = snapshot / name
                if alias.is_symlink():
                    alias.unlink()
                shutil.copyfile(path, alias)
        snapshot.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", type=Path, required=True, help="complete unsigned .pkg.tar.zst package pool")
    parser.add_argument("--output", type=Path, required=True, help="new snapshot directory")
    parser.add_argument("--repository", required=True, help="Pacman repository name")
    parser.add_argument("--architecture", required=True, choices=("x86_64", "aarch64"))
    parser.add_argument("--gnupg-home", type=Path, required=True, help="preconfigured isolated signing keyring")
    parser.add_argument("--fingerprint", required=True, type=str.upper)
    args = parser.parse_args()
    output = args.output.absolute()
    try:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", args.repository):
            raise ValueError("Invalid Pacman repository name")
        if not re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", args.fingerprint):
            raise ValueError("Provide the full fingerprint of the signing key")
        if args.pool.is_symlink() or not args.pool.is_dir() or not args.gnupg_home.is_dir():
            raise ValueError("The package pool and isolated signing keyring must already exist")
        if output.exists() or output.is_symlink() or output.resolve().is_relative_to(args.pool.resolve()):
            raise ValueError("The output must be a new directory outside the input pool")
        stage(output, args.repository, args.pool.absolute(), args.architecture,
              args.gnupg_home.absolute(), args.fingerprint)
    except subprocess.CalledProcessError as error:
        sys.exit(f"Pacman staging failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"Pacman staging failed: {error}")
    print(f"Signed Pacman snapshot staged at {output}")


if __name__ == "__main__":
    main()

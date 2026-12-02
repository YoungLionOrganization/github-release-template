"""Build a signed RPM repository snapshot from a local binary package pool."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from stage_apt import PATH_COMPONENT, run


RPM_FIELDS = ("%{NAME}", "%{VERSION}", "%{RELEASE}", "%{ARCH}", "%{RPMFORMAT}",
              "%{RSAHEADER:pgpsig}", "%{DSAHEADER:pgpsig}", "%{SIGPGP:pgpsig}",
              "%{SIGGPG:pgpsig}", "%{OPENPGP}")


def copy_and_sign(pool, destination, architecture, keyring, fingerprint, database):
    entries = sorted(pool.iterdir())
    if not entries:
        raise ValueError("The RPM pool must contain at least one binary package")
    destination.mkdir()
    check = ("rpmkeys", "--dbpath", database, "--define", "_pkgverify_level all", "--checksig")
    for path in entries:
        if path.is_symlink() or not path.is_file() or not PATH_COMPONENT.fullmatch(path.name) or path.suffix != ".rpm":
            raise ValueError(f"Expected a regular RPM package: {path.name}")
        target = destination / path.name
        shutil.copyfile(path, target)
        fields = run("rpm", "--dbpath", database, "--nosignature", "-qp", "--queryformat",
                     "\n".join(RPM_FIELDS), target).decode("utf-8").splitlines()
        name, version, release, arch, rpm_format, *signatures = fields
        if rpm_format != "4":
            raise ValueError(f"Expected an RPM v4 binary package: {path.name}")
        if arch not in {architecture, "noarch"} or path.name != f"{name}-{version}-{release}.{arch}.rpm":
            raise ValueError(f"RPM metadata does not match its filename or target architecture: {path.name}")
        if all(signature == "(none)" for signature in signatures):
            subprocess.run(
                ("rpmsign", "--dbpath", database, "--define", "_openpgp_sign gpg",
                 "--define", f"_openpgp_sign_id {fingerprint}", "--define", "_gpg_digest_algo sha256",
                 "--rpmv4", "--addsign", target),
                env={**os.environ, "GNUPGHOME": str(keyring)}, check=True, capture_output=True,
            )
        run(*check, target)


def stage(output, pool, architecture, keyring, fingerprint):
    if not run("rpm", "--version").startswith(b"RPM version 6."):
        raise ValueError("RPM 6 staging tools are required")
    gpg = ("gpg", "--no-options", "--batch", "--no-tty", "--homedir", keyring)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        scratch = Path(temporary)
        snapshot = scratch / "snapshot"
        snapshot.mkdir()
        key = scratch / "approved.asc"
        run(*gpg, "--armor", "--output", key, "--export", fingerprint)
        database = scratch / "rpmdb"
        database.mkdir()
        run("rpmkeys", "--dbpath", database, "--import", key)
        copy_and_sign(pool, snapshot / "Packages", architecture, keyring, fingerprint, database)
        run("createrepo_c", "--checksum", "sha256", "--unique-md-filenames",
            "--general-compress-type", "gz", snapshot)
        metadata = snapshot / "repodata/repomd.xml"
        signature = metadata.with_suffix(".xml.asc")
        run(*gpg, "--local-user", fingerprint, "--digest-algo", "SHA256", "--armor",
            "--output", signature, "--detach-sign", metadata)
        trust = scratch / "approved.gpg"
        run(*gpg, "--output", trust, "--export", fingerprint)
        run("gpgv", "--keyring", trust, signature, metadata)
        snapshot.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", type=Path, required=True, help="complete pool of RPM v4 binary packages")
    parser.add_argument("--output", type=Path, required=True, help="new snapshot directory")
    parser.add_argument("--architecture", required=True, choices=("x86_64", "aarch64"))
    parser.add_argument("--gnupg-home", type=Path, required=True, help="preconfigured isolated signing keyring")
    parser.add_argument("--fingerprint", required=True, type=str.upper)
    args = parser.parse_args()
    output = args.output.absolute()
    try:
        if not re.fullmatch(r"(?:[A-F0-9]{40}|[A-F0-9]{64})", args.fingerprint):
            raise ValueError("Provide the full fingerprint of the signing key")
        if args.pool.is_symlink() or not args.pool.is_dir() or not args.gnupg_home.is_dir():
            raise ValueError("The package pool and isolated signing keyring must already exist")
        if output.exists() or output.is_symlink() or output.resolve().is_relative_to(args.pool.resolve()):
            raise ValueError("The output must be a new directory outside the input pool")
        stage(output, args.pool.absolute(), args.architecture, args.gnupg_home.absolute(), args.fingerprint)
    except subprocess.CalledProcessError as error:
        sys.exit(f"RPM staging failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"RPM staging failed: {error}")
    print(f"Signed RPM snapshot staged at {output}")


if __name__ == "__main__":
    main()

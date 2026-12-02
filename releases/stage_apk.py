"""Build a signed APK v2 index from an approved local package pool."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from stage_apt import PATH_COMPONENT, run


def verify_index(index, packages, architecture):
    with tarfile.open(index, "r:gz") as archive:
        metadata = archive.getmember("APKINDEX")
        limit = 65536 * len(packages)
        if not metadata.isfile() or metadata.size > limit:
            raise ValueError("Invalid APKINDEX metadata")
        with archive.extractfile(metadata) as stream:
            records = stream.read().decode("utf-8").strip().split("\n\n")
    names = set()
    for record in records:
        fields = {}
        for line in record.splitlines():
            key, separator, value = line.partition(":")
            if separator and key in {"P", "V", "A"}:
                if key in fields:
                    raise ValueError(f"Duplicate {key} field in APKINDEX")
                fields[key] = value
        if fields.keys() != {"P", "V", "A"} or fields["A"] not in {architecture, "noarch"}:
            raise ValueError("APKINDEX contains incomplete metadata or an unexpected architecture")
        name = f"{fields['P']}-{fields['V']}.apk"
        if name in names:
            raise ValueError(f"Duplicate package in APKINDEX: {name}")
        names.add(name)
    if names != set(packages):
        raise ValueError("APKINDEX package set differs from the staged pool")


def stage(output, pool, arch, public_key, private_key, fingerprint):
    public_der = run("openssl", "pkey", "-pubin", "-in", public_key, "-outform", "DER")
    if hashlib.sha256(public_der).hexdigest() != fingerprint:
        raise ValueError("APK public key fingerprint mismatch")
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        scratch = Path(temporary)
        client = scratch / "client"
        approved_keys = client / "etc/apk/keys"
        approved_keys.mkdir(parents=True)
        trusted_key = approved_keys / public_key.name
        shutil.copyfile(public_key, trusted_key)
        apk = ("apk", "--root", client, "--keys-dir", "etc/apk/keys")
        snapshot = scratch / "snapshot"
        directory = snapshot / arch
        directory.mkdir(parents=True)
        packages = []
        for source in sorted(pool.iterdir()):
            if source.is_symlink() or not source.is_file() or not PATH_COMPONENT.fullmatch(source.name) or source.suffix != ".apk":
                raise ValueError(f"Expected a regular APK package: {source.name}")
            target = directory / source.name
            shutil.copyfile(source, target)
            run(*apk, "verify", target)
            packages.append(source.name)
        if not packages:
            raise ValueError("The APK pool must contain at least one signed package")
        index = directory / "APKINDEX.tar.gz"
        run(*apk, "index", "-o", index.name, *packages, cwd=directory)
        verify_index(index, packages, arch)
        subprocess.run(
            ("abuild-sign", "-t", "RSA256", "-k", private_key, "-p", trusted_key, index.name),
            cwd=directory, env={**os.environ, "ABUILD_CONF": "/dev/null", "ABUILD_USERCONF": "/dev/null"},
            check=True, capture_output=True,
        )
        run(*apk, "verify", index)
        snapshot.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", type=Path, required=True, help="complete pool of trusted signed APK v2 packages")
    parser.add_argument("--output", type=Path, required=True, help="new snapshot directory")
    parser.add_argument("--architecture", required=True, choices=("x86_64", "aarch64"))
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--private-key", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True, type=str.lower, help="SHA-256 of the public key's DER SPKI")
    args = parser.parse_args()
    output = args.output.absolute()
    try:
        if not re.fullmatch(r"[0-9a-f]{64}", args.fingerprint):
            raise ValueError("Provide the APK public key's SHA-256 DER fingerprint")
        if (not PATH_COMPONENT.fullmatch(args.public_key.name) or not args.public_key.name.endswith(".rsa.pub")
                or not args.public_key.is_file() or not args.private_key.is_file()):
            raise ValueError("Provide an RSA key pair with a safe .rsa.pub filename")
        if args.pool.is_symlink() or not args.pool.is_dir():
            raise ValueError("The APK package pool must be an existing directory")
        if output.exists() or output.is_symlink() or output.resolve().is_relative_to(args.pool.resolve()):
            raise ValueError("The output must be a new directory outside the input pool")
        stage(output, args.pool.absolute(), args.architecture, args.public_key.absolute(),
              args.private_key.absolute(), args.fingerprint)
    except subprocess.CalledProcessError as error:
        if error.cmd[0] == "apk":
            details = (error.stdout + error.stderr).decode("utf-8", errors="replace").strip()
            sys.exit(f"APK verification or indexing failed: {details}")
        sys.exit(f"APK staging failed: {error.cmd[0]} exited with status {error.returncode}")
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        sys.exit(f"APK staging failed: {error}")
    print(f"Signed APK snapshot staged at {output}")


if __name__ == "__main__":
    main()

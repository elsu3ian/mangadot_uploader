"""Everything a release needs besides git itself. See "Cutting a release" in README.md.

    python tools/release.py keygen --out <private key file outside this folder>
    python tools/release.py check  --tag v3.1.0
    python tools/release.py build  --tag v3.1.0 --out dist [--previous v3.0.0]
    python tools/release.py sign   --dir dist --key <private key file>
    python tools/release.py verify --dir dist

`build` writes the program zip, `latest.unsigned.json` and `notes.md`. `sign`
turns the unsigned file into `latest.json`, which the app accepts. With no
--key, `sign` reads the key from the UPDATE_SIGNING_KEY environment variable
(the GitHub secret). `keygen` and `sign` need `pip install cryptography`.
"""
import argparse
import ast
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app_bundle"))

from mangadot_app import updates, version  # noqa: E402
from mangadot_app.update_helper import REQUIREMENT_FILES, safe_relative  # noqa: E402

# What users do not need to run the app. Everything else git tracks is shipped.
EXCLUDED_PREFIXES = ("app_bundle/tests/", "docs/", "tools/", "chapters/", ".github/")
KEY_ENV = "UPDATE_SIGNING_KEY"


class ReleaseError(Exception):
    pass


def _git(*args, root=ROOT):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    if done.returncode:
        raise ReleaseError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def cli_version(root=ROOT) -> str:
    tree = ast.parse((root / "mangadot.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "__version__":
            return ast.literal_eval(node.value)
    raise ReleaseError("mangadot.py has no __version__")


def check(tag, root=ROOT) -> tuple[str, str]:
    """(version, release notes) when everything agrees with `tag`, else ReleaseError."""
    number = version.__version__
    problems = []
    if tag != f"v{number}":
        problems.append(f"the tag is {tag}, but app_bundle/mangadot_app/version.py says {number}")
    if cli_version(root) != number:
        problems.append(f"mangadot.py says {cli_version(root)}, but version.py says {number}")
    if f"MANGADOT UPLOADER v{number}:" not in (root / "mangadot.py").read_text(encoding="utf-8"):
        problems.append(f"the banner at the top of mangadot.py does not say v{number}")
    sections = dict(updates.changelog_sections((root / "CHANGELOG.md").read_text(encoding="utf-8")))
    notes = sections.get(number, "")
    if len(notes.splitlines()) < 2:
        problems.append(f"CHANGELOG.md has no notes under '## [{number}] - <date>'")
    if not version.UPDATE_PUBLIC_KEYS:
        problems.append("version.py has no public key yet (run: python tools/release.py keygen)")
    if problems:
        raise ReleaseError("not ready to release:\n  - " + "\n  - ".join(problems))
    return number, notes


def program_files(root=ROOT) -> list[str]:
    names = _git("ls-files", "-z", root=root).decode("utf-8").split("\0")
    names = [n for n in names if n and not n.startswith(EXCLUDED_PREFIXES) and Path(n).name != ".gitignore"]
    return sorted(safe_relative(n) for n in names)


def requirements_changed(previous, root=ROOT) -> bool:
    if not previous:
        return True
    done = subprocess.run(["git", "diff", "--quiet", previous, "HEAD", "--", *REQUIREMENT_FILES],
                          cwd=root, capture_output=True, check=False)
    if done.returncode not in (0, 1):
        raise ReleaseError(f"cannot compare with {previous}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.returncode == 1


def previous_tag(root=ROOT) -> str:
    """The highest vX.Y.Z tag below this version, or ''."""
    found = []
    for tag in _git("tag", "--list", "v*", root=root).decode().split():
        try:
            number = updates.parse_version(tag[1:])
        except ValueError:
            continue
        if number < updates.parse_version(version.__version__):
            found.append((number, tag))
    return max(found)[1] if found else ""


def write_zip(path, number, names, root=ROOT):
    """The same input always gives the same bytes: fixed order and timestamps."""
    contents = {name: (root / name).read_bytes() for name in names}
    listing = sorted([*names, updates.PROGRAM_FILES_LIST])
    contents[updates.PROGRAM_FILES_LIST] = json.dumps({"version": number, "files": listing}, indent=1).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in listing:
            entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, contents[name])


def build(tag, out, previous=None, root=ROOT) -> Path:
    number, notes = check(tag, root)
    if _git("status", "--porcelain", "--untracked-files=no", root=root).strip():
        raise ReleaseError("there are uncommitted changes; a release is built from committed files only")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    zip_path = out / f"MangaDot-Uploader-{number}.zip"
    write_zip(zip_path, number, program_files(root), root)
    heading, _, body = notes.partition("\n")
    date = re.search(r"\d{4}-\d{2}-\d{2}", heading)
    manifest = {
        "schema": updates.SCHEMA,
        "version": number,
        "date": date.group(0) if date else "",
        "notes": notes,
        "file": {
            "name": zip_path.name,
            "size": zip_path.stat().st_size,
            "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
        },
        "requirements_changed": requirements_changed(previous_tag(root) if previous is None else previous, root),
    }
    (out / "latest.unsigned.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    (out / "notes.md").write_text(body.strip() + "\n", encoding="utf-8", newline="\n")
    return zip_path


def _load_key(key_file):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    if key_file:
        pem = Path(key_file).read_bytes()
    else:
        pem = os.environ.get(KEY_ENV, "").strip().encode()
        if not pem:
            raise ReleaseError(f"give --key, or put the key in the {KEY_ENV} environment variable")
    try:
        key = load_pem_private_key(pem, password=None)
    except (ValueError, TypeError):
        raise ReleaseError("that is not a private key made by 'keygen'") from None   # never echo its content
    if not isinstance(key, Ed25519PrivateKey):
        raise ReleaseError("the key is not an Ed25519 key")
    return key


def sign(folder, key_file=None, public_keys=None) -> Path:
    """Signs `latest.unsigned.json`, and fails unless the app would accept the result."""
    folder = Path(folder)
    signed = (folder / "latest.unsigned.json").read_text(encoding="utf-8")
    signature = _load_key(key_file).sign(signed.encode("utf-8"))
    text = json.dumps({"signed": signed, "signature": base64.b64encode(signature).decode()}, indent=2) + "\n"
    _verify_text(text, folder, public_keys)
    target = folder / updates.MANIFEST_NAME
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def _verify_text(text, folder, public_keys=None):
    public_keys = version.UPDATE_PUBLIC_KEYS if public_keys is None else public_keys
    if not public_keys:
        raise ReleaseError("version.py has no public key, so the app could not verify this release")
    try:
        info = updates.parse_manifest(text, public_keys)
    except updates.UpdateError as e:
        raise ReleaseError(f"the app would refuse this release: {e} "
                           "Does the private key belong to the public key in version.py?") from None
    data = (Path(folder) / info.file_name).read_bytes()
    if len(data) != info.size or hashlib.sha256(data).hexdigest() != info.sha256:
        raise ReleaseError(f"{info.file_name} is not the file that was signed")
    return info


def verify(folder, public_keys=None):
    folder = Path(folder)
    return _verify_text((folder / updates.MANIFEST_NAME).read_text(encoding="utf-8"), folder, public_keys)


def keygen(out) -> str:
    """Writes a new private key to `out` and returns the public half."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    out = Path(out).expanduser().resolve()
    if out == ROOT or ROOT in out.parents:
        raise ReleaseError("save the private key outside this folder, so it can never be committed")
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    try:
        handle = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ReleaseError(f"{out} already exists; keys are never overwritten") from None
    with os.fdopen(handle, "wb") as f:
        f.write(pem)
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("keygen").add_argument("--out", required=True)
    commands.add_parser("check").add_argument("--tag", required=True)
    p = commands.add_parser("build")
    p.add_argument("--tag", required=True)
    p.add_argument("--out", default="dist")
    p.add_argument("--previous", help="tag to compare the requirements files with (default: the version before)")
    p = commands.add_parser("sign")
    p.add_argument("--dir", default="dist")
    p.add_argument("--key")
    commands.add_parser("verify").add_argument("--dir", default="dist")
    args = parser.parse_args(argv)
    try:
        if args.command == "keygen":
            public = keygen(args.out)
            print(f"Private key saved to {args.out}. Back it up, and never share or commit it.")
            print("Put this line in app_bundle/mangadot_app/version.py:\n")
            print(f'UPDATE_PUBLIC_KEYS = ("{public}",)')
        elif args.command == "check":
            print(f"Version {check(args.tag)[0]} is ready to release.")
        elif args.command == "build":
            print(f"Built {build(args.tag, args.out, args.previous)}")
        elif args.command == "sign":
            print(f"Signed {sign(args.dir, args.key)}")
        elif args.command == "verify":
            print(f"Version {verify(args.dir).version} is signed correctly.")
    except (ReleaseError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

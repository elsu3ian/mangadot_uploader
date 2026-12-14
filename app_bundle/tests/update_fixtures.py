"""Shared by the update tests: throwaway signing keys, release files and a local "GitHub"."""
import base64
import hashlib
import http.server
import io
import json
import threading
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


class Signer:
    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        raw = self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.public = base64.b64encode(raw).decode()

    def envelope(self, manifest) -> str:
        signed = manifest if isinstance(manifest, str) else json.dumps(manifest)
        return json.dumps({"signed": signed,
                           "signature": base64.b64encode(self.key.sign(signed.encode())).decode()})


def make_zip(files) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name), text)
    return buffer.getvalue()


def make_manifest(version, data=b"zip", **changes):
    manifest = {
        "schema": 1, "version": version, "date": "2030-01-01", "notes": f"## [{version}]\n\n- Something new",
        "file": {"name": f"MangaDot-Uploader-{version}.zip", "size": len(data),
                 "sha256": hashlib.sha256(data).hexdigest()},
        "requirements_changed": False,
    }
    manifest.update(changes)
    return manifest


def program(version, extra=None, main="pass\n", requirements="requests\n"):
    """The smallest set of files the updater accepts as a MangaDot Uploader."""
    return {
        "app_bundle/main.py": main,
        "app_bundle/mangadot_app/version.py": f'__version__ = "{version}"\n',
        "app_bundle/requirements.txt": requirements,
        "mangadot.py": f"# cli {version}\n",
        "requirements.txt": requirements,
        "Start MangaDot GUI.bat": f"rem {version}\n",
        **(extra or {}),
    }


def write_tree(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


class ReleaseServer:
    """Serves {path: bytes} the way the GitHub release pages do."""

    def __init__(self):
        self.files = {}
        self.requests = []          # (path, headers)
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append((self.path, dict(self.headers)))
                body = outer.files.get(self.path)
                if isinstance(body, str):               # a redirect
                    self.send_response(302)
                    self.send_header("Location", body)
                    self.end_headers()
                    return
                self.send_response(200 if body is not None else 404)
                self.send_header("Set-Cookie", "tracker=1")
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *_args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/releases"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def publish(self, signer, version, data, **changes):
        manifest = make_manifest(version, data, **changes)
        self.files["/releases/latest/download/latest.json"] = signer.envelope(manifest).encode()
        self.files[f"/releases/download/v{version}/{manifest['file']['name']}"] = data
        return manifest

    def close(self):
        self._server.shutdown()
        self._server.server_close()

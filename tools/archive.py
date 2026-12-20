"""Build signed content-addressed demo archives from harness/demo.html."""

from __future__ import annotations

from lab.cases import RELEASES
from lab.settings import ROOT, VAR, atomic, dump, sha
from lab.storage import ensure_keypair, sign_manifest


def main():
    src = ROOT / "harness" / "demo.html"
    data = src.read_bytes()
    digest = sha(data)
    priv = VAR / "secrets" / "ci.key"
    pub = VAR / "secrets" / "ci.pub"
    ensure_keypair(priv, pub)

    files_dir = VAR / "ci" / "files"
    manifests_dir = VAR / "ci" / "manifests"
    files_dir.mkdir(parents=True, exist_ok=True)
    manifests_dir.mkdir(parents=True, exist_ok=True)
    (files_dir / digest).write_bytes(data)

    catalog = {}
    for release in RELEASES:
        manifest = {
            "kind": "web",
            "platform": "web",
            "environment": "isolated",
            "release": release,
            "digest": digest,
            "size": len(data),
            "version": "1.0.0",
        }
        envelope = sign_manifest(manifest, priv)
        catalog[release] = envelope
        atomic(manifests_dir / f"{digest}.json", dump(envelope))

    atomic(VAR / "ci" / "catalog.json", dump(catalog))
    print(f"Built signed demo archive for {', '.join(RELEASES)} ({digest[:12]})")


if __name__ == "__main__":
    main()

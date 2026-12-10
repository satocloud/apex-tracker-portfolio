"""CIが生成したマニフェストと配布物を照合する。"""

import argparse
import json
import re
from hashlib import file_digest
from pathlib import Path


DEPLOYMENT_ARCHIVES = ("collector.zip", "web.zip", "static.zip")


def verify_artifacts(directory, commit_sha):
    manifest_path = directory / "manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("Expected a regular artifact manifest.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Invalid artifact manifest.")
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha) or manifest.get("commit_sha") != commit_sha:
        raise ValueError("Artifact commit does not match the workflow commit.")
    if manifest.get("working_tree_dirty") is not False:
        raise ValueError("Deployment requires an artifact from a clean checkout.")
    if manifest.get("lambda_runtime") != "python3.13" or manifest.get("lambda_platform") != "linux/arm64":
        raise ValueError("Artifact runtime or platform does not match the Lambda configuration.")

    archives = manifest.get("artifacts")
    if not isinstance(archives, dict) or set(archives) != set(DEPLOYMENT_ARCHIVES):
        raise ValueError("Manifest does not list the three deployment archives.")
    for name in DEPLOYMENT_ARCHIVES:
        archive = directory / name
        metadata = archives[name]
        if archive.is_symlink() or not archive.is_file() or not isinstance(metadata, dict):
            raise ValueError(f"Missing or invalid deployment archive: {name}")
        with archive.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if metadata.get("sha256") != digest or metadata.get("bytes") != archive.stat().st_size:
            raise ValueError(f"Artifact integrity check failed: {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("commit_sha")
    args = parser.parse_args()
    try:
        verify_artifacts(args.directory, args.commit_sha)
    except (OSError, UnicodeError, json.JSONDecodeError):
        parser.exit(1, "Could not read the deployment archives or the artifact manifest.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print("Verified the workflow commit and SHA-256 for all deployment archives.")

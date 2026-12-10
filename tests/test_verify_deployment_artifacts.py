import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from scripts.verify_deployment_artifacts import verify_artifacts


class VerifyDeploymentArtifactsTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.commit = "a" * 40
        payload = b"archive bytes"
        self.manifest = {
            "commit_sha": self.commit,
            "working_tree_dirty": False,
            "lambda_runtime": "python3.13",
            "lambda_platform": "linux/arm64",
            "artifacts": {},
        }
        for name in ("collector.zip", "web.zip", "static.zip"):
            (self.directory / name).write_bytes(payload)
            self.manifest["artifacts"][name] = {"sha256": sha256(payload).hexdigest(), "bytes": len(payload)}
        self.write_manifest()

    def write_manifest(self):
        (self.directory / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_accepts_matching_commit_and_hashes(self):
        verify_artifacts(self.directory, self.commit)

    def test_rejects_different_commit(self):
        with self.assertRaisesRegex(ValueError, "commit does not match"):
            verify_artifacts(self.directory, "b" * 40)

    def test_rejects_changed_bytes_even_when_size_matches(self):
        (self.directory / "static.zip").write_bytes(b"Archive bytes")
        with self.assertRaisesRegex(ValueError, "integrity check failed: static.zip"):
            verify_artifacts(self.directory, self.commit)

    def test_rejects_dirty_or_unknown_worktree_status(self):
        for dirty in (True, None):
            with self.subTest(dirty=dirty):
                self.manifest["working_tree_dirty"] = dirty
                self.write_manifest()
                with self.assertRaisesRegex(ValueError, "clean checkout"):
                    verify_artifacts(self.directory, self.commit)

    def test_rejects_missing_archive(self):
        (self.directory / "web.zip").unlink()
        with self.assertRaisesRegex(ValueError, "invalid deployment archive: web.zip"):
            verify_artifacts(self.directory, self.commit)

    def test_rejects_incompatible_platform(self):
        self.manifest["lambda_platform"] = "linux/amd64"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "runtime or platform"):
            verify_artifacts(self.directory, self.commit)

"""ビルド済みの依存関係と許可したソースから配布物とマニフェストを作る。"""

import json
import os
import re
import stat
import sys
from hashlib import file_digest
from itertools import chain
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


COLLECTOR_MODULES = ("database.py", "dynamodb_history.py", "lambda_collector.py", "main.py")
WEB_MODULES = ("dashboard_data.py", "database.py", "dynamodb_dashboard.py", "dynamodb_history.py", "lambda_web.py")
STATIC_FILES = (
    "static/dashboard.css",
    "static/dashboard.js",
    "static/vendor/chart.umd.min.js",
    "static/vendor/Chart.js-LICENSE.md",
    "static/vendor/kurkle-color-LICENSE.md",
)
CA_BUNDLES = {"botocore/cacert.pem", "certifi/cacert.pem"}
EXCLUDED_PARTS = {"bin", "__pycache__", "test", "tests", ".pytest_cache"}
PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]+)?|\.aws|\.ssh|\.git|\.terraform|\.venv|"
    r"credentials(?:\.json)?|id_(?:rsa|ed25519|ecdsa|dsa)[^/]*)(?:/|$)"
    r"|\.(?:tfstate|db|sqlite3?)(?:[-.]|$)|\.(?:pem|key|ppk|p12|pfx|tfvars|tfplan)(?:\.json)?$",
    re.IGNORECASE,
)


def source_file(root, name):
    path = root / name
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError(f"Required source is not a regular file in the checkout: {name}")
    return path


def source_files(root, names):
    return ((name, source_file(root, name)) for name in names)


def dependency_files(directory):
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("Unexpected symlink in the dependencies.")
        relative = path.relative_to(directory)
        if (not path.is_file() or EXCLUDED_PARTS.intersection(relative.parts)
                or path.suffix in (".pyc", ".pyo") or path.name in (".DS_Store", "direct_url.json")):
            continue
        yield relative.as_posix(), path


def validate_member(name, data):
    if PRIVATE_PATH.search(name):
        certificates = re.findall(rb"(?m)^-----BEGIN ([A-Z0-9 ]+)-----\r?$", data)
        if name not in CA_BUNDLES or not certificates or set(certificates) != {b"CERTIFICATE"}:
            raise ValueError(f"Private file type is not allowed in the archive: {name}")

    if name.endswith((".dylib", ".dll", ".pyd")):
        raise ValueError(f"Non-Linux native library in archive: {name}")
    is_elf = data.startswith(b"\x7fELF")
    if not is_elf and not re.search(r"\.so(?:\.\d+)*$", name):
        return False
    # ELFMAG、64-bit、little-endian、AArch64 の e_machine を確認する。
    if len(data) < 20 or data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\xb7\x00":
        raise ValueError(f"Native library is not Linux ARM64 ELF: {name}")
    python_abi = re.search(r"\.cpython-(\d+)", name)
    if python_abi and python_abi.group(1) != "313":
        raise ValueError(f"Native library does not match CPython 3.13: {name}")
    return True


def make_archive(archive, files):
    entries, native_count = set(), 0
    with ZipFile(archive, "w") as output:
        for name, path in sorted(files):
            if name in entries:
                raise ValueError(f"Duplicate ZIP path: {name}")
            entries.add(name)
            data = path.read_bytes()
            native_count += validate_member(name, data)
            info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            output.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=6)

    with ZipFile(archive) as result:
        if result.testzip() is not None:
            raise ValueError(f"ZIP integrity check failed: {archive.name}")
    with archive.open("rb") as result:
        digest = file_digest(result, "sha256").hexdigest()
    return {"sha256": digest, "bytes": archive.stat().st_size, "files": len(entries), "native_files": native_count}


def build(root, staging, output, commit, dirty):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected a full Git commit SHA.")
    files = {
        "collector.zip": chain(source_files(root, COLLECTOR_MODULES), dependency_files(staging / "dependencies")),
        "web.zip": source_files(root, WEB_MODULES),
        "static.zip": chain(
            [("index.html", source_file(root, "static/index.html"))], source_files(root, STATIC_FILES)
        ),
    }
    artifacts = {name: make_archive(staging / name, members) for name, members in files.items()}
    manifest = {
        "commit_sha": commit,
        "working_tree_dirty": {"true": True, "false": False, "unknown": None}[dirty],
        "lambda_runtime": "python3.13",
        "lambda_platform": "linux/arm64",
        "artifacts": artifacts,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # すべての検査後に公開する。既存ファイルの上書きを避け、manifest は最後に置く。
    published = []
    try:
        for name in (*artifacts, "manifest.json"):
            target = output / name
            os.link(staging / name, target)
            published.append(target)
    except OSError:
        for target in published:
            target.unlink()
        raise
    for name, metadata in artifacts.items():
        print(f"{name}: {metadata['bytes']} bytes, {metadata['files']} files, {metadata['native_files']} native libraries")


if __name__ == "__main__":
    root, staging, output, commit, dirty = sys.argv[1:]
    try:
        build(Path(root).resolve(), Path(staging), Path(output), commit, dirty)
    except (OSError, ValueError) as error:
        sys.exit(str(error))

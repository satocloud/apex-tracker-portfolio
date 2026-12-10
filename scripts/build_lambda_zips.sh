#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 ]]; then
  echo "Usage: $0 [output-directory]" >&2
  exit 2
fi

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
output="${1:-$root/build}"
python="${PYTHON_BIN:-python3}"
"$python" -B -c 'import sys; (sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 13)) or sys.exit("CPython 3.13 is required.")'

commit="$(git -C "$root" rev-parse --verify HEAD 2>/dev/null || true)"
dirty=unknown
if [[ -n "$commit" ]]; then
  if [[ -n "$(git -C "$root" status --porcelain)" ]]; then
    dirty=true
  else
    dirty=false
  fi
else
  # Gitを含めないビルドコンテナには、ホストで確認したコミットSHAを渡せる。
  commit="${APEX_BUILD_COMMIT:?Set APEX_BUILD_COMMIT when building an exported checkout.}"
fi
if [[ -n "${GITHUB_SHA:-}" && "$commit" != "$GITHUB_SHA" ]]; then
  echo "The checkout does not match GITHUB_SHA." >&2
  exit 1
fi

mkdir -p -- "$output"
output="$(cd -- "$output" && pwd)"
for name in collector.zip web.zip static.zip manifest.json; do
  if [[ -e "$output/$name" || -L "$output/$name" ]]; then
    echo "Output already exists: $output/$name. Choose a new output directory." >&2
    exit 1
  fi
done
stage="$(mktemp -d "$output/.lambda-build.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT

PIP_CONFIG_FILE=/dev/null "$python" -B -m pip --isolated install \
  --disable-pip-version-check --no-cache-dir --no-compile --require-hashes \
  --index-url https://pypi.org/simple --only-binary=:all: \
  --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 \
  --implementation cp --python-version 3.13 --abi cp313 \
  --target "$stage/dependencies" -r "$root/requirements-lambda.lock"

"$python" -B "$root/scripts/package_artifacts.py" "$root" "$stage" "$output" "$commit" "$dirty"

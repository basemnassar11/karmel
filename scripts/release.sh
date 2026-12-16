#!/usr/bin/env bash
# Release Karmel: bump, commit, tag, push, publish via the workflow or the local fallback.
set -euo pipefail
cd "$(dirname "$0")/.."

bump="${1:-patch}"
summary="${2:-$(git log -1 --pretty=%s)}"

case "$bump" in
  patch|minor|major) ;;
  [0-9]*.[0-9]*.[0-9]*) ;;
  *) echo "usage: scripts/release.sh [patch|minor|major|X.Y.Z] [summary]" >&2; exit 2 ;;
esac

if [[ -n "$(git status --porcelain)" ]]; then
  echo "release: the working tree is not clean." >&2
  git status --short >&2
  exit 1
fi

python3 -m pytest tests/test_release.py tests/test_packaging.py -q

version=$(python3 scripts/bump_version.py "$bump" -m "$summary")
git add pyproject.toml debian/changelog
git commit -m "Release v$version"
git tag -a "v$version" -m "Karmel $version"
git push origin main --follow-tags

head_sha=$(git rev-parse HEAD)
published=false
if gh workflow run release.yml --ref main -f bump=auto >/dev/null 2>&1; then
  run_id=""
  for _ in $(seq 1 30); do
    run_id=$(gh run list --workflow release.yml --limit 10 \
      --json databaseId,event,headSha \
      --jq ".[] | select(.event == \"workflow_dispatch\" and .headSha == \"$head_sha\") | .databaseId" \
      | sed -n '1p')
    [[ -n "$run_id" ]] && break
    sleep 2
  done
  watch_release() {
    if [[ -t 1 ]]; then
      gh run watch "$run_id" --interval 10 --exit-status
    else
      gh run watch "$run_id" --interval 10 --exit-status >/dev/null
    fi
  }
  if [[ -n "$run_id" ]] && watch_release; then
    if gh release view "v$version" >/dev/null 2>&1; then
      published=true
    fi
  fi
fi

if [[ "$published" == true ]]; then
  echo "Released v$version"
  exit 0
fi

echo "release: the workflow did not publish v$version; building locally." >&2
if [[ -n "$run_id" ]]; then
  run_url=$(gh run view "$run_id" --json url --jq .url 2>/dev/null || true)
  if [[ -n "$run_url" ]]; then
    echo "release: inspect the failed run: $run_url" >&2
  fi
  echo "release: or run: gh run view $run_id --log-failed" >&2
fi
cleanup() {
  git checkout -- debian/rules 2>/dev/null || true
  rm -f debian/karmel.debhelper.log
  rm -rf debian/karmel debian/.debhelper debian/files debian/debhelper-build-stamp
}
trap cleanup EXIT

dpkg-buildpackage -us -uc -b
(cd .. && sha256sum "karmel_${version}_all.deb" > SHA256SUMS)
if ! gh release view "v$version" >/dev/null 2>&1; then
  gh release create "v$version" "../karmel_${version}_all.deb" ../SHA256SUMS \
    --title "Karmel $version" --generate-notes
fi
echo "Released v$version"

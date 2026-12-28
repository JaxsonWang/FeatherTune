#!/bin/bash
# 仅合并已打正式标签的上游版本，拒绝覆盖 Fork 的扩展或工作流
set -euo pipefail
tag=$1
[[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 1
git fetch --no-tags https://github.com/mingzun09/FeatherTune.git "refs/tags/$tag"
commit=$(git rev-parse 'FETCH_HEAD^{commit}')
if [[ -n "${2:-}" && "$commit" != "$2" ]]; then
    echo "Upstream tag moved since validation" >&2
    exit 1
fi
if [[ -n "$(git ls-tree -r --name-only "$commit" -- extensions/scene .github/workflows)" ]]; then
    echo "Upstream now owns extension or workflow paths; manual review required" >&2
    exit 1
fi
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git merge --no-ff --no-edit -m "Merge upstream FeatherTune $tag" "$commit"
git diff --exit-code --stat "$commit" HEAD -- . ':!extensions/scene' ':!.github/workflows/scene.yml'
printf 'upstream=%s\ntree=%s\n' "$commit" "$(git rev-parse 'HEAD^{tree}')" >> "$GITHUB_OUTPUT"

#!/usr/bin/env bash
set -euo pipefail

cd "${1:-/opt/saigon-food-list}"
export GIT_TERMINAL_PROMPT=0

state_file=$(git rev-parse --git-path saigon-food-deployed)
exec 9>"${state_file}.lock"
flock -n 9 || exit 0

if [[ $(git branch --show-current) != main ]]; then
    echo "Updater requires the main branch." >&2
    exit 1
fi
if [[ -n $(git status --porcelain --untracked-files=no) ]]; then
    echo "Updater skipped because tracked files have local changes." >&2
    exit 1
fi

git fetch --no-tags origin refs/heads/main
target=$(git rev-parse FETCH_HEAD)
if ! git merge-base --is-ancestor HEAD "$target"; then
    echo "Updater requires local main to fast-forward to origin/main." >&2
    exit 1
fi

if [[ -f $state_file ]] && [[ $(<"$state_file") == "$target" ]] &&
   [[ $(git rev-parse HEAD) == "$target" ]]; then
    exit 0
fi

git merge --ff-only "$target"
docker compose build
docker compose up -d --wait --wait-timeout 90
printf '%s\n' "$target" >"${state_file}.tmp"
mv "${state_file}.tmp" "$state_file"
echo "Deployed $target"

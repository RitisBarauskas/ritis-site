#!/usr/bin/env bash
# Build the API image from the commit on origin/main, push it, print its reference by digest.
# Run from anywhere in the repository: infra/push-image.sh
#
# The image is built from a clean checkout of that commit, not from the working copy: a
# mutation run cut short leaves a mutant in api/src (api/scripts/check_mutations.py), and an
# uncommitted change has no CI behind it.
set -euo pipefail

registry=europe-west1-docker.pkg.dev/ritis-dev/api/ritis-api
root=$(git rev-parse --show-toplevel)
git -C "$root" fetch --quiet origin main
commit=$(git -C "$root" rev-parse origin/main)
tree=$(mktemp -d)
trap 'git -C "$root" worktree remove --force "$tree" >/dev/null 2>&1 || true' EXIT
git -C "$root" worktree add --quiet --detach "$tree" "$commit"

tag="$registry:${commit:0:12}"
docker build --quiet --platform linux/amd64 -f "$tree/api/Dockerfile" -t "$tag" "$tree" >&2
docker push --quiet "$tag" >&2
docker inspect --format='{{index .RepoDigests 0}}' "$tag"

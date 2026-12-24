#!/usr/bin/env bash
# Clean up after a merged or closed PR: delete its remote and local branch, return to the default branch.
# Usage: clean-pr.sh <pr_number>
# Exit codes: 0 done, 1 stopped (see the [ERROR] line), 2 usage error.
#
# Independent queries run in parallel through `< <(command && echo ok)`: a missing "ok" means the command failed
# (macOS ships bash 3.2, which cannot `wait` for a process substitution).
set -euo pipefail

pr="${1:-}"
pr="${pr#\#}"
if [[ ! "$pr" =~ ^[0-9]+$ ]]; then
  echo "[ERROR] expected a PR number" >&2
  echo "[USAGE] clean-pr.sh <pr_number>" >&2
  exit 2
fi

stop() { echo "[ERROR] $1" >&2; exit 1; }

exec 3< <(git status --porcelain && echo ok)
paths=$(git rev-parse --path-format=absolute --git-dir --git-common-dir --show-toplevel)
{ IFS= read -r git_dir; IFS= read -r common_dir; IFS= read -r top; } <<<"$paths"
if [[ "$git_dir" != "$common_dir" ]]; then
  stop "this is a linked worktree; run from the main checkout instead"
fi

IFS= read -r first <&3 || first="git status failed"
if [[ "$first" != "ok" ]]; then
  stop "working tree has uncommitted or untracked changes; commit or stash them first"
fi

exec 4< <(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)
info=$(gh pr view "$pr" --json state,headRefName,isCrossRepository,headRefOid \
  --jq '[.state, .headRefName, .isCrossRepository, .headRefOid] | @tsv') \
  || stop "PR #$pr not found"
IFS=$'\t' read -r state branch cross head <<<"$info"
echo "[NOTE] pr: #$pr $state ($branch)"

if [[ "$state" == "OPEN" ]]; then
  stop "PR #$pr is still open; merge it on GitHub first"
fi

IFS= read -r default <&4 || stop "cannot read the default branch from GitHub"
default_wt="" remote="" local_tip="" local_short="" branch_wt=""
refs=$(git for-each-ref "refs/heads/$default" "refs/heads/$branch" \
  --format='%(refname):%(objectname):%(objectname:short):%(upstream:remotename):%(worktreepath)')
while IFS=: read -r ref tip short upstream worktree; do
  case "$ref" in
    "refs/heads/$default") remote=$upstream default_wt=$worktree ;;
    "refs/heads/$branch") local_tip=$tip local_short=$short branch_wt=$worktree ;;
  esac
done <<<"$refs"
if [[ -n "$default_wt" && "$default_wt" != "$top" ]]; then
  stop "$default is checked out in worktree $default_wt; switch it to another branch first"
fi

fetch_state=""
fetched() {  # wait for the background fetch: it must not race `git push` or `git merge` for refs
  [[ -n "$fetch_state" ]] || { IFS= read -r fetch_state <&6; } 2>/dev/null || fetch_state="failed"
  [[ "$fetch_state" == "ok" ]]
}

in_pr() { [[ "$local_tip" == "$head" ]] || git merge-base --is-ancestor "$local_tip" "$head"; }
if [[ -n "$local_tip" ]]; then
  code=0
  in_pr 2>/dev/null || code=$?
  if (( code > 1 )); then  # 1 means "not an ancestor"; anything else, that the PR head is not here yet
    git fetch --quiet origin "refs/pull/$pr/head"
    code=0
    in_pr || code=$?
  fi
  if (( code )); then
    stop "local $branch has commits that are not in PR #$pr; push or move them first"
  fi
  if [[ -n "$branch_wt" && "$branch_wt" != "$top" ]]; then
    git worktree remove "$branch_wt" || stop "cannot remove worktree $branch_wt (see above)"
    echo "[DONE] worktree: removed $branch_wt"
  fi
fi

# `git pull` split in two, so its network half overlaps the remote branch queries. Submodules need the real pull.
[[ -z "$remote" || -e "$top/.gitmodules" ]] || exec 6< <(git fetch --quiet --prune "$remote" && echo ok)

if [[ "$cross" == "true" ]]; then
  echo "[SKIP] remote branch: skipped (fork)"
elif [[ "$branch" == "$default" ]]; then
  echo "[SKIP] remote branch: skipped (default branch)"
else
  exec 5< <(gh api "repos/{owner}/{repo}/branches/$branch" --jq .protected 2>/dev/null)
  code=0
  git ls-remote --exit-code origin "refs/heads/$branch" >/dev/null || code=$?
  if (( code == 2 )); then
    echo "[SKIP] remote branch: already deleted"
  elif (( code )); then
    stop "cannot reach origin (see above); nothing was deleted on the remote"
  else
    IFS= read -r protected <&5 || protected=""
    fetched || true
    if [[ "$protected" == "true" ]]; then
      echo "[SKIP] remote branch: skipped (protected)"
    else
      git push --quiet origin --delete "$branch"
      echo "[DONE] remote branch: deleted"
    fi
  fi
fi

git switch --quiet "$default"
fetched && git merge --quiet --ff-only '@{upstream}' 2>/dev/null || git pull --quiet --ff-only --prune
echo "[DONE] switched to: $default (pulled)"

if [[ -n "$local_tip" ]]; then
  git branch --quiet -D "$branch"
  echo "[DONE] local branch: deleted (was $local_short)"
elif [[ "$branch" == "$default" ]]; then
  echo "[SKIP] local branch: skipped (default branch)"
else
  echo "[SKIP] local branch: not found"
fi

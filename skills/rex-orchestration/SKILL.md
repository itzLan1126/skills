---
name: rex-orchestration
description: Orchestrate Claude Code, Codex, and Antigravity (agy/Gemini) agents in Rex terminal windows from the current session, either to implement a plan with disjoint ownership, a read-only Codex review, and a fix round, or to consult another agent read-only across rounds. Use when asked to coordinate or run multiple agents in Rex ("用 Rex 协调多个 Agent", "新建一个 window 运行 claude/agy/codex", "和 Gemini 一起协作/讨论"). For single Rex commands, pane layout, or Rex configuration, use the rex skill instead.
---

# Rex Orchestration

You are the **orchestrator** running inside a Rex terminal: you coordinate other coding agents — Claude Code (`claude`), Codex (`codex`), and Antigravity/Gemini (`agy`) — in Rex windows of the same Rex session.

**Prerequisite:** Invoke the `rex` skill before your first `rex` command (on hosts that cannot load skills, run `rex skill show`). Follow it for all general Rex usage — locating the session, managing windows and panes, `capture`, `send`, closing windows, and separate sessions. This skill documents only the orchestration layer.

- `<skill-dir>`: directory containing this `SKILL.md`.
- `<repo>`: target repository root.
- `<work>`: scratch directory outside `<repo>` (for example `${TMPDIR:-/tmp}/rex-orchestration/<task>/`) for the plan, task files, and reports.
- **Branches:** **Build** (implement a plan, review, fix, accept) → follow [Roles](#roles) through [Build](#build). **Consult** (get another agent's read-only view across rounds) → follow [Launch](#launch), [Watch](#watch), [Human gates](#human-gates), then [Consult](#consult).

## Roles

Follow the user's role assignment. When the user does not assign roles, use this default split:

| Role               | Who            | Owns                       |
| ------------------ | ---------------- | -------------------------- |
| Plan, code, tests  | Orchestrator   | Scripts, tests, data files |
| Docs               | `agy` worker   | `SKILL.md`, docs, READMEs  |
| Review (read-only) | `codex` worker | Nothing; writes one report |

- **Override:** If the user asks for a separate code worker (for example, "open a window running claude for the code"), `claude` takes the code role and the orchestrator only coordinates.
- **Disjoint ownership:** Every owner — including the orchestrator — gets disjoint path globs. No two owners edit the same path.
- **Frozen contract:** The interface defined by the plan (CLI flags, output format, exit codes) is frozen for every owner.

## Launch

Open each worker in a new window of the current Rex session and record `block_ids[0]` from the JSON output:

```bash
rex window new <Label> -c <repo> --focus=false --json -- <command>
```

| Worker   | `<command>`                                                                                      |
| -------- | ------------------------------------------------------------------------------------------------ |
| `claude` | `claude --permission-mode auto "<prompt>"`                                                       |
| `agy`    | `agy --mode auto --add-dir <work> -i "<prompt>"`                                                 |
| `codex`  | `codex --add-dir <work> "<prompt>"`                                                              |

- **One-line prompt:** Pass `Read <work>/<file>.md and carry it out exactly.` as `<prompt>`; put all details in the task or brief file.
- **Claude `--add-dir`:** Never place `--add-dir` before Claude's `<prompt>` — the option is variadic and swallows the prompt, leaving an empty pane. `claude` in `--permission-mode auto` reads and writes `<work>` without it.
- **Agy mode:** Use `--mode auto`, not `--mode plan`; `--mode plan` cannot write its report or answer file.
- **Codex `--add-dir`:** Codex's `workspace-write` sandbox blocks writes outside `<repo>` (and the temp directory), so pass `--add-dir <work>` or it cannot write its report or answer file. Like the other workers, a read-only codex role is enforced by its task or brief file.
- **Model flags:** Pass only when the user names a model or effort: `--model` works for `claude`, `agy`, and `codex`; `--effort` works only for `claude` and `agy` (`codex` rejects it).
- **Follow-up messages:** Every worker stays open after answering. Capture the pane first to confirm it is idle, then send via `rex send --submit -b <block> "<prompt>"`.

## Watch

Wait for workers with the bundled watcher script. Run it through Monitor (Claude Code) or as a background command — never a foreground `sleep` loop, which gets blocked or times out. The watcher is restartable; rerun it whenever the Monitor expires.

```bash
python3 <skill-dir>/scripts/watch.py --agent <name> <block> <report> [--agent ...] \
  [--repo <dir> [--branch <name>] [--allow '<glob>'] ... [--read-only]] [--stall 300] [--interval 15]
```

Repeat `--allow '<glob>'` once per glob (`fnmatch`; `*` crosses `/`), passing the union of every owner's globs (including the orchestrator's own) plus any pre-existing changed paths recorded in Step 1. Completion is decided solely by the report file: pane markers do not count because the pane echoes the prompt containing them.

**Read-only agents** (the Codex reviewer and Consult agents) can still write to `<repo>`, so watch them with `--repo <repo> --read-only`: any `[OUT-OF-SCOPE]` or `[HEAD]` event then means the agent changed `<repo>`: a file (including the content, executable bit, or symlink target of one already changed at launch) or a commit.

Run `python3 <skill-dir>/scripts/watch.py --help` for what each event and exit code means. The watcher exits `0` only when every report ends with exactly `STATUS: DONE`. Act on each event:

| Event            | Orchestrator action                                                                                                              |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `[REPORT]`       | Read the report; verify its claims against `git status` and the files                                                            |
| `[ATTENTION]`    | Capture the pane to confirm a prompt is actually waiting; if so, follow [Human gates](#human-gates)                              |
| `[STALLED]`      | Capture the pane; if idle without a report, nudge it to finish and write the report                                              |
| `[EXITED]`       | Read the pane; relaunch or report the failure                                                                                    |
| `[GONE]`         | Same as `[EXITED]`                                                                                                               |
| `[OUT-OF-SCOPE]` | Applies only to post-launch changes (never revert pre-existing user work): have the owner revert, or widen ownership if unowned |
| `[BRANCH]`       | Stop workers, switch back to the expected branch, then continue                                                                  |
| `[HEAD]`         | A read-only agent committed or moved `HEAD`: stop it and report `git log` to the user; never reset without approval             |
| `[FINISHED]`     | Check the exit code and proceed                                                                                                  |

## Human gates

`[ATTENTION]` is a signal to check, not proof — normal output can match the pattern, so capture the pane first to confirm a prompt is really waiting. Trust-folder, permission, login, account-eligibility, hook-review, and update prompts in worker panes belong to the user; `codex` shows trust-folder and hook-review prompts before it starts. Never send Enter or approval keys to clear them. Report the window label, the exact prompt, and your recommended option to the user, then keep watching.

After the user accepts a trust prompt, capture the pane: `agy` can drop its start prompt after the trust dialog. If the pane is idle without starting, resend the prompt with `rex send --submit -b <block> "<prompt>"`.

## Build

Skip the Codex review (Steps 4–5) only when the user explicitly says so.

### 1. Prepare

1. Invoke the `rex` skill (or run `rex skill show`).
2. Read the plan or spec. When the orchestrator owns planning, store the plan in `<work>`, never in `<repo>`.
3. Run `git status`, record any pre-existing changed paths (user work — include them in `--allow` and never revert them), then create and switch to a new branch (never `main`).
4. If plan docs sit untracked in `<repo>`, add them to `.git/info/exclude` and confirm with `git check-ignore -v <path>`.
5. Run `which claude agy codex`. If a required CLI is missing, ask the user before reassigning its role.
6. Assign roles ([Roles](#roles)) and disjoint ownership globs covering every planned file, including the orchestrator's own.

**Done when:** `<repo>` is on the new branch, pre-existing dirty paths are recorded, plan docs live in `<work>` or are confirmed ignored by `git check-ignore -v`, required CLIs are present (or reassignments approved), and globs are disjoint and cover every planned file.

### 2. Write task files

Write one `<work>/<worker>-task.md` per implementation/docs worker (the reviewer is tasked and launched only in Step 4, after full checks pass), specifying:

- `<repo>` and branch (already checked out; do not switch branches, commit, or push).
- Plan path, relevant sections, and the frozen contract.
- Owned files (edit only these) and the check command to run before finishing.
- No questions: decide autonomously and record assumptions in the report.
- Report path `<work>/<worker>-report.md` listing changed files, checks and results, deviations and why, and plan doubts, with the last line exactly `STATUS: DONE` or `STATUS: BLOCKED <reason>`.

**Done when:** every implementation/docs worker has a `<work>/<worker>-task.md` matching Step 1.

### 3. Launch and work

Launch only the implementation/docs workers ([Launch](#launch)) — wait until Step 4 to launch the reviewer — and start `watch.py` with those workers, `--repo`, `--branch`, and every owner's `--allow` globs (including the orchestrator's own and any pre-existing dirty paths from Step 1). Meanwhile, complete the orchestrator's own owned work (for example code and tests, test-first) and read finished worker files.

**Done when:** `watch.py` exits `0`, the orchestrator's own checks pass, and every implementation/docs worker report has been read and verified against `git status` and the files.

### 4. Verify, then review

1. Run the project's full checks. Confirm `git status` matches ownership (plus any recorded pre-existing paths) and `<repo>` is still on the working branch.
2. Write `<work>/codex-task.md` for a read-only review (edit nothing except `<work>/codex-review.md`) of every change on the branch (including untracked files): plan conformance, correctness and edge cases, and code–docs consistency. Give the plan's absolute path (normally in `<work>`, plus any excluded plan path in `<repo>`); require findings by severity tagged **Blocker** or **Suggestion** with `file:line`, trigger, wrong result, and suggested fix, each confirmed in code first (list unconfirmed items as open questions), written to `<work>/codex-review.md` ending with `STATUS: DONE` (or `STATUS: BLOCKED <reason>`).
3. Launch `codex` ([Launch](#launch)) and watch `--agent codex <block> <work>/codex-review.md` with `--repo <repo> --read-only` ([Watch](#watch)). On `STATUS: BLOCKED` (watcher exits `1`), resolve the cause, rename the old report to `<work>/codex-review-blocked-N.md` (the watcher treats an existing `STATUS:` line as final), and rerun the review.

**Done when:** `watch.py` exits `0` (`<work>/codex-review.md` ends with exactly `STATUS: DONE`), with no `[OUT-OF-SCOPE]` or `[HEAD]` event.

### 5. Fix round

1. Verify each finding in code yourself and mark it fix, or skip with a reason. If none are marked fix, proceed to Step 6.
2. Have each owner fix its own files (failing test first for code bugs): fix orchestrator-owned files directly, and for each worker write `<work>/<worker>-fix.md` with the same ownership and report path `<work>/<worker>-fix-report.md`.
3. Capture each worker pane to confirm it is idle, send the fix prompt to the same window via `rex send --submit -b <block>`, and watch the fix reports.
4. Update the plan in `<work>` if any fix changed the contract.

**Done when:** every fix report says `STATUS: DONE`, orchestrator fixes are applied, and the project's full checks pass.

### 6. Accept and report

Rerun the project's full checks, verify scope and branch, and exercise the feature along the user's real path. Report per owner what changed, findings fixed or skipped with reasons, checks run with results, and residual risk. Ask before committing, pushing, or closing windows.

**Done when:** the report is delivered and the user has decided about committing and open windows.

## Consult

1. Form your own view first. Write `<work>/<agent>-brief-1.md`: role, **read-only** rule (edit nothing except the answer file), background, required reading paths, numbered questions, length limit, reply language, and answer path `<work>/<agent>-answer-1.md` ending with `STATUS: DONE`. Round 1 gives background and goals without your conclusions to avoid anchoring.
2. Launch the agent (`agy` by default; see [Launch](#launch)) and watch `<work>/<agent>-answer-1.md` with `--repo <repo> --read-only` ([Watch](#watch)).
3. Compare the answer with your view and verify factual claims at the source. For each later round, write `<work>/<agent>-brief-N.md` stating what you adopted, what you rejected and why, and new questions. Capture the pane to confirm it is idle and send to the same pane via `rex send --submit -b <block>`. Watch `<work>/<agent>-answer-N.md` the same way.
4. Stop when a round brings no new substantive point.

**Done when:** the user is told what was adopted and rejected, with reasons and the round count.

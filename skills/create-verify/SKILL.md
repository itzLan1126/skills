---
name: create-verify
description: Create a project's own verify skill, which agents run before each commit to check their change end to end as a real user would. Use only when the user explicitly invokes /create-verify or asks to create a verify skill for a project. Not for verifying a change.
---

# Create Verify

Write one short `verify` skill for the current project, then prove that it catches a real break. The reader is an agent that has never seen the project.

Work from the repository root. Write only the two paths in Step 3, and leave them uncommitted.

## 1. Learn the Project

Find the answers in the code, docs, and scripts. Ask the user only for what the repository cannot tell you.

- **Apps:** what does a user touch (web page, mobile or desktop app, command, API, library)? List every app in the repository.
- **Core path:** for each app, the shortest path that shows it does its main job, ending in a result the user can see.
- **Run:** the simplest real way to run it. Prefer the project's own start command, then a simulator, browser, container, or terminal, whichever its users' experience needs.
- **Data:** the local or test data and accounts it needs, and any action that reaches real people, money, or production.

**Done when:** every app has a core path, a way to run it, and safe data.

## 2. Walk the Core Path

Start each app and walk its core path by hand, using only local or test data. Note the exact commands, the sign that it is ready, what you saw, how to stop it, and anything that surprised you.

If an app does not start or its core path fails, stop. Report the exact error and what would fix it; leave product code unchanged and write no skill.

**Done when:** you have seen every core path work and stopped everything you started.

## 3. Write the Skill

Write `.agents/skills/verify/SKILL.md` from the template, then link it for Claude Code:

```bash
mkdir -p .claude/skills
ln -s ../../.agents/skills/verify .claude/skills/verify
```

If `.claude/skills` already links to `.agents/skills`, skip the link. If git ignores either path, tell the user.

- Include only steps that worked in Step 2, with real commands and expected results.
- Write browser and simulator steps as user actions with visible labels, so that any agent's tool can follow them.
- Name the variable or file that holds a credential, never its value.
- With one app, drop the app heading. With several, give each its own section.
- Add a script only when a step cannot be a short command.

```markdown
---
name: verify
description: Check a change to <project> end to end by using <the app> as a real user would. Use before every commit, except when only docs or tests changed.
---

# Verify

Run from the repository root. Check every app the change affects; a change to shared code affects every app that uses it.

## <App>

1. **Start:** `<command>`. Ready when <sign>.
2. **Core path:** <user actions>. Expect <visible result>.
3. **Stop:** <how to stop only what you started, and remove test data>.

Watch out: <surprises from Step 2; omit when none>

## Check the Change

After the core path, use the changed behavior the way a user would. Then try to break it: odd, empty, or huge input, the same action twice, stopping halfway.

Use only local or test data. <Actions to avoid; omit when none>

## Report

Save output and screenshots in a new temporary directory outside the repository. Give each check one result:

- **Passed:** you ran it and saw the expected result. Quote the output or give the screenshot path.
- **Failed:** say what you expected and what you saw. Fix the code, then run the checks again.
- **Not verified:** you could not run it. Say why. Tests, type checks, and reading code do not count as running it.

Commit only when nothing failed, and tell the user about every check that was not verified. When an intended change makes a step here out of date, update the step and say so. Never weaken a step to make it pass.
```

**Done when:** no `<placeholder>` remains and `.claude/skills/verify/SKILL.md` opens the same file.

## 4. Prove It

For each app, follow the written skill exactly; fix the skill whenever you need something it does not say.

1. **Pass:** run the skill on the current code. The core path passes.
2. **Break:** copy one source file to a temporary directory, then change one thing in it that alters the core path's visible result while the app still starts.
3. **Catch:** run the skill again, restarting or rebuilding as it says. The core path must fail because of the break. If it passes, strengthen the core path, restore the file, and start again from 1.
4. **Restore:** copy the file back from the temporary directory, and confirm with `cmp` that it matches. Never use `git checkout` or `git restore`: they would also discard the user's uncommitted work.
5. **Pass again:** run the skill once more. The core path passes.

Restore the file even if the proof stops partway.

**Done when:** every app went pass, fail, pass; everything you started is stopped; and `git status` shows only the new skill and link beyond what was there before.

## Report

Show the user:

- The verify skill.
- For each app, what you broke and the evidence from all three runs.
- Anything that could not be verified, and why.
- That the files are uncommitted, and that open agent sessions may need a restart to find the skill.

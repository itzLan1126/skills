# skills

[English](README.md) | [简体中文](README.zh-CN.md)

This repo contains personal skills in the [Agent Skills](https://agentskills.io/specification) format.

## Installation

Install skills:

```bash
npx skills add itzLan1126/skills
```

### Skills List

| Skill                                                    | Description                                                                                               |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| [`clean-pr`](skills/clean-pr/SKILL.md)                   | Clean up local and remote branches and switch back to the default branch after a PR is merged or closed   |
| [`create-verify`](skills/create-verify/SKILL.md)         | Create a project's own verify skill so agents check each change end to end before committing              |
| [`design-md`](skills/design-md/SKILL.md)                 | Create or improve a project's DESIGN.md with tokens, decidable rules, and contrast checks                 |
| [`evolve-skills`](skills/evolve-skills/SKILL.md)         | Turn session history into new or improved skills with evidence, blind checks, and explicit approval       |
| [`git-commit`](skills/git-commit/SKILL.md)               | Inspect Git changes, organize logical commits, and write Conventional Commits messages                    |
| [`research`](skills/research/SKILL.md)                   | Find official guidance, open-source implementations, and known problems before building something new     |
| [`review`](skills/review/SKILL.md)                       | Guide the user through reviewing a change themselves with a change map, diffs, callers, and tests         |
| [`rex-orchestration`](skills/rex-orchestration/SKILL.md) | Orchestrate Claude, Codex, and Antigravity agents in Rex windows to implement a plan or consult read-only |

## License

[MIT](LICENSE)

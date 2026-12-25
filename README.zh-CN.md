# skills

[English](README.md) | [简体中文](README.zh-CN.md)

本仓库收录个人使用的 skills，遵循 [Agent Skills](https://agentskills.io/specification) 格式。

## 安装

安装技能:

```bash
npx skills add itzLan1126/skills
```

### 技能列表

| Skill                                                    | 说明                                                                         |
| -------------------------------------------------------- | ---------------------------------------------------------------------------- |
| [`clean-pr`](skills/clean-pr/SKILL.md)                   | PR 合并或关闭后，清理其本地及远程分支并切回默认分支                          |
| [`create-verify`](skills/create-verify/SKILL.md)         | 为项目创建专属的 verify skill，让 Agent 每次提交前像真实用户一样端到端检查   |
| [`design-md`](skills/design-md/SKILL.md)                 | 创建或优化项目的 DESIGN.md，将设计原则写成 token、可执行规则与校验           |
| [`evolve-skills`](skills/evolve-skills/SKILL.md)         | 根据会话历史新建或优化自有 skill，附证据引用、前后对比与显式审批             |
| [`git-commit`](skills/git-commit/SKILL.md)               | 检查 Git 改动、组织逻辑提交并编写 Conventional Commits                       |
| [`research`](skills/research/SKILL.md)                   | 动手前先查官方指南、开源实现与已知问题，给出可直接复用的推荐方案             |
| [`review`](skills/review/SKILL.md)                       | 引导用户亲自逐单元审查代码改动，提供改动地图、原始 diff 与上下文             |
| [`rex-orchestration`](skills/rex-orchestration/SKILL.md) | 在 Rex 窗口中编排 Claude、Codex 与 Antigravity Agent，协作实现计划或只读讨论 |

## 许可证

[MIT](LICENSE)

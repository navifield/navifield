# Agent skills

Skills are folders of instructions and scripts that a coding agent loads when a task needs them. Each one has a `SKILL.md` whose front matter says when it applies.

| Skill | Use it for |
| --- | --- |
| [cfd-postprocessing](cfd-postprocessing/SKILL.md) | Paper-style figures from a finished CFD or field simulation: domain and boundaries, mesh, cross-sections of velocity and pressure, seeded streamlines, combined 3D streamlines with wake planes, and a checklist before reporting. |

## Install

Copy the skill folder to where your agent looks for skills:

- Claude Code: `~/.claude/skills/` (all projects) or `.claude/skills/` in a project.
- Codex CLI and other agents that read `SKILL.md` folders: their skills directory.
- Any other agent: ask it to read `skills/cfd-postprocessing/SKILL.md` before post-processing.

The figure scripts need the plotting extra: `pip install "navifield[plots]"`.

## 中文说明

`skills/` 中是供编码智能体按需加载的技能。`cfd-postprocessing` 按论文的顺序整理仿真结果：先画计算域和网格，再画有物理依据的截面和流线；外流算例还可把三维流线与尾迹截面画在同一张图里，最后对照检查表核对。把该文件夹复制到智能体的技能目录（Claude Code 为 `~/.claude/skills/`），并安装 `navifield[plots]`。

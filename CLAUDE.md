@AGENTS.md

## Claude Code 专属执行规范

本项目与 Codex 共享开发规范。
请遵循 AGENTS.md 中定义的项目架构、
技术选型、UI 设计规范和 Skill 使用规则。

### Skill 调用规则

AGENTS.md 中以 $ 开头的 Skill 名称，
在 Claude Code 中对应同名的 Skill。

例如：

- $shadcn 对应 shadcn
- $assistant-ui 对应 assistant-ui
- $react-bits 对应 react-bits
- $motion 对应 motion
- $runtime 对应 runtime
- $tools 对应 tools
- $streaming 对应 streaming
- $generative-ui 对应 generative-ui

执行开发任务前，根据当前任务主动匹配
已经安装的相关 Skill，并遵循其开发规范。

允许组合使用多个相关 Skill。

不要加载与当前任务无关的 Skill。

如果对应 Skill 不存在，检查项目现有代码
及官方文档后继续开发，并说明缺失情况。
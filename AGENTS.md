# Repository Guidelines

## 项目结构

| 路径 | 用途 |
| --- | --- |
| `backend/main.py` | FastAPI 入口 |
| `backend/engine/` | `cases.py` 定义 Claude 评测用例，`checks.py` 判分 |
| `backend/protocols.py`、`backend/adapters/stream.py` | 分别负责请求转换和 SSE 响应解析 |
| `frontend/src/` | React 组件和 API 客户端 |
| `frontend/public/`、`assets/` | 前端静态文件和深浅色 Logo |

## 本地开发

安装 Python 3.11+、Node.js 22.12+ 和 npm 后，在仓库根目录运行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

`build` 检查类型并构建 `frontend/dist/`，由 FastAPI 托管。需要热更新时，另开终端运行 `npm --prefix frontend run dev`，Vite 将 `/api` 转发到本机 8000 端口。

## 代码风格

- Python 用 4 空格缩进，函数和模块用 `snake_case`，常量用 `UPPER_CASE`。用 `ruff check .` 检查代码。
- TypeScript 用严格模式、2 空格缩进、单引号，不加行尾分号。组件用 `PascalCase`，函数和变量用 `camelCase`。运行 `npm --prefix frontend run format` 应用 Prettier 格式。

## 测试与评测用例

- 用 `python -m pytest -q` 运行 `tests/test_*.py`，测试函数以 `test_` 开头。未设最低覆盖率。
- 新评测用例需有唯一的 `key` 和明确的判分规则。检查协议适用性，更新 `tests/test_engine.py` 中的 `test_catalog`。
- 构建后运行 `npm --prefix frontend run test:e2e`。Playwright 默认用本机 Chrome 执行 `frontend/e2e/*.spec.ts`，自动启动临时后端和模拟上游。
- 手动验证时使用[模拟上游](tests/README.md)，避免产生 API 费用。勿提交密钥、`.env`、`data/` 或敏感报告。

## 提交与合并

1. 先执行 `git checkout main && git pull origin main`。每个任务单独建分支，如 `git checkout -b fix/stream-parsing`。禁止直接在 `main` 开发。
2. 用 `git diff --cached` 核对暂存内容。遵循 Conventional Commits，用中文概括改动，如 `fix: 保留断流前收到的响应`。
3. PR 说明动机、验证步骤和结果。如有相关 Issue，请附链接。界面改动附脱敏截图。
4. 用中文通知用户人工验证。用户确认通过后，方可用 `git merge --no-ff` 合入 `main`，推送并删除本地和远端任务分支。

## Agent 对话界面开发规范

### 1. Skill 自动选择规则

开发 Agent 对话界面、AI 工作台、前端组件及交互动效时，
必须优先检查本地已安装的 Skills，根据当前任务选择对应的
Skill，读取其 SKILL.md 后再进行开发。

允许根据任务组合使用多个 Skill。
仅加载当前任务相关的 Skill，避免加载无关技能。

### 2. 基础 UI 开发

使用 $shadcn

适用场景：
- 页面布局
- 按钮、输入框、下拉菜单
- 弹窗、抽屉、侧边栏
- 表单、卡片、标签页
- 深色模式和浅色模式
- Design Token 和主题系统
- 响应式布局

优先复用项目现有的 shadcn/ui 组件，
保持项目整体设计风格一致。

### 3. Agent 对话系统

以下技能均优先使用 assistant-ui/skills 提供的版本。

#### $assistant-ui
负责 Agent 对话整体架构、组件选型和运行时设计。

#### $setup
负责首次初始化和接入 assistant-ui。
已有项目禁止重复初始化。

#### $elements
负责现有聊天组件的选择、安装和样式定制。

#### $primitives
负责自定义聊天组件，包括：
- 消息列表
- 消息气泡
- 输入框
- 消息操作栏
- 消息编辑
- 重新生成
- 对话分支

#### $runtime
负责：
- Agent 后端接入
- 消息状态管理
- 运行时事件
- 上下文管理
- 对话数据同步

#### $streaming
负责：
- 流式输出
- SSE 数据处理
- 停止生成
- 中断恢复
- 流式消息渲染

#### $tools
负责：
- Tool Calling
- 工具执行状态
- 工具参数展示
- 工具执行结果
- 人工授权确认
- MCP 工具交互
- 多 Agent 协作

#### $generative-ui
负责 AI 动态生成交互界面，包括：
- 交互式表单
- 多选和单选问题
- AI 生成卡片
- 图片预览
- 角色卡片
- 场景卡片
- 分镜预览
- 用户确认与修改操作

#### $thread-list
负责：
- 历史会话
- 多会话管理
- 会话切换
- 会话列表展示

#### $markdown
负责：
- Markdown 渲染
- 代码块和语法高亮
- 表格
- 数学公式
- Mermaid 图表
- 流式富文本显示

### 4. 高级交互与视觉效果

使用 $react-bits

优先从 React Bits 免费组件库中选择适合的组件。

重点关注：
- Prompt Bar：Agent 对话输入框
- Thought Line：执行过程折叠
- Call Chip：工具调用状态
- Agent Gate：操作授权
- Source Stack：引用来源
- Context Meter：上下文用量
- Agent Relay：多智能体协作
- Signal Orb：AI 状态光球
- Rewrite Diff：文本修改对比
- Mention Deck：@引用功能
- Lattice Loader：任务加载状态

组件地址：
https://reactbits.dev/c/micro

### 5. 动画与微交互

使用 $motion

适用场景：
- 消息出现与消失
- 页面过渡
- 面板展开与折叠
- 按钮悬停反馈
- 工具执行状态切换
- 加载动画
- 布局变化
- 任务完成反馈

动画应自然、克制、流畅。
避免影响阅读和连续操作。
尊重 prefers-reduced-motion 设置。

### 6. 其他组件库

#### Cult UI

优先用于：
- Prompt Composer
- Prompt Library
- AI Instructions
- 文件拖拽上传
- AI 交互组件

开发前查阅官方组件文档：
https://www.cult-ui.com/llms.txt

通过 shadcn CLI 按需安装真实组件，
不要凭空编造组件 API。

#### Tailwind CSS

遵循项目当前安装的 Tailwind CSS 版本。
复用已有主题、颜色变量、间距和圆角规范。
避免重复定义设计系统。

### 7. 前端开发执行原则

- 开发前检查项目现有技术栈和已安装组件。
- 优先使用已有 Skill 和成熟组件。
- 优先选择免费且允许商用的组件。
- 避免重复造轮子。
- 避免重复安装功能相同的组件。
- 保留现有项目架构和业务逻辑。
- 不擅自切换包管理器。
- 不擅自升级核心框架。
- 不擅自覆盖现有组件和全局 CSS。
- 对话状态、任务进度必须绑定真实后端事件。
- 工具授权必须由后端进行校验。
- 保证中文输入法正常使用。
- 保证桌面端和移动端的可用性。
- 开发完成后执行项目已有的类型检查和构建测试。

### 8. Skill 使用与反馈

每次进行相关开发时：

1. 分析当前任务。
2. 匹配可用的 Skill。
3. 读取相关 Skill 的 SKILL.md。
4. 检查现有项目结构和组件。
5. 选择合适的实现方案。
6. 执行开发。
7. 验证功能和界面。
8. 汇报实际使用的 Skill 和测试结果。

如果某个 Skill 未安装或不可用，
说明缺失情况，并参考官方文档继续开发。

禁止假装调用未安装的 Skill。
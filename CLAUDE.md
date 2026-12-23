# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

以上 AGENTS.md 已包含安装、构建、代码风格和分支流程，下文只补充常用命令和跨文件的架构说明。界面文案、注释、报错信息和提交说明均使用中文。

## 常用命令

在仓库根目录激活 `.venv` 后执行。

```sh
python -m pytest -q                                   # 全部后端测试
python -m pytest -q tests/test_engine.py::test_catalog  # 单个测试
python -m pytest -q -k stream                         # 按名称筛选
ruff check .                                          # Python lint（行宽 110）
npm --prefix frontend run build                       # tsc 类型检查 + Vite 构建
npm --prefix frontend run test:e2e -- -g "关键字"      # 单个 Playwright 用例，需先 build
python3 tests/mock_provider.py --port 18789           # 本地模拟上游，Key 填 benchley-demo
```

E2E 在 18889 端口启动模拟上游，在 18890 端口运行 `frontend/e2e/server.py`，需要本机已安装 Chrome（可用 `PLAYWRIGHT_CHANNEL` 改用其他浏览器）。

## 架构

### 请求链路

1. `backend/main.py`：前端先调用 `POST /api/connect`，用 `Provider.fingerprint()` 换取有效期 30 分钟的内存 token，再调用 `/api/models` 和 `/api/tasks`。修改配置后指纹改变，token 随即失效。
2. `Workers` 以 `spawn` 方式为每个任务启动独立子进程（最多 2 个并发任务），凭据只通过进程参数传递，不写入命令行或数据库。子进程中的 `run_task` 逐个模型调用 `engine.evaluate`。
3. `backend/engine/__init__.py` 的 `evaluate` 分三个阶段运行用例：先用 4 线程并发执行无依赖用例，再串行执行有 `after=` 依赖的用例，最后串行执行 `exclusive=True` 的性能类用例。顺序由 `_phases` 决定：最先写入 1h 缓存，约 6 分钟的等待与性能类用例重叠，汇总全部响应的用例最后执行。
4. 所有 HTTP 请求都经过 `_Context.send` 到 `transport.do_request`。`send` 负责补全 `model`，并按任务设置补全 `stream`（默认同步，用例显式指定时以用例为准），遇到 429/529 时指数退避，最多重试 3 次，每次尝试都单独记录在 `attempts` 中。
5. `transport.do_request` 只允许访问 `/v1/messages` 和 `/v1/models`。它调用 `protocols.generation_body` 把 Messages 请求转换为所选协议，用 `adapters/stream` 的 `decode_stream`（SSE）或 `decode_body`（同步 JSON）还原成 Anthropic Message 形状，交给判分逻辑。

### 用例与协议

- 用例以 Anthropic Messages 格式定义在 `engine/cases.py` 和 `engine/core_cases.py`（数字指纹、安全基线、结构校验等），由 `engine/__init__.py` 合并为 `CASES`。
- `engine/sections.py` 把用例归入七大板块或可选的「参数验证」（界面显示为「参数对齐测试」）。创建任务时的 `channel`、`sections`、`stream`、`repeat` 写入任务配置，`catalog` 与 `run_task` 必须用同一份 `sections`，否则用例序号会错位。新用例默认归入「参数验证」，属于板块的需登记到 `CHECK_SECTIONS`。
- `REPEAT_KEYS` 中的用例按 `repeat` 连跑，至少 90% 的轮次通过才算通过。
- `kind` 取 positive、negative 或 probe。设置了 `rule=` 的用例按 `MODEL_RULES` 和 `detect_family(model)` 动态决定类型，无法识别型号时作为 probe，不计分。
- 单轮用例通过 `body` 和 `check` 构造请求并判分，由 `checks.judge` 处理。多轮或专项用例（缓存、并发、渠道真伪等）使用 `custom(ctx, r)`，通过 `ctx.record_round` 记录每轮，并自行写入 `r.issues`。
- `protocols._COMMON` 和 `_EXTRA` 列出 OpenAI Chat 和 Responses 协议的适用用例，其余用例标为 `NA`，不发请求。新增用例时需同步判断这里是否适用，并更新 `tests/test_engine.py::test_catalog` 中的总数（目前 168 条，排除带 `huge` 标签的 1 条）。
- `engine._record` 把细分判定映射为对外状态：passed、failed、error、skipped 或 na。`reference=True` 和未识别型号的用例显示为 skipped。

### 存储与进度推送

- `backend/store.py`：SQLite（`benchley.db`）只保存任务索引、版本号和用例摘要，完整详情压缩写入 `<data>/<任务ID>/<模型序号>-<用例序号>.json.gz`。必须先写完详情，再更新数据库。
- 写入前统一经过 `scrubber(config)` 脱敏，覆盖 API Key 和自定义请求头值的原文、URL 编码和 JSON 转义形式。新增持久化字段时也要经过 `clean`。
- `/api/tasks/{tid}/events` 是 SSE 推送，以 `version` 作为事件 ID，支持断线后从中断处补齐。任务结束后返回 204，让 EventSource 停止重连。服务重启时，`Store.recover()` 会把未完成的任务标为 interrupted。

### 测试汇总

- `backend/scorecard.py` 为 `GET /api/tasks/{tid}/scorecard/{index}` 生成单个模型的评分卡，实时读取用例详情，不写数据库，因此旧任务也能使用。单个详情损坏时退回到数据库中的摘要。
- 检测项及说明来自 `sections.py` 的 `CHECK_SECTIONS`，每项 10 分。多次采样的用例按 `_RATIOS` 指定的指标计分，重复执行按 `metrics["逐轮结论"]` 逐轮计分。缓存与归因卡同样按中文指标名取值，修改 `r.metrics` 的键名时需同步修改这里。

### 参数对齐

- `backend/alignment/` 为 `GET /api/tasks/{tid}/alignment/{index}` 生成对齐结果，与评分卡一样实时读取详情，不写数据库。`build` 以任务的 `channel` 加同型号基线为主基线，另一渠道的同型号基线只作参考行，`classify` 得出 7 种结论（见 `CONCLUSIONS`）。没有 `channel` 的旧任务依次尝试 Bedrock 和订阅号。
- 只纳入单次请求、参数明确的用例。详情中的 `attempt`（轮次与重试序号）指向用于判定的请求，旧详情没有该字段时取最后一次请求。
- 基线来自 `testing-anthropic-messages-compat` 技能。更新时把对齐格式的 JSON 复制到 `baselines/`，运行 `python -m scripts.sanitize_baselines` 清理上游 ID、密文和非公开网址，确认不含密钥，再核对 `BEDROCK_UNSUPPORTED` 并运行 `tests/test_alignment.py`。`openrouter-*.json` 不是对齐格式，不要复制。基线按用例 `key` 匹配，修改 `key` 会使该用例无法对比。

### 报告解读

- `backend/llm/`：设置页接入的解读模型。`config.py` 负责校验和存储（`text_providers` 表，Key 与请求头经 `crypto.Vault` 加密），已保存的凭据只在格式和地址来源未变时沿用。写接口一律用 POST，因为同源校验只作用于 POST。
- `llm/client.py` 为四种格式构造 Pydantic AI 模型。认证头由 http client 的请求钩子强制设置，避免 SDK 带出本机环境变量中的凭据。
- `backend/analysis/`：`evidence.py` 整理提示词（用例清单、评分卡、基线差异和高风险节选），`records.py` 读取任意一次请求并支持分段和全文搜索，`agent.py` 定义指令、工具、Harness 能力和输出校验（引用必须存在、P0 失败必须写入风险、高风险用例须先打开原文等），`service.py` 在 Web 进程内后台运行并存入 `analyses` 表，`html.py` 生成下载报告。
- `guide.md` 是移植自技能的判读要点，随指令发送。技能的判定规则更新后需同步修改。
- `retest.py` 供模型复测可疑用例，仅在用户生成解读时重新填写平台凭据后启用。它调用 `engine.rerun` 单独执行一条用例及其依赖，结果只写入解读的 `review.retests`，不改动原任务。依赖整轮数据的用例登记在 `engine._NOT_RERUNNABLE`。
- 离线测试用 `FunctionModel` 替换 `service.build_model`，见 `tests/test_analysis.py`。模拟上游收到带 `final_result` 工具的 Messages 请求时返回合规解读。

### 前端

- `frontend/src` 不使用路由库，`main.tsx` 根据 `location.hash` 切换页面：`#history`、`#settings`、`#task/<32 位 hex>`，其余显示新建任务向导。`Report` 懒加载。
- `api.ts` 封装所有后端调用。`Wizard.tsx` 负责连接、选择模型和启动任务，`TestOptions.tsx` 负责选择模型渠道、测试项目、响应方式和重复轮数，`Report.tsx` 订阅 SSE 并展示用例明细和详情，`Summary.tsx` 展示评分卡，`Alignment.tsx` 展示参数对齐，两者共用 `useReport.ts` 在任务运行时刷新，`Analysis.tsx` 负责解读弹窗与解读标签。`Settings.tsx` 管理解读模型。
- 构建产物 `frontend/dist/` 由 FastAPI 在 `/` 托管，修改前端后需重新 build，后端才能提供新版本。

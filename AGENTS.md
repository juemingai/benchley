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

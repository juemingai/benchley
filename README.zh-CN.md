<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/benchley-dark.svg">
    <img src="./assets/benchley.svg" alt="Benchley" width="360">
  </picture>
</h1>

<p align="center">
  <strong>一套测试，多家服务商，一份报告。</strong>
</p>

<p align="center">
  <a href="./README.md" lang="en">English</a> · <strong>简体中文</strong> · <a href="https://github.com/juemingai/benchley/issues">问题反馈</a> · <a href="./LICENSE">MIT</a>
</p>

**两家服务商提供同一款模型，该接哪家的 API？**

Benchley（同卷）是一款可以在本机或服务器部署的模型 API 评测工具。第一版评测 Claude，支持三种上游协议。ChatGPT 和 Gemini 入口暂未开放。

## 快速启动

在仓库根目录执行以下命令，打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。

```sh
docker compose up -d --build --wait
```

用 `docker compose down` 停止服务。再次启动会保留历史数据。请勿使用 `down -v`，它会删除数据卷。

## 第一次评测

1. 在「新建任务」中选择 Claude，填写提供商名称、请求地址和 API Key。官网链接、自定义请求头和推理等级可选。地址可填站点根路径或以 `/v1` 结尾的 API 前缀，请勿在地址中包含凭据。
2. 展开「高级选项」选择上游格式和认证字段。默认 `ANTHROPIC_AUTH_TOKEN` 对应 `Authorization: Bearer …`，也可选 `ANTHROPIC_API_KEY` 对应 `x-api-key`。推理等级默认为自动，专项用例优先使用自身参数。
3. 点击「测试连接」验证模型列表接口能否访问，再点击「获取模型列表」请求 `GET /v1/models`。按实际 ID 勾选要测试的 Claude 模型。连接凭证有效期为 30 分钟，修改配置后需重新连接。
4. 确认额度后点击「开始测试」。每个任务最多勾选 20 个模型，按顺序执行。一个实例可同时运行两个任务。关闭页面后任务会继续，随时可以从「历史任务」查看进度或停止任务。
5. 在「测试汇总」查看通过率、延迟和 Token 用量。在「参数对齐」查看预期与实测结果。点击已完成用例可查阅判定、每轮请求、重试、脱敏响应原文和解析结果。

**真实上游会产生 API 费用。** 用例包含长输入、多轮调用及 10 路、20 路并发测试，原生缓存验证可能需要等待约 6 分钟。请求次数可能超过用例数。建议先用[本地模拟上游](./tests/README.md)验证流程，无需真实密钥。

## 覆盖范围与计分

| 上游格式 | 生成接口 | 每个模型适用用例数 |
| --- | --- | ---: |
| Anthropic Messages（默认） | `/v1/messages` | 175 |
| OpenAI Chat Completions | `/v1/chat/completions` | 74 |
| OpenAI Responses API | `/v1/responses` | 75 |

- [评测引擎](./backend/engine/)改编自 `testing-anthropic-messages-compat` 的脚本和 176 条用例。默认排除一条百万 Token 的超大上下文用例。两种 OpenAI 格式按等价能力映射，其余条目标为「不适用」，不会发起请求。
- 正常生成统一使用 `stream: true`，检查 SSE 内容和结束事件。模型列表、Token 计数等辅助接口使用 JSON，非法 `stream` 和损坏 JSON 的负例保留原始输入。断流会保留已收内容。单次响应上限为 32 MiB，超限记为异常。
- 通过率为通过数除以通过、未通过和异常的总数。跳过、参考项、不适用和中断均不计分。型号无法识别时，依赖型号规则的用例仅记录探测结果。参数预期来自套件规则。P50 统计完整流式响应，Token 统计仅包含上游提供的用量。

## 服务器部署和数据

**第一版没有内置登录，所有访问者共享任务和报告。** 在可信环境使用。部署到服务器时，建议保留回环监听，在反向代理中启用 HTTPS、访问认证，并关闭 `/api/tasks/*/events` 的响应缓冲，让进度及时送达。只运行一个 Web worker。

| 环境变量 | 默认值及用途 |
| --- | --- |
| `BENCHLEY_BIND`、`BENCHLEY_PORT` | Compose 在宿主机绑定的地址和端口，默认 `127.0.0.1` 和 `8000` |
| `BENCHLEY_DATA_DIR` | 本机默认 `./data`，Compose 容器使用卷 `benchley-data` 挂载到 `/data` |
| `BENCHLEY_ALLOWED_HOSTS` | 默认拒绝内网和本机上游。如需连接可信内网网关，填写逗号分隔的 `主机名:端口`，例如 `gateway.internal:8080`。容器内的回环地址指向容器自身 |

任务索引和统计写入 SQLite，详情逐条压缩为 JSON。备份前停止服务并复制整个数据目录。重启后已完成的记录仍可查询，正在执行的任务会标记为中断。API Key 和自定义请求头值仅用于本次连接和评测，报告对凭据脱敏。请求和响应仍可能包含业务数据，请限制数据目录和备份的访问权限。

## 本地开发

使用 Python 3.11+、Node.js 22.12+ 和 npm。在仓库根目录执行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

FastAPI 会托管构建产物。需要前端热更新时，另开终端运行 `npm --prefix frontend run dev`，Vite 会将 `/api` 转发到本机 8000 端口。

### 验证

在已激活虚拟环境并构建前端后执行。端到端测试默认使用本机 Chrome，自动启动临时服务和模拟上游，不调用真实模型。

```sh
python -m pytest -q
ruff check .
npm --prefix frontend run test:e2e
```

模型图标来自 [LobeHub Icons](./frontend/public/THIRD_PARTY_NOTICES.txt)。

## 贡献评测用例

如果你遇到过同一个请求在不同服务商那里表现不一致的情况，欢迎[提交 Issue](https://github.com/juemingai/benchley/issues/new)，附上输入样例、期望输出和判分规则。提交前请移除 API 密钥和隐私数据。

## 开源协议

[MIT](./LICENSE) © 2026 JueMing

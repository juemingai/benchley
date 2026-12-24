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

首次安装时，在仓库根目录准备数据目录并启动服务。已有旧版命名卷的用户请先[迁移数据](#从旧版命名卷迁移)，再启动新版。

| 首次安装环境 | 创建默认数据目录 |
| --- | --- |
| macOS + OrbStack | `mkdir -m 700 ./data` |
| Linux 常规 Docker 环境 | `sudo install -d -m 0700 -o 10001 -g 10001 ./data` |

准备好目录后，用项目脚本启动服务。

```sh
./scripts/dev.sh start
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。需要停止服务时运行 `./scripts/dev.sh stop`，容器和宿主机上的数据目录都会保留。脚本底层使用 `compose.yaml`，也可以继续直接运行 `docker compose` 命令。

## 第一次评测

1. 在「新建任务」中选择 Claude，填写提供商名称、请求地址和 API Key。官网链接、自定义请求头和推理等级可选。地址可填站点根路径或以 `/v1` 结尾的 API 前缀，请勿在地址中包含凭据。
2. 展开「高级选项」选择上游格式和认证字段。默认 `ANTHROPIC_AUTH_TOKEN` 对应 `Authorization: Bearer …`，也可选 `ANTHROPIC_API_KEY` 对应 `x-api-key`。推理等级默认为自动，专项用例优先使用自身参数。
3. 点击「测试连接」验证模型列表接口能否访问，再点击「获取模型列表」请求 `GET /v1/models`。按实际 ID 勾选要测试的 Claude 模型，点击「下一步」。连接凭证有效期为 30 分钟，修改配置后需重新连接。
4. 选择被测模型的渠道，即 Amazon Bedrock 或 Claude 订阅号，「参数对齐」会用该渠道的实测基线对比。再选择测试项目，默认勾选七大板块、同步响应、重复 1 轮。需要逐项检查 API 参数时勾选「参数对齐测试」。重复 10 轮时，身份真实性、协议一致性和能力完整性的检测项至少有 90% 的轮次通过才算通过，费用和耗时会明显增加。
5. 确认额度后点击「开始测试」。每个任务最多勾选 20 个模型，按顺序执行。一个实例可同时运行两个任务。关闭页面后任务会继续，随时可以从「历史任务」查看进度或停止任务。
6. 在「测试汇总」查看通过率、延迟和 Token 用量。在「参数对齐」将平台与渠道基线的 HTTP 状态和响应原文逐项对比，可按结论、类型和参数筛选。点击已完成用例可查阅判定、每轮请求、重试、脱敏响应原文和解析结果。

**真实上游会产生 API 费用。** 用例包含长输入、多轮调用及 10 路、20 路并发测试。身份真实性中的安全基线会发送 3 次违规请求，用于检查拒绝方式，可能被上游记录。原生缓存验证可能需要等待约 6 分钟。请求次数可能超过用例数。建议先用[本地模拟上游](./tests/README.md)验证流程，无需真实密钥。

## 报告解读

任务完成后，页面会询问是否生成解读报告。AI 以测试工程师视角说明能否替代官方端点、P0 风险、可放心使用的能力和接入建议，结论附测试用例引用。可在「报告解读」标签在线查看，也可下载为单文件 HTML（含解读、测试汇总、未通过清单和引用用例的判定说明，不含请求与响应原文）。

首次使用前，在左侧「设置」中接入文本模型，支持 Anthropic Messages、Chat Completions、Responses 和 Gemini generateContent，模型需支持工具调用。脱敏后的用例结果和响应原文会发送给该模型并产生费用，建议不要用被测平台解读它自己。

点击「生成解读报告」会新建一个会话，右侧对话面板实时显示 AI 的每一步。AI 会先逐条打开可疑用例的原始记录，可查看任意一轮的请求与响应、搜索全部原文，并对照官方渠道基线，再提交报告。可疑用例越多，耗时和费用越高，每轮最长 30 分钟。报告末尾的「复核记录」列出实际核对过的用例和复测结果。解读内容由 AI 生成，请结合原始记录复核。

### 与 AI 对话

任务结束后，点击右下角的「与 AI 对话」随时提问，或在报告的某个要点上点击「追问」。AI 可以更新报告、复测单条用例，或向被测平台发送自定义请求。对话在后端运行，关闭页面不会中断，会话记录随任务保存。

- **复测授权**：默认每次执行前先确认，卡片会显示请求内容和目标地址。选择「本会话都允许」后每轮最多自动执行 10 次，超出后再次确认。复测会产生被测平台的费用。
- **API Key**：新建任务时填写的 Key 和自定义请求头以明文保存在当前浏览器，复测时自动使用，不用重新填写。只在你批准复测或允许自动执行时发送给后端，后端不保存，也不会提供给 AI。换浏览器、清除站点数据，或在 `localhost` 与 `127.0.0.1` 之间切换后，需要在确认卡片中补填一次。在公用电脑上使用后，请到「设置」中清除。

## 覆盖范围与计分

| 上游格式 | 生成接口 | 默认七大板块 | 含参数对齐 |
| --- | --- | ---: | ---: |
| Anthropic Messages（默认） | `/v1/messages` | 43 | 167 |
| OpenAI Chat Completions | `/v1/chat/completions` | 15 | 70 |
| OpenAI Responses API | `/v1/responses` | 15 | 71 |

| 测试项目 | 检查内容 |
| --- | --- |
| 身份真实性 | 数字指纹、thinking 签名、知识截止时间、安全基线、随机数分布 |
| 协议一致性 | 流式与非流式响应结构、结构化输出、代码执行工具 |
| 能力完整性 | 联网搜索、PDF 和图片识别 |
| 提示词注入 | system 覆盖与隐藏提示词注入、上下文隔离 |
| 渠道真伪 | 多渠道切换、响应重放、订阅号特征、渠道指纹 |
| 稳定性并发 | 10 路和 20 路并发、网络与延迟 |
| 缓存命中率 | 5 分钟和 1 小时缓存、自动缓存、混合 TTL、计费归类 |
| 参数对齐测试（可选） | 逐个发送参数的正确值和错误值，检查是否支持、是否生效、非法值是否按规范报错 |

- [评测引擎](./backend/engine/)改编自 `testing-anthropic-messages-compat` 的脚本和 168 条用例。默认排除一条百万 Token 的超大上下文用例。两种 OpenAI 格式按等价能力映射，其余条目标为「不适用」，不会发起请求。
- 「参数对齐」的[基线](./backend/alignment/baselines/)目前包含 Bedrock 的 Opus 5.5、订阅号的 Opus 5.5 和 Opus 5.6。所选渠道没有同型号基线时，结论为「无法对比」，其他测试不受影响。订阅号基线经中转访问测得，不代表官方 API 的行为。未选择渠道的旧任务会自动选用基线，并在页面注明。
- 数字指纹的题库来自开源项目 KBF（Apache-2.0），见 [NOTICE](./backend/engine/kbf/NOTICE)。未收录的型号会跳过指纹验证。回答不足等无法下结论的情况记为「通过，存在偏差」，需查看判定说明。
- 生成请求默认使用 `stream: false`，可在创建任务时改为流式。流式专项、延迟测试、安全基线和响应结构校验会按需使用两种方式。流式响应会检查 SSE 内容和结束事件。模型列表接口使用 JSON，非法 `stream` 和损坏 JSON 的负例保留原始输入。断流会保留已收内容。单次响应上限为 32 MiB，超限记为异常。
- 通过率为通过数除以通过、未通过和异常的总数。跳过、参考项、不适用和中断均不计分。型号无法识别时，依赖型号规则的用例仅记录探测结果。用例是否通过按套件规则判定。总耗时 P50 统计成功的生成请求，首包和首字仅统计流式响应，Token 统计仅包含上游提供的用量。

## 服务器部署和数据

**第一版没有内置登录，所有访问者共享任务、报告和对话，也能让后端向其可达的内网服务发起请求。** 请仅向可信用户开放。部署到服务器时，建议保留回环监听，在反向代理中启用 HTTPS、访问认证，并关闭 `/api/tasks/*/events` 和 `/api/chats/*/events` 的响应缓冲，让进度和对话及时送达。只运行一个 Web worker。

提供商地址无需预先登记，可使用后端能访问的 HTTP 或 HTTPS 地址。使用 Docker 时，`127.0.0.1` 指向容器自身。使用 macOS + OrbStack 连接 Mac 上的提供商时，可填 `http://host.docker.internal:18789`，端口改为提供商实际监听的端口。

| 环境变量 | 默认值及用途 |
| --- | --- |
| `BENCHLEY_BIND`、`BENCHLEY_PORT` | Compose 在宿主机绑定的地址和端口，默认 `127.0.0.1` 和 `8000` |
| `BENCHLEY_SECRET_KEY` | 加密解读模型凭据的 Fernet 密钥。默认自动生成在数据目录的 `.secret_key`，使用 Compose 时需加到服务的 `environment` 中 |
| `BENCHLEY_ALLOWED_HOSTS` | 允许访问的主机名，以英文逗号分隔，不含协议和端口，默认 `localhost,127.0.0.1,[::1]` |
| `BENCHLEY_DATA_PATH` | Compose 使用的宿主机目录，默认是 `compose.yaml` 所在目录下的 `./data`，整体挂载到容器的 `/data` |
| `BENCHLEY_DATA_DIR` | 直接运行 Python 服务时默认 `./data`，Compose 容器内固定为 `/data` |

反向代理使用自定义域名时，可在项目根目录的 `.env` 中设置 `BENCHLEY_ALLOWED_HOSTS=benchley.example.com,127.0.0.1`，为 Docker 健康检查保留 `127.0.0.1`。带 `Origin` 的 POST 请求必须与访问地址的协议、主机和端口一致。请让代理保留原始 `Host`（含非默认端口），由代理设置 `X-Forwarded-Proto`，并配置 Uvicorn 仅信任该代理转发的请求头。

### 数据目录和备份

如需自定义目录，在仓库根目录的 `.env` 文件中设置 `BENCHLEY_DATA_PATH=/opt/benchley/data`。启动前为此路径准备专用目录，并确保容器用户（UID 和 GID 均为 10001）可读写目录及其内容。默认的 `data/` 已被 Git 忽略，自定义目录建议放在仓库外。

任务索引和统计写入 `benchley.db`，详细报告存入 `<任务 ID>/*.json.gz`。备份或更换目录时，等评测结束后停止服务，复制整个目录，包括可能存在的 SQLite WAL 文件。修改挂载路径不会自动搬迁数据。切换到空目录会创建新的数据库。请勿让多个服务实例同时使用同一目录。

重启后已完成的记录仍可查询，正在执行的任务会标记为中断。被测平台的 API Key 和自定义请求头值只在连接、评测和复测期间保留在后端内存中，报告和对话对凭据脱敏。设置中保存的解读模型凭据会加密写入数据库；默认的加密密钥文件与数据库在同一目录，备份整个目录时两者会一起带走，需要分开保管时请在保存模型前设置 `BENCHLEY_SECRET_KEY`。密钥变更后需重新填写凭据。请求和响应仍可能包含业务数据，请限制数据目录和备份的访问权限。

### 从旧版命名卷迁移

旧版使用 `benchley-data` 命名卷。如果旧容器仍在，等任务结束后，先停止旧容器，再从容器复制完整目录。以下示例使用默认路径，目标目录必须尚不存在。任何一步出错时，请保留旧容器和数据卷，确认原因后再继续。

```sh
docker compose stop benchley &&
  mkdir -m 700 ./data &&
  docker compose cp benchley:/data/. ./data/
```

检查 `./data/benchley.db` 和任务目录。Linux 下如需修正权限，只对本次复制出的专用目录执行 `sudo chown -R 10001:10001 ./data`。运行 `docker compose up -d --build --wait`，打开历史任务核对报告。迁移完成前请勿删除原卷。原卷只保留迁移时的数据，后续写入只会更新宿主机目录。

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

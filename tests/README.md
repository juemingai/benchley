# 本地模拟上游

在仓库根目录运行 `python3 tests/mock_provider.py --port 18789`。服务仅监听回环地址，按 Ctrl+C 关闭。

在「新建任务」中选择 Claude。提供商名称可填「本地模拟」，API Key 填测试值 `benchley-demo`。两种认证字段与三种上游格式均可使用。

| Benchley 运行方式 | 模拟服务请求地址 |
| --- | --- |
| 直接在本机运行后端 | `http://127.0.0.1:18789` |
| 在 macOS 的 OrbStack 容器内运行后端，模拟服务在 Mac 上 | `http://host.docker.internal:18789` |

| 模型 | 返回内容 |
| --- | --- |
| `claude-sonnet-4-6` | 按请求返回正常的同步或流式输出，可验证基础问答、翻译、并发等用例 |
| `claude-opus-5-6` | 与上一行相同，用于查看有渠道基线的参数对齐 |
| `claude-test-cut` | 流式请求发送一段正文后断流，同步请求返回不完整的 JSON，详情应保留已收到的内容 |
| `claude-test-json` | HTTP 200 返回字段不全的普通 JSON，流式和同步验证均应失败 |

模拟服务只返回示例数据，不会调用真实模型。它不实现全部模型能力，不能用其通过率评价真实服务商。自动化测试可用 `from tests.mock_provider import serve`，再通过 `with serve() as url:` 取得随机端口的地址，退出上下文后自动关闭服务。

模拟上游也可在「设置」中接入为解读模型（Anthropic Messages 格式，模型选 `claude-sonnet-4-6`），用于离线查看报告解读和对话。消息中包含「复测」「自定义请求」时会触发对应的授权流程，包含「慢速」时持续输出约 10 秒，便于测试停止。

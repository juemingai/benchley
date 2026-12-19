# 本地模拟上游

在仓库根目录运行 `python3 tests/mock_provider.py --port 18789`。服务仅监听回环地址，按 Ctrl+C 关闭。

启动本机 Benchley 后端时设置 `BENCHLEY_ALLOWED_HOSTS=127.0.0.1:18789`，然后在「新建任务」中选择 Claude。提供商名称可填「本地模拟」，请求地址填 `http://127.0.0.1:18789`，API Key 填测试值 `benchley-demo`。两种认证字段与三种上游格式均可使用。

| 模型 | 返回内容 |
| --- | --- |
| `claude-sonnet-4-6` | 模拟正常流式输出，可验证基础问答、翻译、并发等用例 |
| `claude-test-cut` | 发送一段正文后断流，详情应保留已收到的内容 |
| `claude-test-json` | HTTP 200 返回普通 JSON，流式验证应失败 |

模拟服务只返回示例数据，不会调用真实模型。它不实现全部模型能力，不能用其通过率评价真实服务商。自动化测试可用 `from tests.mock_provider import serve`，再通过 `with serve() as url:` 取得随机端口的地址，退出上下文后自动关闭服务。

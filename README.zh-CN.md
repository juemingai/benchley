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

Benchley（同卷）是一个开源的大语言模型（LLM）评测项目。我们计划用同一套用例测试第三方服务商的模型 API，将回答质量、响应速度、稳定性和成本汇总成一份对比报告。

> **项目进度** — Benchley 目前处于设计阶段，尚无可运行的版本。下方示例报告使用模拟数据。

## 评测报告示例

假设你要从 1,000 张收据中提取订单号和实付金额。对每张收据，你向两家服务商各发一次请求，超时设为 10 秒，不重试。只有在时限内返回、符合 JSON 结构要求且两个字段都正确，才算提取成功。

| 指标 | 服务商 A | 服务商 B |
| --- | ---: | ---: |
| 10 秒内响应数 | 990 | 998 |
| 结构检查通过数 | 970 | 989 |
| 正确提取数 | 900 | 960 |
| 首个 Token 延迟中位数 | 320 ms | 510 ms |
| 总费用（美元） | $9.00 | $9.12 |
| 每次成功的成本（美元） | $0.0100 | $0.0095 |

A 的首个 Token 延迟中位数比 B **低 190 毫秒**。选 B 要多花 0.12 美元，但能多拿到 60 份正确结果。用总费用除以正确提取数，**B 每次成功提取的成本低了 5%**。

<details>
<summary>展开查看一张收据的判分过程</summary>

这张收据上同时列出了订单号、税前小计和实付金额。

```text
Order #A-1042
Subtotal    $12.00
Tax          $0.50
Total       $12.50
```

期望输出为一个 JSON 对象，包含订单号和以美分为单位的实付金额。

```json
{"order_id": "A-1042", "total_cents": 1250}
```

如果模型把 `total_cents` 填成 `1200`，JSON 结构检查会通过，但这次提取仍然判错，因为模型取了税前小计。

</details>

## 计划中的评测流程

1. **选择评测对象。** 记录每个 API 对应的服务商和模型 ID。可以比较不同服务商提供的同一款模型，也可以比较不同模型在同一任务上的表现。
2. **运行同一套用例。** 统一提示词、评分规则和请求参数，分别记录超时、接口错误和回答错误。
3. **查看对比报告。** 先比较各项指标，再逐条查看请求和响应，找出哪些用例拉开了差距。

## 贡献评测用例

如果你遇到过同一个请求在不同服务商那里表现不一致的情况，欢迎[提交 Issue](https://github.com/juemingai/benchley/issues/new)，附上输入样例、期望输出和判分规则。提交前请移除 API 密钥和隐私数据。

## 开源协议

[MIT](./LICENSE) © 2026 JueMing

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

> **项目进度** — Benchley 目前处于设计阶段，尚无可运行的版本。

## 计划中的评测流程

1. **选择评测对象。** 记录每个 API 对应的服务商和模型 ID。可以比较不同服务商提供的同一款模型，也可以比较不同模型在同一任务上的表现。
2. **运行同一套用例。** 统一提示词、评分规则和请求参数，分别记录超时、接口错误和回答错误。
3. **查看对比报告。** 先比较各项指标，再逐条查看请求和响应，找出哪些用例拉开了差距。

## 贡献评测用例

如果你遇到过同一个请求在不同服务商那里表现不一致的情况，欢迎[提交 Issue](https://github.com/juemingai/benchley/issues/new)，附上输入样例、期望输出和判分规则。提交前请移除 API 密钥和隐私数据。

## 开源协议

[MIT](./LICENSE) © 2026 JueMing

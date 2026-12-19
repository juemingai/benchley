<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/benchley-dark.svg">
    <img src="./assets/benchley.svg" alt="Benchley" width="360">
  </picture>
</h1>

<p align="center">
  <strong>One test suite. Every provider. One report.</strong>
</p>

<p align="center">
  <strong>English</strong> · <a href="./README.zh-CN.md" lang="zh-CN">简体中文</a> · <a href="https://github.com/juemingai/benchley/issues">Issues</a> · <a href="./LICENSE">MIT</a>
</p>

**Two providers offer the same model. Which API should you use?**

Benchley is an open-source project for evaluating large language models (LLMs) across third-party APIs. The goal is to run the same tests against each provider and generate a report comparing answer quality, latency, reliability, and cost.

> **Project status** — Benchley is in the design stage. There is no runnable release yet.

## Planned workflow

1. **Choose the endpoints.** Record the provider and model ID for each API. Compare the same model across providers or different models on the same task.
2. **Run a shared test suite.** Reuse the prompts, scoring rules, and request settings. Record timeouts and API errors separately from incorrect answers.
3. **Review the report.** Compare results side by side, then inspect individual requests to see which cases account for the difference.

## Contribute a test case

[Open an issue](https://github.com/juemingai/benchley/issues/new) with a sample input, the expected output, and a rule for deciding whether the response passes. A case where two providers behave differently is especially useful. Remove API keys and private data before posting.

## License

[MIT](./LICENSE) © 2026 JueMing

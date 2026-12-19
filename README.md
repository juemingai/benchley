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

> **Project status** — Benchley is in the design stage. There is no runnable release yet. The sample report uses simulated data.

## Sample report

Suppose you need to extract an order ID and a total from each of 1,000 receipts. Each provider gets the same 1,000 requests, with a 10-second timeout and no retries. A response passes only if it arrives on time, matches the JSON schema, and gets both values right.

| Metric | Provider A | Provider B |
| --- | ---: | ---: |
| Replies within 10 s | 990 | 998 |
| Schema matches | 970 | 989 |
| Correct results | 900 | 960 |
| Median time to first token | 320 ms | 510 ms |
| Total cost | $9.00 | $9.12 |
| Cost per correct result | $0.0100 | $0.0095 |

A's median time to first token is **190 ms shorter**. B costs $0.12 more for the batch but gets 60 more receipts right. Divide the total bill by the number of correct results and **B costs 5% less per correct result**.

<details>
<summary>See how one receipt is scored</summary>

The receipt shows an order number, a subtotal, and a final total.

```text
Order #A-1042
Subtotal    $12.00
Tax          $0.50
Total       $12.50
```

The expected response is a JSON object with the order ID and the final total in cents.

```json
{"order_id": "A-1042", "total_cents": 1250}
```

Returning `1200` for `total_cents` passes the schema check but fails the extraction. The model used the subtotal.

</details>

## Planned workflow

1. **Choose the endpoints.** Record the provider and model ID for each API. Compare the same model across providers or different models on the same task.
2. **Run a shared test suite.** Reuse the prompts, scoring rules, and request settings. Record timeouts and API errors separately from incorrect answers.
3. **Review the report.** Compare results side by side, then inspect individual requests to see which cases account for the difference.

## Contribute a test case

[Open an issue](https://github.com/juemingai/benchley/issues/new) with a sample input, the expected output, and a rule for deciding whether the response passes. A case where two providers behave differently is especially useful. Remove API keys and private data before posting.

## License

[MIT](./LICENSE) © 2026 JueMing

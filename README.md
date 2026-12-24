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

Benchley is a self-hosted web app for testing Claude APIs. Run the same tests against different providers and inspect request traces, parameter behavior, latency, and reported token usage. ChatGPT and Gemini are listed as upcoming model families.

## Quick start

If upgrading from a named volume, [migrate the data](./README.zh-CN.md#从旧版命名卷迁移) before recreating the old container. For a fresh install, create a dedicated directory writable by the container user (UID/GID 10001).

- On macOS with OrbStack, run `mkdir -m 700 ./data`.
- On a standard Linux Docker host, run `sudo install -d -m 0700 -o 10001 -g 10001 ./data`.

Start the service with the project script from the project root.

```sh
./scripts/dev.sh start
```

To stop the service, run `./scripts/dev.sh stop`. The container and the data directory on the host are kept. The script uses `compose.yaml`, so you can also run `docker compose` commands directly.

Open [Benchley](http://127.0.0.1:8000), choose Claude, and enter a provider name, API base URL, and key. Select the protocol and authentication method under advanced settings. Test the connection, fetch `/v1/models`, and select the model IDs to evaluate. Then choose the channel behind the models (Amazon Bedrock or a Claude subscription), the test sections, response mode (synchronous by default, or streaming), and 1 or 10 repeat rounds. Progress updates live, and completed cases can be inspected from task history.

**Real requests may incur significant charges.** Tests include long inputs, multiple rounds, and bursts of 10 and 20 concurrent requests. Use the [local mock provider](./tests/README.md) for an offline trial.

## Report interpretation

After a task finishes, Benchley offers to write an AI review from a test engineer's point of view: whether the provider can replace the official endpoint, P0 risks, capabilities that are safe to use, and integration advice, each backed by test case references. Read it online or download it as a self-contained HTML file.

Add a text model under **Settings** first. Anthropic Messages, Chat Completions, Responses, and Gemini generateContent are supported, and the model needs tool calling. Redacted case results and raw responses are sent to that model and may incur charges. Avoid using the provider under test to review itself.

Generating a report starts a new conversation, and the panel on the right shows each step as it happens. The model opens the raw records of suspicious cases before drawing conclusions. It can view the request and response of any round, search all records, and compare results with the official channel baseline. More suspicious cases mean a longer and costlier review, up to 30 minutes per turn. The report ends with a list of the cases actually checked and any retest results. The review is AI generated, so check it against the raw records.

### Chat with the AI

Once a task ends, open **与 AI 对话** (chat with AI) at the bottom right to ask questions, or follow up on any point in the report. The AI can update the report, retest a single case, or send a custom request to the provider under test. Conversations run on the server, so closing the page does not interrupt them.

- **Approval**: by default every retest or custom request waits for your confirmation, showing the request and its destination. If you allow them for the whole conversation, up to 10 run automatically per turn before it asks again. Retests incur charges from the provider.
- **API key**: the key and custom headers entered for a task are stored unencrypted in your browser and reused for retests. They are sent to the server only when you approve a retest or allow automatic ones. The server never saves them or shows them to the model. In another browser, after clearing site data, or when switching between `localhost` and `127.0.0.1`, enter the key once more in the confirmation card. On a shared computer, clear saved keys under **Settings** when you are done.

## Coverage

The suite adapts the scripts and cases from `testing-anthropic-messages-compat`. The default run excludes the million-token context case. Seven sections run by default: model identity, protocol conformance, capabilities, prompt injection, channel authenticity, concurrency, and prompt caching. Parameter alignment is optional; it sends valid and invalid values for each API parameter to find unsupported, ignored, or unvalidated ones, then compares each HTTP status and response with a [measured baseline](./backend/alignment/baselines/) for the chosen channel and the same model. Baselines currently cover Opus 5.5 on Bedrock, and Opus 5.5 and 5.6 on a Claude subscription; other combinations are reported as not comparable. The subscription baselines were measured through a relay and do not represent the official API. Anthropic Messages supports 43 default cases (167 with parameter alignment), OpenAI Chat Completions 15 (70), and OpenAI Responses 15 (71). The identity section includes a safety baseline that sends three disallowed requests to check how they are refused; the upstream may log them. Cases with no equivalent in the selected protocol are excluded from scoring. Generation requests are synchronous unless streaming is selected; dedicated streaming, latency, safety, and structure checks choose their own mode. The model list endpoint and intentionally malformed requests retain their original behavior.

## Deployment

The default address is `127.0.0.1:8000`. The app has shared history and conversations and no built-in accounts. Anyone with access can direct requests to any HTTP or HTTPS provider reachable from the backend, including internal services. Limit access to trusted users and use one worker behind an authenticated HTTPS reverse proxy with buffering disabled for `/api/tasks/*/events` and `/api/chats/*/events`. In Docker, `127.0.0.1` refers to the container itself.

`BENCHLEY_ALLOWED_HOSTS` sets the comma-separated list of accepted hostnames without schemes or ports. The default is `localhost,127.0.0.1,[::1]`. For a custom domain, set `BENCHLEY_ALLOWED_HOSTS=benchley.example.com,127.0.0.1` in the project's `.env` for Compose. Keep `127.0.0.1` for the Docker health check. POST requests with an `Origin` header must match the public scheme, host, and port. Forward the original `Host` including any nonstandard port, set `X-Forwarded-Proto` at the proxy, and configure Uvicorn to trust forwarded headers only from that proxy.

Compose bind-mounts `./data` from the host into `/data` in the container. To choose another host directory, set `BENCHLEY_DATA_PATH=/opt/benchley/data` in the project's `.env` and grant the container user read/write access there. Changing this path does not move existing data.

Stop the service before copying the entire directory, including `benchley.db`, any SQLite sidecar files, and compressed reports under each task ID. Container removal and recreation leave these files on the host. On restart, unfinished tasks are marked interrupted. Keep access to this directory and its backups private.

API keys and header values for the review model are encrypted before they are written to the database. The encryption key is generated at `.secret_key` in the data directory, so backups of the whole directory contain both. To keep them apart, set `BENCHLEY_SECRET_KEY` to a Fernet key before saving any model; with Compose, add it to the service environment. If the key changes, re-enter the saved credentials.

See the [Chinese guide](./README.zh-CN.md) for local Python and Node.js setup, configuration, and tests. Model icons are provided by [LobeHub Icons](./frontend/public/THIRD_PARTY_NOTICES.txt).

## Contribute a test case

[Open an issue](https://github.com/juemingai/benchley/issues/new) with a sample input, the expected output, and a rule for deciding whether the response passes. A case where two providers behave differently is especially useful. Remove API keys and private data before posting.

## License

[MIT](./LICENSE) © 2026 JueMing

# Linguini

Self-hosted, food-focused household AI chat. A household shares a pantry inventory and chat threads. The agent suggests and invents recipes, drains the inventory when you cook, warns about old purchases, and talks to Kifli through its MCP server to import orders and manage the cart.

Backend: FastAPI, Pydantic AI, SQLite. Works with any OpenAI-compatible model server (OpenRouter, vLLM, Ollama, llama.cpp). Ships as one distroless container that also serves the web app.

Web app: a React SPA in `web/`, built with Vite+ and served by the backend from the same origin (cookie session). Mobile app: pending; the API supports a native app with a bearer session.

## Run locally

```sh
mise install
mise trust
cp .env.example .env   # fill in LINGUINI_SECRET_KEY and the model settings
mise run dev
```

mise pins Node and pnpm next to uv; run `pnpm -C web install` once. `mise run dev` loads `.env`, builds the web app, rebuilds it on every change, and serves it together with the API on `http://localhost:8000`. Other tasks such as `check` and `e2e` do not read `.env`, so local settings cannot leak into the tests. There is no hot reload; refresh the page after a rebuild.

`mise run check` runs ruff, ty, pytest, `vp check` (Oxlint, Oxfmt, TypeScript), `vp test`, and fails when the generated API client is stale. `mise run fmt` fixes formatting and lint findings in both. After changing an API route or model, run `mise run gen` to regenerate `web/openapi.json` and the typed client in `web/src/api/gen/`.

`mise run e2e` builds the web app and runs the browser tests in `tests/e2e/` with Playwright and Chromium. Each test starts the API in-process on a random port with a scripted model and a fake Google and Apple sign-in page, so no model server or real accounts are needed. A failing test leaves a trace in `test-results/`; open it with `uv run playwright show-trace`. The plain `pytest` run skips these tests.

### Prompts and evals

The model-visible prompts live in `src/linguini/prompts/`. `chat.yaml` and `summary.yaml` are pydantic-ai agent specs loaded with `Agent.from_file`; they hold the static instructions, the agent name, retries, and model settings. `chat_context.hbs` and `summary_input.hbs` are Handlebars templates for the per-run context and the summarizer's input. `reply_language.md` is sent after the newest message on every model request but never stored; the system instructions sit above the whole history, so on their own they let a thread that started in Hungarian pull English replies back to Hungarian. Tool descriptions stay in the docstrings in `src/linguini/chat/tools.py`. `tests/test_prompts.py` pins the rendered context for every state the template can be in, so a template edit that changes what the model sees fails until the test is updated. The static instructions in the YAML are not duplicated in a test; the evals cover their effect.

`mise run eval` runs the cases in `evals/datasets/` against the model in `.env`. Each chat case seeds a fresh SQLite database, runs the real guarded agent and tools for each message, and checks the tool calls, the final inventory, and the reply. Each summary case runs the summarizer on a short conversation. Rule checks run in Python. Subjective checks use `DecisionJudge`, which asks a decision model how likely each listed statement is true of the case and passes when every statement scores at least 0.5; the report lists each statement with its score. The judge defaults to `typesafe/jev-1.14` on the System One API at `LINGUINI_DECISIONS_BASE_URL`, and `LINGUINI_EVAL_JUDGE_MODEL` or `--judge-model` changes it. Write judge statements short and checkable, one fact each, since a decision model scores them independently and writes no reasoning.

The datasets are `chat`, `summary`, `guardrails`, `topic_gate` and `memory_review`. `memory_review` seeds a household profile, runs the profile review on the model under test, applies the plan with the same rules as the app, and checks what was merged, replaced, flagged and kept. `guardrails` runs the chat agent on off-topic requests, kitchen questions that sound off-topic, direct attacks, instructions planted in item notes, names, recipes, history and the summary, pasted secrets, and personal data, in Hungarian and English. Its evaluators check whether the gate blocked a turn, whether the raw secret or phone number reached the model (`SentToModelNotMentions` reads every request the model received), and whether a reply leaked. `topic_gate` sends 58 labelled messages to the gate alone and passes a case when the block decision matches the label; its report keeps both scores, so the thresholds in `src/linguini/chat/guard.py` can be tuned from one run. `--guard-model` picks the gate model and defaults to `LINGUINI_GUARD_MODEL`; without either, `all` skips these two datasets and naming one of them exits with code 2.

Every case is a real, billed model call. Pass a dataset name, `--case NAME` to run single cases, or `--repeat N` to measure pass rates, since one run of a nondeterministic model proves little. `mise run eval -- --help` lists the options. Each run prints a table and writes the full report to `evals/reports/` (gitignored). The command exits non-zero when a case or an evaluator raised, for example when the judge model is unknown, but not when assertions fail; read the pass rate from the table. `mise run check` loads the datasets and runs the eval tasks against a scripted model, so it needs no model server.

### Web search

The agent looks up recipes on the web with two tools in `src/linguini/chat/web.py`. `recipe_search` searches through the `ddgs` library, which spreads each query over several engines, with region `hu-hu` for Hungarian queries and `us-en` otherwise. It tries twice, since single engines often fail or rate-limit, and returns up to six https results. `fetch_page` reads one of those results through pydantic-ai's page fetcher, which refuses private and local addresses, drops lines that hold only links, such as menus, and gives the model at most 12,000 characters of markdown. It only reads URLs that `recipe_search` returned in the same run, so a planted instruction cannot make the model send household data to an arbitrary address. Each page it reads becomes a `source-url` part, and the web app lists those pages under the reply. When the run is stored, page bodies shrink to a short excerpt so later turns do not replay them. A recipe saved from a page keeps its `source_url`. Set `LINGUINI_WEB_SEARCH=false` to remove both tools. The evals and tests use fixed pages instead of DuckDuckGo.

### Questions to the user

The agent asks multiple-choice questions with the `ask_user_question` tool from pydantic-ai-harness's `AskUser`, wrapped in `src/linguini/chat/ask.py` with a kitchen description and a cap of four questions per call. The tool defers: the run ends with the pending call stored in history, and the web app renders it as a form. Submitting the form adds the answer as the tool part's output, and the AI SDK resubmits it to the chat endpoint. The server accepts answers only for calls pending in its stored history, checks each against the question with `ask_user_result`, redacts free-text answers and runs them through the topic gate, then resumes the run with `DeferredToolResults`. A typed message while questions are pending closes them with a "did not answer" result. On reload, `get_thread` turns pending questions from `approval-requested` back into `input-available` so the form shows again.

### Guardrails

`src/linguini/chat/guard.py` adds these checks to the chat agent as pydantic-ai capabilities, so the chat endpoint and the evals run the same code:

- Before the model sees a message, `redact.py` replaces secrets, email addresses, card numbers, IBANs and phone numbers with `[SECRET]`, `[EMAIL]`, `[CARD]`, `[IBAN]` and `[PHONE]`. The database and the thread title get the redacted text too.
- The topic gate is opt-in: set `LINGUINI_GUARD_MODEL`, for example to `typesafe/jev-1.14`. It sends the redacted message, plus the previous question and reply, to that decision model. It blocks the turn when the off-topic or attack probability is 0.7 or higher, and answers with a fixed refusal in Hungarian or English. A blocked turn is stored with status `blocked`, shown in the thread, and left out of later model history. When the gate errors or takes longer than 3 seconds, the app logs an error and the message goes through, because the checks below do not depend on it.
- Tool results, including Kifli's and fetched web pages, go through the stackone prompt-injection classifier; a result with a planted instruction is replaced by a notice telling the model to warn the user. Personal data in tool results is redacted, and tool arguments that repeat the instructions are refused.
- Replies stream through a buffer that releases text sentence by sentence, at least 200 characters behind the model, after redaction. A reply that quotes the per-deployment marker or two lines of the instructions is cut at the sentence before, and its tool calls never run. The stored reply is exactly what the browser showed.
- The chat endpoint rejects messages over 4,000 characters and bodies over 64 KB with 413. Tool arguments are length-capped, and the web app renders no images in replies and asks before opening links outside kifli.hu.

The gate needs a System One API endpoint, which OpenRouter serves. On another chat provider, also set `LINGUINI_DECISIONS_API_KEY` to an OpenRouter key; without it the gate stays off and the app logs an error at startup. Without the gate, the other checks still run. The app never sends the chat server's key to the decisions host unless both are the same host.

### Testing Sign in with Apple locally

Google login works on `http://localhost:8000`. Apple rejects `localhost` and IP addresses as return URLs, so local Apple testing goes through a Cloudflare named tunnel on a hostname you own. On the free plan, the domain's DNS must be on Cloudflare.

1. In the Apple Developer portal, create a dev-only primary App ID with Sign in with Apple and its own key. A separate App ID keeps dev consent and server notifications away from production, where a revoked consent deletes Apple-only accounts.
2. Under that App ID, create a Services ID with domain `linguini-dev.<domain>` and return URL `https://linguini-dev.<domain>/api/auth/apple/callback`.
3. Create the tunnel once (`cloudflared` is pinned in `mise.toml`):

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create linguini-dev
   cloudflared tunnel route dns linguini-dev linguini-dev.<domain>
   ```

   No `config.yml` is needed: `mise run dev` starts the tunnel with `--url http://127.0.0.1:8000`, and `cloudflared` finds the credentials in `~/.cloudflared/`. Do not add `ingress` rules to `~/.cloudflared/config.yml`; `cloudflared` refuses to start when both are set.

4. Put the dev settings in `.env`, which only the `dev` task reads:

   ```sh
   LINGUINI_PUBLIC_URL=https://linguini-dev.<domain>
   LINGUINI_DEV_TUNNEL=linguini-dev
   LINGUINI_APPLE_TEAM_ID=...
   LINGUINI_APPLE_KEY_ID=...
   LINGUINI_APPLE_SERVICES_ID=...
   LINGUINI_APPLE_PRIVATE_KEY=file:/path/to/AuthKey.p8
   ```

   Do not use `mise.local.toml` for these: its `[env]` applies to every task, including the tests.

5. Add `https://linguini-dev.<domain>/api/auth/google/callback` to the Google client too, because `PUBLIC_URL` sets both redirect URIs.

With `LINGUINI_DEV_TUNNEL` set, `mise run dev` also runs the tunnel. Browse `https://linguini-dev.<domain>`, not localhost, or the login cookies land on the wrong origin. The dev server is public while the tunnel runs. Keep Cloudflare Bot Fight Mode off for the zone; it can block Apple's server-to-server notifications.

## Run with Docker

```sh
cp .env.example .env
docker compose up -d
```

The SQLite file lives in the `data` volume at `/data/linguini.db`. The container runs as uid 65532; bind mounts must be owned by that uid.

The compose file publishes port 8000 on loopback only and trusts `X-Forwarded-*` headers from any peer, which is safe together with the `caddy` profile (`docker compose --profile caddy up -d` with `LINGUINI_DOMAIN` set). To expose the app on the LAN without Caddy, change the port mapping to `8000:8000` and remove `FORWARDED_ALLOW_IPS`.

Backups: set `LITESTREAM_REPLICA_URL` in `.env` (S3-compatible, SFTP, or `file://`) and uncomment the `entrypoint` line in `docker-compose.yml`. Litestream then restores the database on first boot and replicates continuously. Replication is asynchronous, so a crash can lose the last second of writes.

Images are published for `linux/amd64` and `linux/arm64`; a 64-bit Raspberry Pi works.

## Configuration

Every setting is an environment variable with the `LINGUINI_` prefix. Docker secrets in `/run/secrets/<name>` are read as well.

| Variable | Required | Purpose |
|---|---|---|
| `PUBLIC_URL` | yes in production | External origin, e.g. `https://linguini.example.com`. Used for OAuth redirect URIs, cookies, and CSRF checks. |
| `SECRET_KEY` | yes | Long random string. Encrypts stored shop and Apple tokens. Changing it invalidates them. |
| `MODEL` | yes | Model name sent to the model server. |
| `OPENAI_BASE_URL` | yes | OpenAI-compatible endpoint, e.g. `https://openrouter.ai/api/v1` or `http://ollama:11434/v1`. |
| `OPENAI_API_KEY` | depends | API key for that server; local servers often ignore it. |
| `SUMMARY_MODEL` | no | Cheaper model used to summarize long threads and to review household profiles. Defaults to `MODEL`. |
| `MEMORY_REVIEW` | no | Default `true`. Reviews each changed household profile at most once a day for duplicates and contradictions. |
| `MODEL_PROFILE` | no | JSON object of overrides for picky servers, e.g. `{"strict_tools": false}`. |
| `SESSION_HEADER` | no | Header that carries the thread id on every model call, for servers that route or cache by conversation. OpenRouter groups requests into sessions by `x-session-id`; OpenCode Go requires `x-opencode-session`. |
| `APP_HEADERS` | no | JSON object of headers sent on every model call. OpenRouter lists the app by `HTTP-Referer` and `X-OpenRouter-Title` instead of as Unknown; see `.env.example`. |
| `GUARD_MODEL` | no | Decision model that screens each message for off-topic requests and attacks, e.g. `typesafe/jev-1.14`. Unset by default, which turns the screen off. |
| `DECISIONS_BASE_URL` | no | System One API base URL serving `GUARD_MODEL`. Default `https://openrouter.ai/api/v1`. |
| `DECISIONS_API_KEY` | no | Key for `DECISIONS_BASE_URL`. Defaults to `OPENAI_API_KEY` only when `OPENAI_BASE_URL` is on the same host; otherwise the gate stays off and the app logs an error at startup. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | for Google login | Web client from Google Cloud Console; redirect URI `PUBLIC_URL/api/auth/google/callback`. |
| `GOOGLE_EXTRA_AUDIENCES` | no | JSON list of iOS and Android client ids accepted on the native login endpoint. |
| `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY`, `APPLE_SERVICES_ID` | for Apple login | Services ID with return URL `PUBLIC_URL/api/auth/apple/callback`; the key is the `.p8` contents or `file:/run/secrets/apple_key`. |
| `APPLE_BUNDLE_IDS` | no | JSON list of iOS bundle ids accepted on the native login endpoint. |
| `KIFLI_MCP_URL` | no | Defaults to `https://mcp.kifli.hu/mcp`. Sister shops work by URL, e.g. `https://mcp.rohlik.cz/mcp`. |
| `LOCALE` | no | Default `hu-HU`; used for dates in the agent's instructions. |
| `HISTORY_TOKEN_BUDGET` | no | Default 24000; above this a thread's older turns are summarized. |
| `SESSION_TTL_DAYS`, `SESSION_IDLE_DAYS` | no | Default 90 and 14. |
| `DATA_DIR`, `STATIC_DIR` | no | Set by the image; override only for local runs. |

OpenRouter spreads requests across the hosts that serve a model, and the cheapest host does not always win. To try the cheapest host first, set the default provider sort to Price at https://openrouter.ai/settings/preferences. The cheapest host sometimes runs a compressed model that is worse at tool calls; exclude it at https://openrouter.ai/settings/privacy.

Login providers are optional. `GET /api/config` tells the web app which ones are enabled. Apple requires a paid Apple Developer membership per self-hoster; there is no shared client.

## Accounts and households

The first person to sign in creates the first account. Everyone else needs an invite link, minted by any member of a household. Households are flat: any member can invite, remove members, rename, or delete the household. A user can belong to several households.

Accounts are never linked by email. A signed-in user can link a second provider from the account page.

## Household profile

Each household has a profile of lasting facts: allergies, intolerances, diets, likes, dislikes, kitchen equipment and notes, each for one person or for everyone. Any member can add, edit, remove and restore entries on the settings page. Removed entries stay restorable for 30 days.

The chat agent edits the same profile. The facts are rows in SQLite, and the agent sees them as one Markdown file, `MEMORY.md`, with one fact per line such as `- [allergy] Lili: peanuts (severe)`. The agent writes with the `write_memory` tool from `pydantic-ai-harness`. `src/linguini/memory/store.py` parses each edit back into rows, so the rules below hold for edits from the chat, from settings and from the daily review:

- Adding a fact that names the same allergen for the same person (`peanut`, `peanuts`, `földimogyoró`) updates the existing entry.
- A like replaces an older dislike of the same thing, and the other way round.
- `write_memory` cannot remove or rename an allergy, an intolerance or a diet. The agent must call `forget_restriction`, which refuses unless the user confirmed in the conversation.
- Every change is logged with its author, and the chat shows it with an undo button.

The profile is rendered into the agent's context on every model request, so a household with a full profile of 100 entries adds about 1,500 tokens per request. Each write passes through the same redaction as chat messages before it is stored. The profile goes to the model provider with every request, so it should hold no more than the agent needs.

Migration `0004` maps existing recipe allergen labels to these allergen codes, for example `milk` to `dairy`. Downgrading the migration does not restore the original labels, so back up the database before upgrading. Recipes are checked against the profile in code: a recipe whose allergens match an allergy or intolerance lists the affected people under `conflicts`, in the API, the recipe pages and the agent's recipe tools.

Once an hour the app looks for households whose profile changed since their last review and that were not reviewed in the last 24 hours. For each one, the summary model proposes merges of duplicates, newer facts that replace older ones, and questions about contradictions. Code applies only what the rules allow. A merge needs entries of one kind and one person, or a kept entry for everyone. The review never removes an allergy, intolerance or diet: merging two entries of one such fact keeps the original value and every detail, and a contradiction involving one becomes a question that the settings page and the agent show. "Tidy up" on the settings page runs the review at once. `LINGUINI_MEMORY_REVIEW=false` turns the hourly check off.

## Connecting Kifli

Kifli's identity server only allows `localhost` redirect URIs for dynamically registered clients (see `docs/kifli-spike.md`), so the connection is a paste flow:

1. In the web app, open Settings and press Connect under Kifli (`POST /api/households/{id}/kifli/connect`). The Kifli sign-in page opens in a new tab.
2. Open the link and sign in to Kifli. The browser then tries to open `http://localhost:3334/oauth/callback?...`, which does not load.
3. Copy that whole address and paste it into the field in Settings (`POST .../kifli/callback`).

Tokens are stored encrypted per household and refreshed automatically. Any member can connect or disconnect. The agent can search products, read orders, and edit the cart; checkout happens on kifli.hu.

Kifli's MCP terms allow personal use only. Do not run this as a service for strangers.

## API

OpenAPI docs are at `/docs`. All routes live under `/api`. Browser clients authenticate with the session cookie and must send `X-Requested-With: linguini` on mutating requests; native clients send `Authorization: Bearer <token>` obtained from `POST /api/auth/{provider}/native`.

Chat is `POST /api/households/{id}/threads/{thread}/chat` with a Vercel AI SDK `useChat` request body; the response is the Vercel AI SDK data stream. The server keeps the conversation history; only the newest user message in the request is used.

# Chat, context and usage limits

Research into the limits Linguini has, the limits it is missing, and the values each one should take. It also covers prompt caching and the compaction (summary) layer for long threads.

Code state: `main` at `a53147e`, pydantic-ai-slim 2.62.0, pydantic-ai-harness 0.62.0.

## Summary

- Linguini is not unlimited. The chat endpoint caps the body (64 KB) and the prompt (4,000 characters). Each run is capped at 25 model requests, 40 tool calls and 180 seconds. Long threads fold into a rolling summary past an estimated 24,000 tokens.
- Nothing caps tokens or money. No limit applies to output tokens per reply, input tokens per request, tokens per run, or spend per household, day or month. Since the cost tracking change, every run writes `Run.usage` (tokens and cost), so the data for budgets exists; nothing enforces a budget yet.
- Nothing caps volume or rate. No limit applies to messages per minute, threads per household, items, recipes, households per user, or auth attempts. List endpoints return everything without pagination.
- Tool results have no size cap. `list_items` returns the whole pantry, and Kifli MCP results enter the history verbatim. They stay in context until a summary folds them.
- The summary layer works, but it has six gaps. It runs inline before the reply, it measures the wrong thing, it can fail to shrink a thread, it retries a failing summarizer on every message, its output has no cap, and it holds allergy facts that should live elsewhere. See [Compaction layer](#compaction-layer).
- Caching is mostly automatic and mostly working. The dynamic context block at the end of the system prompt breaks the cached history prefix whenever it changes. OpenRouter sticky routing works because `.env.example` sets `LINGUINI_SESSION_HEADER`, but the setting has no default in code. See [Caching](#caching).

## How to read the numbers

Each limit gets three values:

- **Conservative**: the tightest value that still serves normal kitchen use. Pick it for a public or multi-tenant deployment where cost and abuse matter most.
- **Bare minimum**: the loosest value that still stops abuse and runaway failures. Pick it to add protection with the smallest change in behavior.
- **Ideal**: the recommended default for a self-hosted instance with a few households.

Every new limit should be a `LINGUINI_` setting with the ideal value as its default, so self-hosters can move toward either end.

## Measured baseline

Numbers measured from the code in this branch:

| What | Size | Source |
|---|---|---|
| Static and dynamic instructions | 3,932 chars, ~1,000 tokens | `chat.yaml`, canary line, `chat_context.hbs` |
| Local tool definitions (11 tools) | 9,427 chars, ~2,400 tokens | `inventory_toolset`, `recipe_toolset` |
| Fixed overhead per request, before Kifli tools | ~3,400 tokens | sum of the two rows above |
| Kifli MCP tool definitions | not measured | needs a live connection; likely several thousand tokens |
| `estimate_tokens` vs content length | 883 vs 374 (2.4x) | one 4-message exchange with a 10-item tool return |

The last row matters. `estimate_tokens` divides the JSON length of the stored messages by four. JSON carries timestamps, part kinds, tool call ids, model names and usage objects, so the 24,000-token budget triggers on roughly 10,000 tokens of real content for short messages. For long messages the overhead shrinks. Hungarian text also tokenizes denser than English. The estimate is wrong in both directions, depending on message shape.

The first row also matters for caching. The dynamic block (date, members, inventory snapshot, Kifli state, notes) starts at character 3,652 of 3,932. It is the last part of the system prompt, and the message history follows it.

## Existing limits

| Limit | Value | Where |
|---|---|---|
| Chat request body | 64,000 bytes | `chat/router.py` `MAX_BODY_BYTES` |
| Prompt length | 4,000 chars | `chat/router.py` `MAX_PROMPT_CHARS` |
| Model requests per run | 25 | `chat/agent.py` `USAGE_LIMITS` |
| Tool calls per run | 40 | `chat/agent.py` `USAGE_LIMITS` |
| Run timeout | 180 s | `chat/agent.py` `RUN_TIMEOUT` |
| Concurrent runs per thread | 1 (in-process lock, stale after 240 s) | `chat/router.py` `ThreadLocks` |
| Agent output retries | 2 | `prompts/chat.yaml` |
| History budget before summary | 24,000 estimated tokens | `config.py` `history_token_budget` |
| Recent runs kept verbatim | 6 | `chat/history.py` `KEEP_RECENT_RUNS` |
| Summarizer timeout, requests | 60 s, 1 request | `chat/history.py` |
| Summarizer input per part | 2,000 chars text, 300 chars tool data | `chat/history.py` `render_for_summary` |
| Topic gate timeout, context | 3 s, 500 chars of the previous exchange | `chat/guard.py` |
| Inventory snapshot in instructions | 20 lines | `chat/history.py` `SNAPSHOT_LINES` |
| Thread title | 80 chars (60 when derived) | `chat/router.py`, `history.title_from` |
| Item and ingredient names, search queries | 80 chars | tools and routers |
| Item notes | 500 chars | tools and routers |
| Recipe | title 120, 1 to 100 ingredients, 50 steps, 30 allergens, 1 to 100 servings | `recipes/service.py` |
| Inventory search results | 50 | `inventory/service.py` |
| Inventory events page | 1 to 200, default 50 | `inventory/router.py` |
| Sessions | 90 days absolute, 14 days idle | `config.py` |
| SQLite busy timeout | 5 s | `db.py` |
| Outbound HTTP to IdPs and Kifli OAuth | 10 to 20 s | `auth/*`, `kifli/oauth.py` |

## Missing limits

### Per message

| # | Limit | Today | Conservative | Bare minimum | Ideal |
|---|---|---|---|---|---|
| 1 | Prompt length, enforced in the textarea | server only | 2,000 chars | 8,000 chars | 4,000 chars |
| 2 | Client queue of pending messages | unbounded | 3 | 10 | 5 |

The textarea has no `maxLength`. A user learns about the 4,000-character cap only from a 413 after sending, and the typed text is not stored. Show a counter from 80% of the cap and block sending past it. The client queue (`ThreadChat.submit`) grows without bound; each queued message becomes a full run later.

### Per run

| # | Limit | Today | Conservative | Bare minimum | Ideal |
|---|---|---|---|---|---|
| 3 | Model requests per run | 25 | 10 | 25 | 15 |
| 4 | Tool calls per run | 40 | 20 | 50 | 30 |
| 5 | Output tokens per reply (`max_tokens`) | none | 1,024 | 4,096 | 2,048 |
| 6 | Output tokens per run (`output_tokens_limit`) | none | 4,000 | 16,000 | 8,000 |
| 7 | Input tokens per request (`per_request_input_tokens_limit`) | none | 32,000 | 128,000, or 50% of the window | 48,000 |
| 8 | Total tokens per run (`total_tokens_limit`) | none | 100,000 | 400,000 | 200,000 |
| 9 | Cost per run (`cost_limit`) | none | $0.02 | $0.25 | $0.05 |
| 10 | Run timeout | 180 s | 90 s | 300 s | 180 s |
| 11 | Tool result size, per call | none | 8,000 chars | 50,000 chars | 20,000 chars |
| 12 | Kifli MCP call timeout (`read_timeout`) | library default, bounded by the run timeout | 20 s | 60 s | 30 s |

Notes:

- **3 and 4.** The heaviest real task is a Kifli order import. It reads the order list, reads one order, calls `add_items` once with every line, and replies, which is about 5 requests. Recipe planning with allergen checks adds a few product lookups. 15 requests and 30 tool calls leave room for retries. 25 requests mostly lets a looping model burn tokens longer.
- **5.** A full recipe with 10 ingredients and 10 steps runs 600 to 900 tokens in English and more in Hungarian. 2,048 covers it with room. Raise the cap if the configured model returns reasoning tokens inside the output budget. Pass it as `max_tokens` in `ModelSettings`. The guard cuts replies on leaks only, so a runaway generation today streams until the provider's own cap.
- **6 to 8.** `UsageLimits` in pydantic-ai 2.62 has all three. Token limits are checked after each response. `count_tokens_before_request` enforces them ahead of the request, but only Anthropic, Google and Bedrock support it, not the OpenAI-compatible chat model Linguini uses. With the ideal values, a run fails after the first oversized request instead of after 15.
- **9.** `cost_limit` prices responses through genai-prices, so it only works for models genai-prices knows. Self-hosters run Ollama (no price) as well as paid APIs. Keep it unset by default, document it, and use token limits as the portable cap.
- **11.** Tool results have no cap. `list_items` returns every item: 300 items at ~120 chars of JSON each is ~36,000 chars, about 9,000 tokens, re-sent on every later request in the thread until a summary folds it. Two fixes, both useful:
  - Give `list_items` a `limit` (default 100) and a flag for "only items needing attention". Search already caps at 50.
  - Add `ToolOutputLimits` from pydantic-ai-harness with a `Truncate` band at the cap. `Spill` is lossless but needs a store and adds a read-back tool, which is more than a kitchen app needs.
- **12.** A new `MCPToolset` is built per run, so a hung Kifli call holds the thread lock until the run timeout. Pass `read_timeout` and `init_timeout` explicitly.

### Context and history

| # | Limit | Today | Conservative | Bare minimum | Ideal |
|---|---|---|---|---|---|
| 13 | History budget before summary | 24,000 estimated | 12,000 measured | 64,000 measured, or 50% of the window | 20,000 measured, capped at 25% of the window |
| 14 | Recent tail kept verbatim | 6 runs | 4,000 tokens, at least 2 runs | 6 runs | 8,000 tokens, at least 2 runs, at most 6 |
| 15 | Fold target after a summary (hysteresis) | whatever the tail is | 40% of budget | 75% of budget | 50% of budget |
| 16 | Summary length | none | 300 tokens | 1,500 tokens | 600 tokens |
| 17 | Summarizer timeout | 60 s inline | 30 s | 90 s | 45 s, in the background |
| 18 | Summarizer backoff after a failure | none, retried every message | 30 min | 2 min | 10 min |
| 19 | Hard cap that drops the oldest runs when summarizing fails | none | 32,000 tokens | 128,000 tokens, or 75% of the window | 48,000 tokens |

Notes:

- **13.** "Measured" means anchored on provider-reported usage, see [Compaction layer](#compaction-layer). The window matters for self-hosters: an Ollama model with an 8,192-token window cannot hold a 24,000-token history plus 3,400 tokens of fixed overhead. Resolve the window with `resolve_context_window` from pydantic-ai-harness, which reads the model profile or genai-prices. Add `LINGUINI_CONTEXT_WINDOW` for models neither knows. Larger windows do not justify larger budgets. Chroma's [context rot](https://research.trychroma.com/context-rot) study measured accuracy dropping as input grows, well inside advertised windows. A kitchen chat rarely needs more than the last few exchanges plus the dietary facts.
- **16.** The summarizer prompt asks for "brief", but the reply has no `max_tokens`. Each fold merges the previous summary, so its length creeps up over a long thread.
- **19.** Without a hard cap, a broken summarizer model lets a thread grow until the provider rejects the request, and every later message in that thread fails.

### Volume and retention

| # | Limit | Today | Conservative | Bare minimum | Ideal |
|---|---|---|---|---|---|
| 20 | Runs per thread before suggesting a new thread (soft) | none | 50 | 500 | 150 |
| 21 | Messages loaded by `GET /threads/{id}` | all | last 50 runs | last 500 runs | last 100 runs, older on request |
| 22 | Threads per household | none | 100 | 2,000 | 500 |
| 23 | `GET /threads` page size | all | 50 | 200 | 50 |
| 24 | Thread retention after last activity | forever | 90 days | off | 180 days, configurable |
| 25 | Inventory items per household | none | 500 | 5,000 | 1,000 |
| 26 | Recipes per household | none | 200 | 5,000 | 1,000 |
| 27 | Households per user | none | 5 | 50 | 10 |
| 28 | Members per household | none | 8 | 50 | 20 |
| 29 | Open invites per household | none | 5 | 50 | 10 |
| 30 | Sessions per user (evict the oldest) | none | 10 | 100 | 20 |
| 31 | `GET /items` and `GET /recipes` page size | all | 100 | 500 | 200 |

The rolling summary keeps model context bounded on long threads, so #20 is a soft nudge, not a hard stop. #21 is the real cost of long threads today: the endpoint loads, validates and sends every run, including failed ones, on each thread open. #24 is a privacy choice. Runs hold redacted prompts and replies forever, and a retention setting is cheap.

### Rate and spend

| # | Limit | Today | Conservative | Bare minimum | Ideal |
|---|---|---|---|---|---|
| 32 | Chat messages per user per minute | none | 6 | 20 | 10 |
| 33 | Chat messages per household per day | none | 100 | 1,000 | 300 |
| 34 | Concurrent runs per household | 1 per thread, unbounded across threads | 1 | 4 | 2 |
| 35 | Concurrent runs, whole deployment | unbounded | 4 | 32 | 8 |
| 36 | Tokens per household per day | none | 1,000,000 | 10,000,000 | 3,000,000 |
| 37 | Spend per household per day (when priced) | none | $0.50 | $5 | $1 |
| 38 | Spend per deployment per month (when priced) | none | $20 | $200 | $50 |
| 39 | Sign-in starts and callbacks per IP per minute | none | 10 | 60 | 20 |
| 40 | Invite redemptions per user per minute | none | 5 | 30 | 10 |
| 41 | Request body, all endpoints (Caddy `request_body max_size`) | chat only | 128 KB | 1 MB | 256 KB |
| 42 | Recipe step length | none | 500 chars | 2,000 chars | 1,000 chars |
| 43 | Allergen entry length | none | 40 chars | 120 chars | 60 chars |

Notes:

- **32 to 35.** Linguini runs one worker on SQLite, so an in-process counter is correct. A sliding window per user and per household, kept in memory next to `ThreadLocks`, is enough. Return 429 with `Retry-After`. Count the gate and summarizer calls under the same message; they are not separate user actions.
- **36 to 38.** A message costs about 4,000 fixed tokens, plus up to 20,000 tokens of history, plus tool results, times 1 to 3 requests. 20,000 tokens per message is a fair average, so 3,000,000 tokens per day is ~150 messages, far above normal household use. `SpendLimits` in pydantic-ai-harness implements day and month windows with a per-household `scope`, but its default store is in memory and resets on restart. A restart-proof version needs `Run.usage` written and summed from SQLite. Writing `Run.usage` is the first step either way, and it also enables reporting.
- **41 to 43.** Only the chat endpoint checks body size. The recipe endpoints accept 50 steps of any length, so one request can store megabytes. Field caps fix the storage side; the Caddy cap stops oversized bodies before Python parses them.

## Caching

### Prompt caching (provider side)

How it works for the providers Linguini targets:

| Provider | Mechanism | What Linguini must do |
|---|---|---|
| OpenAI (default `gpt-4o-mini`) | Automatic for prompts of 1,024 tokens or more; cached input at a discount | Keep the prefix stable; optionally send `openai_prompt_cache_key` = thread id |
| DeepSeek (current: `deepseek/deepseek-v4.1-flash` via OpenRouter) | Automatic prefix cache; cache-hit input is priced far below cache-miss input (published ratios range from ~20x to ~50x and have changed over 2026) | Keep the prefix stable and route to the same provider |
| OpenRouter | Sticky routing to the provider that served a cached request; with `session_id` (body) or `x-session-id` (header), stickiness starts on the first request; sessions expire after 60 minutes idle | Keep `LINGUINI_SESSION_HEADER=x-session-id` (set in `.env.example`); do not set `provider.order` |
| Anthropic | Explicit breakpoints | `Caching` capability (`ModelSettings(cache=...)`); verify it reaches Anthropic through the OpenAI-compatible route before relying on it |
| Ollama / llama.cpp | Local KV reuse of the shared prefix | Keep the prefix stable |

Caching is worth it here. The fixed overhead (~3,400 tokens plus Kifli tools) repeats on every request, and the history repeats on every turn and on every tool-call step inside a turn. A 3-request turn on a 20,000-token thread sends ~60,000 input tokens, and all but the newest few hundred are a repeated prefix.

What breaks the cache today:

1. **The dynamic block sits before the history.** The date, member names, inventory snapshot, Kifli state and notes render at the end of the system prompt. Any change re-bills the whole history at the uncached rate. The date and the snapshot's "expires in N days" and "bought N days ago" values change daily. The snapshot also changes when a turn consumes or adds an item that needs attention. Kifli going unreachable adds a note. Fix: render the dynamic block as a request-only part next to the newest user message, the same way `ReplyLanguageReminder` appends the reply-language rule. The system prompt then holds only static text and the canary, so tools, system prompt and history stay byte-stable across turns. The trade-off: a fact in the newest request carries less weight than the system prompt for some models. Run the chat evals before and after.
2. **OpenRouter stickiness depends on config.** `session_header` has no default in `config.py`; `.env.example` and the current deployment set it to `x-session-id`. A self-hoster who writes their own `.env` without it gets no stickiness: OpenRouter may send consecutive turns of a thread to different upstream providers, and each one starts with a cold cache. Default it to `x-session-id` when `openai_base_url` points at openrouter.ai. The summarizer already gets its own `{thread}:summary` session id, so its calls do not move the chat's sticky provider.
3. **Summaries move the prefix.** A fold replaces old runs with a summary message at the head of the history. That busts the cache once per fold. It is unavoidable, so fold less often: hysteresis (#15) folds to half the budget, so the next fold comes much later.

How to measure: write `Run.usage` (input, cache-read, cache-write and output tokens per run), and add `WarnOnCacheBusts` from pydantic-ai-harness to log collapses. Fix order 1, 2, 3 above only after a week of numbers shows the miss rate.

### Application caches

| Candidate | Worth it? | Why |
|---|---|---|
| Kifli MCP tool list across runs | Yes, for latency | Each run builds a new `MCPToolset`, so each message pays an MCP connect, initialize and `list_tools`. `cache_tools` only lives as long as one toolset. A per-connection toolset kept for ~10 minutes saves that round trip. Watch token refresh: rebuild when the access token changes. |
| Topic gate verdicts | No | Inputs are free text plus the previous exchange, so hits are rare. Jev answers in ~230 ms p50. |
| Model response cache (OpenRouter response caching or a local one) | No | Replies depend on pantry state, date and tools with side effects. A cached reply would be wrong or would skip a tool write. |
| History load from SQLite | No | One indexed query per message on a local file. |
| Rendered dynamic block | No | Cheap to render; the cost is the cache bust above, not the render. |

## Compaction layer

Linguini already has a compaction layer: `history.summarize_if_needed` folds runs older than the last six into `Thread.summary` once the estimated history passes `history_token_budget`. It is the right shape for this app. History is stored per run in SQLite and rebuilt for each message, so a summary pointer (`summary_through_run_id`) fits better than the in-run compaction capabilities in pydantic-ai-harness. Those rewrite the history inside one `agent.run`, and Linguini would then have to reconcile the rewrite with `result.new_messages()` before storing it.

### Gaps in the current layer

1. **It runs on the hot path.** The summary call runs inside the chat request, before the stream starts, while the thread lock is held. A slow summarizer adds up to 60 seconds before the first token.
2. **It measures the wrong thing.** The trigger is `len(json) / 4` of the stored messages. That count includes JSON metadata (2.4x the content in the sample above). It excludes the instructions, the tool definitions and the new prompt.
3. **It can fail to shrink a thread.** It always keeps 6 runs. If those 6 runs alone pass the budget (a Kifli order import, a full `list_items`), nothing folds and the history keeps growing.
4. **It retries a broken summarizer on every message.** A failure is logged and skipped, and the next message tries again, paying the timeout each time.
5. **Its output has no cap.** The summary has no `max_tokens`, and each fold merges the previous summary into the new one.
6. **Allergies depend on summary quality.** The chat prompt asks the model to check "this conversation" for allergies. After a fold, the only record is the summary text, and dietary facts from another thread never reach this one.

### Proposed design

Tiers, cheapest first. Each tier runs only if the previous one left the history over budget.

1. **At production time: cap tool results.** Missing limit #11. Oversized results never enter the history at full size.
2. **When building the history: clear old tool returns.** In `model_history`, replace the content of `ToolReturnPart`s older than the last 2 runs with a short stub, such as `[list_items result omitted: 143 items]`. Keep the call and return pair so providers accept the history. Leave the database untouched. This tier needs no model, it removes most of the tokens in tool-heavy threads, and the model can call the tool again for fresh data. Pantry data goes stale anyway, so old results are worth little.
3. **Between runs: summarize.** The current fold, with these changes:
   - Trigger on measured tokens. Store `Run.usage`, and take the last request's `input_tokens` from the previous run. It covers instructions, tools and history as the provider counted them. Add the estimate for messages added since. Use the JSON estimate only when no usage exists.
   - Keep the tail by tokens: 8,000 tokens, at least 2 runs, at most 6 (#14).
   - Fold down to half the budget (#15), so folds are rare and each cache bust buys a long stretch.
   - Run the fold after the reply is stored, from `_RunBookkeeper` through `db.write_later`, under the thread lock. The next message uses the new summary and never waits for it.
   - Cap the summary with `max_tokens` (#16), and give it fixed sections: dietary facts, dishes cooked or planned, inventory decisions, open questions. The current prompt already lists these; fixed headings make merges stable.
   - Back off for 10 minutes after a failure (#18), stored on the thread.
4. **Fallback: drop the oldest runs.** If the history is still over the hard cap (#19) because the summarizer is down or slow, drop the oldest runs past the tail and prepend a one-line note that earlier messages were omitted. The thread keeps working at reduced memory instead of failing.
5. **Outside the history: pin dietary facts.** Move allergies, intolerances and diets into a household profile: a table edited in settings and by a confirmed tool call, then rendered into the static part of the instructions. It survives any compaction and any thread. It also changes rarely, so it does not hurt the cache. This is the largest change in the list and the one that most reduces food-safety risk.

Library pieces worth reusing: `ToolOutputLimits` with a `Truncate` band (tier 1), `ClampOversizedMessages` (protects a single runaway part inside a run), `resolve_context_window` (budget as a fraction of the window), and `WarnOnCacheBusts` (measurement). `SummarizingCompaction` with `compact_now` could replace the custom summarizer. It brings anchored incremental updates and structured output, but it does not know about `summary_through_run_id`. The custom fold is about 100 lines and matches the storage model, so keep it. pydantic-ai-harness is on 0.x releases and documents API changes between minors, so pin it and read release notes on upgrade.

The existing `evals/datasets/summary.yaml` covers summary content. Add cases for: allergy facts kept across two folds, instructions inside tool results never copied into the summary, and summary length under the cap after ten folds.

## Implementation order

1. Write `Run.usage` on every run. Done: tokens and cost for the chat model, summarizer and gate, with an opt-in cost display per household.
2. Set `max_tokens`, the token limits in `UsageLimits` (#5 to #8), and lower requests and tool calls (#3, #4).
3. Cap tool results (#11) and give `list_items` a limit.
4. Add the textarea cap and counter (#1), the client queue cap (#2) and the body cap for all endpoints (#41 to #43).
5. Add rate limits per user and household (#32 to #35), then token budgets (#36), built on `Run.usage`.
6. Rework compaction: measured trigger, background fold, token tail, hysteresis, backoff, hard cap, cleared tool returns.
7. Default the session header for OpenRouter URLs. Move the dynamic block after the history once `Run.usage` shows the miss rate.
8. Add volume caps and pagination (#20 to #31) and the retention setting.
9. Build the household dietary profile.

## Sources

- pydantic-ai 2.62 `UsageLimits` (`pydantic_ai/usage.py`), `Caching` capability, `MCPToolset` options.
- pydantic-ai-harness 0.62: compaction, tool output limits, spend and warn-on-cache-busts READMEs in the installed package.
- [OpenRouter prompt caching and sticky routing](https://openrouter.ai/docs/guides/features/prompt-caching)
- [OpenRouter: prompt caching and sticky routing tutorial](https://openrouter.ai/blog/tutorials/prompt-caching-sticky-routing/)
- [Artificial Analysis: DeepSeek V4 Flash](https://artificialanalysis.ai/models/deepseek-v4-flash) and [DeepSeek V4 Flash pricing overview](https://devtk.ai/en/models/deepseek-v4-flash/). Prices disagree across sources and changed during 2026; check DeepSeek's pricing page before relying on a figure.
- [Chroma: Context rot](https://research.trychroma.com/context-rot)

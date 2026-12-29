# Limits

## Input rules

Pydantic models on the routes refuse a body that breaks these with 422. Checks in the services answer 400, or 403 when the input is well formed but not the caller's.

| Input | Rule | Where |
|---|---|---|
| Project name | `^[a-z0-9][a-z0-9-]{0,63}$`, **and** the caller is a member (or a site admin) | `auth/project_access.check_project` |
| Workload id | `^[a-z0-9][a-z0-9-]{0,63}$` | `models/workload.py` |
| Workload input name | `^[A-Za-z_][A-Za-z0-9_]{0,63}$` | `models/workload.py` |
| Workload input value | At most 500 characters, no control characters, then by kind: a choice must be one of its choices, which may be listed live from a public GitHub folder (`services/github_choices.py`: no token, 5-second timeout, kept 10 minutes); a repository must be on the project's list, or else be `apache/<project>` or `apache/<project>-…`; other text must match the admin's pattern, or else be letters, digits and `. _ / + @ : = -` without `..`, `//` or a trailing `/` | `services/workload_service.check_value` |
| Pipeline name (`pipeline.yaml`) | `^[a-z0-9][a-z0-9_-]{0,62}$` | `services/pipeline_io.py` |
| Agent name in a pipeline | `^[A-Za-z0-9][A-Za-z0-9 _.-]{0,120}$` (no `@`) | ″ |
| Import label | Empty (the stable copy), or `^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$` | ″ |
| Env var key | `^[A-Za-z_][A-Za-z0-9_]*$` | ″ |
| GitHub import | `repo` is `owner/name`; repo and ref at most 256 characters, path 1024, token 4096 | `routes_pipelines.py` |
| Pipeline file paths | Resolved against the manifest's folder; refused if they leave it (`..`) or are absolute | `services/pipeline_io.py` |
| Memory entry | Body up to 32,000 characters, summary 300, title 200, up to 50 sources of 500 each, origin 500 | `routes_memory.py` |
| Triage guidance | Up to 32,000 characters | `services/memory/triage.py` |
| Login `return_to` | A path on this site: one leading `/`, no backslash or control characters, at most 2048 characters | `routes_auth.py` |
| Client log event | Event type of up to 64 characters `[A-Za-z0-9_.:-]` (stored as `client:<type>`), a known level, message up to 2000 characters, metadata up to 8 KB | `routes.py` |
| MCP server | URL up to 2048 characters, token up to 4096; a token only over https or to localhost | `services/mcp_client_service.py` |

There is no list of allowed file types for pipeline uploads: any UTF-8 text file is read and anything else is skipped. Only the files the manifest names are used.

### Rules that depend on who is asking

A well-formed value isn't enough when it names something:

- A project in a request must be one the caller belongs to.
- A repository input must be one of that project's.
- A run is seen and stopped by its owner, its project's PMC or a site admin; committers see only their own.
- A data-store document is returned only when its stored owner and namespace match the request, not just its id.

## Size and count limits

| Limit | Value | Configurable |
|---|---|---|
| Request body (Apache) | 64 MB | `LimitRequestBody` in the vhost |
| Pipeline upload | 500 files; a file over 2 MB is skipped without being read | No |
| Trace events per run | 2,000, each message up to 4,096 bytes | No |
| Data-store operations logged per run | 2,000 kept: the first 300 and the latest, with a count of the rest. Every operation still happens | No |
| Stored run | A run CouchDB refuses as too large (`max_document_size`, 8 MB by default) is cut to 4 MB and saved again: the trace keeps its start and end, and result values over 64 KB become a note of their size | `RUN_DOC_FIT_BYTES` |
| Agent runs going at once, site-wide (all workers) | Unlimited; past the limit a run queues | `RUN_MAX_CONCURRENT` (0 = unlimited) |
| Agent runs going at once, per person | Unlimited; past the limit a run queues | `RUN_MAX_PER_USER` (0 = unlimited) |
| Memory recall | 5 entries, 6,000 characters | `MEMORY_RECALL_MAX_ENTRIES`, `MEMORY_RECALL_MAX_CHARS` |
| Memory search hits | 1,000 | No |
| Discuss this run | The conversation up to 400,000 characters; the run's result cut to fit the model's input budget beside it, and the person told | No |
| Session lifetime | 24 hours | `session_ttl_hours` in `auth.yaml` |
| Session idle timeout | 8 hours, to within the membership refresh interval | `session_idle_hours` in `auth.yaml` (0 = off) |
| Membership refresh | Every 15 minutes | `workspace_refresh_minutes` in `auth.yaml` |
| Spend | A per-user monthly allowance, checked before each LLM call; the LLM service records each call's cost | Per user, by an admin: the admin panel, or a site admin's own `/users/me` allowance and usage routes. Users can't change their own allowance, spend remaining or usage |

## Timeouts and retries

| What | Value | Configurable |
|---|---|---|
| Apache request read | headers 20–40 s, body 60 s, with minimum rates (`RequestReadTimeout`) | Vhost |
| Apache and nginx proxy | 3,600 s, for long agent runs and SSE | Vhost, `nginx.conf` |
| gunicorn worker | 1,800 s without a heartbeat | `GUNICORN_TIMEOUT` |
| LLM call | 600 s; connect 10 s; stream idle 300 s. An llmao call is held to 1,750 s, under the 1,800 s llmao gives a request | `LLM_TIMEOUT_SECONDS`, `LLM_CONNECT_TIMEOUT_SECONDS`, `LLM_STREAM_IDLE_TIMEOUT_SECONDS`, `LLMAO_MAX_TIMEOUT_SECONDS` |
| LLM retries | Each kind has its own budget: timeouts 2, rate limits 5, overloaded 5, auth re-mint 1, unrouted model 4, connection 1. Backoff for overload and 5xx is capped at 60 s. Governor's are the only retries: litellm's client is set to none (`max_retries=0`) | `LLM_*_RETRIES`, `LLM_RATE_LIMIT_BACKOFF_CAP` |
| LLM 429 | One 429 makes every call to that model wait: `Retry-After`, and never less than 15, 30, 60 … 300 s. llmao's key limit (`rate_limit_type` on the 429: requests or tokens a minute, or requests at once, all models together) makes every llmao model on the key wait until `retry-after`/`reset_at`; `x-llmao-limit: model` is one full model. A call gives up after waiting 600 s in all. A 429 to a user's own key holds back only that key. The run log prints each 429's limit headers | `LLM_RATE_LIMIT_FIRST_WAIT_SECONDS`, `LLM_RATE_LIMIT_MAX_WAIT_SECONDS`, `LLM_RATE_LIMIT_WINDOW_SECONDS` |
| LLM calls in flight | At most 4 to one llmao model at once across the workers, or the `concurrency` llmao's catalog publishes for it (read every 5 minutes); the rest queue in Governor. Optionally a cap on the key across all llmao models | `LLM_MAX_IN_FLIGHT` (`llmao/*=4,llmao/gemma4-26b=5,llmao=8`: model, default, key; 0 is no cap) |
| LLM key's minute | Off unless set. A call counts its prompt plus `max_tokens` (and one request) against the key's last minute, and waits rather than go over. Take the numbers from llmao's operator: an RAI admin can change a tier at runtime | `LLM_TOKENS_PER_MINUTE`, `LLM_REQUESTS_PER_MINUTE` (`llmao=300000`) |
| LLM gate state | Small files every API worker must share: one directory on the host, writable by all of them. In the API container its `/tmp` is shared by the workers; under systemd with `PrivateTmp` it would not be | `LLM_GATE_DIR` (`/tmp/governor-llm-gate`) |
| LLM breakers | 3 connection failures in a row to a provider ("cannot reach …"), or 3 timeouts in a row from a model ("… is not answering"), and its calls fail at once for 120 s. An answer closes it | `LLM_CIRCUIT_FAILURES`, `LLM_CIRCUIT_COOLDOWN_SECONDS` |
| LLM report | A run's log warns when it gets 20 429s from a provider in 5 minutes, and ends with a line counting its 429s, `Retry-After` values, timeouts, connection failures and queueing per provider | `LLM_429_WARN_COUNT` |
| llmao model list | Asked every 300 s; while asks fail, every 600 s and then 900 s, with one warning, but every 300 s while Governor has no llmao models at all; not asked while llmao's breaker is open | `LLMAO_MODELS_REFRESH_SECONDS`, `LLMAO_MODELS_REFRESH_MAX_SECONDS` |
| LLM connections | litellm sends over aiohttp: at most 1,000 connections per worker process, 500 to one host. A call that finds the pool full waits for a connection inside its own timeout, then fails as a timeout and takes the timeout retries. Pipelines' own concurrency settings keep real use far below the limit | `AIOHTTP_CONNECTOR_LIMIT`, `AIOHTTP_CONNECTOR_LIMIT_PER_HOST` |
| `/specs/fetch` | 5 s | No |
| CouchDB | 300 s, connecting and each wait for data (python-couchdb has one socket timeout for both). Long because CouchDB answers a view or indexed query only once its index is built, which takes minutes on this data after a design doc changes | `COUCHDB_TIMEOUT_SECONDS` |
| Object store (S3/SeaweedFS) | connect 10 s, read 60 s. The read timeout is the wait for the next bytes, not the whole transfer; the objects are memory entries of tens of KB. botocore retries a timed-out call up to 4 times | `STORAGE_CONNECT_TIMEOUT_SECONDS`, `STORAGE_READ_TIMEOUT_SECONDS` |

## The operations that cost the most

| Operation | What protects availability |
|---|---|
| Agent runs (LLM calls, data store, memory) | Only authors run agent code. Starting runs is rate limited. Spend allowance. LLM timeouts and retry budgets; per-model 429 backoff, calls-in-flight caps and breakers (`services/llm_gate.py`), which keep Governor inside a provider's limits: llmao blocks a host that ignores 2,500 429s. `RUN_MAX_CONCURRENT` and `RUN_MAX_PER_USER` queue runs (below). A streamed run gets its own thread: at most `AGENT_MAX_THREADS` (20) per worker, and past that a run fails at once |
| Long requests holding a worker | 4 gunicorn workers (`WEB_CONCURRENCY`) of async uvicorn. Blocking database calls run on worker threads |
| Pipeline import | Author only; the file count and size limits above; a rate limit |
| Uploads | Apache's 64 MB body limit |
| Memory recall and search | The entry, character and hit caps above; rate limits |
| Data-store records edited by hand (the Data pages) | A record's value and metadata together are at most 1 MiB (`DATA_STORE_MAX_EDIT_BYTES`), a namespace or key 512 characters; writes are rate limited. Runs write through their own proxy and aren't held to this. There is no per-person quota |
| Data-store namespace list (totals over every record) | Kept in one CouchDB document per owner (`data_store_totals`) that all workers read. Only the first load reads the views; after that a list older than 60 s whose owner's record count, total size or latest update changed is rebuilt in the background, one rebuild per worker at a time (`DATA_STORE_NAMESPACES_REFRESH_SECONDS`). The list can trail writes by that long; clearing a namespace from the Data Stores page drops it at once. Runs list namespaces fresh |

### Run queue

With `RUN_MAX_CONCURRENT` or `RUN_MAX_PER_USER` set, a run that would go over is recorded as `queued` and starts by itself when a slot frees, oldest first; a queued run of someone at their own limit is passed over, not made to hold up the others. The run pages show how many queued runs are ahead. Stopping a queued run takes it off the queue. The count is kept in the run records in CouchDB, so it holds across all workers. Every recorded run counts: workloads, `/rest/{name}/start`, `/agents/run-code/start` and `/stream`. A pipeline's calls to its sub-agents run inside its run and do not count. The synchronous `/rest/{name}` and `/agents/run-code` keep no record and are not limited. If a worker dies, its queued and running runs are closed by the orphan sweep once its heartbeat is `WORKER_DEAD_AFTER_SECONDS` (120 s) old, which frees their slots. Keep `RUN_MAX_CONCURRENT` at or below `AGENT_MAX_THREADS` times the worker count.

There is no circuit breaker for providers that keep failing, and no alerting on resource exhaustion beyond the logs.

## Rate limits

The app limits sign-in, client log events and the routes that start work or write data (`services/rate_limit.py`). Apache doesn't. LLM use is limited by the spend allowance and by the LLM gateway, not here.

| What | Default | Per | Setting |
|---|---|---|---|
| Sign-in start and callback (`/auth/login`, `/auth/callback`); a sign-in is two requests | 30/minute | Client IP | `RATE_LIMIT_LOGIN` |
| Client log events (`/log/client`) | 120/minute | Session user, else client IP | `RATE_LIMIT_CLIENT_LOG` |
| The admin panel's routes (`/admin/users`), each a check of its password | 30/minute | Session user, else client IP | `RATE_LIMIT_ADMIN_PANEL` |
| Starting an agent run, a deployed agent or a workload | 60/hour | User | `RATE_LIMIT_RUN_START` |
| Memory search | 120/minute | User | `RATE_LIMIT_MEMORY_SEARCH` |
| Memory recall | 30/minute | User | `RATE_LIMIT_MEMORY_RECALL` |
| Memory writes, reviews and triage decisions | 60/minute | User | `RATE_LIMIT_MEMORY_WRITE` |
| Approving, skipping and editing proposals (one request posts at most 50) | 60/minute | User | `RATE_LIMIT_PROPOSAL_WRITE` |
| Data-store writes and deletes | 120/minute | User | `RATE_LIMIT_DATA_STORE_WRITE` |
| Pipeline import | 60/hour | User | `RATE_LIMIT_PIPELINE_IMPORT` |
| Questions about a run (Discuss this run) | 120/hour | User | `RATE_LIMIT_RUN_DISCUSS` |

- Limits are written `<count>/<second|minute|hour|day>`. An invalid value logs a warning and the default applies. `RATE_LIMIT_ENABLED=false` turns them all off.
- Counts are fixed windows. A request over a limit gets 429 with `Retry-After` (seconds until the window ends), and the first refusal per window is logged as `rate_limited`.
- Counters live in each gunicorn worker's memory, so with 4 workers a client can get up to 4 times a limit, and counts restart when a worker does. Each worker keeps at most `RATE_LIMIT_MAX_KEYS` (10,000) keys and drops the least recently used.
- The client IP is the `X-Forwarded-For` entry appended by the outermost of `RATE_LIMIT_PROXY_HOPS` proxies (2: Apache, then nginx). Entries to its left come from the client and are ignored. uvicorn's own client address is the leftmost entry, so logs can show a forged one.

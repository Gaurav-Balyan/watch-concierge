# Watch Concierge: KT progress tracker

Last updated: 2026-11-10

**Progress: 3 / 37 stops visited (8%)**  `[##------------------]`  |  Remaining: 34

How this works: we visit ONE stop at a time (full explanation, then your follow-ups). When we finish a stop, its status changes from `[ ]` to `[x]`. Anything unclear, unverified or worth improving goes in the log below, so nothing is lost.

## 1. Visit list

| # | Part | File | What we cover | Status |
|---|------|------|---------------|--------|
| 1 | A Start-up | `chat.ps1` | Launcher for the --chat CLI | [x] |
| 2 | A Start-up | `start-concierge.ps1` | Docker, Keycloak, one window per server, optional bot | [x] |
| 3 | A Start-up | `common/config.py` | Settings read by almost every file | [x] |
| 4 | B Request path | `concierge/graph.py (part 1)` | main(), --chat, chat_turn, checkpointer, resume | [ ] |
| 5 | B Request path | `concierge/graph.py (part 2)` | State, reducer, nodes, edges, retry, interrupt | [ ] |
| 6 | B Request path | `common/login.py` | PKCE login, token cache, one token per server | [ ] |
| 7 | B Request path | `common/tracing.py` | OpenTelemetry spans, traceparent across processes | [ ] |
| 8 | B Request path | `concierge/router.py` | Rules first, model second: how a route is chosen | [ ] |
| 9 | B Request path | `concierge/workflows.py` | play_title, play_song, tv_status, Ask, pick_option | [ ] |
| 10 | B Request path | `concierge/engine.py (part 1)` | McpToolbox: MCP client, tokens, idempotency key | [ ] |
| 11 | B Request path | `concierge/engine.py (part 2)` | Agent loop, provenance guard, searched ids | [ ] |
| 12 | B Request path | `concierge/recorder.py` | Code (not a model) writes watch history | [ ] |
| 13 | C Servers | `common/auth.py` | Server-side token check, audiences | [ ] |
| 14 | C Servers | `servers/catalog/server.py` | catalog MCP tools | [ ] |
| 15 | C Servers | `servers/catalog/lookup.py` | Title lookup to playable ids | [ ] |
| 16 | C Servers | `servers/catalog/youtube.py` | YouTube search with yt-dlp | [ ] |
| 17 | C Servers | `servers/device/server.py` | device MCP tools, hidden idempotency key | [ ] |
| 18 | C Servers | `servers/device/tv.py` | Talking to the TV: wake, keys, links | [ ] |
| 19 | C Servers | `servers/device/services/*` | Netflix, Prime, YouTube play flows | [ ] |
| 20 | C Servers | `servers/taste/server.py` | taste MCP over Postgres | [ ] |
| 21 | C Servers | `db/ (3 SQL files)` | Tables, row-level security, seed data | [ ] |
| 22 | C Servers | `common/resilience.py` | Backoff, circuit breaker, stale-if-error cache | [ ] |
| 23 | C Servers | `common/logsetup.py` | Server logging | [ ] |
| 24 | C Servers | `keycloak/household-realm.json` | Realm, clients, audiences, users | [ ] |
| 25 | D Model side | `concierge/skills.py + skills/*.md` | Routes described by files, not code | [ ] |
| 26 | D Model side | `concierge/skill_agents.py` | Taste and consensus agents | [ ] |
| 27 | D Model side | `concierge/team.py` | Supervisor and specialists | [ ] |
| 28 | D Model side | `concierge/remote.py` | A2A client | [ ] |
| 29 | D Model side | `servers/catalog_agent/server.py` | A2A server: the Catalog agent as a process | [ ] |
| 30 | D Model side | `concierge/telegram_bot.py` | Second front end | [ ] |
| 31 | E Quality | `tests/ (orchestration, 6 files)` | graph, conversation, agent loop, recovery, routing, multi-agent | [ ] |
| 32 | E Quality | `tests/ (identity and security, 5 files)` | auth, login, injection, profiles, household | [ ] |
| 33 | E Quality | `tests/ (servers and infra, 9 files)` | http servers, resilience, tracing, telegram, a2a, drills | [ ] |
| 34 | E Quality | `evals/ (harness, 5 files)` | run_evals, cases, fixtures, selftest, drills | [ ] |
| 35 | E Quality | `evals/ (fake servers, 9 files)` | eval_servers, _paths, srv_* failure fixtures | [ ] |
| 36 | E Quality | `baselines/ (2 files)` | single_agent.py, routed.py: the older versions | [ ] |
| 37 | E Quality | `tools/ (5 files)` | cli, experiments, groq_models, mcp_probe, profile_probe | [ ] |

Parts: A start-up, B the request path ("play The Friend 2025" end to end), C servers and infrastructure, D the model-driven side, E tests, evals and tools.

Not visited one by one (read-only references): `README.md`, `docs/*`, `COMMANDS.ps1`, `requirements.txt`, `.gitignore`, `evals/results/*.json`.

## 2. Gaps, to-dos and improvement ideas

Type: GAP = something I have not verified yet. IMPROVE = a change worth considering (unverified until we read the code). DOC = documentation that disagrees with the code. IDEA = a feature that does not exist yet. Q = a question of yours to come back to.


| ID | Type | Item | Found in | Status |
|----|------|------|----------|--------|
| G1 | GAP | Confirm `load_login()` has no network call when run with `--status` (only the status branch was read) | chat.ps1 / login.py | open |
| G2 | GAP | Confirm in `graph.py` main(), lines 482-563, what happens when nobody is logged in (taste routes fall to `fallback`) | chat.ps1 / graph.py | open |
| G3 | GAP | Diagram 2 does not draw the hand-over edges `play`/`song` to `fallback`; redraw or annotate | LangGraph diagram | open |
| G4 | GAP | Check how `skills.py` locates `concierge/skills/*.md` (matters if the project is ever installed as a package: needs package data) | concierge/skills.py | open |
| G5 | GAP | PARTLY ANSWERED at stop 3: config.py says empty `*_MCP_URL` = stdio, URL set = HTTP; on your machine all three URLs are set, so HTTP is used. Still to confirm how `engine.py` implements the switch (and whether taste is HTTP-only) | config.py / engine.py | open (partly) |
| G6 | GAP | Confirm `engine.REQUEST_ID` is a context variable and how it feeds the idempotency key | graph.py:369 / engine.py | open |
| G7 | GAP | Check how `turn_kind` behaves on ambiguous replies (answer vs new request) | graph.py:431 / tests/test_conversation.py | open |
| G8 | GAP | Confirm in `workflows.py` (stop 9) that play/song/status/choose never start an agent loop | graph.py / workflows.py | open |
| G9 | GAP | Read what `ask_catalog_tool` does when `CATALOG_AGENT_URL` is set (it is set on your machine) | team.py:124 (stop 28) | open |
| G10 | GAP | Drill idea: `CHAOS_CRASH=fallback:after` in dry-run, then `--resume`: is a title played inside the Supervisor launched only once? | graph.py chaos() / device server | open |
| G11 | GAP | Docs mention cross-process tracing via `traceparent`, but no propagation code was found in app code (grep for `traceparent` empty). Probably done inside the MCP/A2A SDKs (device/server.py:202 mentions the SDK's own `tools/call` span). Confirm | common/tracing.py / engine.py / device server (stops 7, 10, 17) | open |
| I1 | IMPROVE | `chat.ps1` carries on if `conda activate` or the login check fails; consider stopping with a clear message | chat.ps1 | open |
| I2 | IMPROVE | `chat.ps1` is Windows/PowerShell only and the header path is hardcoded (low priority) | chat.ps1 | open |
| I3 | IMPROVE | `graph.py` is 563 lines mixing graph, retry policy, checkpointer, chat_turn and a change-of-mind regex; consider splitting | graph.py | unverified |
| I4 | IMPROVE | `baselines/routed.py` overlaps with the orchestration in `graph.py` | baselines/ | unverified |
| I5 | IMPROVE | Add `pyproject.toml` + `pip install -e .` to replace `evals/_paths.py` (12 files) and manual `sys.path.insert` in tests. Catch: `config.BASE_DIR` uses `__file__`, so only an EDITABLE install keeps `.env`/`.state` found. Low priority; revisit at `common/config.py` (stop 3) and with the cloud plan | whole project | open (low) |
| I6 | IMPROVE | Replace fixed sleeps (1 s between servers, 3 s before the bot) with real readiness checks (poll ports, `pg_isready`). Unverified worry: does `taste-mcp` cope if Postgres is not ready yet? Only Keycloak is polled today | start-concierge.ps1 | open |
| I7 | IMPROVE | `Get-Setting` re-implements `.env` parsing in PowerShell and could drift from python-dotenv rules (low priority) | start-concierge.ps1 | open (low) |
| I8 | IMPROVE | `_bool` returns True only for 1/true/yes/on, so a typo like `DEVICE_DRY_RUN=ture` silently means False = LIVE TV control. Reject unknown values, or keep dry-run unless an explicit off value is given | common/config.py:37 | open |
| I9 | IMPROVE | `CATALOG_BACKOFF` uses bare `float()` (raw traceback on a bad value); picker-layout strings are not validated | common/config.py:165,99-100 | open (low) |
| I10 | IMPROVE | Docstring says modules never read env directly, but `engine.py:43` (GROQ_MODEL), `servers/device/server.py:137` (TV_IP), `tools/experiments.py:45` (TMDB_KEY) do. Move into config; engine's read only works because it imports config first | common/config.py | open |
| I11 | IMPROVE | `TASTE_DB_URL` default holds a dev password in source (`taste-dev-pass`). Fine on a home PC; remove defaults if the project leaves it | common/config.py:128 | open (low) |
| I12 | IMPROVE | `chat()` has no per-turn error handling: one failing turn (login/Groq error) ends the whole chat window; only the one-shot path translates errors | graph.py:550 | open |
| I13 | IMPROVE | Every mode requires `GROQ_API_KEY` up front even for 0-model-call requests (low priority; may be intentional) | graph.py:501,512,529 | open (low) |
| I14 | IMPROVE | Run independent `read_only` tool calls from one model reply in parallel (today sequential, engine.py:521). Never for action tools; keep provenance/repeat guards correct. Modest gain, low priority | engine.py:521 | open (low) |
| I15 | IMPROVE | `TreeExporter.spans` is only cleared in `print_tree()`, which only `finish()` calls; in a long-running process (Telegram bot) with `TRACING=print` spans would accumulate in memory until shutdown. In `--chat` the tree prints only on quit. From reading, not run. Low priority | common/tracing.py:75-107, 187 | open (low) |
| I16 | IMPROVE | Add one capability line to `SUPERVISOR_SYSTEM` (can open titles and check TV status; cannot pause, change volume or power off) so the user gets a clear message instead of relying on the model noticing the missing tool | concierge/team.py:65-83 | open |
| I17 | IMPROVE | The router's model call (`engine.AsyncGroq()` in router.py:132) does not apply `GROQ_MAX_RETRIES` (the agent loop does, engine.py:443), so it uses the SDK default retries; inconsistent with the 'retry at one layer only' rule in config.py | concierge/router.py:132 | open (low) |
| D1 | DOC | `SETUP.md` (~line 280) says start-concierge.ps1 does not start Jaeger, but the script does `docker start jaeger` when the container exists | docs/SETUP.md vs start-concierge.ps1 | open |
| D2 | DOC | `require()` message points to `.env.example`, which does not exist; comments use old file names (`catalog_mcp.py`, `device_mcp.py`, `taste_mcp.py`) | common/config.py:21,108,119,127 | open |
| F1 | IDEA | Feature: a TV control tool on device-mcp (closed list of actions such as pause/play), validated and dry-run aware like `play_title`; a router rule + small code workflow so it costs 0 model calls; extend the dry-run fixture and evals; answer "requested", not "paused". Check aiowebostv docs first. Today the app has NO pause/volume/power capability (device tools: `tv_status`, `play_title` only) | servers/device/server.py, router.py, workflows.py | open |
| F2 | IDEA | Better suggestions: add a discovery step (2-3 parallel code queries by liked genres / liked people / request mood, merged, deduped, dislikes filtered IN CODE) before `check_titles`, so candidates come from real data instead of model memory. Same pattern as `check_titles` (gather + Semaphore); new local tool listed in `suggest.md` local_tools. First check the Streaming Availability API's filter/genre search and quota, and TMDB endpoints/terms. Matches PLAN.md item 5C. Keep queries generic (privacy), add eval cases | skills/suggest.md, skill_agents.py, PLAN.md item 5 | open |
| F3 | IDEA | Subscriptions: split data by sensitivity: a low-sensitivity 'active services' list (readable by workflows/consensus, used to filter offers to services you own and that device-mcp can open: Netflix, Prime, YouTube) vs spending details (price, plan, renewal) behind the restricted `subscriptions-mcp` audience. Money logic in code. Build locally first (same pattern as taste-mcp), separate from the cloud move. Clarify: cost tracking, service filtering, or both. Matches PLAN.md item 8 | PLAN.md item 8 | open |
| F4 | IDEA | Cloud + home (PLAN.md 'Cloud + home plan', C0-C4). Suggested order: C2 per-user identity first (one local .login.json is read in engine.py:251, login.py:122-129, skill_agents.py:96, team.py:212, graph.py:247; Keycloak 26.0 -> >= 26.2 for token exchange), then C3 device-mcp on an always-on home box behind an outbound tunnel (tests long TV actions: ACTION_TIMEOUT 240 s, TOOL_CALL_TIMEOUT 300 s), then C4 rest on an Azure VM + Docker Compose (SQLite state files: checkpoints, catalog, telegram_threads; avoid network file shares). Mobile: keep Telegram, later a home-screen web app with option buttons and live progress | docs/PLAN.md, graph/engine/login | open |

## 3. Your questions to revisit

_(none yet)_

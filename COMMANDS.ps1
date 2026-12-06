return   # CHEAT SHEET, not a script: this line stops it if run by accident. Copy the lines you need.
# =====================================================================================================
# Household Watch Concierge: commands to launch and use the agents (Windows PowerShell)
# Details: SETUP.md. Every command runs from the project folder, with the conda environment active.
# =====================================================================================================

cd "D:\Gaurav Balyan\AI Agents\Streamwise\Watch Concierge"
conda activate watch-concierge


# -----------------------------------------------------------------------------------------------------
# 1. START EVERYTHING (full mode: login, per-person profiles and taste)
# -----------------------------------------------------------------------------------------------------
.\start-concierge.ps1               # starts Keycloak + Postgres (+ Jaeger if it exists), opens the server windows:
                                    #   device-mcp :8002 (first line: LIVE or DRY RUN), taste-mcp :8003
                                    #   and checks that Agent B (the catalog) answers. It does NOT start it:
                                    #   in a 2nd window: cd ..\streaming-discovery-agent; conda activate discovery-agent;
                                    #   .\start-discovery-agent.ps1
python -m common.login --status            # who is logged in, and for how long


# -----------------------------------------------------------------------------------------------------
# 2. LOG IN / SWITCH PERSON (the TV profile and taste follow the logged-in person)
# -----------------------------------------------------------------------------------------------------
python -m common.login                     # browser opens: gaurav / gaurav-dev-pass,  mishika / mishika-dev-pass  or  shubhakshi / shubhakshi-dev-pass
python -m common.login --logout            # then python -m common.login again as the other person


# -----------------------------------------------------------------------------------------------------
# 3. USE IT, DAY TO DAY: concierge/graph.py (router -> the cheapest path; durable)
#    The first line printed is the request id; the [router] line says which route was taken and why.
# -----------------------------------------------------------------------------------------------------
python -m concierge.graph "play The Friend 2025"                         # PLAY: code workflow, 0 model calls
python -m concierge.graph "play The Friend 2025 on prime"                # a named service is used (or it says where the title is)
python -m concierge.graph "play Game Changer"                            # several EXACT matches (2021, 2025) -> it asks which
python -m concierge.graph "can you play lupin?"                          # polite is fine (0 calls); one exact title among partial
                                                                         #   matches -> plays it and says what else was found
python -m concierge.graph "play tum hi ho by arijit singh"               # SONG: YouTube, 0 model calls
python -m concierge.graph "play kesariya on youtube"                     # songs need "youtube"/"yt"/"song" or "by <artist>"
python -m concierge.graph "is the tv on?"                                # STATUS: 0 model calls
python -m concierge.graph "I don't like horror, and I love Nolan films"  # TASTE: saved for the logged-in person
python -m concierge.graph "what do you know about my taste?"             # TASTE: read your own likes/dislikes
python -m concierge.graph "me and Mishika want to watch something"       # SUGGEST: both tastes (with consent)
python -m concierge.graph "I like comedy, can you suggest a few titles"  # TASTE then SUGGEST (two nodes, in order)
python -m concierge.graph "pause the tv"                                 # anything else: FALLBACK to the team

# CHAT (idea 1): one conversation = one thread. Answers continue the open question; history is remembered.
python -m concierge.graph --chat
#   you> play game changer          -> it asks: 2021 on Netflix or 2025 on Prime?
#   you> the 2021 one               -> an ANSWER: plays it (also: "prime", "2", "cancel")
#   you> actually, is the tv on?    -> a NEW request: the open question is closed first
#   you> suggest a comedy for me    -> then:  you> play the first one   (the team reads the conversation)
#   you> quit


# TELEGRAM (text + voice notes from the phone; no open port). Once: @BotFather /newbot -> token into .env:
#   TELEGRAM_BOT_TOKEN=123456789:AA...      then start the bot, message it, copy YOUR id from its window into:
#   TELEGRAM_ALLOWED_IDS=<your id>[,<mishika's id>]      and restart the bot. Everyone else is ignored.
python -m concierge.telegram_bot                       # or let .\start-concierge.ps1 open it (token set)
# In Telegram: /start (help), /new (fresh conversation), then type or hold the mic: "play the diplomat"


# -----------------------------------------------------------------------------------------------------
# 4. IF A REQUEST WAS INTERRUPTED (crash, closed window, PC asleep)
# -----------------------------------------------------------------------------------------------------
python -m concierge.graph --pending                       # unfinished requests: WAITING for your answer, or interrupted (crashed)
python -m concierge.graph --reply 20261023-171200-ab12cd "prime"   # answer a WAITING one (a question it asked)
python -m concierge.graph --resume 20261023-171200-ab12cd # finish a CRASHED one from its last checkpoint (never plays twice)
python -m concierge.graph --draw                          # the graph's shape as Mermaid text (paste into mermaid.live)


# -----------------------------------------------------------------------------------------------------
# 5. HOUSEHOLD SHARING (once per person; off by default; only likes/dislikes, never history)
# -----------------------------------------------------------------------------------------------------
python -m concierge.graph "share my taste with the household"            # run as EACH person (log in as each)
python -m concierge.graph "stop sharing my taste"                        # turn it off again
# Audit: who read whose taste
docker exec household-db psql -U postgres -d household -c "select * from household_reads order by id desc limit 10"


# -----------------------------------------------------------------------------------------------------
# 6. SETTINGS THAT CHANGE BEHAVIOUR (.env; restart the server windows after changing them)
# -----------------------------------------------------------------------------------------------------
# DEVICE_DRY_RUN=1          TV is never touched: play_title only says what it would do (safe default)
# DEVICE_DRY_RUN=0          LIVE: really controls the TV
# TRACING=print,jaeger      print the span tree after each run, and send spans to Jaeger
# ROUTER_MODEL=<model>      optional small model for requests the router's rules can't place
# TV_WAKE_WINDOW=25         seconds to wait for the TV on the network after Wake-on-LAN (raise if standby is slow)
# PRIME_PRESS_PLAY=1        also press Play on Prime title pages (off by default)
# DISCOVERY_AGENT_URL=http://127.0.0.1:8010   Agent B, the catalog (Phase 6). Empty = every search says "try again later"
# DISCOVERY_CLIENT_SECRET=...   Agent A's service identity for Agent B (dev value in keycloak\household-realm.json)
# Phase 8 (Agent B in Azure; A's service token from Microsoft Entra ID instead of Keycloak):
# DISCOVERY_TOKEN_ISSUER=https://login.microsoftonline.com/<tenant id>/v2.0
# DISCOVERY_TOKEN_SCOPE=api://discovery-agent/.default
# DISCOVERY_CLIENT_ID=<concierge-agent app's client id>     DISCOVERY_CLIENT_SECRET=<its Entra secret>
# (The catalog cache, retries and RAPIDAPI_KEY are Agent B's settings, in its own .env.)


# -----------------------------------------------------------------------------------------------------
# 7. OTHER ENTRY POINTS (kept for comparison and evals; concierge/graph.py is the one to use)
# -----------------------------------------------------------------------------------------------------
python -m baselines.routed "play The Friend 2025"         # same routes, hand-written dispatch (Phase 3), not durable
python -m concierge.team "play The Friend 2025"    # the team only: Supervisor + specialists; the catalog is Agent B


# -----------------------------------------------------------------------------------------------------
# 7b. AGENT B (the catalog, Phase 6): its own repo, env and window; it starts itself (start-discovery-agent.ps1).
# -----------------------------------------------------------------------------------------------------
irm http://127.0.0.1:8010/healthz                          # is it up?
irm http://127.0.0.1:8010/.well-known/agent-card.json      # its Agent Card
python -m concierge.team "where can I watch the diplomat?"   # look for ">>> asking Agent B (discover) over A2A"
# In its own repo (conda activate discovery-agent):  python scripts\ask.py lookup_title "The Friend" 2025


# -----------------------------------------------------------------------------------------------------
# 8. LOOK INSIDE (no request, or no model)
# -----------------------------------------------------------------------------------------------------
python -m concierge.team --tools                    # each agent's own toolbox (no overlap); full mode shows "(http, as <person>)"
python -m tools.groq_models                         # model ids your Groq key can use
python -m tools.mcp_probe device tv_status             # read-only TV check, no model
python -m tools.latency_report                         # Phase 7d: Agent B calls: p50/p95, errors, retries (logs\discovery.jsonl)
Get-Content logs\device_mcp.log -Tail 30         # every TV action, with who asked (and idempotent repeats)
ipconfig | Select-String "IPv4"                  # TV unreachable? the PC must be on the TV's network (see README)
ping 192.168.1.6                                 # ...and must reach TV_IP; then: python -m tools.cli info


# -----------------------------------------------------------------------------------------------------
# 9. TESTS, EVALS, DRILLS (close the device and taste windows first: the tests start their own copies)
# -----------------------------------------------------------------------------------------------------
python -m pytest tests                                              # all tests (Keycloak + Postgres up; a fake Agent B)
python evals\drills.py                                              # 7 failure drills, ~1 min, no Groq/TV/Agent B
python evals\run_evals.py --agent graph --reps 3 --label graph      # evals: fake TV + fake Agent B, real Groq
python evals\run_evals.py --compare evals\results\<A>.json evals\results\<B>.json
python evals\selftest.py                                            # proves the eval checks themselves


# -----------------------------------------------------------------------------------------------------
# 10. TV SETUP AND TUNING ONLY (talks to the TV directly: no login, no dry run)
# -----------------------------------------------------------------------------------------------------
python -m tools.cli pair                               # once: accept the prompt on the TV, saves .webos_key
python -m tools.cli wake                               # Wake-on-LAN test
python -m tools.cli apps                               # app ids installed on the TV
python -m tools.profile_probe                          # step through a Netflix profile pick (stop device_mcp first)
python -m tools.cli                                    # full list


# -----------------------------------------------------------------------------------------------------
# 11. QUICK MODE (no login): comment out the two *_MCP_URL lines in .env; Keycloak and Agent B still needed
# -----------------------------------------------------------------------------------------------------
python -m concierge.graph "play The Friend 2025"           # device starts by itself; no taste; highlighted profile


# -----------------------------------------------------------------------------------------------------
# 12. STOP / RESET
# -----------------------------------------------------------------------------------------------------
# Close the server windows (or Ctrl+C in each), then:
docker stop keycloak household-db jaeger         # your data stays; docker start brings it back
Remove-Item -Recurse .state                      # optional: forget unfinished requests, cache, breaker, idempotency records
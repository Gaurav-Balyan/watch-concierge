"""
Runs ONE durable graph request in its own process, for the crash drills in test_resilience.py.
Fake Agent B (in process, as in conftest.py) + fake LIVE TV (every pretend launch is written to launches.log).
No Groq, no TV.

    python tests/drill_driver.py <state dir> run "<request>" <request id>
    python tests/drill_driver.py <state dir> resume - <request id>
    CHAOS_CRASH=play:after python tests/drill_driver.py ...     (the process dies mid-request)
    DRILL_AGENT_B_URL=http://127.0.0.1:<port> ...               (Phase 7g: the REAL Agent B, a separate process)
"""
import asyncio
import contextlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

from concierge import engine as agent
from common import config
from concierge import graph
import fake_discovery_agent as fakeb

config.STATE_DIR = Path(sys.argv[1])               # the checkpoints of THIS drill
config.DISCOVERY_LOG = ""                          # test traffic stays out of logs/discovery.jsonl (7d)
agent.SERVERS = {"device": "evals/srv_device_live.py"}
command, request, request_id = sys.argv[2], sys.argv[3], sys.argv[4]
real_b = os.environ.get("DRILL_AGENT_B_URL", "")
if real_b:                                         # Agent A's real client, real service token (Keycloak)
    config.DISCOVERY_AGENT_URL = real_b
    config.DISCOVERY_CLIENT_SECRET = config.DISCOVERY_CLIENT_SECRET or "concierge-agent-dev-secret"
with (contextlib.nullcontext() if real_b else fakeb.agent_b("ok")):
    answer = asyncio.run(graph.run_durable(request if command == "run" else None, request_id))
print("ANSWER: " + answer)

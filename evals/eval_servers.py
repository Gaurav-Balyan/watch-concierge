"""
Fake version of the device MCP server, for evals and tests.

It is the REAL server (same tools, same validation, same error handling)
with the TV swapped out. (The catalog is Agent B since Phase 6: its fake is
fake_discovery_agent.py, in-process, answering from fixtures.py.)

  device modes:   dryrun        the real dry-run behaviour
                  unreachable   the TV never answers (real TV_UNREACHABLE path)
                  live          a pretend TV that always succeeds, so play_title
                                returns its real "requested" result

Nothing here can reach your TV or the network.
stdout belongs to the MCP protocol: never print() in this file.
"""
import _paths  # noqa: F401  (must come first: sets up sys.path)

import os
import sys
import tempfile
import types
from pathlib import Path

# Phase 4: the fakes keep their idempotency records away from your real .state/.
# A FIXED folder (not one per process): a resumed drill run must see the records of the crashed one.
EVAL_STATE = Path(tempfile.gettempdir()) / "watch_concierge_eval_state"


def _stderr_to_file():
    """Send this server's stderr (its own logging) to a file, not the terminal.

    The runner starts a server per run, and its log lines would bury the
    progress output. They are not lost: see evals/results/eval_servers_stderr.log.
    Done at file-descriptor level so library loggers are silenced too.
    """
    results = _paths.HERE / "results"
    results.mkdir(exist_ok=True)
    fd = os.open(str(results / "eval_servers_stderr.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    os.dup2(fd, 2)
    os.close(fd)
    sys.stderr = os.fdopen(os.dup(2), "w", buffering=1)


def serve_device(mode: str):
    _stderr_to_file()
    from common import logsetup
    # Keep eval logging out of your real logs/device_mcp.log.
    logsetup.LOG_DIR = Path(tempfile.gettempdir()) / "watch_concierge_eval_logs"

    from common import config
    config.STATE_DIR = EVAL_STATE
    from servers.device import server as device_mcp
    from servers.device import tv
    from servers.device.services import SERVICES

    class FakeTV:
        tv_state = types.SimpleNamespace(current_app_id="netflix")

        async def get_power_state(self):
            return {"returnValue": True, "state": "Active"}

        async def disconnect(self):
            pass

    async def fake_connect():
        return FakeTV()

    if mode == "dryrun":
        config.DEVICE_DRY_RUN = True
        tv.connect = fake_connect                    # used only by tv_status (read-only)
    elif mode == "unreachable":
        config.DEVICE_DRY_RUN = False

        async def down():
            raise OSError("no route to host")

        async def down_wake(**kwargs):
            raise tv.TVUnreachable("TV did not come up after wake")

        tv.connect = down
        tv.connect_with_wake = down_wake
    elif mode == "live":
        config.DEVICE_DRY_RUN = False
        tv.connect = fake_connect

        async def fake_wake(**kwargs):
            return FakeTV()

        async def noop_open(c, content_id, press_play):
            # Every pretend LAUNCH is written down: the crash drills count them (a duplicate = a bug).
            EVAL_STATE.mkdir(parents=True, exist_ok=True)
            with open(EVAL_STATE / "launches.log", "a", encoding="utf-8") as f:
                f.write(content_id + "\n")

        tv.connect_with_wake = fake_wake
        # Patch the dict device_mcp ACTUALLY uses (Phase 3: services.PLAYABLE, which adds YouTube).
        # Patching only services.SERVICES would leave device_mcp with the real service modules.
        for registry in (SERVICES, device_mcp.SERVICES):
            for name in list(registry):
                registry[name] = types.SimpleNamespace(NAME=name, DEFAULT_PLAY=True, open_title=noop_open)
    else:
        raise ValueError(f"unknown device mode: {mode}")
    device_mcp.mcp.run()
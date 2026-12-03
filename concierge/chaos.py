"""
Failure drills ONLY: CHAOS_CRASH=<point>[:<when>] kills the process right there, like a power cut
(os._exit: no cleanup, no exception handlers, no last checkpoint). Never set it in .env for normal use.

    suggest              as the node starts (":before" is the default)
    play:after           after the node's work (the TV command was sent), before its checkpoint is saved
    play:after_lookup    Phase 7g: inside the play node, after Agent B answered, BEFORE the TV is touched
"""
import os

from common import config

EXIT_CODE = 70


def crash(name: str, when: str) -> None:
    target, _, at = config.CHAOS_CRASH.partition(":")
    if target == name and (at or "before") == when:
        print(f"[chaos] CHAOS_CRASH={config.CHAOS_CRASH}: killing the process {when.replace('_', ' ')} "
              f"in node {name!r}", flush=True)
        os._exit(EXIT_CODE)

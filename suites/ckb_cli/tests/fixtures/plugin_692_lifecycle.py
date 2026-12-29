#!/usr/bin/env python3
"""Minimal test plugin that provides a config and records its own lifecycle."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def main():
    lifetime_seconds = 120
    expires_at = time.monotonic_ns() + lifetime_seconds * 1_000_000_000
    signal.alarm(lifetime_seconds)
    events = Path(os.environ["CKB_CLI_TEST_PLUGIN_EVENTS"])
    pid = os.getpid()
    identity = {
        "pid": pid,
        "parent": os.getppid(),
        "group": os.getpgrp(),
        "birth": subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "lstart="], text=True, timeout=5
        ).strip(),
        "expires_at": expires_at,
    }

    def record(event):
        with events.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"event": event, **identity}) + "\n")

    record("start")
    for line in sys.stdin:
        request = json.loads(line)
        if request["method"] == "get_config":
            record("get_config")
            result = {
                "type": "plugin_config",
                "content": {
                    "name": "test-plugin-692",
                    "description": "Plugin lifecycle fixture",
                    "daemon": True,
                    "roles": [
                        {"role": "sub_command", "name": "test-692-plugin-command"}
                    ],
                },
            }
            print(
                json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}),
                flush=True,
            )

    # Stay idle on EOF so process exit can be attributed to the CLI.
    while True:
        signal.pause()


if __name__ == "__main__":
    main()

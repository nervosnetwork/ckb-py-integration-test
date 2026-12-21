"""Shared helpers for CLI API and wallet integration tests."""

from contextlib import contextmanager
import subprocess
import time

import pytest
import requests

ADDRESS = (
    "ckt1qzda0cr08m85hc8jlnfp3zer7xulejywt49kt2rr0vthywaa50xws"
    "qw6vjzy9kahx3lyvlgap8dp8ewd8g80pcgcexzrj"
)


def rpc(url, method, params, request_id, timeout=5, headers=None):
    response = requests.post(
        url,
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        },
        timeout=timeout,
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, dict), body
    assert body.get("jsonrpc") == "2.0" and body.get("id") == request_id, body
    print(f"{method} response: {body}")
    return body


@contextmanager
def running(arguments, directory, log_path, env=None):
    with log_path.open("w") as output:
        process = subprocess.Popen(
            [str(arg) for arg in arguments],
            cwd=directory,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def wait_for_rpc(process, url, method, params, log_path, headers=None):
    deadline = time.monotonic() + 30
    last_response = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        assert process.poll() is None, f"Service exited; see {log_path}"
        try:
            last_response = rpc(
                url,
                method,
                params,
                0,
                timeout=min(5, remaining),
                headers=headers,
            )
            if "error" not in last_response and last_response.get("result") is not None:
                return
        except requests.RequestException as error:
            last_response = str(error)
        time.sleep(0.1)
    pytest.fail(f"Service not ready within 30s: {last_response}; see {log_path}")


def confirm_transaction(node_url, tx_hash):
    deadline = time.monotonic() + 30

    def call_node(method, params, request_id):
        remaining = deadline - time.monotonic()
        assert remaining > 0, "Transaction confirmation or indexer sync timed out"
        return rpc(node_url, method, params, request_id, timeout=min(5, remaining))

    transaction = None
    for attempt in range(21):
        response = call_node("get_transaction", [tx_hash], 100 + attempt)
        assert "error" not in response, response
        transaction = response.get("result")
        assert isinstance(transaction, dict), response
        status = transaction["tx_status"]
        if status["status"] == "committed":
            break
        assert status["status"] in {"pending", "proposed"}, transaction
        if attempt == 20:
            break
        block = call_node("generate_block", [], 200 + attempt)
        assert "error" not in block, block
        while time.monotonic() < deadline:
            pool = call_node("tx_pool_info", [], 300 + attempt)
            assert "error" not in pool, pool
            if pool["result"]["tip_hash"] == block["result"]:
                break
            time.sleep(0.1)
    assert transaction["tx_status"]["status"] == "committed", transaction
    height = int(transaction["tx_status"]["block_number"], 16)
    while time.monotonic() < deadline:
        tip = call_node("get_indexer_tip", [], 400)
        assert "error" not in tip, tip
        if tip.get("result") and int(tip["result"]["block_number"], 16) >= height:
            return transaction
        time.sleep(0.1)
    raise AssertionError("Indexer did not reach the transaction's confirmation block")

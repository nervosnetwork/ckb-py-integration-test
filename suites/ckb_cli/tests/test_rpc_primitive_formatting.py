"""CLI RPC formatting regressions for ckb-cli#689."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest


ROOT = Path(__file__).resolve().parents[3]
HASH = "0x" + "00" * 32


class _RpcHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        result = self.server.result
        response = json.dumps(
            {"jsonrpc": "2.0", "id": request["id"], "result": result}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format, *_args):
        pass


class _RpcServer(ThreadingHTTPServer):
    daemon_threads = True


@pytest.fixture
def rpc_stub():
    server = _RpcServer(("127.0.0.1", 0), _RpcHandler)
    server.requests = []
    server.result = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _invoke_cli(tmp_path, rpc_stub, method, *, raw_data=False):
    cli = Path(os.environ.get("CKB_CLI_BIN", ROOT / "source/ckb-cli")).resolve()
    assert cli.is_file() and os.access(cli, os.X_OK), f"Missing CLI binary: {cli}"
    command = [
        str(cli),
        "--local-only",
        "--url",
        f"http://127.0.0.1:{rpc_stub.server_port}",
        "--output-format",
        "json",
        "rpc",
        method,
    ]
    if raw_data:
        command.append("--raw-data")
    if method in {"get_block_median_time", "get_transaction"}:
        command.extend(["--hash", HASH])
    env = {**os.environ, "CKB_CLI_HOME": str(tmp_path / "cli-home"), "TZ": "UTC"}
    request_count = len(rpc_stub.requests)
    process = subprocess.run(
        command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15
    )
    print(
        f"CLI method={method}, raw_data={raw_data}, binary={cli}, "
        f"exit={process.returncode}, stdout={process.stdout!r}, "
        f"stderr={process.stderr!r}"
    )
    assert process.returncode == 0, (
        f"ckb-cli exited {process.returncode}; stdout={process.stdout!r}; "
        f"stderr={process.stderr!r}"
    )
    requests = rpc_stub.requests[request_count:]
    assert len(requests) == 1, requests
    assert requests[0]["method"] == method
    # raw 交易查询显式携带空 verbosity；其他查询只传 hash。
    expected_params = (
        [HASH, None] if method == "get_transaction" and raw_data else [HASH]
    )
    assert requests[0]["params"] == expected_params
    return json.loads(process.stdout)


def _transaction_with_since(value):
    return {
        "transaction": {
            "version": "0x0",
            "cell_deps": [],
            "header_deps": [],
            "inputs": [
                {
                    "since": hex(value),
                    "previous_output": {"tx_hash": HASH, "index": "0x0"},
                }
            ],
            "outputs": [],
            "outputs_data": [],
            "witnesses": [],
            "hash": HASH,
        },
        "cycles": None,
        "time_added_to_pool": None,
        "fee": None,
        "min_replace_fee": None,
        "tx_status": {
            "status": "unknown",
            "block_number": None,
            "block_hash": None,
            "tx_index": None,
            "reason": None,
        },
    }


# TEST-MAP: CLI-RPC-689-01
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (9_000_000_000_000_000, "9000000000000000 (invalid timestamp)"),
        (2**64 - 1, "18446744073709551615 (invalid timestamp)"),
    ],
    ids=["chrono-out-of-range", "u64-max"],
)
def test_invalid_timestamp_is_printed_without_panic(
    tmp_path, rpc_stub, value, expected
):
    """
    1. 本地 RPC 返回超出日期范围或等于 u64 最大值的毫秒时间戳。
    2. 以 --raw-data 查询，检查 CLI 成功退出且读到未修改的 hex 原值。
    3. 查询格式化结果，检查 CLI 成功退出并精确输出原值及 invalid timestamp 提示。
    """
    # 1. 只设置 RPC 原始数值，期望的完整提示字符串由用例参数独立给定。
    rpc_stub.result = hex(value)

    # 2. 原始值必须能经真实 HTTP 和 CLI 正常读取，连接或解析错误不能算通过。
    assert _invoke_cli(
        tmp_path, rpc_stub, "get_block_median_time", raw_data=True
    ) == hex(value)

    # 3. 精确检查格式化值；既能发现 panic，也能发现 u64 最大值被误显示成日期。
    assert _invoke_cli(tmp_path, rpc_stub, "get_block_median_time") == expected


# TEST-MAP: CLI-RPC-689-02
def test_valid_timestamp_still_prints_local_time(tmp_path, rpc_stub):
    """
    1. 本地 RPC 返回合法的毫秒时间戳 1750000000000，CLI 使用 UTC 时区。
    2. 查询格式化结果，检查 CLI 成功退出并精确显示原值、日期和 UTC 偏移。
    """
    # 1. 设置合法毫秒值；日期期望来自独立的 UTC epoch 换算。
    rpc_stub.result = hex(1_750_000_000_000)

    # 2. 完整日期断言同时检查毫秒单位及 UTC 偏移，避免仅检查原值前缀。
    formatted = _invoke_cli(tmp_path, rpc_stub, "get_block_median_time")
    assert formatted == "1750000000000 (2025-06-15 15:06:40 +00:00)"


# TEST-MAP: CLI-RPC-689-03
def test_invalid_since_metric_is_printed_without_panic(tmp_path, rpc_stub):
    """
    1. 本地 RPC 返回结构合法的交易响应，其中输入 since 的 metric 标志为非法值。
    2. 以 --raw-data 查询，检查 CLI 成功退出且读到未修改的 since hex 原值。
    3. 查询格式化结果，检查 CLI 成功退出并精确显示原值及 invalid since 提示。
    """
    # 1. 使用未定义的 metric 0b11，其他响应字段保持可解析。
    value = 0x6000_0000_0000_0000
    rpc_stub.result = _transaction_with_since(value)

    # 2. 先验证输入能通过 HTTP 和 RPC 类型解析，不能以解析错误代替本场景。
    raw = _invoke_cli(tmp_path, rpc_stub, "get_transaction", raw_data=True)
    assert raw["transaction"]["inputs"][0]["since"] == hex(value)

    # 3. 检查发生过 panic 的格式化路径，完整保留原始 since。
    formatted = _invoke_cli(tmp_path, rpc_stub, "get_transaction")
    assert formatted["transaction"]["inputs"][0]["since"] == (
        "0x6000000000000000 (invalid since)"
    )


# TEST-MAP: CLI-RPC-689-04
def test_out_of_range_since_timestamp_is_printed_without_panic(tmp_path, rpc_stub):
    """
    1. 本地 RPC 返回结构合法的交易响应，其中绝对 timestamp since 的内部秒数越界。
    2. 以 --raw-data 查询，检查 CLI 成功退出且读到未修改的 since hex 原值。
    3. 查询格式化结果，检查 CLI 成功退出并精确保留 hex、absolute、内部秒数和 invalid 提示。
    """
    # 1. timestamp metric 合法，但内部秒数取 2^56-1，超出可表示的日期范围。
    value = 0x40FF_FFFF_FFFF_FFFF
    rpc_stub.result = _transaction_with_since(value)

    # 2. 先确认原始响应能被读取，排除网络或 RPC 类型解析失败。
    raw = _invoke_cli(tmp_path, rpc_stub, "get_transaction", raw_data=True)
    assert raw["transaction"]["inputs"][0]["since"] == hex(value)

    # 3. 内部秒数独立计算为 72057594037927935，不能被错误显示为正常日期。
    formatted = _invoke_cli(tmp_path, rpc_stub, "get_transaction")
    assert formatted["transaction"]["inputs"][0]["since"] == (
        "0x40ffffffffffffff (absolute timestamp(72057594037927935, invalid))"
    )


# TEST-MAP: CLI-RPC-689-05
def test_valid_since_still_prints_block_number(tmp_path, rpc_stub):
    """
    1. 本地 RPC 返回结构合法的交易响应，其中输入 since 为绝对块数 100。
    2. 查询格式化结果，检查 CLI 成功退出并精确显示原 hex、absolute、block 和十进制块数。
    """
    # 1. 设置 0x64，即绝对 block since 100，作为正常值兼容性对照。
    rpc_stub.result = _transaction_with_since(100)

    # 2. 正常值必须保留完整原有格式，不能被误判为 invalid。
    formatted = _invoke_cli(tmp_path, rpc_stub, "get_transaction")
    assert formatted["transaction"]["inputs"][0]["since"] == (
        "0x64 (absolute block(100))"
    )

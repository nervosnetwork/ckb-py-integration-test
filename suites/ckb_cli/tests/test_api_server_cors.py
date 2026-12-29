"""ckb-cli API Server 来源白名单的黑盒验收。"""

from contextlib import closing, contextmanager, ExitStack
from dataclasses import dataclass
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time

import pytest

from framework.rpc import RPCClient
from framework.util import create_config_file, get_ckb_configs


ROOT = Path(__file__).resolve().parents[3]
LOOPBACK = "127.0.0.1"
JSON_HEADERS = {"Content-Type": "application/json"}
HTTP_ORIGIN = "http://wallet.example:8080"
HTTPS_ORIGIN = "https://wallet.example"
ALLOW_ORIGIN = "Access-Control-Allow-Origin"


@dataclass(frozen=True)
class ServerConfig:
    directory: Path
    cli: Path
    node_url: str
    port: int
    key: Path
    address: str

    @property
    def host(self):
        return f"{LOOPBACK}:{self.port}"

    @property
    def env(self):
        return {**os.environ, "CKB_CLI_HOME": str(self.directory / "cli-home")}


def binary(variable, default):
    path = Path(os.environ.get(variable, ROOT / default)).resolve()
    assert path.is_file() and os.access(path, os.X_OK), f"Missing {variable}: {path}"
    version = subprocess.check_output([path, "--version"], text=True, timeout=5)
    print(f"{variable}: {path} ({version.strip()})")
    return path


@contextmanager
def running(arguments, directory, log_path, env=None):
    with log_path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            arguments,
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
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


def http_request(port, method, headers, body=None, *, timeout=5):
    with closing(HTTPConnection(LOOPBACK, port, timeout=timeout)) as connection:
        connection.request(method, "/", body=body, headers=headers)
        return read_http_response(connection)


def read_http_response(connection):
    response = connection.getresponse()
    return response.status, response.headers, response.read()


def rpc_body(method, params, request_id):
    return json.dumps(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": request_id}
    ).encode("utf-8")


def wait_for_rpc(process, port, body, log_path):
    deadline = time.monotonic() + 30
    while (remaining := deadline - time.monotonic()) > 0:
        assert process.poll() is None, f"Service exited. See {log_path}"
        try:
            status, headers, content = http_request(
                port, "POST", JSON_HEADERS, body, timeout=min(5, remaining)
            )
        except ConnectionRefusedError:
            time.sleep(0.1)
            continue
        assert status == 200, (status, content, log_path)
        response = json.loads(content)
        assert "error" not in response, (response, log_path)
        if response["result"] is not None:
            return headers, response
        time.sleep(0.1)
    pytest.fail(f"RPC was not ready within 30 seconds. See {log_path}")


@pytest.fixture
def dev_node(tmp_path):
    node = binary("CKB_TEST_BINARY", "download/0.210.0/ckb")
    with ExitStack() as reservations:
        sockets = [reservations.enter_context(socket.socket()) for _ in range(3)]
        for listener in sockets:
            listener.bind((LOOPBACK, 0))
        rpc_port, p2p_port, api_port = [
            listener.getsockname()[1] for listener in sockets
        ]

        config, _, _ = get_ckb_configs(p2p_port, rpc_port)
        config["ckb_rpc_listen_address"] = f"{LOOPBACK}:{rpc_port}"
        config["ckb_network_listen_addresses"] = [f"/ip4/{LOOPBACK}/tcp/{p2p_port}"]
        config["ckb_network_max_outbound_peers"] = 0
        create_config_file(
            config, "source/template/ckb/v210/ckb.toml.j2", tmp_path / "ckb.toml"
        )
        templates = ROOT / "source/template/ckb"
        shutil.copyfile(templates / "v210/specs/dev.toml", tmp_path / "dev.toml")
        shutil.copyfile(
            templates / "default.db-options", tmp_path / "default.db-options"
        )

    node_log = tmp_path / "node.log"
    print(f"Node log: {node_log}")
    with running([node, "run", "--indexer"], tmp_path, node_log) as process:
        _, tip = wait_for_rpc(
            process, rpc_port, rpc_body("get_indexer_tip", [], 1), node_log
        )
        assert tip["result"]["block_number"] == "0x0", tip
        yield f"http://{LOOPBACK}:{rpc_port}", api_port, config[
            "ckb_block_assembler_code_hash"
        ]


@pytest.fixture
def server_config(dev_node, tmp_path):
    node_url, api_port, secp_code_hash = dev_node
    cli = binary("CKB_CLI_BIN", "source/ckb-cli")
    key = tmp_path / "server.key"
    key.touch(mode=0o600)
    key.write_text("0x01" + secrets.token_hex(31) + "\n", encoding="ascii")
    key_info = json.loads(
        subprocess.check_output(
            [
                cli,
                "util",
                "key-info",
                "--privkey-path",
                key,
                "--local-only",
                "--output-format",
                "json",
            ],
            env={**os.environ, "CKB_CLI_HOME": str(tmp_path / "cli-home")},
            timeout=5,
        )
    )
    search_key = {
        "script": {
            "code_hash": secp_code_hash,
            "hash_type": "type",
            "args": key_info["lock_arg"],
        },
        "script_type": "lock",
        "script_search_mode": "exact",
    }
    cells = RPCClient(node_url).call(
        "get_cells", [search_key, "asc", "0x1", None], try_count=1, timeout=5
    )
    assert cells["objects"] == [], cells
    return ServerConfig(
        tmp_path, cli, node_url, api_port, key, key_info["address"]["testnet"]
    )


def server_arguments(config, *options):
    return [
        config.cli,
        "--url",
        config.node_url,
        "server",
        "--listen",
        config.host,
        *options,
    ]


@contextmanager
def api_server(config, *options):
    api_log = config.directory / f"api-server-{time.monotonic_ns()}.log"
    print(f"CLI API Server log: {api_log}")
    with running(
        server_arguments(config, *options), config.directory, api_log, config.env
    ) as process:
        headers, response = wait_for_rpc(
            process,
            config.port,
            rpc_body("get_capacity_by_address", [config.address], 2),
            api_log,
        )
        assert_zero_balance(response, 2)
        yield headers


def assert_zero_balance(response, request_id):
    assert response["jsonrpc"] == "2.0" and response["id"] == request_id, response
    assert "error" not in response, response
    assert response["result"] == {"total": 0, "immature": 0, "dao": 0}, response
    assert all(type(value) is int for value in response["result"].values()), response


def preflight(config, origin):
    return http_request(
        config.port,
        "OPTIONS",
        {
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )


def capacity_post(config, request_id, **headers):
    return http_request(
        config.port,
        "POST",
        {**JSON_HEADERS, **headers},
        rpc_body("get_capacity_by_address", [config.address], request_id),
    )


def assert_capacity_post(response, request_id):
    status, headers, content = response
    assert status == 200, (status, content)
    assert_zero_balance(json.loads(content), request_id)
    return headers


def header_tokens(headers, name):
    return {
        token.strip()
        for value in headers.get_all(name, [])
        for token in value.split(",")
    }


def assert_preflight_allowed(response, origin):
    status, headers, content = response
    assert status == 200, (origin, status, content)
    assert headers.get_all(ALLOW_ORIGIN) == [origin], (origin, headers)
    assert "POST" in header_tokens(headers, "Access-Control-Allow-Methods"), headers
    allowed_headers = header_tokens(headers, "Access-Control-Allow-Headers")
    assert "content-type" in {header.lower() for header in allowed_headers}, headers


def assert_origin_denied(response, method, origin):
    status, headers, content = response
    assert status == 403, (method, origin, status, content)
    assert b"Origin of the request" in content, (method, origin, content)
    assert headers.get_all(ALLOW_ORIGIN) is None, (method, origin, headers)


def run_server_command(config, *options):
    return subprocess.run(
        server_arguments(config, *options),
        cwd=config.directory,
        env=config.env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=5,
    )


def assert_port_closed(port):
    with pytest.raises(ConnectionRefusedError):
        with socket.create_connection((LOOPBACK, port), timeout=5):
            pass


# TEST-MAP: CLI-CORS-1759-01
def test_signing_server_rejects_origins_without_allowlist(server_config):
    """
    1. 在隔离的 dev 节点上确认临时测试地址没有 live cell，启动带私钥且白名单为空的服务。
    2. 不带 Origin 查询余额，检查返回三项零值且没有允许来源响应头。
    3. 分别以外部来源、null 和服务自身来源发预检及只读查询，检查来源拒绝响应。
    """
    # 1. 使用已确认无 live cell 的临时地址，启动带私钥且白名单为空的服务。
    config = server_config
    with api_server(config, "--privkey-path", config.key) as headers:
        # 2. 验证无 Origin 的查询没有允许来源响应头，零余额由就绪查询断言。
        assert headers.get_all(ALLOW_ORIGIN) is None, headers

        # 3. 三种来源的预检及只读查询都应返回完整的来源拒绝响应。
        for request_id, origin in enumerate(
            ("https://client.example", "null", f"http://{config.host}"), 3
        ):
            assert_origin_denied(preflight(config, origin), "OPTIONS", origin)
            assert_origin_denied(
                capacity_post(config, request_id, Origin=origin), "POST", origin
            )


# TEST-MAP: CLI-CORS-1759-02
def test_signing_server_allows_each_configured_origin(server_config):
    """
    1. 签名服务配置一个非默认端口的 HTTP 来源及一个 HTTPS 来源。
    2. 分别发预检和只读查询，确认两个来源均可用并各自正确回显。
    """
    # 1. 通过两个独立的命令行选项配置来源。
    config = server_config
    with api_server(
        config,
        "--privkey-path",
        config.key,
        "--allowed-origin",
        HTTP_ORIGIN,
        "--allowed-origin",
        HTTPS_ORIGIN,
    ):
        # 2. 两个来源均应通过预检和零余额查询，且响应分别回显对应来源。
        for request_id, origin in enumerate((HTTP_ORIGIN, HTTPS_ORIGIN), 3):
            assert_preflight_allowed(preflight(config, origin), origin)
            headers = assert_capacity_post(
                capacity_post(config, request_id, Origin=origin), request_id
            )
            assert headers.get_all(ALLOW_ORIGIN) == [origin], (origin, headers)


# TEST-MAP: CLI-CORS-1759-03
def test_signing_server_requires_exact_origin_match(server_config):
    """
    1. 启用白名单，确认已列入的来源能预检和查询。
    2. 用不匹配的协议、子域、端口、null 和本服务来源发预检及只读查询。
    3. 检查每种请求都收到来源拒绝。
    """
    # 1. 建立白名单正例，验证预检和实际查询均可用。
    config = server_config
    with api_server(
        config,
        "--privkey-path",
        config.key,
        "--allowed-origin",
        HTTP_ORIGIN,
        "--allowed-origin",
        HTTPS_ORIGIN,
    ):
        assert_preflight_allowed(preflight(config, HTTP_ORIGIN), HTTP_ORIGIN)
        headers = assert_capacity_post(capacity_post(config, 3, Origin=HTTP_ORIGIN), 3)
        assert headers.get_all(ALLOW_ORIGIN) == [HTTP_ORIGIN], headers

        # 2. 按协议、子域、端口和特殊来源分别构造白名单外的输入。
        origins = (
            "https://wallet.example:8080",
            "https://app.wallet.example",
            "http://wallet.example:8081",
            "null",
            f"http://{config.host}",
        )

        # 3. 逐个检查实际发送的预检和只读查询返回来源拒绝。
        for request_id, origin in enumerate(origins, 4):
            assert_origin_denied(preflight(config, origin), "OPTIONS", origin)
            assert_origin_denied(
                capacity_post(config, request_id, Origin=origin), "POST", origin
            )


# TEST-MAP: CLI-CORS-1759-04
def test_signing_server_rejects_a_second_origin_header(server_config):
    """
    1. 确认白名单内的单个 Origin 可以查询余额。
    2. 向同一服务发只读请求，保留首个 Origin 并增加一条未列入的 Origin 头。
    3. 检查返回来源拒绝。
    """
    # 1. 用单个允许来源建立合法查询对照。
    config = server_config
    with api_server(
        config, "--privkey-path", config.key, "--allowed-origin", HTTPS_ORIGIN
    ):
        headers = assert_capacity_post(capacity_post(config, 3, Origin=HTTPS_ORIGIN), 3)
        assert headers.get_all(ALLOW_ORIGIN) == [HTTPS_ORIGIN], headers

        # 2. 逐条写入同名 HTTP 头，维持 JSON-RPC 请求有效。
        second_origin = "https://other.example"
        body = rpc_body("get_capacity_by_address", [config.address], 4)
        with closing(HTTPConnection(LOOPBACK, config.port, timeout=5)) as connection:
            connection.putrequest("POST", "/")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(len(body)))
            connection.putheader("Origin", HTTPS_ORIGIN)
            connection.putheader("Origin", second_origin)
            connection.endheaders(body)
            response = read_http_response(connection)

        # 3. 确认服务返回来源拒绝。
        assert_origin_denied(response, "POST", (HTTPS_ORIGIN, second_origin))


# TEST-MAP: CLI-CORS-1759-05
def test_host_is_restricted_only_in_signing_mode(server_config):
    """
    1. 签名模式下不带 Origin，分别用监听地址和同端口 localhost 查询成功。
    2. 保持连接地址不变，换成自定义 Host，检查 Host 拒绝。
    3. 切换为无私钥模式，用相同自定义 Host 再查，检查查询成功。
    """
    # 1. 对同一个本地连接发送两个合法 Host。
    config = server_config
    custom_host = "custom.example"
    with api_server(config, "--privkey-path", config.key):
        for request_id, host in enumerate((config.host, f"localhost:{config.port}"), 3):
            assert_capacity_post(
                capacity_post(config, request_id, Host=host), request_id
            )

        # 2. 自定义 Host 应在 HTTP 层被拒绝，并有 Host 诊断。
        status, _, content = capacity_post(config, 5, Host=custom_host)
        assert status == 403, (status, content)
        assert b"Host header" in content, content

    # 3. 保持同一查询和 Host，确认无私钥服务仍然处理该请求。
    with api_server(config):
        assert_capacity_post(capacity_post(config, 5, Host=custom_host), 5)


# TEST-MAP: CLI-CORS-1759-06
def test_unsigned_server_preserves_permissive_cors(server_config):
    """
    1. 启动不配置私钥和白名单的服务。
    2. 分别用普通外部来源和 null 发预检及只读查询，确认成功并回显来源。
    """
    # 1. 启动无私钥且无白名单的服务。
    config = server_config
    with api_server(config):
        # 2. 两类来源都应通过预检和零余额查询，并回显本次请求的来源。
        for request_id, origin in enumerate(("https://client.example", "null"), 3):
            assert_preflight_allowed(preflight(config, origin), origin)
            headers = assert_capacity_post(
                capacity_post(config, request_id, Origin=origin), request_id
            )
            assert headers.get_all(ALLOW_ORIGIN) == [origin], (origin, headers)


# TEST-MAP: CLI-CORS-1759-07
@pytest.mark.parametrize(
    "origin",
    (
        pytest.param("https://wallet.example/app", id="path"),
        pytest.param("https://wallet.example/", id="trailing-slash"),
        pytest.param("https://*.wallet.example", id="wildcard"),
        pytest.param("https://wallet.example:443", id="default-port"),
        pytest.param("null", id="null-origin"),
        pytest.param("ftp://wallet.example", id="non-http"),
        pytest.param("http://[::1]", id="ipv6"),
    ),
)
def test_cli_rejects_invalid_origin_values(server_config, origin):
    """
    1. 用同一私钥和合法来源启动签名服务，确认能查询余额。
    2. 只更换来源值，检查 CLI 非零退出、诊断指向来源参数且端口无监听。
    """
    # 1. 确认同一二进制、私钥、节点和端口能启动合法配置并查询。
    config = server_config
    with api_server(
        config, "--privkey-path", config.key, "--allowed-origin", HTTPS_ORIGIN
    ):
        pass

    # 2. 只替换来源值，检查退出码、CLI 参数诊断和退出后的端口。
    failed = run_server_command(
        config, "--privkey-path", config.key, "--allowed-origin", origin
    )
    assert failed.returncode > 0, (failed.returncode, failed.stdout, failed.stderr)
    assert "Invalid value" in failed.stderr, failed.stderr
    assert "--allowed-origin" in failed.stderr, failed.stderr
    assert_port_closed(config.port)


# TEST-MAP: CLI-CORS-1759-08
def test_cli_requires_privkey_for_allowlist(server_config):
    """
    1. 同时配置合法来源和私钥，确认服务可用。
    2. 保持来源配置，只移除私钥参数，检查 CLI 非零退出并指出缺少私钥。
    3. 进程退出后确认 API 端口无监听。
    """
    # 1. 先用有效私钥和同一个合法来源建立可用的配置对照。
    config = server_config
    origins = ("--allowed-origin", HTTPS_ORIGIN)
    with api_server(config, *origins, "--privkey-path", config.key):
        pass

    # 2. 仅移除私钥参数，确认 CLI 明确报告缺少必需参数。
    failed = run_server_command(config, *origins)
    assert failed.returncode > 0, (failed.returncode, failed.stdout, failed.stderr)
    assert (
        "The following required arguments were not provided" in failed.stderr
    ), failed.stderr
    assert "--privkey-path" in failed.stderr, failed.stderr

    # 3. 检查进程退出后端口没有启动的服务。
    assert_port_closed(config.port)

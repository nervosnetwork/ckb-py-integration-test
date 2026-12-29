"""Black-box acceptance cases for the ckb-cli plugin lifecycle."""

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import time

import pytest


ROOT = Path(__file__).resolve().parents[3]
PLUGIN_NAME = "test-plugin-692"
PLUGIN_COMMAND = "test-692-plugin-command"
PROMPT = b"CKB> "
ANSI = re.compile(r"\x1b\[[0-9;]*m")
COMMAND_TIMEOUT = 10
DAEMON_OBSERVATION_SECONDS = 5
REAP_TIMEOUT = 5


@dataclass(frozen=True)
class PluginProcess:
    pid: int
    parent: int
    group: int
    birth: str
    expires_at: int


@dataclass(frozen=True)
class ProcessStatus:
    parent: int
    group: int
    state: str
    birth: str


class InteractiveCli:
    def __init__(self, process, log_path):
        self.process = process
        self.log_path = log_path
        self.offset = 0
        self.read_until_prompt()

    def read_until_prompt(self):
        deadline = time.monotonic() + COMMAND_TIMEOUT
        pending = b""
        while time.monotonic() < deadline:
            with self.log_path.open("rb") as log:
                log.seek(self.offset)
                pending = log.read()
            end = pending.find(PROMPT)
            if end != -1:
                self.offset += end + len(PROMPT)
                return ANSI.sub("", pending[:end].decode("utf-8")).strip()
            time.sleep(0.05)
        pytest.fail(
            f"CLI did not return to its prompt. See {self.log_path}\n{pending!r}"
        )

    def command(self, command):
        self.process.stdin.write(f"{command}\n".encode("utf-8"))
        self.process.stdin.flush()
        return self.read_until_prompt()


@contextmanager
def cli_session(cli, home, session):
    log_path = home.parent / f"{session}.log"
    events = home.parent / f"{session}-plugin-events.jsonl"
    env = {
        **os.environ,
        "CKB_CLI_HOME": str(home),
        "CKB_CLI_TEST_PLUGIN_EVENTS": str(events),
        "TERM": "dumb",
        "LC_ALL": "C",
    }
    print(f"CLI log: {log_path}, plugin events: {events}")
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [cli, "--local-only", "--no-color"],
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        try:
            yield InteractiveCli(process, log_path), events
        finally:
            # Kill only the group of this session, before waiting on its leader.
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
            process.stdin.close()


def plugin_processes(events_path, parent):
    events = [json.loads(line) for line in events_path.read_bytes().split(b"\n")[:-1]]
    by_event = {"start": set(), "get_config": set()}
    for event in events:
        fields = event.copy()
        kind = fields.pop("event")
        child = PluginProcess(**fields)
        assert child.parent == child.group == parent and child.birth, child
        by_event[kind].add(child)
    starts, probes = by_event["start"], by_event["get_config"]
    assert len(probes) == 1 and probes <= starts, events
    return next(iter(probes)), starts - probes


def process_status(pid, *, timeout):
    result = subprocess.run(
        [
            "ps",
            "-p",
            str(pid),
            "-o",
            "ppid=",
            "-o",
            "pgid=",
            "-o",
            "stat=",
            "-o",
            "lstart=",
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "LC_ALL": "C"},
    )
    if (
        result.returncode == 1
        and not result.stdout.strip()
        and not result.stderr.strip()
    ):
        return None
    result.check_returncode()
    parent, group, state, *birth = result.stdout.strip().split(maxsplit=3)
    return ProcessStatus(int(parent), int(group), state, "".join(birth))


def wait_for_daemon(events_path, parent):
    deadline = time.monotonic() + COMMAND_TIMEOUT
    while (remaining := deadline - time.monotonic()) > 0:
        _, daemons = plugin_processes(events_path, parent)
        if daemons:
            assert len(daemons) == 1, daemons
            daemon = next(iter(daemons))
            status = process_status(daemon.pid, timeout=remaining)
            assert status is not None, daemon
            assert status.parent == status.group == parent, status
            assert status.birth == daemon.birth and not status.state.startswith(
                "Z"
            ), status
            return daemon
        time.sleep(0.05)
    pytest.fail(f"No daemon started. See {events_path}")


def assert_reaped(child):
    deadline = time.monotonic() + REAP_TIMEOUT
    status = None
    while (remaining := deadline - time.monotonic()) > 0:
        status = process_status(child.pid, timeout=remaining)
        if status is None or (status.birth and status.birth != child.birth):
            assert (
                time.monotonic_ns() < child.expires_at
            ), f"Process {child.pid} reached the fixture lifetime limit"
            return
        time.sleep(0.05)
    pytest.fail(f"Plugin process {child} was not reaped: {status}")


def help_subcommands(output):
    _, heading, commands = output.partition("SUBCOMMANDS:")
    assert heading, output
    names = {
        line.split()[0]
        for line in commands.splitlines()
        if line.startswith(" ") and line.strip()
    }
    assert "plugin" in names, output
    return names


@pytest.fixture
def plugin_environment(tmp_path):
    cli = Path(os.environ.get("CKB_CLI_BIN", ROOT / "source/ckb-cli")).resolve()
    assert cli.is_file() and os.access(cli, os.X_OK), f"Missing ckb-cli: {cli}"
    version = subprocess.check_output([cli, "--version"], text=True, timeout=5).strip()
    print(f"CKB_CLI_BIN: {cli} ({version})")
    home = tmp_path / "cli-home"
    home.mkdir()
    (home / "config").write_text(
        json.dumps({"output_format": "json", "color": False}), encoding="utf-8"
    )
    fixture = tmp_path / "plugin-692.bin"
    shutil.copyfile(Path(__file__).parent / "fixtures/plugin_692_lifecycle.py", fixture)
    fixture.chmod(0o700)
    return cli, home, fixture


def install_plugin(session, fixture, *, inactive=False):
    command = f"plugin install --binary-path {shlex.quote(str(fixture))}"
    if inactive:
        command += " --inactive"
    installed = json.loads(session.command(command))
    assert installed["name"] == PLUGIN_NAME and installed["daemon"] is True, installed


def assert_plugin_state(session, *, active):
    plugins = json.loads(session.command("plugin list"))
    assert len(plugins) == 1 and plugins[0]["name"] == PLUGIN_NAME, plugins
    assert plugins[0]["is_active"] is active, plugins


@pytest.fixture
def active_plugin(plugin_environment):
    cli, home, fixture = plugin_environment
    with cli_session(cli, home, "install") as (session, _):
        install_plugin(session, fixture)
    return cli, home


# TEST-MAP: CLI-PLUGIN-692-01
def test_inactive_plugin_has_no_runtime_role_after_restart(active_plugin):
    """
    1. 在隔离的 CLI HOME 中安装启用的测试插件。
    2. 新开会话，确认插件启用、帮助列出自定义命令且 daemon 存活，再停用插件。
    3. 使用同一 HOME 重启，确认列表显示停用、帮助省略自定义命令，并观察 daemon 启动记录。
    """
    # 1. 使用已安装自定义命令和 daemon 插件的隔离 HOME。
    cli, home = active_plugin

    # 2. 在安装后的新会话通过列表、帮助和存活 daemon 建立正对照，再停用。
    with cli_session(cli, home, "active") as (session, events):
        assert_plugin_state(session, active=True)
        assert PLUGIN_COMMAND in help_subcommands(session.command("help"))
        wait_for_daemon(events, session.process.pid)
        deactivated = json.loads(
            session.command(f"plugin deactive --name {PLUGIN_NAME}")
        )
        assert deactivated == f"Plugin {PLUGIN_NAME} is deactived!", deactivated

    # 3. 重启后确认仍可管理该插件，且新会话未注册命令或启动 daemon。
    with cli_session(cli, home, "inactive") as (session, events):
        assert_plugin_state(session, active=False)
        assert PLUGIN_COMMAND not in help_subcommands(session.command("help"))
        time.sleep(DAEMON_OBSERVATION_SECONDS)
        _, daemons = plugin_processes(events, session.process.pid)
        assert not daemons, daemons
        assert_plugin_state(session, active=False)


# TEST-MAP: CLI-PLUGIN-692-02
def test_deactivating_plugin_reaps_daemon(active_plugin):
    """
    1. 新开会话确认插件启用、安装文件存在且 daemon 正在运行。
    2. 在同一会话停用插件，检查安装文件移入停用目录。
    3. 确认原 daemon 已回收，CLI 仍可列出停用插件。
    """
    # 1. 记录已安装的活动插件和当前存活的 daemon。
    cli, home = active_plugin
    plugin_dir = home / "plugins"
    active_path = plugin_dir / f"{PLUGIN_NAME}.bin"
    inactive_path = plugin_dir / "inactive" / active_path.name
    with cli_session(cli, home, "active") as (session, events):
        assert_plugin_state(session, active=True)
        assert active_path.is_file()
        daemon = wait_for_daemon(events, session.process.pid)

        # 2. 停用插件并检查活动文件移入停用目录。
        deactivated = json.loads(
            session.command(f"plugin deactive --name {PLUGIN_NAME}")
        )
        assert deactivated == f"Plugin {PLUGIN_NAME} is deactived!", deactivated
        assert not active_path.exists()
        assert inactive_path.is_file()

        # 3. 等待原 daemon 被回收，再用新的列表查询证明 CLI 仍可用。
        assert_reaped(daemon)
        assert_plugin_state(session, active=False)


# TEST-MAP: CLI-PLUGIN-692-04
def test_uninstalling_active_plugin_reaps_daemon(active_plugin):
    """
    1. 新开会话确认插件启用、安装文件存在且 daemon 正在运行。
    2. 直接卸载插件，检查活动和停用目录均无安装文件。
    3. 确认原 daemon 已回收，CLI 仍能返回插件列表。
    """
    # 1. 记录已安装的活动插件和当前存活的 daemon。
    cli, home = active_plugin
    plugin_dir = home / "plugins"
    active_path = plugin_dir / f"{PLUGIN_NAME}.bin"
    inactive_path = plugin_dir / "inactive" / active_path.name
    with cli_session(cli, home, "active") as (session, events):
        assert_plugin_state(session, active=True)
        assert active_path.is_file()
        daemon = wait_for_daemon(events, session.process.pid)

        # 2. 直接卸载，检查结果及两个目录中的文件状态。
        uninstalled = json.loads(
            session.command(f"plugin uninstall --name {PLUGIN_NAME}")
        )
        assert uninstalled == f"Plugin {PLUGIN_NAME} uninstalled!", uninstalled
        assert not active_path.exists()
        assert not inactive_path.exists()

        # 3. 等待原 daemon 被回收，再验证 CLI 返回空列表。
        assert_reaped(daemon)
        assert json.loads(session.command("plugin list")) == []


# TEST-MAP: CLI-PLUGIN-692-03
def test_inactive_install_reaps_config_probe(plugin_environment):
    """
    1. 在空的交互会话中以停用状态安装插件，记录本次配置探测进程。
    2. 确认探测进程被回收，CLI 仍能列出停用插件。
    """
    # 1. 安装为 inactive，从本会话事件识别读取配置的子进程。
    cli, home, fixture = plugin_environment
    with cli_session(cli, home, "install") as (session, events):
        assert json.loads(session.command("plugin list")) == []
        install_plugin(session, fixture, inactive=True)
        probe, daemons = plugin_processes(events, session.process.pid)
        assert not daemons, daemons

        # 2. 在会话退出前检查探测进程和新的列表响应。
        assert_reaped(probe)
        assert_plugin_state(session, active=False)


# TEST-MAP: CLI-PLUGIN-692-05
def test_loading_inactive_plugin_reaps_config_probe(plugin_environment):
    """
    1. 安装停用插件并结束安装会话。
    2. 启动新会话，识别本次读取已安装插件配置的子进程。
    3. 确认探测进程被回收，CLI 仍能列出停用插件。
    """
    # 1. 通过真实安装入口准备已停用的插件。
    cli, home, fixture = plugin_environment
    with cli_session(cli, home, "install") as (session, _):
        install_plugin(session, fixture, inactive=True)
        assert_plugin_state(session, active=False)

    # 2. 只从新会话的事件文件识别启动阶段的配置探测。
    with cli_session(cli, home, "inactive") as (session, events):
        assert_plugin_state(session, active=False)
        probe, daemons = plugin_processes(events, session.process.pid)
        assert not daemons, daemons

        # 3. 在当前会话仍可查询插件时确认探测进程被回收。
        assert_reaped(probe)
        assert_plugin_state(session, active=False)

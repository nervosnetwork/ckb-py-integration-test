import hashlib
import http.client
import json
import shutil
import time
from pathlib import Path
from urllib.parse import urlparse

from framework.basic import CkbTest
from framework.util import get_project_root


class TestStaleParentAncestorEviction(CkbTest):
    """区分必须保留与可以逐出的祖先，检查池集合、统计和容量。"""

    ALWAYS_SUCCESS_CODE_HASH = (
        "0x28e83a1277d48add8e72fadaa9248559e1b632bab2bd60b27955ebc4c03800a5"
    )
    SPEC_PATH = "tmp/stale_parent_ancestor_eviction_dev.toml"
    MAX_ANCESTORS_COUNT = 1_000
    CHAIN_LENGTH = MAX_ANCESTORS_COUNT
    TX_FEE = 1_000
    CELL_A_CAPACITY = 10_000_000_000

    @classmethod
    def setup_class(cls):
        node_path = cls._create_always_success_node_path()
        cls.node = cls.CkbNode.init_dev_by_port(
            node_path,
            "tx_pool/stale_parent_ancestor_eviction",
            8470,
            8471,
        )
        cls.limited_node = cls.CkbNode.init_dev_by_port(
            node_path,
            "tx_pool/stale_parent_ancestor_eviction_limited",
            8472,
            8473,
        )
        try:
            cls.node.clean()
            cls.node.prepare(
                other_ckb_config={
                    "ckb_tx_pool_max_ancestors_count": cls.MAX_ANCESTORS_COUNT,
                    "ckb_rpc_listen_address": "127.0.0.1:8470",
                    "ckb_network_listen_addresses": ["/ip4/127.0.0.1/tcp/8471"],
                }
            )
            cls._copy_always_success_cell(cls.node)
            cls.node.start()
            cls.Miner.make_tip_height_number(cls.node, 30)
            cls.always_success_dep = cls._find_always_success_dep()
            cls.genesis_source = cls._genesis_always_success_source()
            (
                cls.split_tx,
                cls.cell_b_capacity,
                cls.split_transaction,
            ) = cls._create_committed_cells()
        except Exception:
            cls.node.stop()
            cls.node.clean()
            raise

    @classmethod
    def teardown_class(cls):
        if cls.limited_node.ckb_pid != -1:
            cls.limited_node.stop()
        cls.limited_node.clean()
        cls.node.stop()
        cls.node.clean()

    def setup_method(self, method):
        self.did_pass = None
        self.node.getClient().clear_tx_pool()

    def teardown_method(self, method):
        if self.did_pass:
            return
        report_dir = (
            Path(get_project_root())
            / "report"
            / f"{self.__class__.__name__}_{method.__name__}"
        )
        report_dir.mkdir(parents=True, exist_ok=True)
        for name, node in (("node", self.node), ("limited_node", self.limited_node)):
            node_log = Path(node.ckb_dir) / "node.log"
            if node_log.is_file():
                shutil.copy2(node_log, report_dir / f"{name}.log")

    # TEST-MAP: TP-INT-TXPOOL-5293-001
    def test_evicting_cell_dep_parent_removes_stale_descendants(self):
        """
        1. 使用已上链 A/B 构建 1,000 笔未上链依赖链，首笔以 A 为 dep。
        2. 检查链条完整、链尾祖先数达上限，池总量等于条目自身 size/cycles 之和。
        3. 提交同时消费 A 与链尾输出的 R；整条链都是必要祖先，断言返回 -1105。
        4. 检查原链的全部条目和祖先统计未变，R 未入池，池计数和总量未变。
        """
        # 1. 使用已上链 A/B 构建首笔引用 A 的 1,000 笔依赖链。
        client = self.node.getClient()
        rpc_url = urlparse(client.url)
        connection = http.client.HTTPConnection(
            rpc_url.hostname, rpc_url.port, timeout=30
        )
        try:
            chain_hashes, tail_capacity = self._submit_ancestor_chain(
                connection,
                self.split_tx,
                self.cell_b_capacity,
            )
            tail_hash = chain_hashes[-1]

            # 2. 检查完整链集合、链尾祖先数和提交 R 前的精确总量。
            pool_before = self._rpc_call(connection, "get_raw_tx_pool", [True])
            assert set(pool_before["pending"]) == set(chain_hashes)
            assert pool_before["proposed"] == {}
            assert (
                int(pool_before["pending"][tail_hash]["ancestors_count"], 16)
                == self.MAX_ANCESTORS_COUNT
            )
            info_before = client.tx_pool_info()
            entries_before = list(pool_before["pending"].values())
            assert int(info_before["pending"], 16) == self.CHAIN_LENGTH
            assert int(info_before["proposed"], 16) == 0
            assert int(info_before["total_tx_size"], 16) == sum(
                int(entry["size"], 16) for entry in entries_before
            )
            assert int(info_before["total_tx_cycles"], 16) == sum(
                int(entry["cycles"], 16) for entry in entries_before
            )

            # 3. R 消费未上链的链尾输出；逐出链首会连带移除 R 的输入来源。
            replacement = self._build_transaction(
                inputs=[
                    {"tx_hash": self.split_tx, "index": "0x0"},
                    {"tx_hash": tail_hash, "index": "0x0"},
                ],
                output_capacity=(
                    self.CELL_A_CAPACITY + tail_capacity - 10 * self.TX_FEE
                ),
                cell_deps=[self.always_success_dep],
            )
            response = self._rpc_response(
                connection,
                "send_transaction",
                [replacement, "passthrough"],
            )
            assert "result" not in response, response
            assert response["error"]["code"] == -1105, response
            assert (
                response["error"]["data"] == "ExceededMaximumAncestorsCount"
            ), response

            # 4. 对照已校验的快照，检查既没有加入 R，也没有丢失任何原条目。
            pool_after = self._rpc_call(connection, "get_raw_tx_pool", [True])
        finally:
            connection.close()

        assert pool_after["pending"] == pool_before["pending"]
        assert pool_after["proposed"] == pool_before["proposed"]
        info_after = client.tx_pool_info()
        for field in ("pending", "proposed", "total_tx_size", "total_tx_cycles"):
            assert info_after[field] == info_before[field], field
        assert client.get_tip_header()["hash"] == info_before["tip_hash"]
        self.did_pass = True

    # TEST-MAP: CPK16-02
    # TEST-MAP: CPK16-01
    def test_ancestor_eviction_frees_capacity_without_evicting_independent_transaction(
        self,
    ):
        """
        1. 提交独立 U 和首尾都引用 A 的依赖链，实测逐出前的真实总大小 S。
        2. R 只消费已上链 A，检查读 A 的链被逐出；按 U/R 的实际大小选择限额 L。
        3. 用 L 启动独立限额节点，重放相同已上链 A/B/U 资金准备。
        4. 重放 U 与依赖链，检查未提前逐出、精确总量及容量触发条件。
        5. 提交 R，检查链条逐出但 U/R 均保留，精确总量低于 L 且 tip 正常。
        6. 移除 U，再移除最后一笔 R；重复移除 R 返回 false，两次空池统计均为零。
        """
        # 1. 准备节点实测完整链和独立 U 的真实大小，不用硬编码交易大小。
        client = self.node.getClient()
        independent = self._build_transaction(
            inputs=[{"tx_hash": self.split_tx, "index": "0x2"}],
            output_capacity=self.CELL_A_CAPACITY - self.TX_FEE,
            cell_deps=[self.always_success_dep],
        )
        independent_hash = client.send_transaction(independent)
        rpc_url = urlparse(client.url)
        connection = http.client.HTTPConnection(
            rpc_url.hostname, rpc_url.port, timeout=30
        )
        try:
            chain_hashes, tail_capacity = self._submit_ancestor_chain(
                connection, self.split_tx, self.cell_b_capacity, tail_also_reads_a=True
            )
            pool_before = self._rpc_call(connection, "get_raw_tx_pool", [True])
            assert set(pool_before["pending"]) == set(chain_hashes) | {independent_hash}
            assert pool_before["proposed"] == {}
            entries_before = list(pool_before["pending"].values())
            size_before = sum(int(entry["size"], 16) for entry in entries_before)

            # 2. 链尾也读 A，因此读者及其祖先已达上限；R 本身不需要链中任何输出。
            replacement = self._build_transaction(
                inputs=[{"tx_hash": self.split_tx, "index": "0x0"}],
                output_capacity=self.CELL_A_CAPACITY - 10 * self.TX_FEE,
                cell_deps=[self.always_success_dep],
            )
            replacement_hash = self._rpc_call(
                connection, "send_transaction", [replacement, "passthrough"]
            )
            measured_pool = self._rpc_call(connection, "get_raw_tx_pool", [True])
        finally:
            connection.close()

        assert set(measured_pool["pending"]) == {independent_hash, replacement_hash}
        assert measured_pool["proposed"] == {}
        independent_entry = measured_pool["pending"][independent_hash]
        replacement_entry = measured_pool["pending"][replacement_hash]
        independent_size = int(independent_entry["size"], 16)
        replacement_size = int(replacement_entry["size"], 16)
        independent_fee = int(independent_entry["fee"], 16)
        replacement_fee = int(replacement_entry["fee"], 16)
        assert independent_fee * replacement_size < replacement_fee * independent_size
        min_fee_rate = int(client.tx_pool_info()["min_fee_rate"], 16)
        assert independent_fee * 1_000 >= min_fee_rate * independent_size
        pool_limit = size_before + replacement_size // 2
        assert size_before <= pool_limit
        assert size_before + replacement_size > pool_limit
        assert independent_size + replacement_size < pool_limit
        print(
            f"S={size_before}, L={pool_limit}, "
            f"size(U)={independent_size}, size(R)={replacement_size}"
        )

        # 3. 启动同一 CURRENT_TEST 的独立限额节点，重放相同资金交易。
        self.limited_node.clean()
        self.limited_node.prepare(
            other_ckb_config={
                "ckb_tx_pool_max_ancestors_count": self.MAX_ANCESTORS_COUNT,
                "ckb_tx_pool_max_tx_pool_size": pool_limit,
                "ckb_rpc_listen_address": "127.0.0.1:8472",
                "ckb_network_listen_addresses": ["/ip4/127.0.0.1/tcp/8473"],
            }
        )
        self._copy_always_success_cell(self.limited_node)
        self.limited_node.start()
        self.Miner.make_tip_height_number(self.limited_node, 30)
        limited_client = self.limited_node.getClient()
        assert limited_client.send_transaction(self.split_transaction) == self.split_tx
        self.Miner.miner_until_tx_committed(self.limited_node, self.split_tx)
        tip_hash = limited_client.get_tip_header()["hash"]
        assert int(limited_client.tx_pool_info()["max_tx_pool_size"], 16) == pool_limit

        # 4. 重放 U 与完整链，按条目自身值验证统计及三个容量不等式。
        assert limited_client.send_transaction(independent) == independent_hash
        rpc_url = urlparse(limited_client.url)
        connection = http.client.HTTPConnection(
            rpc_url.hostname, rpc_url.port, timeout=30
        )
        try:
            replayed_hashes, replayed_capacity = self._submit_ancestor_chain(
                connection, self.split_tx, self.cell_b_capacity, tail_also_reads_a=True
            )
            assert replayed_hashes == chain_hashes
            assert replayed_capacity == tail_capacity
            limited_before = self._rpc_call(connection, "get_raw_tx_pool", [True])
            assert set(limited_before["pending"]) == set(chain_hashes) | {
                independent_hash
            }
            assert limited_before["proposed"] == {}
            assert (
                int(limited_before["pending"][chain_hashes[-1]]["ancestors_count"], 16)
                == self.MAX_ANCESTORS_COUNT
            )
            replayed_entries = list(limited_before["pending"].values())
            replayed_size = sum(int(entry["size"], 16) for entry in replayed_entries)
            replayed_cycles = sum(
                int(entry["cycles"], 16) for entry in replayed_entries
            )
            limited_info = limited_client.tx_pool_info()
            assert int(limited_info["pending"], 16) == self.CHAIN_LENGTH + 1
            assert int(limited_info["proposed"], 16) == 0
            assert (
                int(limited_info["total_tx_size"], 16) == replayed_size == size_before
            )
            assert int(limited_info["total_tx_cycles"], 16) == replayed_cycles
            assert replayed_size <= pool_limit
            assert replayed_size + replacement_size > pool_limit
            assert independent_size + replacement_size < pool_limit

            # 5. R 释放链条容量后仅保留 U/R，检查精确总量及节点响应。
            assert (
                self._rpc_call(
                    connection, "send_transaction", [replacement, "passthrough"]
                )
                == replacement_hash
            )
            limited_after = self._rpc_call(connection, "get_raw_tx_pool", [True])
        finally:
            connection.close()

        assert set(limited_after["pending"]) == {independent_hash, replacement_hash}
        assert limited_after["proposed"] == {}
        remaining_entries = list(limited_after["pending"].values())
        remaining_size = sum(int(entry["size"], 16) for entry in remaining_entries)
        remaining_cycles = sum(int(entry["cycles"], 16) for entry in remaining_entries)
        limited_info = limited_client.tx_pool_info()
        assert int(limited_info["pending"], 16) == 2
        assert int(limited_info["proposed"], 16) == 0
        assert int(limited_info["total_tx_size"], 16) == remaining_size
        assert remaining_size == independent_size + replacement_size < pool_limit
        assert int(limited_info["total_tx_cycles"], 16) == remaining_cycles
        assert (
            int(limited_after["pending"][replacement_hash]["ancestors_count"], 16) == 1
        )
        assert limited_client.get_tip_header()["hash"] == tip_hash

        # 6. U 与 R 无依赖；留下 R 后普通移除它，且重复移除不会改变空池。
        assert limited_client.remove_transaction(independent_hash) is True
        assert set(limited_client.get_raw_tx_pool(True)["pending"]) == {
            replacement_hash
        }
        for expected_removed in (True, False):
            assert (
                limited_client.remove_transaction(replacement_hash) is expected_removed
            )
            empty_pool = limited_client.get_raw_tx_pool(True)
            assert empty_pool["pending"] == {}
            assert empty_pool["proposed"] == {}
            empty_info = limited_client.tx_pool_info()
            for field in ("pending", "proposed", "total_tx_size", "total_tx_cycles"):
                assert int(empty_info[field], 16) == 0, field
        self.did_pass = True

    @classmethod
    def _create_committed_cells(cls):
        # A 被首笔用作 dep，B 用于长链，U 的资金与链条及 R 输入独立。
        source_capacity = cls.genesis_source["capacity"]
        cell_b_capacity = source_capacity - 2 * cls.CELL_A_CAPACITY - cls.TX_FEE
        assert cell_b_capacity > cls.CELL_A_CAPACITY

        split_transaction = {
            "version": "0x0",
            "cell_deps": [cls.always_success_dep],
            "header_deps": [],
            "inputs": [
                {
                    "previous_output": cls.genesis_source["out_point"],
                    "since": "0x0",
                }
            ],
            "outputs": [
                {
                    "capacity": hex(cls.CELL_A_CAPACITY),
                    "lock": cls._always_success_lock(),
                },
                {
                    "capacity": hex(cell_b_capacity),
                    "lock": cls._always_success_lock(),
                },
                {
                    "capacity": hex(cls.CELL_A_CAPACITY),
                    "lock": cls._always_success_lock(),
                },
            ],
            "outputs_data": ["0x", "0x", "0x"],
            "witnesses": [],
        }
        split_tx = cls.node.getClient().send_transaction(split_transaction)
        cls.Miner.miner_until_tx_committed(cls.node, split_tx)
        return split_tx, cell_b_capacity, split_transaction

    def _submit_ancestor_chain(
        self, connection, split_tx, capacity, *, tail_also_reads_a=False
    ):
        previous_out_point = {"tx_hash": split_tx, "index": "0x1"}
        chain_hashes = []
        deadline = time.monotonic() + 180

        for index in range(self.CHAIN_LENGTH):
            assert (
                time.monotonic() < deadline
            ), f"submitted only {index}/{self.CHAIN_LENGTH} ancestor transactions"
            # 容量场景让首尾都读 A。提高尾笔费率，使链首（含后代的费率）先于链尾被选中，
            # 一次逐出整条链，而不是只逐出尾笔；不依赖入池时间或哈希顺序。
            is_tail_reader = tail_also_reads_a and index == self.CHAIN_LENGTH - 1
            capacity -= self.TX_FEE * (10 if is_tail_reader else 1)
            cell_deps = [self.always_success_dep]
            if index == 0 or is_tail_reader:
                cell_deps.append(
                    {
                        "out_point": {"tx_hash": split_tx, "index": "0x0"},
                        "dep_type": "code",
                    }
                )

            transaction = self._build_transaction(
                inputs=[previous_out_point],
                output_capacity=capacity,
                cell_deps=cell_deps,
            )
            tail_hash = self._rpc_call(
                connection,
                "send_transaction",
                [transaction, "passthrough"],
                request_id=index,
            )
            chain_hashes.append(tail_hash)
            previous_out_point = {"tx_hash": tail_hash, "index": "0x0"}

        return chain_hashes, capacity

    @classmethod
    def _build_transaction(cls, inputs, output_capacity, cell_deps):
        return {
            "version": "0x0",
            "cell_deps": cell_deps,
            "header_deps": [],
            "inputs": [
                {"previous_output": out_point, "since": "0x0"} for out_point in inputs
            ],
            "outputs": [
                {
                    "capacity": hex(output_capacity),
                    "lock": cls._always_success_lock(),
                }
            ],
            "outputs_data": ["0x"],
            "witnesses": [],
        }

    @classmethod
    def _rpc_call(cls, connection, method, params, request_id=1):
        response = cls._rpc_response(connection, method, params, request_id)
        assert "result" in response, response
        return response["result"]

    @staticmethod
    def _rpc_response(connection, method, params, request_id=1):
        request = {
            "id": request_id,
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        connection.request(
            "POST",
            "/",
            body=json.dumps(request),
            headers={"Content-Type": "application/json"},
        )
        http_response = connection.getresponse()
        response = json.loads(http_response.read().decode("utf-8"))
        assert http_response.status == 200, response
        return response

    @classmethod
    def _create_always_success_node_path(cls):
        current = cls.CkbNodeConfigPath.CURRENT_TEST
        root = Path(get_project_root())
        spec_text = (root / current.ckb_spec_path).read_text(encoding="utf-8")

        system_cells_lock = "\n[genesis.system_cells_lock]"
        assert system_cells_lock in spec_text
        spec_text = spec_text.replace(
            system_cells_lock,
            "\n[[genesis.system_cells]]\n"
            'file = { file = "specs/cells/always_success" }\n'
            "create_type_id = false\n" + system_cells_lock,
            1,
        )

        bootstrap_lock = (
            "[genesis.bootstrap_lock]\n"
            'code_hash = "0x0000000000000000000000000000000000000000000000000000000000000000"\n'
            'args = "0x"\n'
            'hash_type = "type"'
        )
        assert bootstrap_lock in spec_text
        spec_text = spec_text.replace(
            bootstrap_lock,
            "[genesis.bootstrap_lock]\n"
            f'code_hash = "{cls.ALWAYS_SUCCESS_CODE_HASH}"\n'
            'args = "0x"\n'
            'hash_type = "data"',
            1,
        )

        issued_cell_lock = (
            'lock.code_hash = "0x9bd7e06f3ecf4be0f2fcd2188b23f1b9fcc88e5d4b65a8637b17723bbda3cce8"\n'
            'lock.args = "0xc8328aabcd9b9e8e64fbc566c4385c3bdeb219d7"\n'
            'lock.hash_type = "type"'
        )
        assert issued_cell_lock in spec_text
        spec_text = spec_text.replace(
            issued_cell_lock,
            f'lock.code_hash = "{cls.ALWAYS_SUCCESS_CODE_HASH}"\n'
            'lock.args = "0x"\n'
            'lock.hash_type = "data"',
            1,
        )

        generated_spec_path = root / cls.SPEC_PATH
        generated_spec_path.parent.mkdir(parents=True, exist_ok=True)
        generated_spec_path.write_text(spec_text, encoding="utf-8")
        return cls.CkbNodeConfigPath(
            current.ckb_config_path,
            current.ckb_miner_config_path,
            cls.SPEC_PATH,
            current.ckb_bin_path,
        )

    @classmethod
    def _copy_always_success_cell(cls, node):
        cells_dir = Path(node.ckb_dir) / "specs" / "cells"
        cells_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(
            Path(get_project_root()) / "source" / "contract" / "always_success",
            cells_dir / "always_success",
        )

    @classmethod
    def _find_always_success_dep(cls):
        genesis = cls.node.getClient().get_block_by_number("0x0")
        for transaction in genesis["transactions"]:
            for index, output_data in enumerate(transaction["outputs_data"]):
                digest = hashlib.blake2b(
                    bytes.fromhex(output_data[2:]),
                    digest_size=32,
                    person=b"ckb-default-hash",
                ).hexdigest()
                if "0x" + digest == cls.ALWAYS_SUCCESS_CODE_HASH:
                    return {
                        "out_point": {
                            "tx_hash": transaction["hash"],
                            "index": hex(index),
                        },
                        "dep_type": "code",
                    }
        raise AssertionError("always-success system cell not found in genesis")

    @classmethod
    def _genesis_always_success_source(cls):
        genesis = cls.node.getClient().get_block_by_number("0x0")
        candidates = []
        for transaction in genesis["transactions"]:
            for index, output in enumerate(transaction["outputs"]):
                if output["lock"] == cls._always_success_lock():
                    candidates.append(
                        {
                            "out_point": {
                                "tx_hash": transaction["hash"],
                                "index": hex(index),
                            },
                            "capacity": int(output["capacity"], 16),
                        }
                    )
        assert candidates, "always-success issued cell not found in genesis"
        return max(candidates, key=lambda candidate: candidate["capacity"])

    @classmethod
    def _always_success_lock(cls):
        return {
            "code_hash": cls.ALWAYS_SUCCESS_CODE_HASH,
            "hash_type": "data",
            "args": "0x",
        }

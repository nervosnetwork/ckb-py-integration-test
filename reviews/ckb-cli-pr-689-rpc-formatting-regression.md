# ckb-cli 异常 RPC 时间戳与 since 输出回归用例

## 导读

- **这个改动要做什么**：CLI 连接的 RPC 返回异常时间戳或交易输入锁定条件时，仍能打印响应并提示原值无效。
- **行为变化**：修复前，三类异常会让 CLI panic，另一个极大时间戳会被错误显示为 1970 年附近；修复后保留原值并给出明确的无效提示，正常值继续显示。
- **最怕出什么问题**：只验证进程没崩溃而遗漏错误日期、把 RPC 返回的错误当成格式化成功，或者使用 `--raw-data` 绕过被修复的路径。
- **能测到什么**：用户已确认使用真实 CLI 进程连接本地可控 HTTP JSON-RPC，验证 stdout、退出码和原始值对照；本轮完成五条用例、六个参数实例及其新旧对照。正常 timestamp 以 UTC 精确验证日期，异常输入同时验证 raw 和格式化路径。
- **测不到的**：本轮不证明真实 CKB 节点会产生异常值，也不证明交易有效、节点共识、钱包转账或服务恢复。header、sync state、banned address 等其他字段入口、relative/epoch/合法 timestamp since、YAML 输出尚未覆盖，测试树保留后续入口。

依据：[PR #689](https://github.com/nervosnetwork/ckb-cli/pull/689) 的描述、[固定 head 完整改动](https://github.com/nervosnetwork/ckb-cli/compare/d1e482b1318e42aadb6a89f7b2e33765e8d42763...fb72bd9c4ee777eed7ac762ce233fea68c225119)、[head 格式化实现和原有单测](https://github.com/nervosnetwork/ckb-cli/blob/fb72bd9c4ee777eed7ac762ce233fea68c225119/src/utils/rpc/primitive.rs)、[CLI RPC 入口](https://github.com/nervosnetwork/ckb-cli/blob/fb72bd9c4ee777eed7ac762ce233fea68c225119/src/subcommands/rpc.rs)。2026-11-17 用户先后确认 G1 用例、G2 首条代码标准，要求继续完成并自我 review；本轮遵循已确认范围，不修改 AGENTS.md。

## 需要你决定

无。本轮五条用例（六个实例）已获 G1/G2 确认；用户明确不修改 `AGENTS.md`。测试树中的其余入口保留为后续范围，本轮不计入覆盖。

## 用例

公共约定：每个实例使用随机 localhost 端口、临时 `CKB_CLI_HOME`、`TZ=UTC` 和 `CKB_CLI_BIN` 指定的二进制，CLI 命令带 `--local-only --output-format json`，单次进程超时 15 秒。`--local-only` 只关闭启动时的 alerts/network 探测，所测 RPC 命令仍通过 HTTP 请求本地端点。异常实例先用 `--raw-data` 验证原始合法 JSON 和 hex 值可读取，再关闭该选项检查真实格式化输出；断连、解析错误、超时和非零退出码均不算通过。每次调用还检查恰好产生一个新 HTTP RPC 请求、method 及 params；raw 交易查询的 params 为 `[hash, null]`，其他本轮查询为 `[hash]`。

`[x]` 只表示代码中存在规范的 `TEST-MAP`，与是否运行通过无关。本轮五条均已映射，六个 pytest 实例的执行结论见后文原生证据。代码为 [test_rpc_primitive_formatting.py](../suites/ckb_cli/tests/test_rpc_primitive_formatting.py)，不把其他已有测试重复计入本次覆盖。

<!-- TEST-CASES-BEGIN -->
| 用例 | 场景 | 预期结果 | 防止的问题 | 优先级 |
| --- | --- | --- | --- | --- |
| `CLI-RPC-689-01` | - [x] 本地 `get_block_median_time` 分别返回 `9000000000000000` 与 `18446744073709551615` 的 hex 编码，先读取 raw，再读取格式化输出 | 两个实例退出码均为 0，raw 保留原值，格式化分别输出 `9000000000000000 (invalid timestamp)` 与 `18446744073709551615 (invalid timestamp)` | 越界时 panic，或有符号转换回绕后误显示正常日期 | P1 |
| `CLI-RPC-689-02` | - [x] 本地 `get_block_median_time` 返回 `1750000000000` 毫秒，以 `TZ=UTC` 运行格式化查询 | 退出码为 0，输出精确为 `1750000000000 (2025-06-15 15:06:40 +00:00)` | 修复误伤合法时间戳，或把秒与毫秒混淆 | P1 |
| `CLI-RPC-689-03` | - [x] `get_transaction` 的结构合法，唯一输入的 `since` 为 `0x6000000000000000`，先读取 raw，再读取格式化输出 | 退出码为 0，raw 保留原值，`transaction.inputs[0].since` 精确为 `0x6000000000000000 (invalid since)` | 未知 metric 标志导致 CLI panic 或错误解读为合法锁定条件 | P1 |
| `CLI-RPC-689-04` | - [x] 同一交易响应结构中，输入 `since` 为 `0x40ffffffffffffff`，先读取 raw，再读取格式化输出 | 退出码为 0，raw 保留原值，字段精确为 `0x40ffffffffffffff (absolute timestamp(72057594037927935, invalid))` | timestamp since 的值超出可表示时间范围时 panic 或丢失原值 | P1 |
| `CLI-RPC-689-05` | - [x] 同一交易响应结构中，输入 `since=0x64`，执行格式化查询 | 退出码为 0，字段精确为 `0x64 (absolute block(100))` | 修复误伤正常 block since 的数值、类型或绝对标志 | P1 |
<!-- TEST-CASES-END -->

## 测试树

<!-- TEST-TREE-BEGIN -->
- RPC 响应经真实 CLI 输出
  - timestamp：get_block_median_time
    - hex 可被 RPC 类型读取，但时间不可表示
      - chrono 越界和 u64 最大值保留原值并显示 invalid：CLI-RPC-689-01 [primary] -> SPEC-01
    - 时间可表示
      - 毫秒值按 UTC 精确显示：CLI-RPC-689-02 [primary] -> SPEC-04
  - 交易输入 since：get_transaction
    - metric 标志无效
      - 原 hex 值加 invalid since：CLI-RPC-689-03 [primary] -> SPEC-02
    - metric 为 timestamp
      - 最大内部秒数超出时间范围并显式提示：CLI-RPC-689-04 [primary] -> SPEC-03
      - 合法 timestamp since：[pending] — 现有六实例没有此输入；后续从同一交易 fixture 补充，需单独确认新增范围
    - metric 为 block number
      - 绝对 block 100 保持原格式：CLI-RPC-689-05 [primary] -> SPEC-04
    - relative 标志与 epoch metric：[pending] — 现有六实例没有此输入；后续从 Since 分支确定代表向量
  - 其他字段入口
    - header.timestamp、sync_state.best_known_block_timestamp、banned_addresses 的 ban_until/created_at：[pending] — 尚未逐入口构造响应；后续从 types.rs 的 Timestamp 使用者扩展
  - 其他输出格式
    - YAML：[pending] — 当前只执行 JSON；后续沿用响应 fixture 验证 YAML 结果
<!-- TEST-TREE-END -->

## Spec

### SPEC-01：时间不可表示时保留数值并提示 invalid timestamp
- Condition: RPC 返回可被 Uint64 读取、但无法安全转换成本地时间的毫秒时间戳。
- Expected: CLI 完成输出，保留十进制原值并追加 ` (invalid timestamp)`。
- Observable: CLI 退出码为 0；JSON stdout 解码后等于明确的完整提示字符串。
- Basis: PR #689 的 “What is changed” 与固定 head 的 `test_out_of_range_timestamp_does_not_panic`；该单测明确涵盖 chrono 越界及 u64::MAX。
- Source: explicit
- Testing: required

### SPEC-02：未知 since metric 保留 hex 原值并提示 invalid since
- Condition: RPC 交易输入的 since 使用未定义 metric 标志 `0b11`。
- Expected: CLI 完成输出，字段为 `0x<原值> (invalid since)`。
- Observable: CLI 退出码为 0；交易响应对应字段精确匹配完整字符串。
- Basis: PR #689 的无效 metric 输出约定及固定 head 的 `test_invalid_since_does_not_panic`。
- Source: explicit
- Testing: required

### SPEC-03：timestamp since 越界时保留内部秒数及 absolute/relative 语义
- Condition: since 的 metric 为 timestamp，但内部秒数无法表示成本地时间。
- Expected: CLI 完成输出；绝对值示例格式为 `0x<原值> (absolute timestamp(<内部秒数>, invalid))`。
- Observable: CLI 退出码为 0；JSON 字段完整显示原 hex 值、absolute 和内部十进制秒数。
- Basis: PR #689 的 timestamp since 无效提示约定，以及固定 head 对 `0x40ffffffffffffff` 的明确预期。
- Source: explicit
- Testing: required

### SPEC-04：合法值保留原有显示规则
- Condition: RPC 返回合法毫秒 timestamp 或合法绝对 block since。
- Expected: 时间戳保留原毫秒值并显示本地日期与时区；block since 保留 hex、absolute、block 类型和十进制块数。
- Observable: UTC 下 `1750000000000` 精确显示为 `2025-06-15 15:06:40 +00:00`；`0x64` 显示 `absolute block(100)`。
- Basis: PR #689 明确要求 “Valid values are printed as before”；固定 head 单测给出合法日期与 block 示例。UTC 期望由公开 epoch 定义及独立日期换算确定。
- Source: explicit
- Testing: required

## 验证设计

- **独立预期**：异常提示字符串来自 PR 明确的外部约定，不调用产品格式化函数生成期望。since 低 56 位的最大值手算为 `2^56-1=72057594037927935`；`0x64=100`。合法时间按 `1750000000000 / 1000` 转为 UTC 秒，得到 `2025-06-15 15:06:40`，与产品 chrono 实现分离。
- **实际入口与新观察**：本地 HTTP 端点仅提供响应数据，不替 CLI 生成预期显示字符串；真实二进制读取响应并经过 RPC 类型转换、Serialize 和 JSON stdout 输出。每次采集新进程的退出码、stdout、stderr，并检查实际到达的 RPC method。
- **验证层级**：这是“真实 CLI + 可控 RPC 响应”的进程级回归。mock 响应只解决异常输入的可达性；通过不等于异常交易能在真实链上成立。`--raw-data` 成功只能作为输入有效及绕过路径对照，不能代替格式化断言。
- **为何不复用其他用例作为覆盖**：`test_sync_state_by_ckbcli.py` 只检查正常同步字段；`test_ckbcli_bugfix_200.py` 只检查正常交易费用；`test_panic_send_tx.py` 向 CKB 节点发送异常 since，没有读取 CLI 格式化响应；PR #150 的 API server 用例测试认证和转账容量解析，入口不同。
- **可复用代码**：沿用 PR #150 的 pytest 目录、`CKB_CLI_BIN` 选版、临时 CLI home 和随机端口方式。现有 `framework/helper/ckb_cli.py` 固定调用 `source/ckb-cli`，不直接支持本轮选版；`dev_node`/API server fixture 会启动无关的真实节点与钱包服务。本轮只为两种 RPC 响应增加最小 HTTP fixture，采用仓库已有 `ThreadingHTTPServer` 写法。
- **实现与映射**：五条用例各有一个 TEST-MAP，均位于定义或 decorator 上方，并包含编号中文 docstring 和对应代码块注释。两个非法 timestamp 保持参数化，两个非法 since 按不同观察结果拆为独立函数，合计仍为六个实例。合法 timestamp 已改为固定 UTC 的完整字符串断言。

## 独立审查与检查

独立 B 设计审查已完成：原生子会话 `/root/pr689_design_review` 以 `fork_turns: none` 启动，读取原始 PR、固定源码、项目规则、设计与初始草稿，结论为本轮五条 Case / 六实例设计通过，无需处理的设计意见。详见 [B 输入、结论和边界](../reports/ckb-cli-pr-689/design-review.md)。用户随后明确确认 G1/G2。该审查限于设计，不表示独立核验了最终实现覆盖或历史执行。

`python3 /Users/sunchengzhu/project/ai-test-agent/scripts/check_test_design.py --root <本工作树> --review reviews/ckb-cli-pr-689-rpc-formatting-regression.md --json`：结构检查退出 0，五条 Case 与四条 Spec 的关系有效，无 errors/warnings；四个明确的 pending 分支保留为后续范围。[最终检查输出](../reports/ckb-cli-689-final/design-check.json)。

同参数运行 `check_test_map.py --require-complete`：退出 1，本轮 `5/5` 映射，无本次 marker mismatch、孤立或重复 ID；另有 28 项其他既有 review 的勾选差异导致失败。[最终检查输出](../reports/ckb-cli-689-final/map-check.json)。不改动无关 review 或检查器来消除此基线。映射只表示关联，不表示运行通过或断言已证明行为。

## 执行证据

独立新旧对照包含本文件的五条 Case、六个原生 pytest 实例。两版复用 G2 已记录的 Rust `1.95.0`、`cargo build --locked --release` 构建及独立保存的二进制；源码 checkout 无 tracked/untracked 改动。[旧构建](../reports/ckb-cli-689-g2-build-base/execution.json)、[新构建](../reports/ckb-cli-689-g2-build-head/execution.json) 均退出 0；[旧身份记录](../reports/ckb-cli-689-g2-identity-base/execution.json) 和 [新身份记录](../reports/ckb-cli-689-g2-identity-head/execution.json) 绑定二进制摘要、实际 `--version` 输出与构建 receipt。该轮测试声明这些记录及二进制为输入，并核对二进制摘要与身份记录一致。

执行由 bundled `run_with_evidence.py --junit` 包装，实际 native 命令为 `/usr/bin/env CKB_CLI_BIN=<对应二进制> <现有 venv>/bin/python -m pytest -vv -s -o addopts= suites/ckb_cli/tests/test_rpc_primitive_formatting.py --junitxml=<新建 XML>`。完整 argv/cwd、产品源提交和声明输入摘要在 receipt 中；JUnit 与日志位于同目录。

- [旧版 receipt](../reports/ckb-cli-689-final-base/execution.json)、[JUnit](../reports/ckb-cli-689-final-base/native-results.xml)、[日志](../reports/ckb-cli-689-final-base/execution.log)：源提交 `d1e482b1318e42aadb6a89f7b2e33765e8d42763`，pytest 与 wrapper 均退出 1，原生结果为 **4 failed、2 passed、0 errors、0 skipped**。四个异常实例的 raw 查询均成功；格式化 chrono 越界 timestamp、非法 metric since、越界 timestamp since 时各以 panic 退出 101；u64 最大值的格式化调用虽退出 0，却误显示 `1969-12-31 23:59:59.999 +00:00`。两个合法值完整格式断言均通过，故四个失败均对应已设计的异常行为。
- [新版 receipt](../reports/ckb-cli-689-final-head/execution.json)、[JUnit](../reports/ckb-cli-689-final-head/native-results.xml)、[日志](../reports/ckb-cli-689-final-head/execution.log)：源提交 `ccca1c9c37e58919619e9ea0e421e66228af6f18`，pytest 与 wrapper 均退出 0，原生结果为 **6 passed、0 failed、0 errors、0 skipped**。四个异常值保留原值并精确显示规定提示；正常 UTC 时间戳、正常绝对块数 since 保留完整格式。

两版 `inputs_unchanged=true`，共同测试文件、pytest.ini、requirements.txt 摘要一致；仅产品二进制及对应构建/身份记录不同。运行环境为 Python `3.10.16`、pytest `7.3.2`；时区在测试进程中固定 UTC。没有 xfail、跳过或反转旧版断言。报告放在忽略的 `reports/`；这些结果只覆盖当前六实例，不计入测试树中尚未执行的其他入口。

此前无 receipt 的草稿终端观察不作为本次凭证；G2 首条的独立 [旧记录](../reports/ckb-cli-689-g2-base/execution.json) 和 [新记录](../reports/ckb-cli-689-g2-head/execution.json) 保留供核对当时获确认的代码标准。

## 自我 review

- 逐项核对五条 Case 的输入、raw 基线、真实 CLI 新请求、退出码及完整字段断言；确认五个唯一 TEST-MAP、中文步骤和代码块编号一致，原生参数记录数为六。日期期望通过独立 UTC 换算核对，since 内部最大秒数为 `2^56-1`；不使用产品函数生成期望。
- 复查 fixture 的随机端口、临时 CLI home、单进程 15 秒超时和 finally 中 HTTP server/thread 清理；失败、超时和解析错误不会被吞掉，也没有把 raw 成功替代格式化断言。每次必须新增一个正确 method/params 的 RPC 请求。
- 补充静态检查发现并修正了 helper 的参数断言：raw `get_transaction` 的实际调用含空 verbosity，必须匹配 `[hash, null]`，不能统一匹配 `[hash]`。修正后重跑完整两版；最终失败均来自产品格式化行为。补充检查者复核修正成立；该检查限于静态代码，不作为完整 B 实现覆盖或独立执行认证。
- 核对 receipt/JUnit、产品提交、二进制身份和共同输入摘要；最终测试无 errors/skips，旧版四个失败的来源明确。`black --check` 与 `git diff --check` 退出 0；设计/映射结果见前节，历史 28 项差异如实保留。

## 2026-11-17 最新组合构建复测

本节为拆分前的历史联合记录；PR #150 当前范围和验证见文末。

用户要求更新 CLI 二进制并一起重跑 #689/#690/#691。最新 `develop=e5b77200bc6e3f8f429e002d4c2d3173fb7fe884` 已含 #689、#691 和 #686；将仍未合入的 #690 最新 head `1778af7e600280abb98a74370ce466ba9b5074c8` 合并后，本地测试产品提交为 `8ceebb956b7d66ccdcd7c63f0563ad1f3e3a0089`。

同一份最新 CLI 执行整个 `suites/ckb_cli/tests`：[联合 receipt](../reports/pr150-latest/execution.json)、[JUnit](../reports/pr150-latest/native-results.xml)、[日志](../reports/pr150-latest/execution.log) 为 **34 passed、0 failed、0 errors、0 skipped**，pytest 与 wrapper 均退出 0，`inputs_unchanged=true`。其中本文件六实例全部通过；#690 为 24 个、#691 的 API 与 CLI 为 4 个。本文件代码与此前独立对照一致，异常响应仍由本地 HTTP fixture 注入。

[构建](../reports/pr150-latest-build/execution.json) 与 [二进制身份](../reports/pr150-latest-identity/execution.json) 绑定最新源提交和实际版本/摘要；合并过程、运行入口和 #691 fixture 的认证兼容调整详见 [#691 最新组合复测](ckb-cli-pr-691-api-transfer-regression.md#2026-11-17-最新组合构建复测)。本轮联合回归与上文固定父/头的独立对照分别保留。

## 拆分 690 后的当前范围

PR #150 当前只包含 #689 和 #691，共八条 Case、十个实例；#690 的八条认证 Case、二十四个实例及其 review 移入独立补充 PR。`make test-ckb-cli-api` 显式选择保留的三个测试文件，认证用例不会随该入口执行。本文五条 Case、六实例的输入、完整输出断言和 TEST-MAP 均保持原样。

测试分支已基于上游 main `9adeb1601280dc63b6c5c93ae0a821de08c5e5f0` 整理。使用未合入 #690 的 CKB CLI develop `7d17138c551bec3ee37a09b9cd5e58b4a934e539`，通过 [构建记录](../reports/split690-develop-build/execution.json)、[身份记录](../reports/split690-develop-identity/execution.json) 和 [make 入口执行记录](../reports/split690-pr150/execution.json) 验证：**10 passed、0 failed、0 errors、0 skipped**，退出 0，`inputs_unchanged=true`；本文件六实例全部通过。源码未额外叠加 #690 或产品测试补丁。

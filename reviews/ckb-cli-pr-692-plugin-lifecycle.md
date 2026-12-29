# ckb-cli PR #692 插件停用与进程清理用例

## 导读

- **这个改动要做什么**　让停用的插件在下次启动时仍可管理，同时停止注册其运行时角色。CLI 在停用、卸载或读完配置时回收相应的插件进程。
- **行为变化**　停用状态会同时反映在插件列表、交互帮助和后台进程上。安装及重启时读取配置所启动的临时进程，在回复后结束。
- **最怕出什么问题**　列表显示停用或卸载成功时，插件的命令仍注册或进程还活着。反复启动 CLI 时，配置探测进程不断积累。
- **能测到什么**　用例面向默认 Ubuntu 22.04/Python 3.10 环境，使用隔离的 `CKB_CLI_HOME`、`--local-only` 和最小插件观察帮助、列表及进程退出。
- **范围**　覆盖正常 daemon、自定义子命令和配置探测。其他运行时角色和异常响应的继续分析入口见测试树。

用例按 ckb-cli PR #692 的 base `523c33d01a18daec8356e329fc49bda16289cbf2` 和 head `4927b409eca82a3e768e0b774bb47cf35be48025` 设计。 [PR #692](https://github.com/nervosnetwork/ckb-cli/pull/692) · [固定版本的插件协议文档](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/docs/Plugin.md)

## 需要你决定

无。

## 用例

每例使用独立临时 HOME 和固定 PR head 构建的真实 ckb-cli。正常 daemon 测试夹具只声明一个与内建命令不重名的自定义子命令。它在启动时记录进程身份，在回答 `get_config` 前记录请求，事件按 CLI 会话隔离。配置探测由 `get_config` 事件识别。活动 daemon 在 `plugin list` 返回后仍应是独立于探测进程的存活子进程。inactive 会话若在配置探测以外记录到夹具启动，即使额外进程已经结束，也判为启动了 daemon。

通过 `plugin install --binary-path <fixture>` 安装夹具，inactive 用例追加 `--inactive`。`plugin deactive` 和 `plugin uninstall` 都用 `--name <fixture-name>`。默认 Linux 环境的安装文件为 `$CKB_CLI_HOME/plugins/<fixture-name>.bin`，停用文件位于其下的 `inactive/` 目录。

用交互会话中的新 `plugin list` 响应确认 CLI 仍可用。每次等候命令响应至多 10 秒，操作成功后等候已识别子进程回收至多 5 秒。预期没有 daemon 的场景从新会话列表和帮助返回起观察 5 秒。需要观察回收时，夹具在 stdin 关闭后仍保持空闲，自行退出上限超过从进程启动到最后一次断言的整个用例时间预算。按 CLI 会话、父进程、PID 和启动时间标识原进程。回收要求该进程身份从系统进程表消失，僵尸进程仍算存在。用例最后只清理本次启动的进程组。

<!-- TEST-CASES-BEGIN -->
| 用例 | 场景 | 预期结果 | 防止的问题 | 优先级 |
| --- | --- | --- | --- | --- |
| `CLI-PLUGIN-692-01` | - [x] 安装 active 插件后新开交互 CLI，确认列表为 active、帮助列出自定义命令且 daemon 存活。停用后用同一 HOME 再新开 CLI，查询列表和帮助。 | 列表显示 `is_active: false`，帮助仍列出内建命令但无自定义命令。新会话有配置探测事件，观察窗口内无 daemon 启动。 | 停用插件在重启时重新注册命令或启动 daemon。 | P1 |
| `CLI-PLUGIN-692-02` | - [x] 确认 active 插件的 daemon 正在运行，在同一交互会话执行 `plugin deactive`。 | 列表显示 inactive，文件移入 inactive 目录。CLI 仍存活时，停用前识别的 daemon PID 已回收。 | 状态切到停用后，原 daemon 还在后台。 | P1 |
| `CLI-PLUGIN-692-04` | - [x] 确认 active 插件的 daemon 正在运行，在同一交互会话直接执行 `plugin uninstall`。 | 列表中已无该插件，active 和 inactive 目录均无安装文件。CLI 仍存活时，卸载前识别的 daemon PID 已回收。 | 卸载删除文件后遗留运行中的 daemon。 | P1 |
| `CLI-PLUGIN-692-03` | - [x] 在持续运行的交互会话执行 `plugin install --inactive`，夹具回复 `get_config` 后继续空闲等待。 | 安装成功并可查询到 inactive 插件，CLI 仍存活时该次配置探测 PID 已回收。 | 安装后遗留配置探测进程。 | P1 |
| `CLI-PLUGIN-692-05` | - [x] 安装 inactive 插件后结束该会话，再用同一 HOME 启动新 CLI 并查询插件列表。新会话的夹具回复配置后继续空闲等待。 | 新 CLI 列出该插件且 `is_active: false`，本次启动的配置探测 PID 在该 CLI 仍存活时已回收。 | 每次启动时为读取已安装插件配置而残留进程。 | P1 |
<!-- TEST-CASES-END -->

## 测试树

<!-- TEST-TREE-BEGIN -->
- 插件停用与进程清理
  - 启动时加载 inactive 插件
    - 列表保留停用记录，同时省略自定义命令和 daemon：CLI-PLUGIN-692-01 [primary] -> SPEC-01
  - 活动 daemon 的回收
    - 停用后文件转入 inactive，已识别的 daemon 结束：CLI-PLUGIN-692-02 [primary] -> SPEC-02
    - 直接卸载后列表和文件均移除，已识别的 daemon 结束：CLI-PLUGIN-692-04 [primary] -> SPEC-02
  - 配置探测进程的回收
    - 安装阶段读完配置并回收临时进程：CLI-PLUGIN-692-03 [primary] -> SPEC-03
    - 启动阶段读完已安装插件的配置并回收临时进程：CLI-PLUGIN-692-05 [primary] -> SPEC-03
  - 其余路径
    - [unanalysed] keystore、indexer 和 callback — 后续从各自的公开命令和可观察结果补充
    - [unanalysed] 已停用插件重新启用 — 后续从 `plugin active` 和新会话的命令与 daemon 观察补充
    - [unanalysed] 配置解析失败后的回收 — 后续从返回完整的错误响应、命令诊断和探测进程退出补充
    - [unanalysed] 过期 daemon 句柄 — 后续先确认能够从公开 CLI 到达的路径
<!-- TEST-TREE-END -->

## Spec

### SPEC-01：停用插件不占用运行时角色
- Condition: 声明顶层子命令与 normal daemon 的插件已证实在 active 状态注册命令和启动 daemon，随后经 `plugin deactive` 保存在 `plugins/inactive/`。
- Expected: 新启动的 ckb-cli 保留其可见状态，但不注册子命令，也不启动 daemon。
- Observable: 安装后新开的 active 会话中，列表显示 `is_active: true`，`help` 列出自定义命令且 daemon 存活。停用后新开的会话中，`plugin list` 显示 `is_active: false`，`help` 列出同一内建命令，且省略自定义命令。事件中可识别本次配置探测，观察窗口内无 daemon 启动。
- Basis: [inactive 插件过滤规则](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L72-L119) · [交互帮助的注册入口](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/interactive.rs#L119-L131)。
- Source: explicit
- Testing: required

### SPEC-02：停用或卸载时回收活动 daemon
- Condition: normal daemon 插件且其子进程已启动，用户在同一 CLI 会话执行 `plugin deactive` 或 `plugin uninstall`。
- Expected: 停用或卸载成功后，原 daemon 在限定观察时间内回收，CLI 仍可用。停用保留 inactive 记录和文件，卸载移除记录及文件。
- Observable: 原 daemon 进程在 CLI 存活时已消失，新的 `plugin list` 和安装路径符合对应操作。
- Basis: [停用与卸载入口](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L340-L441) · [终止与回收子进程规则](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L920-L939)。
- Source: explicit
- Testing: required

### SPEC-03：配置探测进程在返回后结束
- Condition: CLI 安装或启动时加载插件，插件返回合法配置后仍空闲等待。
- Expected: ckb-cli 在配置请求结束后终止并回收临时进程。
- Observable: 当前 CLI 列出目标插件，此次配置请求有记录且对应子进程已回收，CLI 主进程仍可处理下一条命令。
- Basis: [启动扫描并查询配置](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L125-L162) · [安装入口](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L410-L434) · [探测后的回收规则](https://github.com/nervosnetwork/ckb-cli/blob/4927b409eca82a3e768e0b774bb47cf35be48025/src/plugin/manager.rs#L1143-L1155)。
- Source: explicit
- Testing: required

## 验证设计

- **独立预期**　预先固定夹具的插件名、唯一子命令和期望的文件路径。根据公开的停用、卸载和配置读取规则，检查可见状态、文件和进程。夹具只通过公开协议返回配置，并向独立事件文件记录观察数据。
- **实际入口与新观察**　运行真实 `ckb-cli --local-only`，通过交互命令进入正式的安装、停用、卸载和列表路径。交互帮助在会话启动时生成，安装后和停用后各新开一个会话检查帮助正文。在用例收尾前检查子进程的实际退出，并用新的列表请求确认 CLI 仍可响应。
- **验证边界**　证明默认环境下的本地 CLI 状态和直接子进程生命周期。读完配置指收到一条可解析的响应。永久不返回配置、插件自行派生子孙进程和跨平台行为属于不同验证范围。

## 独立设计复核

原有三条设计记录了独立评审对 active 基线、CLI 存活、进程清理身份和会话事件隔离的意见。本轮保留这些验证要求，并补充直接卸载和启动加载两条路径。

本轮独立评审核对了全部五条用例和固定版本源码。已根据意见明确两次新建交互会话、将回收断言限定在实际观察窗口，并通过进程身份和夹具存活上限排除僵尸进程与自行退出。修订稿复核通过。

## 执行验证

使用 ckb-cli `2.0.0 (4927b40)` 在本地 macOS ARM64 运行全部 5 条用例，结果为 `5 passed`，pytest 和证据工具均以 `0` 退出。默认 Ubuntu 环境尚待执行。 [用例代码](../suites/ckb_cli/tests/test_plugin_lifecycle.py) · [本地运行记录](../reports/ckb-cli-692/execution.json)

从测试仓库根目录运行，将二进制路径替换为待测构建。

```sh
CKB_CLI_BIN=/path/to/ckb-cli python -m pytest -q -o addopts= suites/ckb_cli/tests/test_plugin_lifecycle.py
```

结构检查通过，本设计的 5 条用例均有 `TEST-MAP`。PR #152 分支的全仓映射检查因其他文档已有的 28 处勾选与映射不一致而返回 `1`。

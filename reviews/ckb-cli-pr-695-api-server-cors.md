# ckb-cli API Server 来源白名单验收用例

## 导读

- **这个改动要做什么**　启动签名服务时，只有明确列入白名单的网页来源可以通过服务端的来源检查。
- **行为变化**　签名模式由允许任意来源改为默认拒绝带 `Origin` 的请求。显式配置后允许指定来源，未携带 `Origin` 的本地客户端继续可用。无私钥模式保留原有查询兼容性。
- **最怕出什么问题**　默认配置意外放行，或开启白名单后匹配范围超过配置值。也要防止合法查询、浏览器预检和本地客户端受到影响。
- **能测到什么**　项目根目录没有 `AGENTS.md` 中的用例偏好，本次采用 Python 黑盒集成测试，通过真实 CLI 进程和本地 dev 节点观察启动结果、HTTP 响应及只读余额查询。
- **验证范围**　本轮验证 CLI 参数和服务端 HTTP 策略。浏览器对回环地址的额外限制、客户端认证以及签名与交易提交各有独立入口。

本设计固定 ckb-cli PR head `5df02a7cbb67259e99eff7d064ce3861c2ade917`，集成测试分支从 `origin/main` 的 `40a62da75597b107a249f80e3c5b445fc6f7b017` 创建。上游 macOS 集成测试的 `ApiServerOrigins` 在读取 HTTP 响应时遇到连接重置并失败，尚无本地证据判定失败原因。 [Acceptance #1759](https://github.com/nervosnetwork/acceptance-internal/issues/1759) · [ckb-cli PR #695](https://github.com/nervosnetwork/ckb-cli/pull/695) · [上游 macOS 集成测试](https://github.com/nervosnetwork/ckb-cli/actions/runs/45567828040/job/139046852586)

## 需要你决定

无。

## 用例

使用固定版本的 ckb-cli 和 CKB v0.210.0，按仓库 v210 dev 模板启动隔离节点及 indexer。每个服务使用本地动态端口和独立 `CKB_CLI_HOME`。签名场景使用临时生成的无资金测试密钥。HTTP POST 统一调用只读 `get_capacity_by_address`，查询已用节点确认无 live cell 的有效测试地址。签名场景先用合法 `Host` 且省略 `Origin` 的请求确认服务可用。

`OPTIONS` 发正常 CORS 预检，声明 `POST` 和 `content-type`，请求体为空。POST 使用合法 JSON-RPC 和 `application/json`。表中“查询成功”要求 HTTP 200、匹配的请求 id、无 JSON-RPC 错误且 `total/immature/dao` 都为 0。来源拒绝和 Host 拒绝都要求 HTTP 403，诊断分别标识 `Origin of the request` 和 `Host header`，来源拒绝响应无 `Access-Control-Allow-Origin`。预检通过要求 HTTP 200，在相应头字段的逗号分隔列表中找到 `POST` 和 `content-type`，头名称按大小写不敏感匹配。回显来源要求恰好一个 `Access-Control-Allow-Origin` 值且与本次请求值一致。

<!-- TEST-CASES-BEGIN -->
| 用例 | 场景 | 预期结果 | 防止的问题 | 优先级 |
| --- | --- | --- | --- | --- |
| `CLI-CORS-1759-01` | - [x] 带私钥、未配置白名单，先用无 `Origin` 的只读 POST 查询，再分别用外部来源、`null` 和本服务来源发预检和只读 POST。 | 无 `Origin` 时查询成功且无允许来源响应头，其余变体的预检及 POST 均返回来源拒绝。 | 默认配置放行带来源的请求，或阻断无 Origin 客户端。 | P0 |
| `CLI-CORS-1759-02` | - [x] 重复指定 `--allowed-origin` 配置一个含非默认端口的 HTTP 来源和一个 HTTPS 来源，分别发预检和只读 POST。 | 两个来源各自通过预检、查询成功，两种响应均回显本次允许的来源。 | 重复选项只保留一个值、漏支持 HTTP 或 HTTPS，或白名单允许预检却阻断实际请求。 | P0 |
| `CLI-CORS-1759-03` | - [x] 已确认白名单正例可用，改用 scheme、子域或端口与白名单不一致的来源，以及未列入的 `null` 和本服务来源。 | 每个变体的预检及只读 POST 均返回来源拒绝。 | 开启白名单时误允许近似来源或隐式放行。 | P0 |
| `CLI-CORS-1759-04` | - [x] 已确认一个合法 `Origin` 的只读 POST 可用，在同一个请求中再加一个未列入的独立 `Origin` 头。 | POST 返回来源拒绝。 | 服务只取第一个来源，而忽略重复头。 | P1 |
| `CLI-CORS-1759-05` | - [x] 省略 `Origin`，在签名模式分别使用监听地址、同端口的 `localhost` 和自定义 `Host` 查询，再用同一自定义 `Host` 查询无私钥服务。 | 签名模式下两个本地 `Host` 的查询成功，自定义 `Host` 返回 HTTP 403 和 Host 拒绝。无私钥模式下自定义 `Host` 查询成功。 | Host 限制漏拦截、误拦本地客户端或误用于无私钥服务。 | P1 |
| `CLI-CORS-1759-06` | - [x] 不配置私钥和白名单，分别使用任意外部来源和 `null` 发预检和只读 POST。 | 两个来源各自通过预检、查询成功，两种响应均回显本次来源。 | 签名模式的限制误用于无私钥服务。 | P1 |
| `CLI-CORS-1759-07` | - [x] 带有效私钥，分别把含路径、尾部斜杠、通配符、显式默认端口、`null`、非 HTTP(S) 或 IPv6 的值传给 `--allowed-origin`。 | CLI 非零退出，诊断指向来源参数，退出后端口无监听。 | 配置接受非规范来源，或把通配值当作有效白名单。 | P1 |
| `CLI-CORS-1759-08` | - [x] 用合法来源和有效私钥确认服务能启动，保留相同来源配置，仅移除 `--privkey-path` 后重新启动。 | CLI 非零退出，诊断指出缺少 `--privkey-path`，退出后端口无监听。 | 运维以为无私钥模式已启用来源白名单。 | P1 |
<!-- TEST-CASES-END -->

## 测试树

<!-- TEST-TREE-BEGIN -->
- 带私钥的服务
  - 默认配置下保留无 Origin 客户端并拒绝带 Origin 的请求：CLI-CORS-1759-01 [primary] -> SPEC-01
  - 已配置来源白名单
    - 两个精确来源各自通过预检和查询：CLI-CORS-1759-02 [primary] -> SPEC-02
    - 白名单外的来源在预检和查询时都被拒绝：CLI-CORS-1759-03 [primary] -> SPEC-02
    - 同一请求出现允许来源和第二个来源时拒绝：CLI-CORS-1759-04 [primary] -> SPEC-03
  - Host 检查
    - 本地 Host 可查询，其他 Host 被拒绝：CLI-CORS-1759-05 [primary] -> SPEC-04
- 无私钥服务
  - 任意外部来源和 null 可预检和查询：CLI-CORS-1759-06 [primary] -> SPEC-05
  - 保持原有 Host 兼容性：CLI-CORS-1759-05 [ref] -> SPEC-04
- CLI 白名单配置
  - 接受规范的 HTTP 和 HTTPS 来源：CLI-CORS-1759-02 [ref] -> SPEC-06
  - 非规范来源导致启动失败：CLI-CORS-1759-07 [primary] -> SPEC-06
  - 有来源参数但无私钥参数导致启动失败：CLI-CORS-1759-08 [primary] -> SPEC-07
<!-- TEST-TREE-END -->

## Spec

### SPEC-01：默认关闭签名服务的网页来源访问

- Condition: 指定 `--privkey-path`，没有任何 `--allowed-origin`。
- Expected: 拒绝所有带 `Origin` 的请求，继续处理不带 `Origin` 的合法请求。
- Observable: 来源拒绝响应和无 Origin 的成功查询。
- Basis: [API Server 固定版本文档](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/docs/API-Server.md#L21-L23)。
- Source: explicit
- Testing: required

### SPEC-02：逐个匹配配置中的精确来源

- Condition: 签名服务以重复的 `--allowed-origin` 配置多个 HTTP(S) 来源。
- Expected: 每个精确的跨域来源均可通过预检和实际请求，来源清单以外的请求被拒绝。
- Observable: 预检响应允许的方法、请求头和来源，POST 响应的来源和查询结果，或来源拒绝。
- Basis: [API Server 来源规则](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/docs/API-Server.md#L21) · [上游预检和拒绝断言](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/test/src/spec/api_server.rs#L50-L81)。
- Source: explicit
- Testing: required

### SPEC-03：签名服务拒绝同时携带允许和未允许来源的请求

- Condition: 一个签名服务请求携带两条独立的 `Origin` 头，其中一条在白名单内。
- Expected: 整个请求被拒绝。
- Observable: 来源拒绝响应。
- Basis: [上游重复头拒绝断言](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/test/src/spec/api_server.rs#L59-L64)。
- Source: explicit
- Testing: required

### SPEC-04：签名服务限制 HTTP Host

- Condition: 服务绑定到 `127.0.0.1`，分别启用和关闭私钥。
- Expected: 签名模式接受绑定地址或同端口的 `localhost`，拒绝其他 `Host`。无私钥模式保留原有 Host 兼容性。
- Observable: 切换模式与 Host 得到成功查询或 HTTP 403 的 Host 拒绝响应。
- Basis: [API Server Host 规则](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/docs/API-Server.md#L23) · [签名模式专属 Host 限制](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/src/subcommands/api_server.rs#L155-L162) · [jsonrpc-server-utils 18.0.0 的 Host 列表更新](https://docs.rs/jsonrpc-server-utils/18.0.0/src/jsonrpc_server_utils/hosts.rs.html)。
- Source: explicit
- Testing: required

### SPEC-05：无私钥模式保留原有 CORS 行为

- Condition: 服务未配置 `--privkey-path` 和 `--allowed-origin`。
- Expected: 保持兼容普通跨域来源及 `null`，两者均可预检和查询。
- Observable: 成功的预检和余额查询，响应中的允许来源与请求一致。
- Basis: [API Server 无私钥模式说明](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/docs/API-Server.md#L23) · [固定版本 CORS 依赖的响应规则](https://docs.rs/jsonrpc-server-utils/18.0.0/jsonrpc_server_utils/cors/fn.get_cors_allow_origin.html)。
- Source: explicit
- Testing: required

### SPEC-06：仅接收浏览器规范序列化的 HTTP(S) 来源

- Condition: 签名服务启动参数包含 `--allowed-origin`。
- Expected: 接受精确的 HTTP(S) 来源值，拒绝表中列出的非规范或不支持的值。
- Observable: 合法列表对应服务启动并可查询，非法值对应 CLI 诊断和非零退出。
- Basis: [API Server 来源格式和 IPv6 限制](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/docs/API-Server.md#L21)。
- Source: explicit
- Testing: required

### SPEC-07：来源参数依赖私钥参数

- Condition: 传入有效的 `--allowed-origin` 值，省略 `--privkey-path`。
- Expected: CLI 拒绝该组合。
- Observable: CLI 诊断指出私钥参数必需，进程非零退出。
- Basis: [PR 命令行参数契约](https://github.com/nervosnetwork/ckb-cli/blob/5df02a7cbb67259e99eff7d064ce3861c2ade917/src/subcommands/api_server.rs#L64-L74) 明确声明参数依赖。
- Source: explicit
- Testing: required

## 验证设计

- **独立预期**　按文档写死允许与拒绝的输入类别，允许来源的响应头应等于测试指定的完整值。通过 dev 节点 indexer 确认查询地址没有 live cell，据此预期余额三项为 0。按上游用例和固定版本 HTTP 依赖区分 Origin 与 Host 的 403，匹配诊断关键字即可。 [HTTP 依赖的错误响应](https://docs.rs/jsonrpc-http-server/18.0.0/src/jsonrpc_http_server/response.rs.html)
- **实际入口与新观察**　运行真实 `ckb-cli server` 子命令，等待 indexer 就绪并用成功的只读请求确认 API 可用。每次发送新请求，单次 HTTP 超时 5 秒，就绪总限时 30 秒。白名单负例在同一进程的正例基础上改变一个输入。重复头用能保留两条字段的 HTTP/1.1 客户端。按 HTTP 消息的边界读取响应，连接重置、超时或响应截断均作为失败处理。
- **CLI 启动失败**　用同一二进制成功启动合法配置作为对照。负例在空闲端口上限时运行，检查子进程的退出码、参数诊断和退出后端口状态。启动超时或节点故障作为前置失败。
- **证明边界**　真实 CLI、真实 dev 节点及只读 HTTP 响应能验证参数和服务端准入。浏览器兼容性、客户端身份验证与资金状态没有运行证据。本轮执行针对固定 PR head，复用 pytest 和仓库 v210 模板，通过二进制路径指定构建版本。
- **独立评审**　评审者直接核对了 issue、固定版本源码和设计，复核确认可以进入 G1。根据意见补齐了两种来源协议和无私钥 Host 对照，收紧了启动失败的可观察断言，并修正了引用位置。

## 执行验证

在 macOS arm64 上使用 ckb-cli `2.0.0 (5df02a7)` 和 CKB `0.210.0 (2592ddf)` 执行全部用例。8 条设计展开为 14 个 pytest 测试项，其中 `CLI-CORS-1759-07` 有 7 个独立参数变体。运行结果为 `14 passed in 13.13s`，pytest 和证据工具的退出码均为 `0`。 [用例代码](../suites/ckb_cli/tests/test_api_server_cors.py) · [本地运行记录](../reports/acceptance-1759/execution.json) · [JUnit 结果](../reports/acceptance-1759/native-results.xml)

复跑时从测试仓库根目录执行下列命令，将二进制路径替换为待测构建。

```sh
CKB_CLI_BIN=/path/to/ckb-cli CKB_TEST_BINARY=/path/to/ckb \
  python -m pytest -q -o addopts= suites/ckb_cli/tests/test_api_server_cors.py
```

结构检查通过，本设计的 8 条用例均有 `TEST-MAP`，勾选状态一致。映射检查器同时报告仓库其他设计中已有的 28 处勾选与映射不一致，退出码为 `1`。

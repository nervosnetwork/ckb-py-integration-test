# ckb-cli API 服务认证回归用例

## 导读

- **这个改动要做什么**：避免本机浏览器中的网页绕过用户意愿，调用钱包 API 签名并发送转账。
- **行为变化**：旧服务不要求认证；最新 #690 源码要求带私钥启动时提供合法 token。配置 token 后，普通请求必须携带匹配的 Bearer 认证头，否则返回 HTTP 401；无认证的预检请求仍可通过，但不能执行转账。最新源码允许无私钥、无 token 启动且不认证请求，与原审阅预期和仍未同步的 PR 描述有差异，见下方待决项。
- **最怕出什么问题**：看到了 401，却没有发现转账仍被广播；批量请求或其他 HTTP 入口绕过认证；长连接上一个已认证请求或免认证 OPTIONS 让后续转账继承权限；未认证的大请求在认证前耗尽读取资源；把无效转账误当认证拒绝；带私钥服务被误配置成对外监听；或加了认证以后合法客户端无法运行。
- **能测到什么**：以攻击者是否能接触 API 和能否导致真实资金状态改变为主线，继续采用已确认的 Python 黑盒集成层，用真实 CLI、公开 dev genesis 账户、CKB 节点和 indexer，覆盖不同 HTTP 请求形态、启动暴露面、认证拒绝、资金副作用及后续合法请求。项目没有根 `AGENTS.md` 的用例偏好，本次不创建或修改该文件。
- **测不到的**：HTTP 请求可以构造网页 Origin、`Origin: null` 和匹配的伪造 Host/Origin，但不等同于运行真实浏览器和 DNS 重绑定全链路；网络耗时不能稳定证明 token 比较的时序性质，本轮仅核查源码，不以黑盒时间断言作安全结论。

依据：[PR #690](https://github.com/nervosnetwork/ckb-cli/pull/690)、固定版本源码及实际 HTTP 依赖。当前产品版本固定为 `fa2e417d502810a3b0c10e807019e34d6d57dfd7`，以其[启动规则](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L60-L84)和 [API 文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)区分当前行为与历史验收结论。

## 需要你决定

认证场景已获确认。用户于 2026-11-12 明确批准追加长连接逐请求认证与未发送 body 时及时拒绝两条安全场景。后者是额外安全回归要求，不把它冒称为 #690 PR 原文作出的抗 DoS 保证。本次将认证用例独立为补充 PR，保留 8 个 Case ID、24 个原生参数化实例及现有测试断言，不加 skip/xfail，也不在未经明确指示时发布 #690 的验收评论。

- **Draft / needs-decision 阻塞项：`CLI-API-690-01[read_only]`**。原断言要求无私钥、无 token 启动在 5 秒内因缺少必需参数退出且端口关闭。最新产品 head `fa2e417d502810a3b0c10e807019e34d6d57dfd7` 的源码只在提供 `--privkey-path` 时强制 token；无 token 时打印警告并跳过认证中间件，[产品文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)也明确允许这种只读部署，PR 描述仍保留旧的所有部署必需 token 口径。需要重新确认只读启动契约；当前保留旧断言，既不随源码放宽预期，也不把历史通过或尚未执行的新运行当作本补充 PR 已验收。`wallet` 变体的必须 token 要求没有该分歧。

## 用例

共同前提与口径：

- 本补充 PR 使用独立分支 `codex/ckb-cli-auth-regressions`，基于 `origin/main` 的 `9adeb1601280dc63b6c5c93ae0a821de08c5e5f0`。认证测试在 `suites/ckb_cli_auth/tests/test_api_server_auth.py`，同套件支持在 `suites/ckb_cli_auth/tests/cli_api_support.py`，共享 CLI 进程及 HTTP 帮助代码在 `framework/helper/cli_api.py`；不依赖其他回归测试模块或其他补充 PR。
- 当前待验收的 CLI 固定为最新 #690 head `fa2e417d502810a3b0c10e807019e34d6d57dfd7`。历史旧新对照使用原 #690 直接父提交 `d1e482b1318e42aadb6a89f7b2e33765e8d42763` 与当时 head `558a3648e44cc8829a5d1d9fab2135b1be8d2d94`，使用 Rust 1.95.0 和各自未修改的锁文件执行 `cargo build --locked --release`；这些构建及结果只作为历史证据。节点继续使用相同的 CKB 0.209.0 和 dev/indexer 配置；最新 head 的实际构建和运行结果另行记录，不从历史结果推定。
- 每例使用隔离目录、CLI home、随机本地端口及本例 Popen 进程；只监听 127.0.0.1，不连接外部 P2P。私钥取现有公开 `ACCOUNT_PRIVATE_1`，来自 dev genesis 容量；发送地址由该测试私钥对应的 CLI 输出确定，收款地址为认证套件支持代码中的固定测试地址。显式将矿工 lock 设置为不同于双方的测试脚本并检查不同，避免出块奖励改变发送或收款余额。所有资金操作仅发生在本地 dev 链。
- 服务使用固定的公开测试 token `!ckb-cli-test-token-690~`，同时覆盖 ASCII 图形字符边界 `!`、`~`。正确认证头为 `Authorization: Bearer !ckb-cli-test-token-690~`；不使用用户 token，不输出用户私钥。
- HTTP 旧新对照仅允许按 `server --help` 是否支持 `--auth-token` 选择启动形态：新版本传入该选项，旧版本保持原有无认证启动。请求体、认证头变体、预期断言和状态检查保持一致；不按测试失败结果回退，不跳过旧版，不以相同的 `2.0.0` 版本号区分构建。缺参数/非法参数启动场景直接构造相应 argv，不受此启动兼容逻辑影响。
- 转账体使用 `capacity=6100000000`（61 CKB）、`fee_rate=1000`、合法收款地址及 `force_small_change_as_fee="0.001"`。请求必须可在同一服务中仅补正确认证头后成功提交并 committed，且收款增加恰好 61 CKB；不使用非法容量字符串，以免无关输入错误掩盖认证问题。
- 成功余额查询要求 HTTP 200、JSON-RPC 2.0、匹配请求 id、无 error，result 恰含 `total/immature/dao` 三个非负整数字段；新链中固定收款地址的三个字段应全为 0，发送方 genesis 总额必须足以完成测试转账。无私钥查询场景也以这组已知初始收款余额为预期，不只检查响应存在。
- 每个未授权转账变体先建立健康查询和空交易池基线，发送完整合法转账体，再独立检查 HTTP 401、`WWW-Authenticate: Bearer`、响应正文与响应头均不泄露测试 token、节点 pending/proposed 和 verify queue 没有变化。随后在有限期限内出块，等待 indexer 跟上新 tip，再重新查询发送和收款余额，两者均须与基线一致。响应错误、交易池变化或余额变化分别记录，不能在第一个断言失败后放弃资金检查。
- 未授权阶段完成后，同一 API 进程不重启，仅将认证头改为正确值发送相同转账体，检查交易哈希、节点 committed 和收款增加 `6100000000` shannon；发送方必须减少至少该数额，但不硬编码实际手续费。再次检查 API pid 未变且仍存活。首次未授权失败仍使本例失败，后续合法请求不能将其覆盖。
- 拒绝矩阵包括：没有认证头、同长度错误 token、正确 token 多一个后缀、只有 token 而缺少 Bearer 前缀、无认证的 `Origin: https://example.com`、无认证的 `Origin: null`、无认证且 `Host=attacker.example:<port>` 与 `Origin=http://attacker.example:<port>` 匹配。同组还发送含有效 transfer 的 JSON-RPC 批量请求，确认认证发生在整个 HTTP 请求入口前，而不是仅检查单条请求形状；使用独立服务实例以免批量旧版交易污染后续变体。Host 变体仍通过 TCP 连接本地服务，仅证明这种 HTTP 输入形态受保护。未授权响应无需有 CORS 头，不要求网页脚本能读取 401。
- HTTP 方法和解析入口另以 GET 和含无效 JSON 正文的 POST 探测：先带正确 token 验证分别到达 HTTP 方法拒绝（405）和 JSON 解析错误（HTTP 200、JSON-RPC parse error），再只删认证头；配置 token 的新版服务两者都应先得到 401，避免把仅由下游拒绝造成的结果误判为认证。不带私钥的服务分别在本机和 `0.0.0.0` 监听，均显式配置 token，后者仍通过 127.0.0.1 连接；两种配置都要求认证查询，正确 token 查询成功，但 transfer 明确因缺少 `privkey-path` 返回 JSON-RPC `-32603` 且无 result、交易池和出块后余额不变。此处不声称已从远端机器发起请求，也不覆盖无 token 的只读服务契约。
- 带私钥服务还须用有效节点、私钥和正确 token 尝试 `--listen 0.0.0.0:<port>`；必须因非本地监听地址失败，不以网络/私钥错误代替。此项检查原有的本机监听安全边界，旧版和修复版都应通过。
- 启动失败应在 5 秒内正常退出并报告对应的 auth-token 参数问题，API 端口不对外服务；缺参数与校验错误分开识别，不将未知选项、节点断连或非法私钥当正确拒绝。非法 token 矩阵为 `""`、包含空格、包含换行、非 ASCII 和 DEL（`0x7f`）；空值可由 clap 的空参数校验直接拒绝，不强求进入自定义 validator 或匹配完整错误文案。NUL 无法作为进程 argv 传入，不伪造 CLI 覆盖。
- 预检使用 `OPTIONS`、Origin、`Access-Control-Request-Method: POST`、`Access-Control-Request-Headers: authorization, content-type`，分别发送浏览器实际使用的空 body 和故意附带的同一有效 transfer body。两者无认证时均须返回 HTTP 200，允许所给 Origin、POST 和上述两个请求头，无 RPC 转账结果，交易池与出块后的双方余额不变；之后用同一 Origin 和正确 token 发出 POST，其响应也必须有匹配该 Origin 的 `Access-Control-Allow-Origin`，并包含匹配请求 id 的 JSON-RPC 2.0 成功交易哈希且无 error，再真实确认交易。Origin 参数分为普通网页来源和 `null`。
- 长连接补充场景用真实 HTTP/1.1 keep-alive TCP 连接，证明前置请求与随后的无认证转账共享同一 socket。前置请求分别为正确认证的余额查询、无认证且空 body 的正常 OPTIONS；其后发送无认证的完整合法转账，必须 401、交易池为空、出块及 indexer 同步后双方余额不变。未认证请求的 body 被中间件丢弃后，HTTP 库可合法关闭连接；最后在同一 API 进程上使用新连接仅补正确认证头转账，必须真实确认且收款增加 61 CKB。已有独立的 Case05 负责带转账 body 的 OPTIONS，不把 401 后连接关闭误判成认证失败。
- 请求头阶段补充场景先证明同一服务可用，再通过原始 TCP 只发送合法 JSON POST 的完整 HTTP 请求头，声明较大的 `Content-Length`，不发送 body。新服务应在有界期限内返回 401 与 Bearer challenge，不泄露测试 token；原服务须保持存活、空交易池且能继续处理正确认证的余额查询。旧服务无认证时等待 body，应作为旧失败对照；测试不以慢网络耗时推断 token 内容或恒时比较。
- 所有 HTTP 请求显式设置超时 5 秒；进程就绪、出块及 indexer 同步各有总期限和次数上限，由本套件与共享帮助代码提供有限等待，不使用无限重试或任意长 sleep。缺少二进制、节点启动失败、健康基线失败均是前置失败，不是复现成功。

<!-- TEST-CASES-BEGIN -->
| 用例 | 场景 | 预期结果 | 防止的问题 | 优先级 |
| --- | --- | --- | --- | --- |
| `CLI-API-690-01` | - [x] 健康节点下，不传 auth-token 启动服务，分别带或不带 privkey-path。 | `wallet`：5 秒内因缺必需参数退出，端口不提供 API；`read_only`：待确认，现有测试仍保留同一退出及端口关闭断言，见 needs-decision 阻塞项。 | 带私钥服务无认证启动；只读部署的认证契约变化未被显式确认。 | P1 |
| `CLI-API-690-02` | - [x] 合法测试 token 可启动后，分别用空、空格、控制字符、非 ASCII token 启动。 | 因 token 校验失败退出，不能误认未知选项或节点故障为通过。 | 无效 token 被接受，或合法 ASCII 图形字符被误拒绝。 | P1 |
| `CLI-API-690-03` | - [x] 已注资钱包发送缺失、错误或变形认证头的合法转账，含网页/null Origin、伪造 Host 和批量请求；再仅补正确认证头。 | 未授权请求为 401、无 token 泄露，交易池和出块后余额不变；同进程认证转账确认并收款增加 61 CKB。 | 401 仍执行转账、批量入口绕过认证，或拒绝后正常钱包不可用。 | P1 |
| `CLI-API-690-04` | - [x] 显式配置 token 的带私钥及两种监听方式的无私钥服务查询余额；用 GET/无效 JSON 做认证前后对照，并尝试认证后无私钥转账。 | 未认证请求先返回 401；正确认证可查询；缺私钥转账明确因该原因被拒、无资金变化。 | 非转账接口、特殊 HTTP 入口或已配置 token 的对外监听无私钥部署绕过认证。 | P1 |
| `CLI-API-690-05` | - [x] 不带认证头发送空 body 及含合法转账 body 的 CORS 预检，再以同一 Origin 和正确 token 发 POST。 | 预检为 200 且允许所需 Origin/方法/头、无资金副作用；认证 POST 同样允许该 Origin 并真实转账成功。 | OPTIONS 被认证拦截、预检意外转账，或持 token 的网页客户端无法使用。 | P1 |
| `CLI-API-690-06` | - [x] 带有效私钥及 token 的服务尝试监听 `0.0.0.0`，再以本机地址正确启动作前置对照。 | 对外监听尝试明确因地址安全限制退出、端口不服务；本机启动可用。 | 认证改动意外放宽原有的带私钥服务监听边界。 | P1 |
| `CLI-API-690-07` | - [x] 同一 HTTP/1.1 长连接上先认证查询或无认证 OPTIONS，再无认证转账；同一服务最后仅补正确认证头转账。 | 同一 socket 上的中间请求为 401、交易池与出块后余额不变；最后请求确认并收款增加 61 CKB。 | 把认证或 OPTIONS 豁免错误地缓存到整个连接，令后续无认证请求可签名转账。 | P1 |
| `CLI-API-690-08` | - [x] 仅发送无认证 JSON POST 请求头并声明大请求体，暂不发送 body。 | 在有界期限内直接得到 401 与 Bearer challenge；服务保持可用，空交易池且认证查询成功。 | 必须先读完整 body 才拒绝无认证客户端，导致未授权慢请求占用服务资源。 | P2 |
<!-- TEST-CASES-END -->

## 测试树

<!-- TEST-TREE-BEGIN -->
- 启动前建立认证配置
  - 带私钥必须给 token；无私钥必须给 token 的保留断言待确认：CLI-API-690-01 [primary] -> SPEC-01
  - 合法 ASCII 图形 token 可用，非法 token 被校验拒绝：CLI-API-690-02 [primary] -> SPEC-01
- 普通请求的认证边界
  - 无认证、错误认证及变形认证的有效转账被拒绝：CLI-API-690-03 [primary] -> SPEC-02
  - 批量 JSON-RPC 不能绕过整个 HTTP 请求的认证边界：CLI-API-690-03 [ref] -> SPEC-02
  - 网页 Origin、null Origin 与伪造 Host/Origin 不绕过认证：CLI-API-690-03 [ref] -> SPEC-02
  - 拒绝后交易池、发送及收款资金不变：CLI-API-690-03 [ref] -> SPEC-02
  - 原进程补正确认证头可确认同一合法转账：CLI-API-690-03 [ref] -> SPEC-03
  - 显式配置 token 后，带或不带私钥的余额接口都要求认证，对外监听的无私钥服务亦然：CLI-API-690-04 [primary] -> SPEC-02 SPEC-03
  - GET、无效 JSON POST 在有效 token 时到达下游错误，去掉 token 时先受 HTTP 认证拦截：CLI-API-690-04 [ref] -> SPEC-02
  - 无私钥服务即使已认证也因缺少私钥不能转账：CLI-API-690-04 [ref] -> SPEC-05
  - 同一 TCP 连接上的已认证查询或免认证 OPTIONS 不授权后续无认证转账：CLI-API-690-07 [primary] -> SPEC-02 SPEC-04
  - 同一 TCP 连接上的正确认证转账在拒绝后仍能提交并确认：CLI-API-690-07 [ref] -> SPEC-03
  - 只有请求头而没有请求体的无认证 POST 被及时拒绝，服务继续可用：CLI-API-690-08 [primary] -> SPEC-07
- 浏览器预检例外
  - 空 body 及含转账 body 的无认证 OPTIONS 允许所需 Origin、POST、authorization/content-type，但不执行转账：CLI-API-690-05 [primary] -> SPEC-04
  - 随后的同 Origin 认证 POST 也允许该 Origin，并正常确认交易：CLI-API-690-05 [ref] -> SPEC-03 SPEC-04
- 原有服务配置的安全边界
  - 即使有正确 token，带私钥服务仍只能监听本机 IPv4：CLI-API-690-06 [primary] -> SPEC-06
<!-- TEST-TREE-END -->

## Spec

### SPEC-01：启动 token 的校验及只读部署契约待确认
- Condition: `ckb-cli server` 使用正常节点配置，分别带或不带私钥。
- Expected: 带私钥启动必须传入非空、不包含空格的 ASCII 图形 token；非法 token 在参数处理阶段被拒绝，合法 token 可以启动。无私钥时是否也必须传 token 为 needs-decision：最新源码允许省略，但 `CLI-API-690-01[read_only]` 当前仍保留缺 token 必须退出及端口关闭的旧断言，等待契约重新确认。
- Observable: 进程退出状态、auth-token 对应的参数诊断、端口状态及合法 token 的健康认证查询。
- Basis: [最新参数规则](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L60-L84)、[校验函数](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L172-L177)及 [API 文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)明确 token 仅在带私钥时必需；[PR 描述](https://github.com/nervosnetwork/ckb-cli/pull/690)仍是所有部署必需 token 的旧口径。此处记录实际差异，不将实现自动视为已重新批准的预期。
- Source: observation
- Testing: required

### SPEC-02：未认证普通请求被拒绝且没有转账副作用
- Condition: 健康且显式配置 token 的钱包 API 收到普通请求，缺少或未精确匹配 `Authorization: Bearer <token>`；请求可以带任意 Origin 或 Host 输入，正文可以是批量 JSON-RPC 或无效 JSON；无私钥服务可以监听在 `0.0.0.0`。
- Expected: HTTP 401、Bearer 认证挑战，响应不泄露 token，不执行转账；该规则同样覆盖余额接口、未配置私钥的服务及特殊 HTTP 入口。
- Observable: 新 HTTP 响应、节点交易池及验证队列、出块且 indexer 同步后的发送和收款余额。
- Basis: [最新 API 文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)明确配置 token 后所有方法均受认证保护；[中间件响应](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L195-L213)定义 401 和 Bearer challenge。
- Source: explicit
- Testing: required

### SPEC-03：正确认证不破坏正常钱包操作
- Condition: 同一 API 服务收到带正确 token 的余额查询或有效转账，包括先前曾拒绝未认证请求的服务。
- Expected: 查询返回真实容量；合法转账可提交并 committed，收款增量与请求的 61 CKB 一致。
- Observable: JSON-RPC 成功响应、真实节点交易确认及 indexer 同步后的余额增量，进程 pid 不变。
- Basis: [PR 描述和合法请求测试](https://github.com/nervosnetwork/ckb-cli/pull/690)明确正确 token 请求被处理；[转账 API 文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#transfer)定义真实转账行为和 shannon 单位。
- Source: explicit
- Testing: required

### SPEC-04：预检无需 token，但不能执行 RPC 转账
- Condition: 显式配置 token 的服务收到浏览器形态的 OPTIONS 预检请求，不带认证，要求 POST 与 authorization/content-type，Origin 为网页来源或 null。
- Expected: 空 body 与含转账 body 的预检均成功且允许所需跨域请求，不执行 RPC 方法；合法持 token 客户端可继续 POST，实际 POST 响应同样允许该 Origin。
- Observable: HTTP 200、预检及 POST 的 CORS 允许头、OPTIONS 无 RPC 转账结果、无交易池及出块后资金变化，以及后续实际认证转账成功。
- Basis: [API 文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)明确 OPTIONS 认证豁免及持 token 浏览器客户端可用；[OPTIONS 豁免](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L203-L206)，锁定依赖 `jsonrpc-http-server 18.0.0` 的 OPTIONS 与 CORS 处理用于核对实际可观察入口。
- Source: explicit
- Testing: required

### SPEC-05：没有私钥的 API 不具备转账能力
- Condition: 服务未配置 `--privkey-path`，本机或 `0.0.0.0` 监听，请求携带正确 token、完整有效转账参数。
- Expected: 转账因缺少私钥被明确拒绝，不产生交易及资金变化。
- Observable: 匹配 id 且无 result 的 JSON-RPC `-32603` 错误，信息指向 `privkey-path`；真实节点交易池与出块后收款余额。
- Basis: [历史旧版](https://github.com/nervosnetwork/ckb-cli/blob/d1e482b1318e42aadb6a89f7b2e33765e8d42763/src/subcommands/api_server.rs#L218-L230)与[最新 head](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L303-L317)均明确只在提供私钥时允许 transfer；这是独立于认证的既有资金安全边界。
- Source: explicit
- Testing: required

### SPEC-06：带私钥服务不能对外监听
- Condition: 使用有效私钥、正常节点及新版本的合法 token，指定非本机监听地址。
- Expected: 服务在开放端口前拒绝该配置；正确本机地址可启动。
- Observable: CLI 退出、明确的 listen-ip 安全错误、端口不可连接与同参数本机对照。
- Basis: [历史旧版](https://github.com/nervosnetwork/ckb-cli/blob/d1e482b1318e42aadb6a89f7b2e33765e8d42763/src/subcommands/api_server.rs#L71-L76)与[最新 head](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L88-L93)均有此显式限制；它阻止把可签名钱包直接暴露到网络。
- Source: explicit
- Testing: required

### SPEC-07：未认证请求在读取请求体前被拒绝
- Condition: 健康且显式配置 token 的钱包 API 收到无 `Authorization` 的 JSON POST 请求头，已有较大的 `Content-Length` 声明，但客户端尚未发送 body。
- Expected: 服务在有界期限内以 HTTP 401 和 Bearer challenge 响应，不等待整个 body；后续正确认证查询仍可用，节点交易池无变化。
- Observable: 同一 TCP 请求的响应状态和挑战头、服务 PID/后续查询及真实节点交易池状态。
- Basis: 用户于 2026-11-12 批准此额外安全场景。无认证客户端可以声明较大请求体再缓慢发送；若必须读完整体才拒绝，就能在没有 token 的情况下占用请求处理资源。此要求独立于 #690 PR 原文的 401/不运行方法承诺；[中间件](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L195-L213)与锁定 HTTP 库只用于确认本版本具备可测试的头阶段入口。
- Source: explicit
- Testing: required

## 验证设计

- **独立预期**：认证、预检及带私钥的启动规则来自产品明确要求；无私钥缺 token 的启动规则作为 needs-decision 保留旧断言，不能从最新实现自行推定预期。资金预期由测试输入的固定数额独立给出：拒绝和 OPTIONS 阶段双方余额增量均为 0，随后合法转账收款增量为 `6100000000` shannon。余额字段来自新鲜查询，交易池和确认状态直接查询真实节点，不通过被测中间件推导预期。
- **有效基线**：实际使用已注资测试私钥，先证明节点和 API 正常；负请求保留所有合法业务字段，之后同一进程只改认证头的请求必须真正 committed。仅收到 401、或仅看到一个瞬时余额不变，均不足以支持无转账副作用。
- **实际入口与观察**：直接启动真实 `ckb-cli server`，通过新 HTTP 请求发送单条及批量 transfer、查询、GET、无效 JSON 和 OPTIONS，并检查私钥模式的监听地址限制；资金检查观察节点交易池和出块、indexer 同步后的新状态。没有 mock RPC、模拟钱包、产品代码修改或只计数的替代服务；黑盒资金观察证明未广播/确认转账，不声称观察了内部所有函数调用。
- **旧失败／新通过**：历史对照以认证拒绝与缺 token 启动为旧版复现主线；旧版出现无认证服务启动或无认证合法转账实际进入交易池/确认，当时 head 按旧契约拒绝并保持资金不变。最新 head 的无私钥缺 token 启动已有明确差异，不能沿用历史全通过结论。合法请求和 OPTIONS 在两版都可能通过，这是兼容性验证。旧版不能识别新增选项属于能力差异，不能将 unknown argument 当作非法 token 校验或认证修复证据；旧版原生失败保留，不改为 xfail/skip。
- **新增安全边界的判据**：批量请求与单条请求共用“完整合法转账、401、交易池与资金不变”的 oracle；随后仅增加正确认证头，批量中的转账也须真实确认。没有 id 的 `transfer` 不加入资金 oracle：本仓锁定的 `jsonrpc-core 18.0.0` 只执行注册为 notification 的方法，普通 `transfer` 即使在旧版也不会因去掉 id 而执行。`CLI-API-690-06` 检查旧有对外监听限制，旧、新版都应通过，不算 #690 修复证明。
- **新增长连接与慢 body 判据**：长连接例必须验证前置请求与随后的无认证转账使用同一实际 socket；未认证转账仍用完整合法 body，并在出块后核对双方余额。最后的合法转账只要求同一 API 进程，允许 401 后新建连接。头阶段例声明 body 长度但不发送内容，以限时 401 证明认证先于 body 读取；只能说明该入口的先后顺序与本次有界负载下的服务可用性，不声称全面抗 DoS。
- **独立补充 PR**：从原组合测试改动中拆出认证场景，本分支只包含 #690 的测试和 review。本套件能够直接从 main 运行，不依赖转账回归测试模块或另一补充 PR；历史组合运行仅保留为旧版本证据。
- **复用与自动化风格**：由本套件支持代码提供真实 dev 节点、容量与确认检查，通过 `framework/helper/cli_api.py` 复用进程和 HTTP 支持，测试中的拒绝、状态和资金断言保持直接可读。拆分保留全部 8 个 TEST-MAP、24 个原生参数化实例、编号中文步骤和对应块注释，不改现有测试断言，也不改根 `AGENTS.md`。
- **执行证据**：构建及运行使用 `ai-test-agent/scripts/run_with_evidence.py`，按版本分 scope，保存原生 JUnit、命令退出状态、构建提交/二进制身份、请求与服务日志。`reports/` 是本地忽略目录，不随代码提交发布；实测结果见下文。
- **检查及 CI 边界**：本文件保留可检查的 Case、测试树与 Spec 格式；检查结果与最新产品的原生运行结果分别记录。通过显式 opt-in 入口 `make test-ckb-cli-auth` 运行 `suites/ckb_cli_auth/tests/test_api_server_auth.py`，默认 CI 不运行本 suite；不以永久 skip 掩盖尚未接入 CI 的事实，也不在本次设计中扩展全局 CI 改造。

## 尚未由 #690 消除的风险

- `--auth-token` 目前只校验非空和 ASCII 图形字符，单字符 token 也合法，服务鉴权层没有应用级猜测频率限制。[源码](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L172-L223)与[文档](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/docs/API-Server.md#authentication)一起说明：安全性依赖部署者按建议使用长随机 token。现行参数规则明确允许任何非空可打印 ASCII，因此不能把“短 token 必须被拒绝”伪装成已批准的验收断言。
- PR 文档明确提示命令行 token 对本机其他用户可能可见。若目标系统允许其他用户读取该进程参数，读取者就可带 token 调用钱包转账；需要在目标 OS/权限模型下验证，当前只有源码与 PR 声明，尚无跨用户实验。HTTP 401 黑盒用例无法证明 token 保密。
- 虽然 PR 描述使用“恒时比较”，[实际比较函数](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L217-L223)对长度不等立即返回；只有长度相同的字节内容不按匹配前缀提前退出。本轮不据此声称可从网络计时稳定推算 token，也不声称比较对不同长度仍完全恒时。
- 不带私钥的服务可以监听 `0.0.0.0`，并仍用明文 HTTP 传输 Bearer token。显式配置 token 时认证可保护其查询接口，但若部署在可被旁路观察的网络上，token 仍可能暴露；不配置 token 时最新源码直接允许未认证查询，此启动契约仍是上方待决项。本用例只验证本机建立的该类监听配置与 HTTP 入口，不证明远端链路保密。[监听规则](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L88-L93)、[按 token 配置中间件](https://github.com/nervosnetwork/ckb-cli/blob/fa2e417d502810a3b0c10e807019e34d6d57dfd7/src/subcommands/api_server.rs#L145-L163)。
- 另一个既存、与 #690 分开的产品风险候选：插件管理器会扫描 `plugins/inactive` 并执行插件的 `get_config`，发生在 `server` 启动前；使用第三方插件密钥库且开启调试日志时，插件请求/响应可能包含密码或导出的密钥。需有已安装的不可信插件或可读日志等额外前提，宜单列后续安全复核，不能把它们记为 #690 验收失败。[插件加载](https://github.com/nervosnetwork/ckb-cli/blob/558a3648e44cc8829a5d1d9fab2135b1be8d2d94/src/plugin/manager.rs#L61-L97)、[插件执行](https://github.com/nervosnetwork/ckb-cli/blob/558a3648e44cc8829a5d1d9fab2135b1be8d2d94/src/plugin/manager.rs#L1085-L1117)。

上述安全问题来自本地源码审查与独立复核，尚未通过动态测试验证，不作为已证实的漏洞结论。

## 历史独立设计复核

本节是原用例在当时固定产品版本下的历史复核记录，不是对最新 head 或独立补充 PR 的无阻塞结论；当前 `CLI-API-690-01[read_only]` 的 needs-decision 仍然有效。

独立 B 会话 `/root/cli690_auth_design_review` 以无父会话历史的方式读取原始 PR、完整 diff、固定版本源码及 HTTP 依赖，随后完成整个文档及有界修订复核，结论为无剩余阻塞项、可提交 G1 审阅。本地原生 subagent 的来源边界不等于宿主级隔离证明。

扩展安全面后，新的独立 B 会话 `/root/cli690_broadened_design_b` 同样从原始 PR 和源码审查六项设计，指出 GET/无效 JSON 需要正确 token 的下游错误对照、无私钥转账须核对专属错误，并要求将既有监听边界与 #690 修复证据分开。上述项均已纳入用例与 Spec；有界复核结论为无剩余设计阻塞。另一只读威胁建模会话指出弱 token、命令行参数及插件边界等残余问题，均只按实际前提记录，不将静态候选冒称已动态验证。

追加长连接与慢 body 两项后，独立 B 会话 `/root/cli690_raw_design_review` 发现 401 可使未消费请求体的连接合法关闭，要求只证明前置请求与未认证转账共享 socket，后续合法转账只要求相同服务 PID；此修订已落实。该会话也确认慢 body 的及时拒绝属于用户批准的额外安全要求，不冒称 PR 原文的抗 DoS 承诺；最终复核无阻塞项。

- 必要修订：浏览器可用性不能只靠预检 200 与 requests POST 成功证明；已补普通空 body 预检、带转账 body 的对抗预检，以及实际认证 POST 响应的匹配 CORS 允许头。
- 资金观察：已明确矿工 lock 与发送/收款隔离，检查交易池、出块及 indexer 同步后双方余额，再用同一请求仅改正确认证头证明有效转账。
- 实现注意：空 token 可由 clap 拒绝，不限定自定义全文；成功查询校验完整字段和已知初始收款余额，已经纳入共同约定。

历史两版构建均已完成：[旧版构建记录](../reports/ckb-cli-690-build-base/execution.json)、[当时 head 构建记录](../reports/ckb-cli-690-build-head/execution.json)的原生及 wrapper 退出码均为 0、`inputs_unchanged=true`。源码和锁文件未修改，各自二进制目录保存实际版本及 SHA-256。构建、设计复核与用例运行是不同结论。

## 历史本地验收结果

- 首轮六个 Case 的历史记录：#690 父提交 `d1e482b` 的 21 个参数化实例中 18 失败、3 通过；未认证的合法转账返回 200、交易池出现 pending 交易，出块后收款增加 61 CKB。#690 PR head `558a3648` 的 21 个实例全部通过，无失败、错误或跳过。原生 JUnit 与命令分别保留在本地 `reports/ckb-cli-690-base/` 和 `reports/ckb-cli-690-head/`。
- 新增 Case07、Case08 单独运行：#690 父提交 `d1e482b` 的 3 个实例全部失败，长连接的无认证转账返回 200、进入交易池并在出块后改变双方余额；只发无认证请求头时则等待 body 并超时。#690 PR head `558a3648` 的 3 个实例全部通过，无错误或跳过：两种前置请求后共用 socket 的无认证转账均为 401 且无资金副作用，后续同进程合法转账确认；不发送 body 时也及时返回 401，服务继续可用。两版运行均有原生 JUnit、`inputs_unchanged=true`，记录分别保留在本地 `reports/ckb-cli-690-raw-base/` 与 `reports/ckb-cli-690-raw-head/`。历史 21 个实例未在本次新增场景运行中重跑，结果仍见上条独立记录。
- 上述历史轮次中，`check_test_design.py` 对八个 Case 无错误、警告或待决项；八个 Case 均有唯一 `TEST-MAP`。`check_test_map.py` 当时整仓仍因另外 28 项既有 review 标记不一致而退出 1，本 review 映射为 8/8。这些均为当时组合分支的检查记录，不表示本次独立分支或最新产品 head 已通过检查。

## 历史组合构建复测（2026-11-17）

此处仅保留原组合分支的历史运行。当时使用同一份新构建 CLI，同时执行 #689/#690/#691 的整个 `suites/ckb_cli/tests`。[历史联合 receipt](../reports/pr150-latest/execution.json)、[JUnit](../reports/pr150-latest/native-results.xml)、[日志](../reports/pr150-latest/execution.log)为 **34 passed、0 failed、0 errors、0 skipped**，pytest/wrapper 退出 0、`inputs_unchanged=true`；本文件的 24 个实例当时全部通过，包含此前分开执行的首轮 21 个和后加的 3 个。这不是 `suites/ckb_cli_auth`、当前独立分支或最新 #690 head 的执行结果。

当时产品基于 `develop=e5b77200bc6e3f8f429e002d4c2d3173fb7fe884`（含 #689/#691/#686），合并当时 #690 head `1778af7e600280abb98a74370ce466ba9b5074c8`，本地合并提交为 `8ceebb956b7d66ccdcd7c63f0563ad1f3e3a0089`。认证请求、资金断言、进程检查和 Case ID 当时未改动；组合套件中其他测试的 fixture 增加了新版 token 前置条件，允许整套共用该构建。上述版本均不同于当前待验收的 `fa2e417d502810a3b0c10e807019e34d6d57dfd7`。

[历史构建记录](../reports/pr150-latest-build/execution.json)、[身份记录](../reports/pr150-latest-identity/execution.json)与 [API server 单测记录](../reports/pr150-latest-api-unit/execution.json)保存在本地；当时单测原生日志为 8 passed，命令退出 0。以上仅为当时的显式执行结果，不依赖其他 review 文档作为本独立套件的运行入口。

## 拆分后的验收状态

独立套件保留 8 个 Case ID 与 24 个原生参数化实例，以 `make test-ckb-cli-auth` 显式运行；当前测试请求和断言保持不变。共享 helper 与 PR #150 中的 `framework/helper/cli_api.py` 内容一致，但本分支自行包含该文件，可以基于 main 独立收集及运行，不依赖另一个 PR 的测试文件。

最新产品 head `fa2e417d502810a3b0c10e807019e34d6d57dfd7` 经 Rust 1.95.0、`cargo build --locked --release` 构建，[构建 receipt](../reports/split690-auth-build/execution.json) 退出 0，[身份 receipt](../reports/split690-auth-identity/execution.json) 绑定实际 CLI 与 CKB 节点版本/摘要。节点复用本地 CKB 0.209.0、真实 dev/indexer 配置。

[本次 make 入口 receipt](../reports/split690-auth-current/execution.json)、[JUnit](../reports/split690-auth-current/native-results.xml)、[日志](../reports/split690-auth-current/execution.log) 结果为 **23 passed、1 failed、0 errors、0 skipped**，原生 pytest 退出 1，make 与 wrapper 退出 2，耗时 26.81 秒，`inputs_unchanged=true`。唯一失败为 `CLI-API-690-01[read_only]`：健康认证查询已成功，随后不带私钥且不提供 token 的服务器持续运行，没有满足旧断言要求的退出。其余 23 个实例均通过，没有为获得全绿修改原断言、skip 或 xfail。

该失败与当前源码、API 文档允许无私钥时省略 token 的行为一致；原 PR 正文仍保留全模式必需 token 的描述。`CLI-API-690-01[read_only]` 的契约差异继续作为 draft / needs-decision 阻塞项，待确认后修订相应预期。PR #150 的默认回归入口不收集本独立目录；本文的待定项不会阻塞 #689/#691 的十实例回归。

拆分后的 [结构检查](../reports/split690-checks/check_test_design.json) 退出 0，无 errors/warnings，并明确列出上述 Case01/SPEC-01 的待确认项；[映射检查](../reports/split690-checks/check_test_map.json) 为 8/8，因其他 review 的 28 项历史勾选差异退出 1。black 与 git diff --check 通过；映射完整不代表最新 head 已验收通过。

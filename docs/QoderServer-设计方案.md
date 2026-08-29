# QoderServer 设计方案（精简落地版）

> 目标：**单进程、单实例、无外部依赖**的 Linux 常驻服务，让前端能调 Qoder 并流式拿结果。
> 技术栈：Node.js 20+ / TypeScript + Fastify + `@qoder-ai/qoder-agent-sdk`。
> 部署：直接 `node` 跑，systemd 托管。**不用 Docker，不依赖 Redis / 数据库。**

---

## 1. 先说清楚不做什么

裁剪原则：**不为「以后可能要」付现在的成本**。

| 砍掉 | 原因 |
| --- | --- |
| Docker / 编排 | 当前单机直接跑就够，容器化是运维形态不是架构问题 |
| Redis / PostgreSQL | 单实例下进程内内存结构完全够用；引入外存才需要分布式锁那一套 |
| 多副本、会话亲和、fencing token | 单机不存在这个问题 |
| Prometheus / 指标后端 / 告警 / 链路追踪 | 先看日志；等真有量了再接 |
| 用量落库与计费 | 改成**一行一条 JSON 写 `usage.jsonl`**，够排查、够对账 |
| WebSocket | SSE 完全覆盖流式回传场景，且抗代理、自动重连 |
| MCP 业务工具注册 | 留代码扩展点，一期不内置 |
| 前端审批 UI | 默认 `dontAsk`（未授权即拒绝），留配置开关，需要时再开 |
| 多租户体系 | 单个 `apiKey` 鉴权即可，不做租户配额模型 |

**保留的底座**（这些不是"复杂"，是"必须"）：配置文件、结构化日志、并发控制、幂等、超时、优雅停机、健康检查、会话恢复。

---

## 2. SDK 的硬约束（设计地基，务必先读）

这些是官方文档明写、会直接决定代码怎么写的事实：

1. **一个会话 = 一个 qodercli 子进程。** 并发上限由内存决定，不是 CPU。
2. **多轮靠长驻 `query()` + `AsyncIterable<SDKUserMessage>`**（TypeScript 没有 `QoderSDKClient`）。
3. **`startup()` 预热的 `WarmQuery` 只能 `query()` 一次** → 预热池是「一次性弹夹」，取一个补一个。
4. **无人值守必须显式给权限**：SDK 收到 CLI 授权请求但没配 `canUseTool` 时**直接报错、不会默认放行**。→ 必须用 `permissionMode: 'dontAsk'`。
5. **`disallowedTools` 优先级最高**，高于 `allowedTools` 和权限模式，可作兜底黑名单。
6. **开 `includePartialMessages` 后增量流与整段 assistant 消息重叠** → 映射层只下发 delta，否则前端文本翻倍。
7. **会话默认持久化**（`persistSession: true`），`init` 消息里的 `session_id` 是 `resume` 的锚点 → 进程重启后能接着聊。
8. **Credits 有两套**：请求级看 `assistant.message.usage.credits`，会话级看 `result.total_credits`。**别读 `result.usage`**。
9. **CLI 不继承代理环境变量**，要显式配 `options.proxy`。
10. **同一 `sessionId` 不能开两个 `query()`** → 会话文件双写，上下文错乱。会话内必须串行。
11. **Result `error_code` 和 CLI 进程退出码是两套编号** → 不能用退出码匹配 `error_code`，反之亦然。`error_code` 用于业务恢复，退出码仅做 Transport 诊断。
12. **Result subtype 含 `error_max_budget_usd`** → 费用上限触达时走这个 subtype，不是 `error_during_execution`。处理分支必须覆盖。
13. **`onAuthExpired` 回调是运行时续命的唯一通道** → PAT 在会话中途过期时，SDK 不会自动重试，必须注册回调触发凭据刷新，否则会话静默死亡。

---

## 3. 架构

```
   前端
    │  POST /v1/sessions/:id/messages
    │  GET  /v1/sessions/:id/events   (SSE, ?since=seq)
    ▼
┌─────────────────────── qoder-server（单进程）───────────────────────┐
│                                                                      │
│  API 层        会话路由 / 事件路由 / 一次性任务 / healthz             │
│       │                                                              │
│  SessionRegistry   Map<sessionId, SessionActor> + 空闲扫描回收        │
│       │                                                              │
│  SessionActor      串行队列(1) · 事件环形缓冲 · seq · 超时 · interrupt │
│       │                                                              │
│  并发闸门          进程内 Semaphore(maxConcurrent) + 有界队列          │
│       │                                                              │
│  QoderRunner       query() / startup() 预热池 / 工具策略 / hooks 截断  │
│       │                                                              │
└───────┼──────────────────────────────────────────────────────────────┘
        ▼
   qodercli 子进程 × N（受信号量限制）

   /etc/qoder-server/config.yaml    配置
   /var/lib/qoder-server/data       会话历史(QODER_CONFIG_DIR) + 工作区
   /var/log/qoder-server/           app.log / error.log / usage.jsonl
```

**关键取舍**：事件缓冲、幂等键、并发计数全部放**进程内内存**，重启即清空——这是可接受的代价，换来零外部依赖。会话历史因为本来就落盘，重启后靠 `resume` 恢复，用户感受不到。

---

## 4. 配置项

`/etc/qoder-server/config.yaml`，敏感值走环境变量（不写进文件）。所有字段有默认值，最小配置只需填 `auth.token`。

```yaml
server:
  port: 8080
  host: 0.0.0.0
  apiKey: ${SERVER_API_KEY}      # 前端调用凭证，X-API-Key 头
  bodyLimit: 8mb
  corsOrigins: ["http://localhost:3000"]

qoder:
  token: ${QODER_PERSONAL_ACCESS_TOKEN}   # 环境变量注入，勿写明文
  configDir: /var/lib/qoder-server/data/qoder   # QODER_CONFIG_DIR，会话历史落盘处
  model: auto                    # auto | efficient | performant | 具体模型名
  proxy: null                    # 出网受限时显式配置，CLI 不继承环境变量
  profile: readonly              # readonly | workspace（见 §6 权限）
  systemPrompt: null             # 可选：string 完全自定义，或 { preset: 'qodercli', append: '...' } 追加
  persistSession: true           # 显式锁定，防 SDK 升级改默认值破坏会话恢复

session:
  maxConcurrent: 8               # 同时活跃的 CLI 进程数上限（按内存定）
  queueMax: 32                   # 有界队列，超出返回 429
  idleTTL: 600000                # 空闲 10min 回收 CLI 进程（上下文已落盘）
  maxLifetime: 7200000           # 会话总寿命 2h
  turnTimeout: 600000            # 单轮 wall-clock 超时 10min
  maxTurns: 30                   # 防模型死循环
  eventBufferSize: 2000          # 每会话事件环形缓冲条数（用于断线续传）

warmPool:
  size: 2                        # 预热 CLI 数，按「平均并发」的 30%~50% 配
  idleTTL: 300000                # 预热实例轮换，防长驻老化

logging:
  level: info                    # debug | info | warn | error
  dir: /var/log/qoder-server
  retentionDays: 14
  logToolInput: false            # true 才记录完整工具入参（含敏感数据）

storage:
  workspaceRoot: /var/lib/qoder-server/data/workspaces
  workspaceTTL: 604800000        # 工作区 7 天后清理
```

**加载规则**：`config.yaml` → 环境变量覆盖（`QODERSERVER_SERVER_PORT` 这类嵌套形式）→ `zod` schema 校验 → 缺失即启动失败（**fail fast，不要带病上线**）。

`maxConcurrent` 的定法：`floor(可用内存 * 0.7 / 单会话内存)`。单会话内存需要实测起步（经验值按 300–500MB 规划），**这个数字必须压测拿到，别拍脑袋**。

---

## 5. API

```
GET    /healthz                              存活探针（进程在就返回 200）
GET    /readyz                               就绪探针（CLI 可启动 + token 有效 + 并发未满）

POST   /v1/sessions                          创建会话 → { sessionId }
GET    /v1/sessions/:id                      会话状态
DELETE /v1/sessions/:id                      关闭并回收

POST   /v1/sessions/:id/messages             发消息 → { turnId }
         body: { text, clientMsgId? }        clientMsgId 用于幂等，重发不重复提问
GET    /v1/sessions/:id/events               SSE 事件流，?since=<seq> 断点续传
POST   /v1/sessions/:id/turns/:turnId/interrupt

POST   /v1/tasks                             一次性任务（无会话）→ SSE 事件流
         body: { prompt }                      返回 text/event-stream，复用同一事件协议
GET    /v1/models                            可用模型
```

就这些。**没有**历史分页、手动压缩、审批接口、用量接口——需要时再加。

### 事件协议

统一信封，前端只对接这一套：

```ts
type ServerEvent = {
  seq: number;        // 会话内单调递增，SSE 断线靠它续传
  ts: number;
  turnId: string;
  type: string;
  payload: unknown;
};
```

| type | 说明 |
| --- | --- |
| `session.ready` | CLI 已就绪，带 sessionId、model |
| `turn.start` | 本轮开始（含排队后的实际启动） |
| `turn.queued` | 并发满了，含 `position`、`estimatedWaitMs` |
| `delta.text` | 打字机增量 |
| `delta.thinking` | 推理过程（模型支持时才有） |
| `tool.call` | `{ id, name, input }` |
| `tool.result` | `{ id, output, isError }`，**服务端已截断** |
| `tool.denied` | 被策略拒绝 `{ toolName, reason, reasonType }` |
| `turn.retry` | SDK 上游重试，`{ retryCount, reason, waitMs }`（映射 `api_retry`） |
| `turn.model_queued` | 模型排队中（映射 `model_queue_status`），前端可展示等待提示 |
| `turn.done` | `{ text, numTurns, durationMs, totalCredits }` |
| `turn.error` | `{ subtype, errorCode?, message, errors? }`，`errorCode` 用于前端区分可重试/不可重试 |
| `auth.expired` | PAT 过期，前端提示用户联系管理员刷新 |
| `session.compact` | 上下文已压缩，含压缩前后 token 数（映射 `compact_boundary`） |
| `error` | 服务端异常 |
| `heartbeat` | 15s 一次，保活 + 防代理超时 |

**兜底规则**：映射层 `switch` 必须有 `default` 分支，对所有未识别的 SDK 消息类型做 `logger.debug({ rawType, rawSubtype })` 记录。SDK 可能在未来版本增加新 subtype，应用不能因为收到未知消息就崩溃。

### 错误处理与恢复

SDK 报告失败有三个层次，处理优先级从高到低：

**① Result 消息（Agent 已结束但任务未成功）**

收到 `ResultMessage` 后先检查 `subtype` + `is_error`，再用可选的 `error_code` 选择恢复策略：

| 分类 | 错误码 | 处理策略 |
| --- | --- | --- |
| **认证/配额** | 105 | 触发 `onAuthExpired` 回调，刷新凭据后重建会话；不原样重试 |
| | 110, 113–119, 122 | 配额耗尽类，**绝不重试**，直接通知用户等待或升级 |
| **请求/策略** | 406, 416, 430, 80411, 80412 | 输入内容问题，**绝不原样重试**，需修改后重新提交 |
| **轮数/预算** | 47902 | 先排查循环和工具失败，确认需要后再提高 `maxTurns` |
| | `error_max_budget_usd` | 费用上限触达，通知用户，不重试 |
| **瞬时故障** | 500, 10408, 10500, 10605 | **仅此分类允许重试**：有次数上限（≤ 2 次）的指数退避 + 随机抖动 |
| **自定义模型** | 100400, 100401, 100403 | 检查 Provider 配置，不重试 |
| **未知** | 其他数值 | 记录日志（含 `sessionId`、`subtype`、`error_code`、`errors`），走 `error_during_execution` 兜底分支 |

> **重试原则**：只对已确认属于瞬时故障的错误码重试，且必须设置最大尝试次数 + 指数退避 + 随机抖动。认证、配额、策略、输入类错误必须先改变条件再运行。

**② SDK 异常（会话无法启动或维持）**

在 `query()` 迭代外捕获，按类型分别处理：

| 异常类型 | 含义 | 处理 |
| --- | --- | --- |
| `AbortError` | 主动取消（停机/中断） | 正常退出，记录 info 日志 |
| `ProtocolVersionMismatchError` | SDK/CLI 协议版本不兼容 | 启动自检应已拦截；若运行时出现，记录 error 并通知运维 |
| `ModelPolicyTimeoutError` | `resolveModel` 回调超时 | 一期不用 `resolveModel`，不应出现；若出现，记录 error |
| `QoderCliProcessError` | CLI 进程意外退出 | 读 `exitCode` / `stderr` 诊断，按退出码分类处理（见下） |
| `AuthAccessTokenEnvVarError` | PAT 环境变量不存在 | 启动配置问题，fail fast |
| `UnsupportedCliCapabilityError` | CLI 缺少所需能力 | 升级 CLI 或降级功能 |

**③ CLI 进程退出码（仅 Transport 诊断）**

| 退出码 | 含义 |
| --- | --- |
| 0 | 正常退出 |
| 1 | 通用失败 |
| 41 | 认证失败（也会触发 `onAuthExpired`） |
| 42 | 命令行参数无效 |
| 44 | 沙箱致命错误 |
| 52 | 配置致命错误 |
| 53 | 轮数限制致命错误 |
| 54 | 工具执行致命错误 |
| 130 | 取消/中断 |

**认证过期回调**：创建 `query()` 时必须注册 `onAuthExpired`：

```ts
onAuthExpired: () => {
  // 1. 向该会话事件流推送 auth.expired 事件
  // 2. 日志告警
  // 3. 不自动重试——等管理员刷新 token 后由前端重建会话
}
```

**日志要求**：一条完整的失败记录应包含——SDK 版本、CLI 版本（从 `system/init` 消息取）、`session_id`、Result `subtype`、`error_code`、`errors`、异常类型、`code`、进程退出码和信号。**绝不记录** PAT、完整 prompt 或工具输出。

---

## 6. 权限（默认最小，配置驱动）

单进程服务不需要复杂的运行时审批，用**静态策略 + 兜底黑名单**即可：

```ts
// readonly 档（默认）
tools: ['Read', 'Grep', 'Glob', 'WebFetch', 'WebSearch']
allowedTools: ['Read', 'Grep', 'Glob']
disallowedTools: ['Bash', 'Write', 'Edit']
permissionMode: 'dontAsk'      // 关键：未预授权直接拒绝，绝不弹交互

// workspace 档（在会话工作区内产出文件）
tools: [..., 'Write', 'Edit']
allowedTools: [..., 'Write', 'Edit']
disallowedTools: ['Bash']      // Bash 默认永不开放
permissionMode: 'acceptEdits'
```

配套三条硬约束（用 hooks 强制，不依赖模型自觉）：

1. **路径隔离**：每会话 `cwd = {workspaceRoot}/{sessionId}`，`PreToolUse` 校验路径前缀，越界直接 deny
2. **输出截断**：`PostToolUse` 用 `updatedToolOutput` 截断到 8KB，防单条事件几 MB 打爆前端
3. **Bash 禁用**：`disallowedTools` 优先级最高，即使模型想调用也不会执行

> 若将来确实需要人工审批：加 `permissions.ask: true` 开关，`canUseTool` 把请求挂到内存待批列表，配 `GET/POST /v1/sessions/:id/approvals`。**一期不做。**

---

## 7. 并发控制（单实例版）

不需要 Redis，进程内三个结构就够：

| 机制 | 实现 | 作用 |
| --- | --- | --- |
| **全局并发闸** | 进程内 Semaphore(`maxConcurrent`) | 限制同时存活的 CLI 进程数，防内存打爆 |
| **有界队列** | 数组 + 上限 `queueMax` | 闸满时排队，返回 `202 + ticket`；队列也满 → `429 + Retry-After` |
| **会话内串行** | 每个 Actor 一个 `concurrency: 1` 队列 | 同一 `sessionId` 绝不开第二个 `query()` |

**三条容易错、但很重要的点**：

- **队列必须有界。** 有界 + 快速失败，永远优于无界 + 全员超时。
- **排队时间不计入单轮超时。** 分别记 `queuedMs` 和 `executionMs`，否则高峰期会批量误判执行超时。
- **预热池 refill 要限流**（并发 ≤ 2 + 失败退避），否则一次抖动会「疯狂拉起 CLI → 内存打满 → 更多重试」雪崩。

**会话内串行的价值**（这层做好，「好用」才成立）—— 把 SDK 能力直接翻译成前端语义：

| 前端行为 | 服务端动作 |
| --- | --- |
| 连发多条消息 | 排队按序执行 |
| 用户改主意要插话 | `priority: 'now'`，打断当前回复优先处理 |
| 补充背景但不想触发回复 | `shouldQuery: false` |
| 想停但不发新消息 | `interrupt()`，会话保留 |

---

## 8. 会话生命周期

```
新建 → 活跃（长驻 CLI，可打断）→ 空闲 → 回收进程 → 冷存（上下文已落盘）
                    ↑                                      │
                    └──────────── resume 冷恢复 ────────────┘
```

空闲超过 `idleTTL` 就 `interrupt()` → `close()` 释放进程，上下文因为在 `QODER_CONFIG_DIR` 里已落盘，下次请求用 `resume: sessionId` 重新拉起即可。**进程重启同理**：重启后所有会话都是冷存态，用户发下一条消息时自动恢复，无感知。

**会话发现（重启后）**：进程内存 `Map` 重启即清空，前端持有的 `sessionId` 需要能被识别。处理策略：

1. **启动时重建索引**：`SessionRegistry` 初始化时调用 SDK 的 `listSessions()` 扫描 `QODER_CONFIG_DIR` 下的持久化会话，将已知 `sessionId` 写入内存索引（状态标记为 `cold`）。
2. **消息触发恢复**：前端对冷存会话发 `POST /v1/sessions/:id/messages` 时，`SessionActor` 用 `resume: sessionId` 创建新 `query()`，状态转为 `active`。
3. **GET 兜底**：`GET /v1/sessions/:id` 先查内存索引；命中冷存态则返回 `{ status: 'cold', sessionId }`，前端知道会话还在、只是没跑起来。
4. **清理**：`DELETE /v1/sessions/:id` 同时删除 SDK 持久化文件和内存索引。

---

## 9. 日志

用 `pino`（结构化、快、生态成熟），三个输出目的地：

| 文件 | 内容 |
| --- | --- |
| `app.log` | 全量 info 级：请求进出、会话生命周期、事件统计 |
| `error.log` | 仅 error 级 + 堆栈，方便快速定位故障 |
| `usage.jsonl` | **每轮一行 JSON**，含 `sessionId/turnId/model/numTurns/durationMs/tokens/credits/toolCalls` |

`usage.jsonl` 就是「计费 + 排查」的最小实现——不引数据库也能对账和做容量分析，需要时一行 `jq` 就能出报表。

**字段约定**：每条日志带 `sessionId` / `turnId`（用 `AsyncLocalStorage` 透传，高并发下不会串味）。

**脱敏**：工具入参默认**只记工具名 + 入参大小**，完整入参需开 `logging.logToolInput: true`（`debug` 级）。日志里绝不出现 token。

**切分**：`pino-roll` 按天切，或者交给 `logrotate`（配置见 §10）。

---

## 10. 部署（systemd，无 Docker）

**目录**

```
/opt/qoder-server/                     # 程序（dist + node_modules）
/etc/qoder-server/config.yaml          # 配置
/var/lib/qoder-server/data/            # 会话历史 + 工作区（需持久化）
/var/log/qoder-server/                 # 日志
```

**`/etc/systemd/system/qoder-server.service`**

```ini
[Unit]
Description=QoderServer
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=qoder
Group=qoder
WorkingDirectory=/opt/qoder-server
ExecStart=/usr/bin/node /opt/qoder-server/dist/index.js
Restart=always
RestartSec=5
TimeoutStopSec=45

Environment=NODE_ENV=production
EnvironmentFile=/etc/qoder-server/qoder-server.env   # 放 token，权限 600

# 资源护栏（按实测调整）
MemoryMax=6G
LimitNOFILE=65535

# 安全基线
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/var/lib/qoder-server /var/log/qoder-server

[Install]
WantedBy=multi-user.target
```

**`/etc/logrotate.d/qoder-server`**

```
/var/log/qoder-server/*.log {
    daily
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    su qoder qoder
}
```

**Nginx 反代 SSE 必配**（否则流会被缓冲住）：

```nginx
location /v1/ {
    proxy_pass         http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header   Connection '';
    proxy_buffering    off;          # 关键
    proxy_cache        off;
    proxy_read_timeout 3600s;        # 长连接
    chunked_transfer_encoding off;
}
```

**启动自检（fail fast）**：进程启动时用 `startup()` 做一次冒烟——校验 CLI 能起、token 有效、模型列表能取。任一失败**直接退出**，让 systemd 重启并让 `readyz` 不通过，而不是带病接收流量。

**认证传递**：代码中用 `accessToken(config.qoder.token)` 显式传入从配置解析到的 token（而非 `accessTokenFromEnv()`），这样配置文件可以覆盖环境变量，且认证路径在 config 层统一校验。

**优雅停机**：收到 SIGTERM → 摘流量（停止接受新请求）→ 创建全局 `AbortController` 并 `abort()` → 等待在跑的 turn（grace 30s）→ 对每个活跃 `SessionActor` 调 `interrupt()` → `close()` → 退出。`AbortController` 贯穿到每个 `query()` 的 `options.abortController`，确保 SDK 层面也能及时取消。

---

## 11. 代码结构

约 13 个文件，每个职责单一：

```
src/
  index.ts            启动：加载配置 → 自检 → 起服务 → 注册停机钩子
  config.ts           配置加载 + zod 校验 + 环境变量覆盖
  logger.ts           pino 实例、AsyncLocalStorage 上下文、usage.jsonl
  server.ts           Fastify、路由注册、healthz/readyz、鉴权中间件
  routes/
    sessions.ts       会话 CRUD、发消息、interrupt
    events.ts         SSE 事件流（since 续传）
    tasks.ts          一次性任务（SSE 流式返回）
  session/
    registry.ts       Map 注册表 + 空闲扫描回收 + 启动时 listSessions() 重建冷存索引
    actor.ts          单会话：串行队列、事件缓冲、seq、超时、interrupt
  runner.ts           QoderRunner：query / startup 预热池 / 重试 / onAuthExpired 回调
  errors.ts           ★ Result error_code 分级策略 + SDK 异常分类 + 重试逻辑
  events.ts           ★ SDK 消息 → ServerEvent 映射（前端一切依赖它，必须单测）
  policy.ts           工具策略 + hooks（路径拦截、输出截断）
```

`events.ts` 和 `errors.ts` 是心脏：**用录制的 SDK 消息流做回归测试**，这两个文件最值得写测试。

---

## 12. 实施步骤

| 步骤 | 内容 | 验收 |
| --- | --- | --- |
| 1 | 压测探针：单次 `query()` + 并发 1/2/4/8 爬坡 | 拿到单会话真实内存、冷启动耗时、上游限流拐点 |
| 2 | 骨架：config + logger + Fastify + healthz | 能起来，`/healthz` 返回 200 |
| 3 | 一次性任务 `POST /v1/tasks`（SSE 流式） | 前端能看到打字机流式输出 |
| 4 | `events.ts` 映射 + `errors.ts` 错误分级 + 单测 | 增量不重复、工具结果已截断、错误码分级正确 |
| 5 | 会话：Actor + 串行队列 + idle 回收 + resume 冷恢复 | 杀进程重启后能接着聊 |
| 6 | SSE + `since` 断线续传 | 刷新页面不丢流 |
| 7 | 并发闸 + 有界队列 + 预热池 | 超限时返回 429 而非挂起 |
| 8 | 权限策略 + hooks 拦截 | 越权路径 100% 被拒 |
| 9 | systemd + logrotate + Nginx | 开机自启、日志按天切、SSE 不缓冲 |

第 1 步的压测数字决定后面所有并发参数，**别跳过**。

---

## 13. 本次不做，但留了口子

等真遇到再加，现在不为它付成本：

- **水平扩展** → 需要时引入 Redis：会话索引外置、事件总线、分布式并发闸与会话锁（fencing token 防「锁过期但上一轮还在跑」）
- **指标与告警** → 挂 `/metrics`（prom-client），核心看板就四个数：活跃会话数、队列长度、单轮 P95、错误率
- **用量治理** → `usage.jsonl` 导入 PG 即可出账单，不需要改服务
- **MCP 业务工具** → 用 `createSdkMcpServer()` 注册，让 Agent 按需查业务数据而不是把数据塞进 prompt
- **交互式审批** → `permissions.ask: true` + 待批列表接口
- **容器化** → 架构不变，只是打包形态

---

## 附：坑位清单（写代码时逐条对照）

1. **没配 `canUseTool` 又没用 `dontAsk`** → CLI 请求授权时 SDK 直接报错。服务端首跑失败的头号原因。
2. **增量流与整段 assistant 消息重叠** → 前端文本翻倍。映射层只下发 delta。
3. **工具输出不截断** → 一条事件几 MB，前端卡死 + token 爆炸。
4. **`WarmQuery` 复用** → 第二次 `query()` 抛错。预热池必须「取一个补一个」。
5. **从 `result.usage` 读请求级 credits** → 数据错误。请求级看 `assistant.message.usage.credits`。
6. **同一 `sessionId` 开两个 `query()`** → 会话文件双写，上下文错乱、`seq` 不再单调。
7. **队列无界** → 高峰期全员排队到超时，比快速失败更糟。
8. **排队时间算进单轮超时** → 高峰期批量误判超时，正常任务被 abort。
9. **预热池 refill 不限流** → 抖动时疯狂拉起 CLI，OOM 后触发更多重试，雪崩。
10. **代理没显式配置** → CLI 出网失败（不继承环境变量），但工具子进程可能继承，表现非常迷惑。
11. **`options.env` 覆盖时忘展开 `process.env`** → CLI 缺基础环境变量，行为诡异。
12. **几 MB 的同步 `JSON.parse`** → 阻塞事件循环，卡住所有会话。大 payload 一律流式处理。
13. **日志里打了 token 或完整工具入参** → 敏感信息泄漏。默认只记工具名 + 大小。
14. **`resolveModel` 默认 500ms 超时硬失败且不降级** → 一期用固定模型，别碰动态选模型。
15. **没注册 `onAuthExpired`** → PAT 在会话中途过期时会话静默死亡，前端只看到通用错误。必须注册回调推送 `auth.expired` 事件。
16. **`turn.error` 不带 `errorCode`** → 前端无法区分「配额耗尽」和「临时超时」，要么永远重试要么永远不重试。`errorCode` 是差异化恢复的前提。
17. **`POST /v1/tasks` 想同步返回** → `query()` 是异步流式，HTTP 同步等待会被 Nginx 超时切断。必须走 SSE。
18. **映射层没有 `default` 分支** → SDK 新增 subtype 时服务崩溃或丢消息。未识别消息必须 `logger.debug` 兜底。
19. **`persistSession` 依赖默认值不显式声明** → SDK 升级改了默认值，会话恢复悄无声息地坏掉。必须在配置中显式锁定。
20. **重启后不重建会话索引** → 前端持有的 `sessionId` 在重启后查不到，报 404。启动时必须调 `listSessions()` 恢复冷存索引。

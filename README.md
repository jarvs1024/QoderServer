# QoderServer

单进程、无外部依赖的 HTTP 网关服务，让前端通过 REST API 调用 Qoder Agent 并流式获取结果。

完整设计方案：[docs/QoderServer-设计方案.md](./docs/QoderServer-设计方案.md)

---

## 快速开始

```bash
# 1. 初始化（检测 Python、创建目录、生成配置、安装依赖）
./qoder-server.sh init <your-token>

# 2. 启动
./qoder-server.sh start

# 3. 验证
curl http://127.0.0.1:8080/healthz
```

### 管理脚本

```bash
./qoder-server.sh init [token]   # 初始化目录、配置、依赖
./qoder-server.sh start          # 启动
./qoder-server.sh stop           # 停止
./qoder-server.sh restart        # 重启
./qoder-server.sh status         # 状态检查（含健康探针）
./qoder-server.sh logs [N]       # 查看最近 N 行日志
```

---

## 技术栈

Python 3.10+ / **FastAPI** + **uvicorn** + `qoder-agent-sdk`

配置 Pydantic 校验 · 日志 logging + 按天切分 · SSE StreamingResponse · 部署 systemd

---

## 架构

```
前端 ──▶ Nginx :443 ──▶ qoder-server :8080 ──▶ qodercli 子进程 × N
         (buffering off)   FastAPI · 单进程        受并发限制
                                │
         test-run/config/ 配置 · test-run/data/ 数据 · test-run/logs/ 日志
```

---

## API 接口

当配置了 `server.apiKey` 时，业务接口需要 `X-API-Key` 请求头鉴权（`/healthz` 和 `/readyz` 除外）。`apiKey` 留空则免鉴权。

### 健康检查

#### `GET /healthz`

存活探针。进程在运行即返回 200。

**响应** `200 OK`
```json
{"status": "ok"}
```

#### `GET /readyz`

就绪探针。检查 CLI 是否可用、并发是否已满。

**响应** `200 OK` / `503 Service Unavailable`
```json
{"status": "ok"}
{"status": "at_capacity"}
```

---

### 会话管理

#### `POST /v1/sessions`

创建新会话。

**请求体**
```json
{
  "sessionId": "optional-custom-id"   // 可选，不传则自动生成 UUID
}
```

**响应** `201 Created`
```json
{
  "sessionId": "517c3ba2-58a6-40aa-918f-1432cb58bf6d",
  "status": "cold"
}
```

**错误**
- `409` — 会话已存在

---

#### `GET /v1/sessions/:id`

查询会话状态。

**响应** `200 OK`
```json
{
  "sessionId": "517c3ba2-...",
  "status": "cold",          // cold | active | idle | closing
  "createdAt": 1787971586422,
  "lastActivity": 1787971586422
}
```

**错误**
- `404` — 会话不存在

---

#### `DELETE /v1/sessions/:id`

关闭并回收会话。释放 CLI 进程和内存。

**响应** `204 No Content`

**错误**
- `404` — 会话不存在

---

### 消息与事件

#### `POST /v1/sessions/:id/messages`

向会话发送消息。冷会话会自动启动 SDK query。

**请求体**
```json
{
  "text": "你的消息内容",          // 必填
  "priority": "next"              // 可选：now | next | later
}
```

| priority | 行为 |
| --- | --- |
| `now` | 打断当前回复，优先处理 |
| `next` | 排队，下一个执行（默认） |
| `later` | 等当前轮结束后执行 |

**响应** `202 Accepted`
```json
{
  "turnId": "2ab252b9-abd5-4875-b2c6-4cf472e9"
}
```

**错误**
- `400` — 缺少 `text` 字段
- `404` — 会话不存在
- `409` — 会话正在关闭

---

#### `GET /v1/sessions/:id/events`

SSE 事件流。支持 `?since=<seq>` 断线续传。

**查询参数**
- `since` — 从指定序号之后开始推送（默认 `0`，推送全部缓冲事件）

**响应** `200 OK` · `Content-Type: text/event-stream`

```
data: {"seq":1,"ts":1787971908244,"turnId":"","type":"session.ready","payload":{"sessionId":"...","model":"Lite","permissionMode":"dontAsk"}}

data: {"seq":2,"ts":1787971912913,"turnId":"","type":"delta.thinking","payload":{"thinking":"The"}}

data: {"seq":7,"ts":1787971913081,"turnId":"","type":"delta.text","payload":{"text":"Hello to you!"}}

data: {"seq":8,"ts":1787971913540,"turnId":"","type":"turn.done","payload":{"text":"Hello to you!","numTurns":1,"durationMs":4343,"totalCredits":0}}
```

**事件类型**

| type | 说明 | payload |
| --- | --- | --- |
| `session.ready` | CLI 已就绪 | `sessionId`, `model`, `permissionMode` |
| `turn.start` | 本轮开始 | `turnId` |
| `turn.queued` | 并发满，排队中 | `position`, `estimatedWaitMs` |
| `delta.text` | 打字机增量文本 | `text` |
| `delta.thinking` | 推理过程 | `thinking` |
| `tool.call` | 工具调用 | `id`, `name`, `input` |
| `tool.result` | 工具结果（已截断） | `id`, `output`, `isError` |
| `tool.denied` | 工具被策略拒绝 | `toolName`, `reason`, `reasonType` |
| `turn.retry` | SDK 上游重试 | `retryCount`, `reason`, `waitMs` |
| `turn.model_queued` | 模型排队中 | `status`, `position` |
| `turn.done` | 轮次完成 | `text`, `numTurns`, `durationMs`, `totalCredits` |
| `turn.error` | 轮次出错 | `subtype`, `errorCode`, `message`, `errors` |
| `auth.expired` | PAT 过期 | `message` |
| `session.compact` | 上下文已压缩 | — |
| `error` | 服务端异常 | `message` |
| `heartbeat` | 保活（SSE 注释） | — |

---

#### `POST /v1/sessions/:id/turns/:turnId/interrupt`

中断正在执行的轮次。会话保留，可继续发消息。

**响应** `200 OK`
```json
{"ok": true}
```

---

### 任务（异步）

#### `POST /v1/tasks`

创建异步任务。后台执行，通过 `GET /v1/tasks/:taskId` 查询结果。

**请求体**
```json
{
  "prompt": "分析以下日志...",           // prompt 和 artifactId 至少填一个
  "artifactId": "art-uuid",            // 可选，引用已上传的文件
  "systemPrompt": "你是日志分析专家...",   // 可选，覆盖默认系统提示
  "sync": false                         // 可选，true 则同步等待结果返回
}
```

**响应** `202 Accepted`
```json
{
  "taskId": "d82cb11e-f431-4941-9170-4cd5b8b50723",
  "status": "pending"
}
```

`sync: true` 时直接返回完整结果（`200 OK`），格式同 `GET /v1/tasks/:taskId`。

---

#### `POST /v1/tasks/stream`

流式任务。返回 SSE 事件流，适合前端实时展示打字机效果。

**请求体**：同 `POST /v1/tasks`（不含 `sync` 字段）

**响应** `200 OK` · `Content-Type: text/event-stream`

---

#### `GET /v1/tasks/:taskId`

查询任务状态和结果。断线后可重取。

**响应** `200 OK`
```json
{
  "taskId": "d82cb11e-...",
  "batchId": null,
  "status": "done",
  "createdAt": 1787989839136,
  "startedAt": 1787989839137,
  "finishedAt": 1787989904622,
  "durationMs": 2015,
  "model": "Lite",
  "numTurns": 1,
  "result": "OK"
}
```

| status | 含义 |
| --- | --- |
| `pending` | 排队中 |
| `running` | 执行中 |
| `done` | 完成，`result` 有值 |
| `error` | 失败，`error` 有值 |

---

#### `GET /v1/tasks`

列出任务。支持过滤。

**查询参数**
- `batchId` — 按批次过滤
- `status` — 按状态过滤（pending / running / done / error）
- `limit` — 返回条数（默认 50）
- `offset` — 偏移量

**响应** `200 OK`
```json
{
  "tasks": [...],
  "total": 3
}
```

---

#### `DELETE /v1/tasks/:taskId`

删除任务记录。

**响应** `204 No Content`

---

### 批量任务

#### `POST /v1/batches`

批量创建任务组。所有子任务并行执行。

**请求体**
```json
{
  "items": [
    { "prompt": "分析失败原因", "artifactId": "art-001" },
    { "prompt": "分析失败原因", "artifactId": "art-002" },
    { "prompt": "分析失败原因", "artifactId": "art-003" }
  ],
  "systemPrompt": "你是测试日志分析专家，请分类归纳失败原因。"
}
```

`systemPrompt` 会应用到所有子任务，子任务也可单独设置 `systemPrompt` 覆盖。

**响应** `202 Accepted`
```json
{
  "batchId": "4f089848-01d4-4429-b36e-92c0eb231fa1",
  "taskIds": ["c538c210-...", "47165fcc-...", "521e68e0-..."],
  "total": 3
}
```

---

#### `GET /v1/batches/:batchId`

查询批量进度和各子任务结果。

**响应** `200 OK`
```json
{
  "batchId": "4f089848-...",
  "total": 100,
  "done": 45,
  "error": 2,
  "running": 3,
  "pending": 50,
  "progress": 47.0,
  "createdAt": 1787989839136,
  "tasks": [
    { "taskId": "c538c210-...", "status": "done", "result": "超时类" },
    { "taskId": "47165fcc-...", "status": "done", "result": "断言失败" },
    { "taskId": "521e68e0-...", "status": "running", "result": null }
  ]
}
```

---

#### `DELETE /v1/batches/:batchId`

删除批次及其所有子任务。

**响应** `204 No Content`

---

### 文件上传

#### `POST /v1/artifacts`

上传日志文件。返回 `artifactId` 供任务引用。适合大日志场景（避免 JSON body 过大）。

**请求** `multipart/form-data`
```
file: <二进制文件>
```

**响应** `201 Created`
```json
{
  "artifactId": "b01a68f8-e168-4299-8be1-6d18f1eea8b6",
  "filename": "case-001.log",
  "size": 524288
}
```

---

#### `GET /v1/artifacts/:artifactId`

查询文件元信息。

**响应** `200 OK`
```json
{
  "artifactId": "b01a68f8-...",
  "filename": "case-001.log",
  "size": 524288,
  "createdAt": 1787989839136
}
```

---

#### `DELETE /v1/artifacts/:artifactId`

删除已上传的文件。

**响应** `204 No Content`

---

### 模型

#### `GET /v1/models`

获取当前配置的可用模型。

**响应** `200 OK`
```json
{
  "models": ["Lite"]
}
```

---

### 典型场景调用示例

#### 单 case 分析

```bash
# 小日志：直接传
curl -X POST /v1/tasks -d '{
  "prompt": "分析以下日志的失败原因:\n<日志内容粘贴在这里>",
  "systemPrompt": "你是测试日志分析专家"
}'

# 大日志：先上传再分析
curl -X POST /v1/artifacts -F "file=@case-001.log"    # → artifactId
curl -X POST /v1/tasks -d '{"prompt":"分析失败原因","artifactId":"art-xxx"}'
curl GET /v1/tasks/:taskId                              # → result
```

#### 批量分析

```bash
# 1. 批量上传日志
A1=$(curl -s -X POST /v1/artifacts -F "file=@case-001.log" | jq -r .artifactId)
A2=$(curl -s -X POST /v1/artifacts -F "file=@case-002.log" | jq -r .artifactId)
# ... × 100

# 2. 批量下发
curl -X POST /v1/batches -d '{
  "items": [
    {"prompt":"分析失败原因","artifactId":"'$A1'"},
    {"prompt":"分析失败原因","artifactId":"'$A2'"}
  ],
  "systemPrompt": "你是测试日志分析专家，请分类归纳失败原因"
}'
# → { batchId, taskIds, total }

# 3. 轮询进度
curl /v1/batches/:batchId    # → { total:100, done:45, progress:45.0% }

# 4. 取单个结果
curl /v1/tasks/:taskId       # → { status:"done", result:"超时导致..." }
```

---

## 错误处理

### HTTP 状态码

| 状态码 | 含义 |
| --- | --- |
| `200` | 成功 |
| `201` | 创建成功 |
| `202` | 已接受（异步处理） |
| `204` | 删除成功 |
| `400` | 请求参数错误 |
| `401` | 缺少或错误的 `X-API-Key` |
| `404` | 资源不存在 |
| `409` | 冲突（会话已存在 / 正在关闭） |
| `500` | 服务端内部错误 |
| `503` | 服务未就绪 / 并发已满 |

### SDK 错误码映射

`turn.error` 事件的 `errorCode` 字段对应 SDK 错误码，前端可据此决定恢复策略：

| 分类 | 错误码 | 建议 |
| --- | --- | --- |
| 认证 | 105 | PAT 过期，需刷新凭据 |
| 配额 | 110, 113-119, 122 | 配额耗尽，不重试 |
| 输入 | 406, 416, 430, 80411, 80412 | 修改输入后重试 |
| 瞬时故障 | 500, 10408, 10500, 10605 | 可指数退避重试 |
| 自定义模型 | 100400, 100401, 100403 | 检查 Provider 配置 |

---

## 配置

`test-run/config/config.yaml`，敏感值走 `.env` 文件或环境变量。

```yaml
server:
  port: 8080
  host: 0.0.0.0
  api_key: ''                         # 留空则免鉴权；填写后前端需带 X-API-Key 头
  body_limit: 8mb
  cors_origins: ["http://localhost:3000"]

qoder:
  token: ${QODER_PERSONAL_ACCESS_TOKEN}
  config_dir: test-run/data/qoder
  model: auto                         # 原样透传: auto | lite | 具体模型ID（空串=不传，走 CLI 侧默认）
  proxy: null                         # 出网受限时配置
  profile: readonly                   # readonly | workspace
  persist_session: true

session:
  max_concurrent: 8
  queue_max: 32
  idle_ttl: 600000                    # 空闲 10min 回收
  max_lifetime: 7200000               # 会话总寿命 2h
  turn_timeout: 600000                # 单轮超时 10min
  max_turns: 30
  event_buffer_size: 2000             # SSE 断线续传缓冲

warm_pool:
  size: 2
  idle_ttl: 300000

logging:
  level: info
  dir: test-run/logs
  retention_days: 14
  log_tool_input: false               # true 才记录完整工具入参

storage:
  workspace_root: test-run/data/workspaces
  workspace_ttl: 604800000
```

---

## 日志

| 文件 | 内容 |
| --- | --- |
| `app.log` | 全量 info：请求进出、会话生命周期、SDK 消息 |
| `error.log` | 仅 error + 堆栈 |
| `usage.jsonl` | 每轮一行 JSON（sessionId/turnId/model/耗时/tokens/credits） |

工具入参默认只记工具名 + 大小，完整入参需开 `logging.logToolInput`。日志中绝不出现 PAT。

---

## 项目结构

```
QoderServer/
├── qoder-server.sh                  一键管理脚本（init/start/stop/restart/status/logs）
├── README.md
├── docs/
│   └── QoderServer-设计方案.md       完整设计文档（含 20 条坑位清单）
├── py/
│   ├── main.py                      入口
│   ├── requirements.txt             Python 依赖
│   ├── pytest.ini
│   ├── src/
│   │   ├── config.py                配置加载 + Pydantic 校验
│   │   ├── logger.py                结构化日志 + 按天切分
│   │   ├── events.py                SDK 消息 → ServerEvent 映射
│   │   ├── errors.py                错误码分级 + 异常分类 + 重试策略
│   │   ├── runner.py                QoderRunner：query() 会话管理
│   │   ├── server.py                FastAPI 应用 + 鉴权 + 生命周期
│   │   ├── task_store.py            任务持久化存储（状态/结果/事件）
│   │   ├── artifact_store.py        文件上传存储
│   │   ├── routes/
│   │   │   ├── sessions.py          会话 CRUD + 发消息 + interrupt
│   │   │   ├── events.py            SSE 事件流
│   │   │   ├── tasks.py             异步任务 + 流式任务 + 查询
│   │   │   ├── batches.py           批量任务组 + 进度查询
│   │   │   └── artifacts.py         文件上传/查询/删除
│   │   └── session/
│   │       ├── actor.py             单会话：事件缓冲 + 超时 + interrupt
│   │       └── registry.py          会话注册表 + 空闲/寿命扫描回收
│   └── tests/
└── test-run/                        运行时数据（init 自动创建）
    ├── config/config.yaml           配置文件
    ├── data/qoder/                  Qoder agent 配置数据
    ├── data/workspaces/             会话工作区 + 产物存储
    └── logs/                        服务日志 + 应用日志
```

---

## Nginx 反代配置

SSE 必须关闭缓冲，否则流会被卡住：

```nginx
location /v1/ {
    proxy_pass         http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header   Connection '';
    proxy_buffering    off;
    proxy_cache        off;
    proxy_read_timeout 3600s;
}
```

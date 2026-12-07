# miniagent

一个不依赖 langchain 的轻量 Python Agent 框架：基于 OpenAI SDK 接入 DeepSeek，提供**可视化对话页**（实时展示思考 / 工具调用 / 结果）、**工具与工作流编排**、**可对外服务的异步任务 API**（持久化、取消、鉴权、限流）。仓库内另含独立的 `CdpTools`（CDP 网页自动化）与 `vision` 视觉扩展模块（开发中）。

| 目录 | 说明 |
|---|---|
| `agent/` | 函数调用型 Agent 主体（FastAPI 服务 + WebSocket 聊天 + `/api/v1` 异步接口） |
| `CdpTools/` | 基于 Chrome DevTools Protocol 的网页元素拾取 + 流程编排 + 多进程执行工具 |
| `demo/` | 零依赖演示工具与工作流，用于展示前端执行流程（见 [demo/README.md](demo/README.md)） |
| `vision/` | 视觉行为扩展：截图 → PaddleOCR 观察/提取 → Agent 工具 → 视觉点击验证（MVP 开发中） |

## 特性

- **多轮工具编排**：`@tool` 装饰器从类型注解自动生成 Schema；LLM 自主决定调用与顺序
- **可视化执行时间线**：思考（流式）、调用、结果、回答四类步骤实时推送
- **任务持久化**：`/api/v1` 任务落 SQLite，进程重启不丢；支持协作式取消
- **服务安全**：API Key 鉴权 + 令牌桶限流 + 工具可见性过滤（`public` 元数据）
- **LLM 韧性**：指数退避重试、token usage 统计、全链路 logging
- **上下文管理**：字符预算滑动窗口裁剪 + 可选摘要压缩，tool 消息配对完整

## 界面预览

以下截图由 `demo/` 演示流程产生（演示台词与截图清单见 [demo/README.md](demo/README.md)）。

### 主界面

左侧对话区 + 右侧执行时间线，顶栏可切换角色：

![主界面](docs/images/web-main.png)

### 执行时间线

紫色思考（流式）、蓝色调用、绿色结果、黑色回答，四类卡片实时推送：

![时间线](docs/images/timeline.png)

### 工作流执行

LLM 编排 `weather_brief` 慢工具，展示长任务的调用与结果卡片：

![工作流](docs/images/demo-workflow.png)

### 角色切换

切换 `data_analyst` 角色后重置会话并更换提示词：

![角色](docs/images/roles.png)

## 架构

```mermaid
graph LR
    A["Web /ws/chat 聊天页"] --> L["run_agent 多轮循环"]
    B["/api/v1 异步任务"] --> T[("SQLite 任务表<br/>持久化 · 取消 · 并发限流")]
    B --> L
    L --> R["run_tool 快慢线程池<br/>结果 JSON 化 + 限长"]
    L --> C["LLM 客户端<br/>重试 · usage 统计 · logging"]
    C --> D[("DeepSeek API")]
    S["security.py<br/>API Key 鉴权 · 令牌桶限流"] -.-> A
    S -.-> B
    X["工具注册表<br/>@tool / @workflow"] --> R
```

## 快速开始

### 环境要求

- Python 3.12
- `CdpTools` 的捕获器需要图形界面，浏览器需 Chrome / Edge（只用 agent 可忽略）

### 安装

```bash
# Windows
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt          # agent 核心（Web 服务 / 工具 / 测试客户端）

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 可选扩展（只用 agent 核心不需要安装）
pip install -r CdpTools/requirements-cdp.txt    # CDP 网页自动化（含 PyQt5 捕获器）
pip install -r vision/requirements-vision.txt   # 视觉模块（PaddleOCR 重依赖）
```

### 配置密钥

复制 `agent/.env.example` 为 `agent/.env` 并填写（该文件已被 `.gitignore` 忽略，不要提交）：

```ini
API_KEY=sk-xxxxxxxxxxxxxxxx
DS_URL=https://api.deepseek.com

# 对外服务安全（可选）
AGENT_API_KEY=              # 配置后 /api/v1 与 /ws/chat 需携带此 key；留空 = 开发模式放行
AGENT_RATE_LIMIT_PER_MIN=20 # 每 caller 每分钟请求数上限
AGENT_INTENT_ROUTING=0      # 1 = 启用意图路由到工作流
```

### 运行

```bash
python main.py            # 生产入口
python demo/start_demo.py # 演示入口：额外注册 demo 工具/工作流
```

启动后访问 <http://127.0.0.1:8008>：网页内可切换角色、对话，并在右侧时间线实时查看 agent 的思考、工具调用与执行结果。

## agent：函数调用型 Agent

### 目录结构

```
miniagent/
├── agent/                      # Agent 主体（Python 包，相对导入）
│   ├── agent_tools/
│   │   ├── build_tools.py      # @tool 装饰器 + Schema 自动生成 + 注册（public/required 元数据）
│   │   └── command_exec.py     # 执行 shell 命令（本地示例，未注册进工具表）
│   ├── dbase/
│   │   └── db_query.py         # SQLAlchemy 通用查询工具（标识符校验 + 参数绑定 + 行数限量）
│   ├── fs/
│   │   ├── sandbox.py          # 路径沙箱：白名单根目录 + 逃逸/符号链接拦截 + 敏感文件黑名单
│   │   └── file_ops.py         # 受限文件 CRUD 工具（读/写/编辑/删除/列目录，public=False）
│   ├── workflows/
│   │   ├── registry.py         # @workflow 注册 + run_workflow 调度
│   │   └── demo_workflow.py    # 示例工作流（text_upper / text_stats）
│   ├── llm/
│   │   ├── agent.py            # LLM 客户端：流式调用、重试、usage、system_msg(role)
│   │   ├── agent_loop.py       # AgentStep + run_agent 多轮循环（取消 / 摘要压缩）
│   │   ├── context.py          # 上下文裁剪：字符预算滑动窗口 + 可选摘要
│   │   ├── intent.py           # 意图识别：LLM 分类 + 工作流路由
│   │   └── prompts.py          # Prompt 角色库
│   ├── task/
│   │   └── runner.py           # 工具执行器：快慢池分流 + 超时 + 结果标准化
│   ├── web/
│   │   ├── app.py              # FastAPI：WS /ws/chat + 静态聊天页
│   │   └── static/             # 前端页面（原生 HTML/JS/CSS）
│   ├── service/
│   │   ├── async_api.py        # /api/v1/*：提交 / 查询 / 取消
│   │   ├── task_store.py       # 任务 SQLite 存取层
│   │   └── security.py         # API Key 鉴权 + 令牌桶限流
│   ├── .env                    # 密钥（已被 git 忽略，不入仓）
│   └── .env.example            # 密钥模板（只写键名）
├── demo/                       # 演示工具与工作流（零外部依赖）
├── tests/                      # 单元测试与服务冒烟测试
├── docs/                       # 项目说明书与截图
├── main.py                     # 统一入口：python main.py
├── CdpTools/                   # CDP 工具（详见 CdpTools/README.md）
└── requirements.txt
```

### 模块一览

| 模块 | 作用 |
|---|---|
| `agent_tools/build_tools.py` | `@tool` 装饰器：从类型注解自动生成 function-calling Schema 并注册；`get_tools(include_private=...)` / `get_registry()` |
| `dbase/db_query.py` | `query_database(db_url, table, fields, filters, limit)` 通用查询，`@tool` 注册，标识符校验 + 参数绑定 + 行数限量 |
| `fs/sandbox.py` | `check_path(path, for_write)` 路径沙箱：`AGENT_FS_ROOTS` 白名单 + resolve 逃逸拦截 + 敏感文件黑名单；skills/插件复用同一校验 |
| `fs/file_ops.py` | `file_read / file_write / file_edit / file_delete / file_list` 五个受限文件工具，`public=False` 仅本地会话可见，删除移动到 `.trash/` 可恢复 |
| `workflows/` | `@workflow` 注册短固定工作流，`run_workflow(name, **kwargs)` 统一调度；自动包装为慢工具（300s 超时） |
| `llm/agent_loop.py` | `run_agent()` 多轮循环：流式输出 → 解析 tool_calls → 执行 → 回填；参数错误回填重试；协作式取消（`cancel_event`） |
| `llm/context.py` | `trim_messages()` 字符预算裁剪（默认 30000），保证 tool 配对；`summarize_fn` 摘要压缩开关 |
| `llm/intent.py` | `detect_intent(text, client)` 意图分类；`route_to_workflow()` 按置信度路由到工作流 |
| `task/runner.py` | 快/慢线程池分流执行 + 超时 + `normalize_result()`（JSON 化 + 6000 字符限长） |
| `web/app.py` | 聊天页 + `WS /ws/chat`（握手鉴权 + 限流）+ `GET /roles`、`/workflows` |
| `service/async_api.py` | `POST /api/v1/chat` 提交、`GET /api/v1/task/{id}` 查询、`POST /api/v1/task/{id}/cancel` 取消 |
| `service/task_store.py` | 任务 SQLite 存取（重启不丢，清理只淘汰终态任务） |
| `service/security.py` | API Key 鉴权依赖 + 内存令牌桶限流（/api/v1 与 /ws/chat 共用） |

### 对外接口

```bash
# macOS / Linux
curl -X POST http://127.0.0.1:8008/api/v1/chat \
     -H "Content-Type: application/json" \
     -d '{"message": "1+1 等于几", "role": "default"}'
# → {"task_id": "...", "status": "queued"}
```

```powershell
# Windows PowerShell（中文消息需显式 UTF-8 编码）
$body = [System.Text.Encoding]::UTF8.GetBytes('{"message": "1+1 等于几", "role": "default"}')
$resp = Invoke-RestMethod -Uri "http://127.0.0.1:8008/api/v1/chat" -Method Post `
        -ContentType "application/json" -Body $body

# 查询结果；include_steps=true 附带全部执行步骤
Invoke-RestMethod -Uri "http://127.0.0.1:8008/api/v1/task/$($resp.task_id)?include_steps=true"

# 取消任务（协作式：运行中的单个工具无法强杀，轮间退出）
Invoke-RestMethod -Uri "http://127.0.0.1:8008/api/v1/task/$($resp.task_id)/cancel" -Method Post
```

> 注意：PowerShell 里 `curl` 是 `Invoke-WebRequest` 的别名，不接受 `-X/-H/-d` 参数；
> 想用 Unix 风格请写 `curl.exe`。

鉴权与限流（`AGENT_API_KEY` 配置后生效）：

```bash
curl -X POST http://127.0.0.1:8008/api/v1/chat \
     -H "X-API-Key: <你的key>" -H "Content-Type: application/json" \
     -d '{"message": "...", "role": "default"}'
```

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8008/api/v1/chat" -Method Post `
    -Headers @{ "X-API-Key" = "你的key" } -ContentType "application/json" `
    -Body ([System.Text.Encoding]::UTF8.GetBytes('{"message": "...", "role": "default"}'))
```

WebSocket：连接 `ws://127.0.0.1:8008/ws/chat`，发送 `{"message": "...", "role": "default"}`，逐条接收 `{"type": "step", "step": {...}}`，最终收到 `{"type": "done", "content": "..."}`（或 `{"type": "error", ...}`）。步骤 `step.type` 为 `reasoning / tool_call / tool_result / answer`。

异步任务查询响应（含完整执行步骤）：

![异步任务查询](docs/images/api-task.png)

### 测试

```bash
python -m unittest discover -s tests -p "test_*.py"   # 全部单元测试（无需密钥）
python tests/test_phase4_6_smoke.py                   # 服务冒烟测试（自动起停）
```

### 当前进度

- [x] 工具 Schema 自动生成与注册（含 `public` 可见性元数据）
- [x] LLM 客户端与多轮对话（指数退避重试 + usage 统计 + logging + 协作式取消）
- [x] 通用数据库查询工具（`agent/dbase`）
- [x] 工作流注册与示例（`agent/workflows`）
- [x] Prompt 角色库与 `system_msg(role)` 切换
- [x] Web 可视化对话页（`agent/web`）
- [x] 对外异步服务接口（`agent/service`）：SQLite 持久化 + 取消 + 并发上限 + 鉴权限流
- [x] 上下文管理：字符预算裁剪 + 可选摘要压缩（`summarizer` 参数）
- [x] 意图识别真实实现（`AGENT_INTENT_ROUTING=1` 启用路由）
- [x] 文件 CRUD 工具 + 路径沙箱（`agent/fs`）：白名单根目录、逃逸拦截、敏感文件黑名单、大小限制
- [ ] 前端逻辑测试与 CI

## demo：前端演示

`demo/` 提供一组零外部依赖的演示工具（模拟天气、掷骰子、数字统计）与演示工作流（`weather_brief`），
按 [demo/README.md](demo/README.md) 的演示台词提问，即可在时间线上完整展示
**思考 → 调用 → 结果 → 回答** 的全流程：

```bash
python demo/start_demo.py
# 试试输入：对比北京和上海的天气，再掷一次骰子
```

## CdpTools

仓库地址：[https://github.com/Kallen6/CdpTools](https://github.com/Kallen6/CdpTools.git)

基于 CDP 做网页自动化，不写 CSS/XPath、不依赖 Selenium：用捕获器在浏览器里点选元素，存成 JSON 元素库，脚本里按「分组 + 元素名」操作元素。

```bash
python CdpTools/capture/element_capture_qt.py   # 1. 捕获元素，保存为元素库 JSON
python CdpTools/examples/run_parallel.py --list # 2. 查看示例任务
```

```python
from cdp_flow import Browser

browser = Browser.launch(port=9222, library="CdpTools/examples/demo_lib.json")
tab = browser.new_tab("https://example.com/")
tab.group("demo").element("search_input").input_text("hello")
```

完整说明（元素库格式、API 速查、多进程规则、常见问题）见 [`CdpTools/README.md`](CdpTools/README.md)。

## vision：视觉行为模块（MVP 开发中）

基于截图的视觉扩展，**MVP 已闭环（P1～P4 全部完成）**：
本地图片 / CDP 浏览器页面截图 → PaddleOCR 识别 → 结构化元素列表（`element_id` + 原图坐标 `bbox_px`）→ Agent 可调用工具（观察 / 提取 / 点击）→ 动作后截图验证。
后续可选：自定义 YOLO UI 控件检测（P5）。详见 `vision/reference/` 本地开发文档（不入库）。

```
vision/
├── requirements-vision.txt     # 重型可选依赖：paddlepaddle 3.3.1 + paddleocr 3.8.0
├── src/
│   ├── schemas.py              # 数据契约：Frame / Element / Observation / ActionResult + 错误码
│   ├── runtime.py              # VISION_* 配置、OCR 引擎懒加载单例、FrameStore（容量+TTL）
│   ├── capture/                # 截图捕获：本地图片（PNG/JPEG 字节头解析尺寸）、CDP 截图
│   ├── perception/             # PaddleOCR 引擎适配与观察管线（过滤：关键词/区域/数量）
│   ├── actions/                # 坐标换算、贝塞尔轨迹、CDP 鼠标输入、动作后验证（P4 已实现）
│   ├── models/                 # 本地模型缓存（不入库，清单见 models/MODELS.md）
│   └── tools/                  # vision_observe / vision_extract / vision_click（P3+P4 已实现）
├── tests/                      # 离线单元测试 + 集成脚本（基准截图 / OCR 基准 / 点击冒烟）
└── artifacts/                  # 运行产物：截图、基准报告（不入库）
```

### 安装（可选，不影响核心服务）

```bash
pip install -r vision/requirements-vision.txt
```

未安装视觉依赖或未开启开关时，`python main.py` 行为与原有一致。

### 主要配置（`VISION_*`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `VISION_TOOLS_ENABLED` | `0` | 为 `1` 时启动注册视觉 Agent 工具（P3 已实现） |
| `VISION_MODEL_DIR` | `vision/src/models` | 模型缓存目录（不入库） |
| `VISION_ARTIFACT_DIR` | `vision/artifacts` | 截图与基准报告产物目录（不入库） |
| `VISION_OCR_VARIANT` | `mobile` | OCR 模型变体：`mobile`（默认，快）/ `medium`（慢约 4 倍） |
| `VISION_OCR_LANG` | `ch` | OCR 语言（指定模型名时忽略） |
| `VISION_MAX_ELEMENTS` | `80` | 单次观察返回元素上限，超出置 `truncated` |
| `VISION_ACTIONS_ENABLED` | `0` | 为 `1` 时允许 `vision_click` 真实执行（P4 已实现） |
| `VISION_CDP_PORT` | `9335` | CDP 截图/点击浏览器调试端口（被外部浏览器占用时自动换端口，不复用他人实例） |
| `VISION_CDP_HEADLESS` | `1` | CDP 浏览器无头模式 |
| `VISION_ALLOW_FILE_URL` | `0` | 为 `1` 时才允许 `file://` 页面观察（默认禁用，防本地敏感文件被 OCR） |
| `VISION_ALLOWED_IMAGE_DIRS` | 空 | 本地图片观察白名单（分号分隔）；`vision/artifacts` 始终允许 |
| `VISION_DRY_RUN` | `1` | 为 `1` 时强制 dry-run（只返回轨迹计划不发送事件） |

### Agent 工具用法（P3 已完成）

`VISION_TOOLS_ENABLED=1` 时启动 `python main.py`（或 `demo/start_demo.py`），Agent 获得 `vision_operator` 角色与三个慢工具：

| 工具 | 输入 | 返回 |
|---|---|---|
| `vision_observe` | `image_path` 或 `page_url`（二选一）+ 可选 `contains`/`region_px`/`limit` | 元素列表（文本、`bbox_px`、置信度、`element_id`）+ 截图引用 |
| `vision_extract` | `target`（目标文本）+ `image_path` 或 `page_url` | 匹配元素及坐标，`matched=0` 表示未找到 |
| `vision_click` | `frame_id` + `element_id` + `dry_run`（默认 true） | 轨迹计划 / 执行结果 + 动作后验证 `passed/unknown`（`public=False`，不进对外工具表） |

`vision_click` 双重安全门：`VISION_ACTIONS_ENABLED=1` 且 `VISION_DRY_RUN=0` 才发送真实事件；
陈旧帧（页面已离开/TTL 过期）返回 `stale_frame`，越界返回滚动建议，动作后重截图验证。
三个工具均支持可选 `session` 参数：会话命名空间隔离（A2），点击时需与观察一致。
安全边界（阶段 A）：`image_path` 仅允许白名单目录（默认 `vision/artifacts` + `VISION_ALLOWED_IMAGE_DIRS`）；
`file://` 页面默认禁用；CDP 不复用非本模块启动的浏览器。
对话示例（`vision_operator` 角色）：「打开 https://example.com 并提取页面上的链接文字」「点击页面上的‘登录’按钮」。

### 测试与基准

```bash
python -m unittest discover -s vision/tests -p "test_*.py"    # 104 个离线单元测试（假 OCR，视觉依赖缺失时相关用例自动跳过）
python vision/tests/integration/capture_baseline.py           # CDP 生成基准截图（需 Chrome/Edge + PyChromeDevTools）
python vision/tests/integration/bench_ocr.py --truth vision/tests/integration/baseline_truth.json
python vision/tests/integration/click_smoke.py                # 视觉点击冒烟（自动开启真实点击，4 用例）
```

### 实测结论（Windows CPU，2026-12-04）

- paddlepaddle 3.3.1 的 MKLDNN/PIR 推理路径存在兼容问题（`NotImplementedError`），已固定 `enable_mkldnn=False`
- 默认 `PP-OCRv5_mobile` 检测+识别模型：1280x720 ≈2.3s、2560x1440 ≈5.3s/图，测试页 6 个真实文本（含低对比度）全部命中
- 坐标约定：识别结果统一为原截图像素坐标 `bbox_px=[x1,y1,x2,y2]`；序列化不含 base64，截图仅以产物引用传递

### 规划中（未实现）

- **P5**：自定义 YOLO UI 控件检测（定位无文字图标等非文本控件；不阻塞 MVP）

## 更新日志

### 2026.12.04 vision 阶段 A：安全与并发加固（Review 后修复）

- **图片路径沙箱**：`image_path` 仅允许 `vision/artifacts` + `VISION_ALLOWED_IMAGE_DIRS`（分号分隔）白名单目录，越权路径先于存在性检查被拦截
- **`file://` 默认禁用**：防止本地敏感文件（如 `.env`）被页面渲染后 OCR 泄露；受控测试页用 `VISION_ALLOW_FILE_URL=1` 显式开启（`click_smoke.py` 已内置）
- **CDP 端口归属**：不复用非本模块启动的浏览器；端口被外部实例占用时自动换端口（`_select_port`），杜绝误操作用户浏览器
- **并发修复**：CDP 会话启动/导航全程持锁；`FrameStore` 新增 `session` 命名空间（观察/提取/点击工具可选 `session` 参数，跨会话帧不可见）
- **健壮性**：`mousePressed` 后异常也保证 `mouseReleased`（try/finally）；视觉单测 PIL 依赖改为可选（未安装时相关用例自动跳过，不再 collection 失败）
- 视觉单测增至 104 个（新增 16 个阶段A专项用例），根目录回归 95 个通过；点击冒烟复验 4/4 passed

### 2026.12.04 vision 视觉模块 P4：视觉点击、轨迹与动作验证（MVP 闭环）

- 新增 `vision/src/actions/`：`coordinates.py`（screenshot_px→CSS 换算、视口判定与滚动建议）、`trajectory.py`（分段三次贝塞尔轨迹，时长 0.25~1.2s 自适应，种子可复现）、`mouse.py`（CDP `Input.dispatchMouseEvent` 逐点移动 + 点击，dry-run 零事件）、`verifier.py`（动作后重截图，页面级/目标区域双差异率验证）
- 新增 `vision/src/tools/interact.py`：`vision_click`（`public=False` 慢工具）；双重安全门（`VISION_ACTIONS_ENABLED=1` 且 `VISION_DRY_RUN=0` 才真实执行）；陈旧帧/越界/元素缺失结构化错误
- `vision_operator` Prompt 升级：点击流程、stale_frame 必须重新观察、验证失败不盲目重试
- 测试页增加点击反应（状态栏 + 背景色/输入框底色变化）供像素验证
- 集成冒烟 `click_smoke.py`：4 用例（按钮×2/链接/输入框聚焦）全部 executed=True 且验证 passed
- 视觉单测增至 88 个，根目录回归 95 个通过

### 2026.12.04 vision 视觉模块 P3：Agent 工具接入

- 新增 `vision/src/capture/cdp_capture.py`：复用 CdpTools 启动/复用 CDP 浏览器，支持 `page_url` 观察（URL 协议白名单，单标签模型，会话退出清理）
- 新增 `vision/src/tools/`：`vision_observe` / `vision_extract` 慢工具（`VISION_TOOLS_ENABLED` 开关控制注册；输出有界，超预算自动裁剪并落盘完整结果）；`vision_operator` 角色 Prompt（先观察、按 element_id 选择、不编造坐标）
- 启动导入链：`main.py` 与 `demo/start_demo.py` 按开关注册，依赖缺失仅告警不阻塞
- 安全修复：`/api/v1` 任务执行改用 `get_tools(include_private=False)`，私有/动作工具不再对外暴露（含回归测试）
- 配置模板：`agent/.env.example` 新增 `VISION_*` 键名
- 视觉单测增至 61 个，根目录回归 95 个通过

### 2026.12.04 vision 视觉模块 P1+P2：OCR 观察核心与基准基线

- 新增 `vision/`：数据契约（`schemas.py`）、运行时（`runtime.py`：`VISION_*` 配置 / OCR 懒加载 / FrameStore）、截图捕获层（本地图片 + CDP）、PaddleOCR 引擎适配与观察管线（`perception/`）
- 重型依赖隔离：`vision/requirements-vision.txt`（paddlepaddle 3.3.1 + paddleocr 3.8.0），未安装不影响核心服务与测试
- 基准评测：`basic_controls.html` 固定布局测试页 + CDP 基准截图脚本 + OCR 基准报告（mobile 模型 1280x720 ≈2.3s，真值全命中）
- 已知约束：MKLDNN/PIR 推理路径不兼容，固定 `enable_mkldnn=False`；默认 `PP-OCRv5_mobile` 模型（`VISION_OCR_VARIANT` 可切换）
- 视觉离线单测 50 个通过（假 OCR），根目录 93 个回归测试不受影响

### 2026.11.24 文件 CRUD 与路径沙箱

- 新增 `agent/fs/sandbox.py`：`check_path()` 路径沙箱（`AGENT_FS_ROOTS` 白名单、`../` 与符号链接逃逸拦截、`.env`/`.db`/密钥等敏感文件黑名单），供文件工具与未来 skills/插件共用
- 新增 `agent/fs/file_ops.py`：`file_read`（行号分页）/ `file_write`（覆盖/追加）/ `file_edit`（唯一匹配替换）/ `file_delete`（移入 `.trash/`）/ `file_list`（glob 过滤）五个工具，默认 `public=False`
- 新增配置：`AGENT_FS_ROOTS` / `AGENT_FS_MAX_READ_BYTES` / `AGENT_FS_MAX_WRITE_BYTES`（见 `.env.example`）
- 新增 `tests/test_file_ops.py`：28 个用例覆盖逃逸拦截与 CRUD 全流程

### 2026.11.23 文档与演示

- README 重构：特性速览、架构图、界面预览占位、目录结构更新
- 新增 `demo/`：演示工具与工作流 + 演示台词脚本 + 截图清单

### 2026.11.17 P1/P2：从开发自用升级为可对外服务

- **任务持久化**：`/api/v1` 任务落 SQLite（`agent/data/tasks.db`），重启不丢；清理只淘汰终态任务
- **任务取消与并发控制**：新增 `POST /api/v1/task/{id}/cancel`（协作式取消）；信号量限同时执行 4 个任务；修复异步任务可能被垃圾回收的问题
- **鉴权与限流**：配置 `AGENT_API_KEY` 后 `/api/v1` 与 `/ws/chat` 强制校验（未配置 = 开发模式放行）；令牌桶限流默认 20 次/分钟，超限 401/429
- **LLM 韧性**：调用失败指数退避重试（3 次）；token usage 统计；全链路 logging
- **循环健壮性**：工具参数解析失败/必填缺失回填结构化错误让模型重试；达到轮数上限时优先返回已有结论
- **上下文摘要压缩**：`run_agent(summarizer=...)` 可选，被裁历史压缩为记忆保留（默认关闭）
- **意图路由**：`AGENT_INTENT_ROUTING=1` 启用，命中工作流时缩小工具集（默认关闭）
- **工具可见性**：`@tool(public=False)` 私有工具机制；`tests/` 修复 gitignore 误忽略

### 2026.11.09 P0：可靠性基础

- 工具结果标准化：统一 JSON 输出 + 6000 字符限长截断（`agent/task/runner.py`）
- 上下文长度管理：字符预算滑动窗口裁剪，保证 tool 消息配对完整（`agent/llm/context.py`）

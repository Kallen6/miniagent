# miniagent

[![CI](https://github.com/Kallen6/miniagent/actions/workflows/ci.yml/badge.svg)](https://github.com/Kallen6/miniagent/actions/workflows/ci.yml)

一个不依赖 langchain 的轻量 Python Agent 框架：基于 OpenAI SDK 接入 DeepSeek，提供**可视化对话页**（实时展示思考 / 工具调用 / 结果）、**工具与工作流编排**、**可对外服务的异步任务 API**（持久化、取消、鉴权、限流）。仓库内另含独立的 `CdpTools`（CDP 网页自动化）与 `vision` 视觉扩展模块；核心框架可 `pip install -e .` 安装（分发名 `miniagent-core`）。

## 特性

- **多轮工具编排**：`@tool` 装饰器从类型注解自动生成 Schema；LLM 自主决定调用与顺序
- **可视化执行时间线**：思考（流式）、调用、结果、回答四类步骤实时推送
- **任务持久化**：`/api/v1` 任务落 SQLite，进程重启不丢；支持协作式取消
- **服务安全**：API Key 鉴权 + 令牌桶限流 + 工具可见性过滤（`public` 元数据）
- **LLM 韧性**：指数退避重试、token usage 统计、全链路 logging
- **上下文管理**：字符预算滑动窗口裁剪 + 可选摘要压缩，tool 消息配对完整

## 界面预览

以下截图由 `demo/` 演示流程产生（演示台词与截图清单见 [demo/README.md](demo/README.md)）：

**主界面**（左侧对话区 + 右侧执行时间线，顶栏可切换角色）

![主界面](docs/images/web-main.png)

**执行时间线**（紫色思考 / 蓝色调用 / 绿色结果 / 黑色回答，四类卡片实时推送）

![时间线](docs/images/timeline.png)

**工作流执行**（LLM 编排 `weather_brief` 慢工具）

![工作流](docs/images/demo-workflow.png)

**角色切换**（切换 `data_analyst` 角色后重置会话并更换提示词）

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

# 作为 Python 库安装（可编辑模式）
pip install -e .    # 分发名 miniagent-core；按需 extras：.[cdp] / .[capture] / .[vision]
```

### 配置密钥

复制 `agent/.env.example` 为 `agent/.env` 并填写（已被 `.gitignore` 忽略，不要提交）：

```ini
API_KEY=sk-xxxxxxxxxxxxxxxx
DS_URL=https://api.deepseek.com

# 对外服务安全（可选）
AGENT_API_KEY=              # 配置后 /api/v1 与 /ws/chat 需携带此 key；留空 = 开发模式放行
AGENT_RATE_LIMIT_PER_MIN=20 # 每 caller 每分钟请求数上限
AGENT_INTENT_ROUTING=0      # 1 = 启用意图路由到工作流
```

全部键与默认值（含文件沙箱 / 视觉 / CDP 捕获器三套体系）见[项目说明书 1.4 配置总表](docs/项目说明书.md)。

### 运行

```bash
python main.py            # 生产入口
python demo/start_demo.py # 演示入口：额外注册 demo 工具/工作流
```

启动后访问 <http://127.0.0.1:8008>：网页内可切换角色、对话，并在右侧时间线实时查看 agent 的思考、工具调用与执行结果。

## 测试

```bash
python -m unittest discover -s tests -p "test_*.py"    # 单元测试 + CdpClient 协议层测试（无需密钥）
python -m unittest discover -s vision/tests -p "test_*.py"   # 视觉离线测试
node tests/frontend/test_core.js                        # 前端纯逻辑测试（Node 14+）
python tests/test_phase4_6_smoke.py                     # 服务冒烟测试（自动起停）
```

## 仓库导航

| 目录 | 说明 |
|---|---|
| `agent/` | 函数调用型 Agent 主体（FastAPI 服务 + WebSocket 聊天 + `/api/v1` 异步接口） |
| `demo/` | 零依赖演示工具与工作流（见 [demo/README.md](demo/README.md)） |
| `CdpTools/` | CDP 网页元素拾取 + 流程编排 + 多进程执行（见 [CdpTools/README.md](CdpTools/README.md)） |
| `vision/` | 视觉行为扩展：截图 → PaddleOCR 观察/提取 → Agent 工具 → 视觉点击验证 |
| `docs/` | 项目说明书（配置/使用/扩展/FAQ 单一来源）与 [更新日志](docs/CHANGELOG.md) |
| `mkd/` | 开发笔记与阶段落地总结（不入库） |

**vision（MVP 已闭环）**：默认关闭（`VISION_TOOLS_ENABLED=0`），开启后 Agent 获得 `vision_operator` 角色与三个慢工具（`vision_observe` / `vision_extract` / `vision_click`），点击带双重安全门与动作后验证。配置、安全边界、测试与基准详见[项目说明书 2.7](docs/项目说明书.md)；规划中的 P5（YOLO UI 控件检测）不阻塞 MVP。

**CdpTools**：不写 CSS/XPath、不依赖 Selenium——用捕获器在浏览器里点选元素存成 JSON 元素库，脚本里按「分组 + 元素名」操作元素，支持 `@task` 多进程。安装与完整 API 见 [CdpTools/README.md](CdpTools/README.md)。

```python
from cdp_flow import Browser

browser = Browser.launch(port=9222, library="CdpTools/examples/demo_lib.json")
tab = browser.new_tab("https://example.com/")
tab.group("demo").element("search_input").input_text("hello")
```

## 当前进度

- [x] 工具 Schema 自动生成与注册（含 `public` 可见性元数据）
- [x] LLM 客户端与多轮对话（指数退避重试 + usage 统计 + logging + 协作式取消）
- [x] 通用数据库查询工具（`agent/dbase`）
- [x] 工作流注册与示例（`agent/workflows`）
- [x] Prompt 角色库与 `system_msg(role)` 切换
- [x] Web 可视化对话页（`agent/web`）
- [x] 对外异步服务接口（`agent/service`）：SQLite 持久化 + 取消 + 并发上限 + 鉴权限流
- [x] 上下文管理：字符预算裁剪 + 可选摘要压缩（`summarizer` 参数）
- [x] 意图识别真实实现（`AGENT_INTENT_ROUTING=1` 启用路由）
- [x] 文件 CRUD 工具 + 路径沙箱（`agent/fs`）
- [x] 打包分发（`pyproject.toml`，`miniagent-core`）与依赖分层安装
- [x] CI（GitHub Actions 双平台：单元测试 + 视觉离线测试 + 冒烟）
- [x] CdpClient 协议层离线单测（42 个）与前端纯逻辑测试（`core.js`）

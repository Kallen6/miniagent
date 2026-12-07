# 更新日志

> 历史沿革自 README 迁移至此（README 保持着陆页形态）；各阶段实现细节见 `mkd/` 开发笔记。

### 2026.12.07 修复计划落地：依赖隔离 / 打包分发 / 巨石拆分 / CI / 测试补齐（C1–C9）

- **C1 依赖隔离**：新增 `CdpTools/requirements-cdp.txt`，根 `requirements.txt` 移除 PyQt5 三件套与 PyChromeDevTools（websocket-client 因冒烟测试客户端保留）；`vision/requirements-vision.txt` 补 PyChromeDevTools
- **C2 打包分发**：新增 `pyproject.toml`（分发名 `miniagent-core`，extras：`cdp` / `capture` / `vision`）；补 `vision/__init__.py`；验证 `pip install -e .` 与仓库外导入
- **C3 巨石拆分**：`element_capture_qt.py`（3020 行）机械拆分为 `capture/` 包（config / constants / cdp_scripts / cdp_client / ui 五对话框与主窗 / app）；旧入口薄壳兼容；最大单文件 892 行
- **C6 协议层测试**：`cdp_client.py` 新增 42 个离线单测（fake websocket 注入，覆盖三类失败、事件分流、拾取四类返回、截图/采集链、连接生命周期）
- **C4 仓库卫生**：venv `miniagt/` 更名 `.venv/`；`pri/` 草稿清理；`.gitignore` 去重
- **C5 CI**：GitHub Actions（ubuntu + windows 矩阵跑 137 + 104 个单测；冒烟独立 job 观察稳定性）
- **C8 前端测试**：纯逻辑抽取 `static/core.js`（routeMessage / stepCardSpec / truncateText / sortRoles）+ 14 个离线断言（Node 14 兼容运行器）
- **C7/C9 文档收敛**：README 瘦身为着陆页；接口/配置/FAQ 收敛至项目说明书单源；说明书新增三套配置体系统一总表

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

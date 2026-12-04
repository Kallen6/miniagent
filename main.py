"""miniagent 统一入口：启动 Web 对话页与对外异步服务。

运行后访问 http://127.0.0.1:8008
"""
import logging

import uvicorn

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # 显式指定 WS 实现，避免 auto 探测失败时静默禁用 WebSocket（握手 404）
    # 视觉工具按开关注册（VISION_TOOLS_ENABLED=1 时生效；依赖缺失仅告警，不阻塞启动）
    try:
        from vision.src.tools import register_vision_tools

        register_vision_tools()
    except ImportError as exc:
        logging.getLogger("miniagent").warning("视觉模块不可用，跳过注册: %s", exc)
    uvicorn.run("agent.web.app:app", host="127.0.0.1", port=8008, ws="websockets-sansio")

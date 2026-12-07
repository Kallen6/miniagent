"use strict";

/* 纯逻辑核心（无 DOM 依赖）：供 app.js 渲染消费，并被 tests/frontend 离线单测。
 * 约定：只做数据 → 数据的映射，不触碰 document/window。
 */

/* WS 消息路由：step / done / error 三类，未知消息返回 null（前端忽略）。 */
function routeMessage(msg) {
  if (!msg || typeof msg !== "object") return null;
  if (msg.type === "step" && msg.step) return { kind: "step", step: msg.step };
  if (msg.type === "done") return { kind: "done", content: msg.content };
  if (msg.type === "error") return { kind: "error", message: msg.message };
  return null;
}

/* 超长文本截断：超出 limit 时截断并以省略号结尾（时间线卡片限长展示）。 */
function truncateText(text, limit) {
  const s = String(text == null ? "" : text);
  return s.length > limit ? s.slice(0, limit) + " …" : s;
}

/* step → 时间线卡片规格：节点类名、徽标文案、正文与等宽标记。
 * reasoning 的流式聚合含 DOM 状态，留在 app.js 处理；其余三类在此映射。 */
function stepCardSpec(step) {
  if (!step || typeof step !== "object") return null;
  if (step.type === "tool_call") {
    return {
      cls: "toolcall",
      badge: `调用 ${step.tool_name}`,
      mono: true,
      text: JSON.stringify(step.tool_args),
    };
  }
  if (step.type === "tool_result") {
    return {
      cls: "toolresult",
      badge: `结果 · ${step.tool_name}`,
      mono: true,
      text: truncateText(step.tool_result, 600),
    };
  }
  if (step.type === "answer") {
    return {
      cls: "answer",
      badge: "回答",
      mono: false,
      text: truncateText(step.content, 400),
    };
  }
  return null;
}

/* 角色列表排序：default 固定最前，其余按本地化字典序。 */
function sortRoles(roles) {
  return (roles || []).slice().sort((a, b) =>
    a === "default" ? -1 : b === "default" ? 1 : a.localeCompare(b));
}

/* node（离线单测 require）导出；浏览器环境下函数即为全局。 */
if (typeof module !== "undefined" && module.exports) {
  module.exports = { routeMessage, truncateText, stepCardSpec, sortRoles };
}

"use strict";

/* core.js 离线单测（纯逻辑，无 DOM / 无服务依赖）。
 * 运行：node tests/frontend/test_core.js   （Node 14+，assert 迷你运行器）
 */

const assert = require("assert");
const {
  routeMessage, truncateText, stepCardSpec, sortRoles,
} = require("../../agent/web/static/core.js");

let passed = 0;
function t(name, fn) {
  fn();
  passed += 1;
  console.log(`ok - ${name}`);
}

/* ---------- routeMessage ---------- */

t("routeMessage: step 消息路由到 step 且透传 step 对象", () => {
  const step = { type: "tool_call", tool_name: "t", tool_args: {} };
  const routed = routeMessage({ type: "step", step });
  assert.deepStrictEqual(routed, { kind: "step", step });
});

t("routeMessage: done 消息携带最终回答", () => {
  assert.deepStrictEqual(routeMessage({ type: "done", content: "答案" }),
    { kind: "done", content: "答案" });
});

t("routeMessage: error 消息携带错误文案", () => {
  assert.deepStrictEqual(routeMessage({ type: "error", message: " boom" }),
    { kind: "error", message: " boom" });
});

t("routeMessage: 未知类型/非法输入返回 null（前端忽略）", () => {
  assert.strictEqual(routeMessage({ type: "whatever" }), null);
  assert.strictEqual(routeMessage({ type: "step" }), null);   // 缺 step
  assert.strictEqual(routeMessage(null), null);
  assert.strictEqual(routeMessage("oops"), null);
});

/* ---------- truncateText ---------- */

t("truncateText: 短文本原样返回", () => {
  assert.strictEqual(truncateText("hello", 600), "hello");
});

t("truncateText: 超限截断并以省略号结尾", () => {
  const out = truncateText("x".repeat(601), 600);
  assert.strictEqual(out.length, 602);                        // 600 + " …"
  assert.ok(out.endsWith(" …"));
});

t("truncateText: 空值安全", () => {
  assert.strictEqual(truncateText(null, 10), "");
  assert.strictEqual(truncateText(undefined, 10), "");
});

/* ---------- stepCardSpec ---------- */

t("stepCardSpec: tool_call → toolcall 卡片，正文为参数 JSON", () => {
  const spec = stepCardSpec({ type: "tool_call", tool_name: "query", tool_args: { a: 1 } });
  assert.deepStrictEqual(spec, {
    cls: "toolcall", badge: "调用 query", mono: true, text: '{"a":1}',
  });
});

t("stepCardSpec: tool_result → toolresult 卡片，600 字限长", () => {
  const spec = stepCardSpec({ type: "tool_result", tool_name: "query", tool_result: "r".repeat(700) });
  assert.strictEqual(spec.cls, "toolresult");
  assert.strictEqual(spec.badge, "结果 · query");
  assert.strictEqual(spec.mono, true);
  assert.strictEqual(spec.text.length, 602);                  // 600 + " …"
});

t("stepCardSpec: tool_result 未超限原样返回", () => {
  const spec = stepCardSpec({ type: "tool_result", tool_name: "q", tool_result: "短结果" });
  assert.strictEqual(spec.text, "短结果");
});

t("stepCardSpec: answer → answer 卡片，400 字限长", () => {
  const spec = stepCardSpec({ type: "answer", content: "a".repeat(401) });
  assert.deepStrictEqual([spec.cls, spec.badge, spec.mono], ["answer", "回答", false]);
  assert.strictEqual(spec.text.length, 402);
});

t("stepCardSpec: reasoning/未知类型返回 null（reasoning 流式留在 app.js）", () => {
  assert.strictEqual(stepCardSpec({ type: "reasoning", content: "…" }), null);
  assert.strictEqual(stepCardSpec(null), null);
});

/* ---------- sortRoles ---------- */

t("sortRoles: default 固定最前，其余字典序", () => {
  assert.deepStrictEqual(
    sortRoles(["data_analyst", "vision_operator", "default", "alpha"]),
    ["default", "alpha", "data_analyst", "vision_operator"]);
});

t("sortRoles: 缺省/空列表安全且不改原数组", () => {
  assert.deepStrictEqual(sortRoles(null), []);
  const src = ["b", "a"];
  sortRoles(src);
  assert.deepStrictEqual(src, ["b", "a"]);
});

console.log(`\n${passed} assertions passed`);

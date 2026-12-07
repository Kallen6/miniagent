"""注入页面的 JS 采集/定位计数脚本（纯字符串，无 Python 逻辑）。"""

# --------------------------------------------------------------------------- #
# 采集函数：Runtime.callFunctionOn 的 functionDeclaration，`this` = 被点中的元素
# 返回链路 + 每层的全部候选属性（供界面勾选），不做取舍
# --------------------------------------------------------------------------- #
CAPTURE_FN = r"""
function () {
    var el = this;

    var NOISE = /^data-v-[0-9a-f]+$|[0-9a-f]{8,}/i;
    var stable = function (v) {
        return !!v && v.split(/\s+/).every(function (c) { return c && !NOISE.test(c); });
    };
    // Shadow DOM 穿透：shadow 内节点 parentElement 为 null，需从 host 继续向上
    var parentOf = function (n) {
        if (n.parentElement) return n.parentElement;
        var p = n.parentNode;
        return (p && p.nodeType === 11 && p.host) ? p.host : null;
    };
    var kidsOf = function (n) {
        return Array.prototype.slice.call((n.parentNode && n.parentNode.children) || []);
    };
    // index 必须与匹配脚本里的 getIndex 完全一致（都用 parentElement.children），
    // 否则采集出的 index 值在实际定位时永远匹配不上
    var indexOf = function (n) {
        if (!n || !n.parentElement) return 0;
        var k = Array.prototype.slice.call(n.parentElement.children || []);
        var i = k.indexOf(n);
        return i < 0 ? 0 : i;
    };
    var attrsOf = function (n) {
        var o = {};
        for (var i = 0; i < n.attributes.length; i++) {
            var a = n.attributes[i];
            o[a.name] = (a.value || '').slice(0, 200);
        }
        return o;
    };
    // 稳定性打分：语义化文本 > 显式标识 > 结构信息；hash 类特征判 0（不可用）
    var score = function (k, v) {
        if (!v) return 0;
        if (k === 'aria-label' || k === 'placeholder') return 100;
        if (k === 'name' || k === 'title' || k === 'alt') return 90;
        if (k === 'innerText') return v.length <= 20 ? (/\d/.test(v) ? 55 : 80) : 40;
        if (k === 'id') return stable(v) ? 70 : 0;
        if (k === 'class') return stable(v) ? 60 : 0;
        if (k === 'role' || k === 'type') return 50;
        return 10;
    };

    try { el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }); } catch (e) {}

    // root -> leaf，方向与定位端逐层收窄一致
    var chain = [];
    for (var n = el; n && n.nodeType === 1; n = parentOf(n)) chain.unshift(n);

    var ATTRS = ['aria-label', 'placeholder', 'name', 'title', 'alt', 'role', 'type', 'id', 'class'];

    var layers = chain.map(function (n, i) {
        var src = {}, k;
        for (var a = 0; a < ATTRS.length; a++) { k = ATTRS[a]; src[k] = n.getAttribute(k); }
        src.innerText = (n.innerText || '').trim();

        var best = 0;
        for (k in src) { if (src[k]) best = Math.max(best, score(k, src[k])); }

        var rules = [];
        for (k in src) {
            if (!src[k]) continue;                       // 空值不展示
            var s = score(k, src[k]);
            rules.push({ name: k, type: '等于', value: src[k], score: s,
                         recommended: s > 0 && s === best });
        }
        // 该层没有任何可用特征时，index 作为唯一可精确定位的兜底
        rules.push({ name: 'index', type: '等于', value: String(indexOf(n)), score: 0,
                     recommended: best === 0 });

        return {
            index: i,
            tag: n.tagName.toLowerCase(),
            text: (n.innerText || '').trim().slice(0, 40),
            id: n.getAttribute('id') || '',
            cls: (n.getAttribute('class') || '').slice(0, 60),
            rules: rules,
            best: best
        };
    });

    var xpathOf = function (e) {
        var segs = [];
        for (var m = e; m && m.nodeType === 1; m = parentOf(m)) {
            if (m.id && stable(m.id)) {
                return '//*[@id="' + m.id + '"]' + (segs.length ? '/' + segs.join('/') : '');
            }
            var i = 1;
            for (var s = m.previousElementSibling; s; s = s.previousElementSibling) {
                if (s.tagName === m.tagName) i++;
            }
            segs.unshift(m.tagName.toLowerCase() + '[' + i + ']');
        }
        return '/' + segs.join('/');
    };

    var r = el.getBoundingClientRect();
    return {
        tag_name: el.tagName.toLowerCase(),
        outer_html: (el.outerHTML || '').slice(0, 200000),
        xpath: xpathOf(el),
        attributes: attrsOf(el),
        node_path: chain.map(function (n) {
            return {
                tag: n.tagName.toLowerCase(),
                attributes: attrsOf(n),
                index: indexOf(n),
                sibling_count: kidsOf(n).length,
                innerText: (n.innerText || '').trim().slice(0, 300)
            };
        }),
        layers: layers,
        target_index: chain.length - 1,
        rect: { x: r.left, y: r.top, width: r.width, height: r.height },
        page_rect: {
            x: r.left + (window.scrollX || 0),
            y: r.top + (window.scrollY || 0),
            width: r.width, height: r.height
        }
    };
}
"""

# --------------------------------------------------------------------------- #
# 定位计数脚本：按 node_path 从根到叶逐层收窄，每层用启用的规则过滤
# payload = {"node_path": [...], "checked": [层索引...], "node_rules": {层索引: {属性: [方式, 值, 启用]}}}
# 返回匹配到的元素数量与前若干个样本（供列表展示与浏览器高亮）
# --------------------------------------------------------------------------- #
COUNT_FN_TMPL = r"""
(function () {
    try {
        var data = __PAYLOAD__;
        var nodePath = Array.isArray(data.node_path) ? data.node_path : [];
        var rawChecked = Array.isArray(data.checked) ? data.checked : [];
        var rulesByNode = data.node_rules || {};
        // '' / 'count' = 只统计；其余动作在定位到元素后就地执行（见下方分支）
        var action = (data.action || '').toString();
        // 清除标记不需要定位，放在最前面（定位失败提前 return 时也能正常清除）
        if (action === 'clear_marks') {
            try {
                var staleMarks = window.__elecap_marks__;
                if (staleMarks && staleMarks.destroy) staleMarks.destroy();
            } catch (e) {}
            return { ok: true, action: action, cleared: true };
        }

        function normalizeChecked(arr, n) {
            var seen = {}, out = [];
            for (var i = 0; i < arr.length; i++) {
                var v = arr[i];
                if (typeof v !== 'number' || v < 0 || v >= n || seen[v]) continue;
                seen[v] = true; out.push(v);
            }
            out.sort(function (a, b) { return a - b; });
            return out;
        }
        function matchValue(val, rule) {
            val = (val || '').toString();
            var t = (rule[0] || '等于').toString();
            var v = (rule[1] === undefined || rule[1] === null) ? '' : rule[1].toString();
            if (t === '等于') return val === v;
            if (t === '包含') return val.indexOf(v) >= 0;
            if (t === '正则') { try { return new RegExp(v).test(val); } catch (e) { return false; } }
            return false;
        }
        function activeRules(ruleMap) {
            var out = [];
            if (!ruleMap) return out;
            for (var k in ruleMap) {
                var r = ruleMap[k];
                if (!r || !r[2]) continue;               // [方式, 值, 是否启用]
                out.push({ name: k, type: r[0], value: r[1] });
            }
            return out;
        }
        function getIndex(el) {
            if (!el || !el.parentElement) return 0;
            var children = Array.prototype.slice.call(el.parentElement.children || []);
            var idx = children.indexOf(el);
            return idx < 0 ? 0 : idx;
        }
        function getAttrValue(el, name) {
            if (name === 'index') return getIndex(el).toString();
            if (name === 'innerText') return ((el.innerText || el.textContent || '') + '').trim();
            var val = '';
            try { val = el.getAttribute(name) || ''; } catch (e) {}
            return val;
        }
        function matchAttrs(el, ruleMap) {
            var rules = activeRules(ruleMap);
            for (var i = 0; i < rules.length; i++) {
                var r = rules[i];
                if (!matchValue(getAttrValue(el, r.name), [r.type, r.value])) return false;
            }
            return true;
        }
        // Shadow DOM 穿透，与采集端保持一致
        function traverseShadowRoots(root, tagName) {
            var out = [];
            var queryTag = (tagName || '').toLowerCase() || '*';
            function add(node) { if (node && node.nodeType === 1 && out.indexOf(node) < 0) out.push(node); }
            function collectWithin(r) {
                if (!r || !r.querySelectorAll) return;
                var nodes = [];
                try { nodes = Array.prototype.slice.call(r.querySelectorAll(queryTag)); } catch (e) { nodes = []; }
                for (var i = 0; i < nodes.length; i++) add(nodes[i]);
            }
            function collectAllShadow(r) {
                if (!r || !r.querySelectorAll) return;
                var hosts = [];
                try { hosts = Array.prototype.slice.call(r.querySelectorAll('*')); } catch (e) { hosts = []; }
                for (var i = 0; i < hosts.length; i++) {
                    var h = hosts[i];
                    try {
                        if (h && h.shadowRoot) { collectWithin(h.shadowRoot); collectAllShadow(h.shadowRoot); }
                    } catch (e) {}
                }
            }
            collectWithin(root);
            collectAllShadow(root);
            return out;
        }
        function collectCandidates(scope, tag) {
            var tagName = (tag || '').toLowerCase();
            if (!scope) return [];
            if (scope.nodeType === 9 || scope.nodeType === 11) return traverseShadowRoots(scope, tagName);
            if (scope.nodeType === 1) {
                var list = [];
                if (!tagName || (scope.tagName || '').toLowerCase() === tagName) list.push(scope);
                var within = traverseShadowRoots(scope, tagName);
                for (var i = 0; i < within.length; i++) if (list.indexOf(within[i]) < 0) list.push(within[i]);
                try {
                    if (scope.shadowRoot) {
                        var sub = traverseShadowRoots(scope.shadowRoot, tagName);
                        for (var j = 0; j < sub.length; j++) if (list.indexOf(sub[j]) < 0) list.push(sub[j]);
                    }
                } catch (e) {}
                return list;
            }
            return [];
        }
        function findMatches(scope, tag, ruleMap) {
            var cand = collectCandidates(scope, tag), out = [];
            for (var i = 0; i < cand.length; i++) {
                if (matchAttrs(cand[i], ruleMap)) out.push(cand[i]);
            }
            return out;
        }

        var steps = normalizeChecked(rawChecked, nodePath.length);
        if (!steps.length) return { ok: false, error: '没有勾选任何层' };

        var scopes = [document];
        var trace = [];
        for (var si = 0; si < steps.length; si++) {
            var idx = steps[si];
            var info = nodePath[idx] || {};
            var tag = (info.tag || '').toLowerCase();
            var ruleMap = rulesByNode[String(idx)] || {};
            var next = [];
            for (var sc = 0; sc < scopes.length; sc++) {
                var found = findMatches(scopes[sc], tag, ruleMap);
                for (var f = 0; f < found.length; f++) if (next.indexOf(found[f]) < 0) next.push(found[f]);
            }
            trace.push({ layer: idx, tag: tag, count: next.length });
            if (!next.length) {
                return { ok: true, count: 0, trace: trace, samples: [],
                         action: action, marked: 0 };
            }
            scopes = next;
        }

        var rectOf = function (e) {
            var r = e.getBoundingClientRect();
            return { x: r.left, y: r.top, width: r.width, height: r.height };
        };
        // 取前 50 个匹配位置（供需要坐标的场景使用）
        if (action === 'rects') {
            var rects = [];
            for (var ri = 0; ri < scopes.length && ri < 50; ri++) rects.push(rectOf(scopes[ri]));
            return { ok: true, count: scopes.length, action: action, rects: rects };
        }
        // 页面内自绘标记层：给全部匹配元素同时画框 + 左上角序号，滚动/缩放时实时跟随。
        // 不用 Overlay.highlightRect 的原因：一次只能画一个矩形（后画覆盖先画），
        // 且新版 Chrome 把它改成了 rect 参数，调用失败会被静默吞掉、界面上什么都看不到。
        if (action === 'marks') {
            try {
                var prevMarks = window.__elecap_marks__;
                if (prevMarks && prevMarks.destroy) prevMarks.destroy();
            } catch (e) {}
            // 兜底清理：万一上次的句柄丢了（如页面内跳转），按属性把残留覆盖层删掉
            var staleHosts = document.querySelectorAll('[data-elecap-marks]');
            for (var sh = 0; sh < staleHosts.length; sh++) {
                try { staleHosts[sh].parentNode.removeChild(staleHosts[sh]); } catch (e) {}
            }
            var limit = (typeof data.mark_limit === 'number' && data.mark_limit > 0)
                ? Math.min(data.mark_limit, 300) : 100;
            var host = document.createElement('div');
            host.setAttribute('data-elecap-marks', '1');
            host.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;'
                + 'pointer-events:none;z-index:2147483646;';
            (document.documentElement || document.body).appendChild(host);
            var boxes = [];
            for (var mk = 0; mk < scopes.length && mk < limit; mk++) {
                var box = document.createElement('div');
                box.style.cssText = 'position:fixed;box-sizing:border-box;pointer-events:none;'
                    + 'border:2px solid #ff5722;background:rgba(255,87,34,0.14);';
                var tag = document.createElement('div');
                tag.textContent = String(mk + 1);
                tag.style.cssText = 'position:absolute;left:-2px;min-width:18px;height:18px;'
                    + 'line-height:18px;padding:0 4px;background:#ff5722;color:#fff;'
                    + 'font:bold 12px/18px monospace;text-align:center;';
                box.appendChild(tag);
                host.appendChild(box);
                boxes.push({ box: box, tag: tag, el: scopes[mk] });
            }
            var painting = false;
            var paint = function () {
                painting = false;
                var vw = window.innerWidth || 0, vh = window.innerHeight || 0;
                for (var b = 0; b < boxes.length; b++) {
                    var it = boxes[b];
                    var el = it.el;
                    if (!el || !el.isConnected) { it.box.style.display = 'none'; continue; }
                    var r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0 || r.bottom < 0 || r.top > vh
                        || r.right < 0 || r.left > vw) {
                        it.box.style.display = 'none';      // 视口外不画，滚回来会自动出现
                        continue;
                    }
                    it.box.style.display = 'block';
                    it.box.style.left = r.left + 'px';
                    it.box.style.top = r.top + 'px';
                    it.box.style.width = Math.max(r.width, 2) + 'px';
                    it.box.style.height = Math.max(r.height, 2) + 'px';
                    // 元素贴视口顶部时，序号标签挪到框内，避免被裁掉
                    it.tag.style.top = (r.top >= 22 ? '-20px' : '0px');
                }
            };
            var schedule = function () {
                if (painting) return;
                painting = true;
                if (window.requestAnimationFrame) window.requestAnimationFrame(paint);
                else setTimeout(paint, 16);
            };
            var api = {
                repaint: schedule,
                focus: function (i) {
                    var it = boxes[i];
                    if (!it || !it.el) return false;
                    try { it.el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' }); }
                    catch (e) {
                        try { it.el.scrollIntoView(); } catch (e2) {}
                    }
                    try {
                        it.box.style.borderColor = '#1565c0';
                        it.box.style.background = 'rgba(21,101,192,0.25)';
                        it.tag.style.background = '#1565c0';
                        setTimeout(function () {
                            it.box.style.borderColor = '#ff5722';
                            it.box.style.background = 'rgba(255,87,34,0.14)';
                            it.tag.style.background = '#ff5722';
                        }, 1200);
                    } catch (e) {}
                    return true;
                },
                destroy: function () {
                    try {
                        window.removeEventListener('scroll', schedule, true);
                        window.removeEventListener('resize', schedule, true);
                    } catch (e) {}
                    try { if (host.parentNode) host.parentNode.removeChild(host); } catch (e) {}
                    if (window.__elecap_marks__ === api) window.__elecap_marks__ = null;
                }
            };
            window.__elecap_marks__ = api;
            window.addEventListener('scroll', schedule, true);
            window.addEventListener('resize', schedule, true);
            paint();
            return { ok: true, count: scopes.length, action: action, marked: boxes.length };
        }
        // 对首个匹配元素执行“点击 / 读取文本 / 写入文本”，用于验证定位是否为目标元素
        if (action === 'click' || action === 'text' || action === 'input') {
            var target = scopes[0];
            if (!target) return { ok: true, count: 0, action: action, found: false };
            try { target.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }); } catch (e) {}
            var targetRect = rectOf(target);
            var targetText = ((target.innerText || target.textContent || '') + '').trim().slice(0, 4000);
            if (action === 'click') {
                try { target.click(); } catch (e) { return { ok: false, error: String(e) }; }
            } else if (action === 'input') {
                var iv = (data.input_text === undefined || data.input_text === null)
                    ? '' : String(data.input_text);
                try {
                    if (target.isContentEditable) { target.textContent = iv; }
                    else { target.value = iv; }
                    target.dispatchEvent(new Event('input', { bubbles: true }));
                    target.dispatchEvent(new Event('change', { bubbles: true }));
                } catch (e) { return { ok: false, error: String(e) }; }
            }
            var currentValue = '';
            try {
                currentValue = target.isContentEditable
                    ? ((target.textContent || '') + '').slice(0, 200)
                    : (('' + (target.value === undefined ? '' : target.value)) || '').slice(0, 200);
            } catch (e) {}
            return { ok: true, count: scopes.length, action: action, found: true,
                     tag: target.tagName.toLowerCase(), text: targetText,
                     value: currentValue, rect: targetRect };
        }

        var samples = [];
        for (var i = 0; i < scopes.length && i < 100; i++) {
            var e = scopes[i];
            var rr = e.getBoundingClientRect();
            samples.push({
                tag: e.tagName.toLowerCase(),
                text: ((e.innerText || '') + '').trim().replace(/\s+/g, ' ').slice(0, 60),
                x: rr.left, y: rr.top, width: rr.width, height: rr.height
            });
        }
        return { ok: true, count: scopes.length, trace: trace, samples: samples };
    } catch (e) {
        return { ok: false, error: String(e) };
    }
})()
"""


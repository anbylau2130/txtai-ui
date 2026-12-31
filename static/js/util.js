/* 通用工具：DOM 构建、格式化、命中词标记 */

/** style 对象里的数字值浏览器会直接忽略（CSS 值必须带单位），这里统一补上 px。
 *  无单位属性（lineHeight、opacity、zIndex、flex 等）除外。 */
const UNITLESS = new Set(["lineHeight", "opacity", "zIndex", "flex", "flexGrow", "flexShrink", "order", "fontWeight", "zoom"]);

function applyStyle(el, style) {
  for (const [k, v] of Object.entries(style)) {
    if (v == null) continue;
    el.style[k] = typeof v === "number" && !UNITLESS.has(k) ? `${v}px` : v;
  }
}

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") applyStyle(el, v);
    else if (k === "html") el.innerHTML = v; // 仅用于服务端已转义的 HTML（Pygments 输出）
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k === "ref" && typeof v === "function") v(el);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

/** 供 el.replaceChildren(...kids(list)) 使用：过滤掉 null/false，避免被转成文字 "null" */
export const kids = (list) => [list].flat(Infinity).filter((c) => c != null && c !== false);

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export function fmtSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
  return `${(n / 1073741824).toFixed(2)} GB`;
}

export function fmtTime(s) {
  if (!s) return "";
  const cur = new Date();
  const sameYear = String(s).startsWith(String(cur.getFullYear()));
  return sameYear ? String(s).slice(5) : String(s);
}

export function fmtDur(sec) {
  if (sec == null || !isFinite(sec)) return null;
  sec = Math.round(sec);
  if (sec < 60) return `${sec} 秒`;
  if (sec < 3600) return `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`;
  return `${Math.floor(sec / 3600)} 小时 ${Math.floor((sec % 3600) / 60)} 分`;
}

export function debounce(fn, ms = 200) {
  let t;
  return (...a) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...a), ms);
  };
}

export function splitPath(name) {
  const i = (name || "").lastIndexOf("/");
  return i < 0 ? { dir: "", file: name || "" } : { dir: name.slice(0, i + 1), file: name.slice(i + 1) };
}

export function extOf(name) {
  const m = String(name || "").match(/\.([a-z0-9]+)$/i);
  return m ? m[1].toLowerCase() : "";
}

/**
 * 复制文本。返回 true 表示成功；false 表示当前环境没有 Clipboard API（http 访问 NAS 时常见），
 * 调用方应弹出手动复制框。
 */
export async function copyText(text) {
  try {
    if (!navigator.clipboard?.writeText) return false;
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * 在 root 的文本节点中把查询词用 <mark> 标出（大小写不敏感）。返回标记的数量，最多 maxMarks 个。
 */
export function markTerms(root, query, maxMarks = 600) {
  const q = query.toLowerCase().trim();
  if (!q) return 0;
  const tokens = [...new Set(q.split(/[^\p{L}\p{N}_]+/u).filter((t) => t.length >= 2 && !/^[a-z]{1,2}$/.test(t)))]
    .concat(q.length >= 2 ? [q] : [])
    .sort((a, b) => b.length - a.length);
  if (!tokens.length) return 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement.closest("mark,script,style") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);

  const find = (lower, from) => {
    let idx = -1, len = 0;
    for (const t of tokens) {
      const i = lower.indexOf(t, from);
      if (i >= 0 && (idx < 0 || i < idx || (i === idx && t.length > len))) { idx = i; len = t.length; }
    }
    return [idx, len];
  };

  let marks = 0;
  for (const node of nodes) {
    if (marks >= maxMarks) break;
    const text = node.nodeValue;
    const lower = text.toLowerCase();
    let [idx, len] = find(lower, 0);
    if (idx < 0) continue;
    const frag = document.createDocumentFragment();
    let pos = 0;
    while (idx >= 0 && marks < maxMarks) {
      frag.append(text.slice(pos, idx));
      const m = document.createElement("mark");
      m.textContent = text.slice(idx, idx + len);
      frag.append(m);
      marks++;
      pos = idx + len;
      [idx, len] = find(lower, pos);
    }
    frag.append(text.slice(pos));
    node.replaceWith(frag);
  }
  return marks;
}

export function timeAgo(ts) {
  if (!ts) return "";
  const d = Date.now() / 1000 - ts;
  if (d < 5) return "刚刚";
  if (d < 60) return `${Math.floor(d)} 秒前`;
  if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
  if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
  return `${Math.floor(d / 86400)} 天前`;
}

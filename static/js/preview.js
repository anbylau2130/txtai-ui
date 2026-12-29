/* 文件预览抽屉：分页加载、语法高亮、定位到行、Markdown 大纲 */

import { api, errMsg } from "./api.js";
import { icon } from "./icons.js";
import { state, setState } from "./state.js";
import { fmtSize, h, kids, splitPath } from "./util.js";

const PAGE = 1200;

export function Drawer() {
  const backdrop = h("div", { class: "drawer-backdrop hidden", onclick: close });
  const title = h("div", { class: "drawer__title" });
  const tabs = h("div", { class: "drawer__tabs" });
  const body = h("div", { class: "drawer__body" });
  const foot = h("div", { class: "drawer__foot" });
  const aside = h("aside", { class: "drawer", id: "drawer" }, h("div", { class: "drawer__head" }, title, h("button", { class: "icon-btn", "aria-label": "关闭预览", onclick: close }, icon("x", 18))), tabs, body, foot);
  return { el: h("div", {}, backdrop, aside), render }; // 遮罩放在抽屉外面：抽屉自身有 transform，会把内部 fixed 元素一起带走
}

export function close() {
  setState({ preview: { ...state.preview, open: false, docId: null } });
}

export async function openPreview(docId, { lines = null, line = null } = {}) {
  const target = lines ? lines[0] : line || 1;
  const p = { open: true, docId, doc: null, data: null, loading: true, error: null, hlLines: lines ? range(lines[0], lines[1]) : [], target, tab: "code", outline: null };
  setState({ preview: p });
  // 文件内容和大纲信息分开请求：大纲失败不影响看文件
  api.get(`/api/documents/${encodeURIComponent(docId)}`)
    .then((doc) => { if (state.preview.docId === docId) setState({ preview: { ...state.preview, doc } }); })
    .catch((e) => console.warn("文档详情加载失败:", e.message));
  try {
    const start = Math.max(1, target - 80);
    const data = await api.file(docId, { start, end: start + PAGE - 1, lines: lines ? lines.join(",") : "" });
    if (state.preview.docId !== docId) return;
    setState({ preview: { ...state.preview, data, loading: false, error: null } });
    requestAnimationFrame(() => scrollToLine(target));
  } catch (e) {
    if (state.preview.docId !== docId) return;
    console.error("预览加载失败:", e);
    setState({ preview: { ...state.preview, loading: false, error: `${e.message}${e.status ? `（HTTP ${e.status}）` : ""}` } });
  }
}

async function loadMore(after = true) {
  const p = state.preview;
  const d = p.data;
  if (!d || p.loading) return;
  setState({ preview: { ...p, loading: true } });
  try {
    const start = after ? d.end + 1 : Math.max(1, d.start - PAGE);
    const more = await api.file(p.docId, { start, end: start + PAGE - 1 });
    setState({ preview: { ...state.preview, loading: false, data: after ? { ...d, end: more.end, html: d.html + more.html } : { ...d, start: more.start, html: more.html + d.html } } });
  } catch (e) {
    setState({ preview: { ...p, loading: false } });
  }
}

function scrollToLine(n) {
  const el = document.querySelector(`#drawer [id="L-${n}"]`);
  if (!el) return;
  el.classList.add("anchor-target");
  el.scrollIntoView({ block: "center" });
}

function render() {
  const p = state.preview;
  const el = document.getElementById("drawer");
  if (!el) return;
  el.classList.toggle("open", p.open);
  document.querySelector(".drawer-backdrop")?.classList.toggle("hidden", !p.open);
  if (!p.open) return;
  const d = p.data;
  const doc = p.doc;
  const name = doc?.name || d?.name || "";
  const { dir, file } = splitPath(name);
  const title = el.querySelector(".drawer__title");
  title.replaceChildren(...kids([
    h("div", { class: "path" }, dir ? h("span", { class: "dir" }, dir) : null, file || "加载中…"),
    h("div", { class: "sub" }, [doc?.group_path, d ? `${d.total_lines.toLocaleString()} 行` : null, doc ? fmtSize(doc.size) : null, p.hlLines.length ? `命中 L${p.hlLines[0]}–${p.hlLines[p.hlLines.length - 1]}` : null].filter(Boolean).join(" · ")),
  ]));
  const tabsEl = el.querySelector(".drawer__tabs");
  const isMd = /\.(md|markdown|mdx|rst)$/i.test(name);
  tabsEl.replaceChildren(...kids([
    h("button", { class: p.tab === "code" ? "on" : "", onclick: () => { setState({ preview: { ...state.preview, tab: "code" } }); } }, "源码"),
    isMd ? h("button", { class: p.tab === "outline" ? "on" : "", onclick: () => { setState({ preview: { ...state.preview, tab: "outline" } }); } }, "大纲") : null]));
  tabsEl.style.display = isMd ? "" : "none";
  const body = el.querySelector(".drawer__body");
  const footEl = el.querySelector(".drawer__foot");
  if (p.tab === "outline" && doc) {
    body.replaceChildren(h("div", { class: "outline" }, ...outline(doc)));
    footEl.replaceChildren();
    return;
  }
  if (p.error && !d) {
    body.replaceChildren(h("div", { class: "empty" }, h("span", { class: "glyph" }, "!"), h("h3", {}, "预览加载失败"), h("p", { class: "mono", style: { whiteSpace: "pre-wrap", wordBreak: "break-all" } }, p.error),
      h("div", { class: "row" }, h("button", { class: "btn btn--primary", onclick: () => openPreview(p.docId, { lines: p.hlLines.length ? [p.hlLines[0], p.hlLines[p.hlLines.length - 1]] : null }) }, icon("refresh", 14), "重试"))));
    footEl.replaceChildren(h("span", {}, `文档 id: ${p.docId}`));
    return;
  }
  if (p.loading && !d) body.replaceChildren(h("div", { class: "empty" }, h("div", { class: "skel" }), h("div", { class: "skel" })));
  else if (d) body.replaceChildren(h("div", { class: "code-view" },
    d.start > 1 ? h("button", { class: "btn btn--sm loadmore", onclick: () => loadMore(false) }, icon("up", 14), `加载前面的内容（当前从第 ${d.start} 行开始）`) : null,
    h("div", { html: d.html }),
    d.end < d.total_lines ? h("button", { class: "btn btn--sm loadmore", onclick: () => loadMore(true), disabled: p.loading || null }, p.loading ? "加载中…" : `加载更多（已显示到第 ${d.end.toLocaleString()} 行，共 ${d.total_lines.toLocaleString()} 行）`) : null));
  footEl.replaceChildren(
    h("span", {}, d ? `L${d.start.toLocaleString()}–${d.end.toLocaleString()} / ${d.total_lines.toLocaleString()}` : ""),
    h("div", { style: { marginLeft: "auto", display: "flex", gap: 6 } },
      d?.raw_available ? h("a", { class: "btn btn--sm", href: `/api/documents/${encodeURIComponent(p.docId)}/raw`, target: "_blank" }, icon("external", 13), "打开原文件") : null,
      p.hlLines.length ? h("button", { class: "btn btn--sm", onclick: () => scrollToLine(p.hlLines[0]) }, "回到命中位置") : null));
}

function outline(doc) {
  const seen = new Set();
  const out = [];
  for (const c of doc.chunk_list || []) {
    if (!c.heading || seen.has(c.heading + c.lines?.[0])) continue;
    const parts = c.heading.split(" › ");
    const title = parts[parts.length - 1];
    const key = title;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(h("a", { "data-depth": Math.min(parts.length, 5), onclick: () => { setState({ preview: { ...state.preview, tab: "code" } }); requestAnimationFrame(() => { if (c.lines?.[0] < (state.preview.data?.start || 1) || c.lines?.[0] > (state.preview.data?.end || 0)) openPreview(doc.id, { line: c.lines[0] }); else scrollToLine(c.lines[0]); }); } }, title, h("span", { class: "ln" }, `L${c.lines?.[0] ?? ""}`)));
  }
  return out.length ? out : [h("div", { class: "muted", style: { padding: 10 } }, "没有识别到标题")];
}

function range(a, b) {
  const out = [];
  for (let i = a; i <= b; i++) out.push(i);
  return out;
}

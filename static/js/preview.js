/* 文件预览抽屉：Markdown 提供「阅读」（渲染）/「源码」双视图，其他文件只有源码；分页加载、语法高亮、定位到行/章节 */

import { api, errMsg } from "./api.js";
import { icon } from "./icons.js";
import { state, setState } from "./state.js";
import { toast } from "./toast.js";
import { fmtSize, h, kids, markTerms, splitPath } from "./util.js";

const PAGE = 1200;
const renderedCache = new Map(); // docId → { html, toc, name, key }
const navStack = []; // 阅读视图里点链接打开过的文档：[{ docId, name, scrollTop }]，「返回」用
let renderSeq = 0; // 每次渲染结果一个序号；界面重复渲染时据此判断要不要重建 DOM
let backButton = null;
export const isMarkdown = (name) => /\.(md|markdown|mdx|rst)$/i.test(name || "");

/** 文档重新入库后调用，清掉渲染缓存 */
export function invalidateRendered() {
  renderedCache.clear();
}

export function Drawer() {
  const backdrop = h("div", { class: "drawer-backdrop hidden", onclick: close });
  backButton = h("button", { class: "btn btn--sm drawer__back", hidden: true, onclick: goBack }, icon("arrowLeft", 14), "返回");
  const title = h("div", { class: "drawer__title" });
  const tabs = h("div", { class: "drawer__tabs" });
  const body = h("div", { class: "drawer__body" });
  const foot = h("div", { class: "drawer__foot" });
  body.addEventListener("click", followLink); // 阅读视图里的链接：锚点滚动、站内文档在抽屉里打开
  const aside = h("aside", { class: "drawer", id: "drawer" }, h("div", { class: "drawer__head" }, backButton, title, h("button", { class: "icon-btn", "aria-label": "关闭预览", onclick: close }, icon("x", 18))), tabs, body, foot);
  return { el: h("div", {}, backdrop, aside), render }; // 遮罩放在抽屉外面：抽屉自身有 transform，会把内部 fixed 元素一起带走
}

export function close() {
  navStack.length = 0; // 关掉抽屉就清掉「返回」历史
  setState({ preview: { ...state.preview, open: false, docId: null } });
}

export async function openPreview(docId, { lines = null, line = null, name = "", tab = null, anchor = "", restoreScroll = null, fromHistory = false } = {}) {
  const cur = state.preview;
  // 抽屉里正看着另一篇时把它记进历史，「返回」可以回到它（和离开时的滚动位置）
  if (!fromHistory && cur.open && cur.docId && cur.docId !== docId) {
    navStack.push({ docId: cur.docId, name: cur.doc?.name || renderedCache.get(cur.docId)?.name || "", scrollTop: document.querySelector("#drawer .drawer__body")?.scrollTop || 0 });
    if (navStack.length > 50) navStack.shift();
  }
  const target = lines ? lines[0] : line || 1;
  const known = name || renderedCache.get(docId)?.name || state.docs.items.find((d) => d.id === docId)?.name || "";
  const rendered = renderedCache.get(docId) || null;
  setState({
    preview: {
      open: true, docId, doc: null, data: null, loading: true, error: null,
      hlLines: lines ? range(lines[0], lines[1]) : [], target, scrollTarget: target, anchor, restoreScroll,
      tab: tab || (isMarkdown(known) ? "read" : "code"),
      rendered, renderedLoading: false, renderedError: null,
    },
  });
  // 三个请求互不阻塞：详情（标题/大纲）、渲染视图（Markdown）、源码首页
  api.get(`/api/documents/${encodeURIComponent(docId)}`)
    .then((doc) => {
      if (state.preview.docId !== docId) return;
      setState({ preview: { ...state.preview, doc, tab: state.preview.tab === "read" && !isMarkdown(doc.name) ? "code" : state.preview.tab } });
      if (isMarkdown(doc.name) && !renderedCache.has(docId)) loadRendered(docId);
    })
    .catch((e) => console.warn("文档详情加载失败:", e.message));
  if (isMarkdown(known) || rendered) loadRendered(docId);
  loadSource(docId, target, lines ? range(lines[0], lines[1]) : null);
}

async function loadSource(docId, target, lines) {
  try {
    const start = Math.max(1, target - 80);
    const data = await api.file(docId, { start, end: start + PAGE - 1, lines: lines ? lines.join(",") : "" });
    if (state.preview.docId !== docId) return;
    setState({ preview: { ...state.preview, data, loading: false, error: null } });
    if (state.preview.tab === "code") requestAnimationFrame(() => scrollToLine(target));
  } catch (e) {
    if (state.preview.docId !== docId) return;
    console.error("源码加载失败:", e);
    setState({ preview: { ...state.preview, loading: false, error: `${e.message}${e.status ? `（HTTP ${e.status}）` : ""}` } });
  }
}

async function loadRendered(docId) {
  if (renderedCache.has(docId)) {
    setState({ preview: { ...state.preview, rendered: renderedCache.get(docId), renderedLoading: false, renderedError: null } });
    return;
  }
  setState({ preview: { ...state.preview, rendered: null, renderedLoading: true, renderedError: null } });
  try {
    const res = await api.get(`/api/documents/${encodeURIComponent(docId)}/rendered`);
    if (state.preview.docId !== docId) return;
    res.key = ++renderSeq;
    renderedCache.set(docId, res);
    setState({ preview: { ...state.preview, rendered: res, renderedLoading: false } });  // renderRead 会在插入 DOM 后安排 afterRender
  } catch (e) {
    if (state.preview.docId !== docId) return;
    console.error("渲染视图加载失败:", e);
    setState({ preview: { ...state.preview, renderedLoading: false, renderedError: `${e.message}${e.status ? `（HTTP ${e.status}）` : ""}` } });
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
    console.error("加载更多失败:", e);
  }
}

/* ------------------------------------------------------------------ 定位 */
function scrollToLine(n) {
  const el = byId(document.getElementById("drawer"), `L-${n}`);
  if (!el) return;
  el.classList.add("anchor-target");
  el.scrollIntoView({ block: "center" });
}

/** 渲染视图渲染完/切换后：滚到目标位置（链接锚点 / 命中行所在的章节），并标出检索词 */
function afterRender() {
  const p = state.preview;
  if (!p.open || p.tab !== "read" || !p.rendered) return;
  const article = document.querySelector("#drawer .md-view");
  if (!article) return;
  for (const t of article.querySelectorAll("table")) if (!t.parentElement.classList.contains("table-wrap")) t.replaceWith(h("div", { class: "table-wrap" }, t.cloneNode(true)));
  // 从别的文档的链接过来：先滚到链接里的锚点
  const anchorEl = p.anchor ? findHeading(article, p.rendered.toc, p.anchor) : null;
  if (anchorEl) {
    anchorEl.classList.add("anchor-target");
    anchorEl.scrollIntoView({ block: "start" });
    setState({ preview: { ...state.preview, anchor: "", restoreScroll: null } });  // 只在这次定位，之后切换标签页不要再跳
    return;
  }
  const target = p.scrollTarget;
  const section = target > 1 ? [...p.rendered.toc].reverse().find((t) => t.line && t.line <= target) : null;
  const heading = section ? headingEl(article, p.rendered.toc, section) : null;
  // 检索词标黄：有命中章节时只标该章节内的，避免整篇都是黄块
  const query = state.view === "search" ? state.search.query : "";
  if (query) {
    if (heading) {
      // 从命中章节的标题起，到下一个同级或更高级标题为止
      const blocks = Array.from(article.children);
      let budget = 200;
      for (let i = blocks.indexOf(heading); i >= 0 && i < blocks.length; i++) {
        const el = blocks[i];
        if (el !== heading && /^H[1-6]$/.test(el.tagName) && Number(el.tagName[1]) <= section.level) break;
        budget -= markTerms(el, query, budget);
        if (budget <= 0) break;
      }
    } else {
      markTerms(article, query, 300);
    }
  }
  if (heading) {
    heading.classList.add("anchor-target");
    heading.scrollIntoView({ block: "start" });
    return;
  }
  const drawerBody = document.querySelector("#drawer .drawer__body");
  if (drawerBody) drawerBody.scrollTop = p.restoreScroll ?? 0;  // 「返回」时回到离开时的位置
}

function byId(root, id) {
  if (!root || id == null) return null;
  return root.querySelector(`[id="${String(id).replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`);
}

/** 目录项对应的标题元素。优先按 id 找；万一 id 对不上（比如被净化器剥掉），按它在目录里的序号到文章标题里兜底 */
function headingEl(article, toc, entry) {
  const hit = byId(article, entry?.id);
  if (hit) return hit;
  const idx = (toc || []).indexOf(entry);
  const heads = article?.querySelectorAll("h1,h2,h3,h4,h5,h6");
  return idx >= 0 && heads && idx < heads.length ? heads[idx] : null;
}

/** 链接里的锚点 → 文章里的标题：先按 id 精确找；找不到再和目录项的 id / 文本做归一化比较（各平台的 slug 规则不一样） */
function findHeading(article, toc, frag) {
  if (!article || !frag) return null;
  let id = frag;
  try { id = decodeURIComponent(frag); } catch (e) { /* 不是合法的百分号编码，按原样找 */ }
  const norm = (s) => String(s || "").normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const entries = toc || [];
  const entry = entries.find((t) => t.id === id) || entries.find((t) => norm(t.id) === norm(id)) || entries.find((t) => norm(t.text) === norm(id));
  return entry ? headingEl(article, entries, entry) : byId(article, id);
}

function jumpToAnchor(frag) {
  const article = document.querySelector("#drawer .md-view");
  const el = findHeading(article, state.preview.rendered?.toc, frag);
  if (!el) { toast("这篇文档里没有这个锚点", "err"); return; }
  article.querySelectorAll(".anchor-target").forEach((x) => x.classList.remove("anchor-target"));
  el.classList.add("anchor-target");
  el.scrollIntoView({ block: "start" });
}

/** 「返回」：回到上一篇文档（恢复离开时的滚动位置） */
function goBack() {
  const prev = navStack.pop();
  if (!prev) return;
  openPreview(prev.docId, { name: prev.name, restoreScroll: prev.scrollTop, fromHistory: true });
}

/** 阅读视图里的链接：页内锚点 → 滚到标题；指向知识库里其他文档的站内路径 → 在抽屉里打开（可「返回」）；外部网址交给浏览器 */
async function followLink(e) {
  const a = e.target.closest?.("a[href]");
  const p = state.preview;
  if (!a || !a.closest(".md-view") || p.tab !== "read" || e.defaultPrevented) return;
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // 想在新标签页打开的（中键 / Ctrl+点击）照常
  const href = a.getAttribute("href") || "";
  if (href.startsWith("#")) { e.preventDefault(); jumpToAnchor(href.slice(1)); return; }
  if (/^([a-z][a-z0-9+.-]*:|\/\/)/i.test(href)) return;  // 外部网址：保持新标签页打开
  e.preventDefault();  // 站内路径：应用并不提供这些地址，交给浏览器只会得到 404
  const cut = href.indexOf("#");
  const path = cut >= 0 ? href.slice(0, cut) : href;
  try {
    const hit = await api.get(`/api/documents/lookup?${new URLSearchParams({ path, from_id: p.docId })}`);
    openPreview(hit.id, { name: hit.name, anchor: cut >= 0 ? href.slice(cut + 1) : "" });
  } catch (err) {
    toast(err.status === 404 ? `知识库里没有「${path}」对应的文档` : errMsg(err), "err");
  }
}

/* ------------------------------------------------------------------ 渲染 */
function render() {
  const p = state.preview;
  const el = document.getElementById("drawer");
  if (!el) return;
  el.classList.toggle("open", p.open);
  document.querySelector(".drawer-backdrop")?.classList.toggle("hidden", !p.open);
  if (backButton) {
    const prev = navStack[navStack.length - 1];
    backButton.hidden = !prev;
    backButton.title = prev ? `返回上一篇：${prev.name || prev.docId}` : "";
  }
  if (!p.open) return;
  const d = p.data;
  const doc = p.doc;
  const name = doc?.name || p.rendered?.name || d?.name || "";
  const { dir, file } = splitPath(name);
  const title = el.querySelector(".drawer__title");
  title.replaceChildren(...kids([
    h("div", { class: "path" }, dir ? h("span", { class: "dir" }, dir) : null, file || "加载中…"),
    h("div", { class: "sub" }, [doc?.group_path, d ? `${d.total_lines.toLocaleString()} 行` : null, doc ? fmtSize(doc.size) : null, p.hlLines.length ? `命中 L${p.hlLines[0]}–${p.hlLines[p.hlLines.length - 1]}` : null].filter(Boolean).join(" · ")),
  ]));
  const isMd = isMarkdown(name) || !!p.rendered;
  const tabsEl = el.querySelector(".drawer__tabs");
  const mkTab = (key, label) => h("button", { class: p.tab === key ? "on" : "", onclick: () => switchTab(key) }, label);
  tabsEl.replaceChildren(...kids([isMd ? mkTab("read", "阅读") : null, mkTab("code", "源码")]));
  tabsEl.style.display = isMd ? "" : "none";
  const body = el.querySelector(".drawer__body");
  const footEl = el.querySelector(".drawer__foot");
  if (p.tab === "read" && isMd) renderRead(p, body, footEl);
  else renderCode(p, d, body, footEl);
}

function switchTab(tab) {
  const p = state.preview;
  setState({ preview: { ...p, tab } });
  if (tab === "read") requestAnimationFrame(afterRender);
  else if (tab === "code") requestAnimationFrame(() => scrollToLine(p.target));
}

function renderCode(p, d, body, footEl) {
  if (p.error && !d) {
    body.replaceChildren(h("div", { class: "empty" }, h("span", { class: "glyph" }, "!"), h("h3", {}, "源码加载失败"), h("p", { class: "mono", style: { whiteSpace: "pre-wrap", wordBreak: "break-all" } }, p.error),
      h("div", { class: "row" }, h("button", { class: "btn btn--primary", onclick: () => openPreview(p.docId, { lines: p.hlLines.length ? [p.hlLines[0], p.hlLines[p.hlLines.length - 1]] : null }) }, icon("refresh", 14), "重试"))));
    footEl.replaceChildren(h("span", {}, `文档 id: ${p.docId}`));
    return;
  }
  if (p.loading && !d) body.replaceChildren(h("div", { class: "empty" }, h("div", { class: "skel" }), h("div", { class: "skel" })));
  else if (d) body.replaceChildren(h("div", { class: "code-view" },
    d.start > 1 ? h("button", { class: "btn btn--sm loadmore", onclick: () => loadMore(false) }, icon("up", 14), `加载前面的内容（当前从第 ${d.start} 行开始）`) : null,
    h("div", { html: d.html }),
    d.end < d.total_lines ? h("button", { class: "btn btn--sm loadmore", onclick: () => loadMore(true), disabled: p.loading || null }, p.loading ? "加载中…" : `加载更多（已显示到第 ${d.end.toLocaleString()} 行，共 ${d.total_lines.toLocaleString()} 行）`) : null));
  footEl.replaceChildren(...kids([
    h("span", {}, d ? `L${d.start.toLocaleString()}–${d.end.toLocaleString()} / ${d.total_lines.toLocaleString()}` : ""),
    h("div", { style: { marginLeft: "auto", display: "flex", gap: 6 } },
      d?.raw_available ? h("a", { class: "btn btn--sm", href: `/api/documents/${encodeURIComponent(p.docId)}/raw`, target: "_blank" }, icon("external", 13), "打开原文件") : null,
      p.hlLines.length ? h("button", { class: "btn btn--sm", onclick: () => scrollToLine(p.hlLines[0]) }, "回到命中位置") : null),
  ]));
}

function renderRead(p, body, footEl) {
  const section = p.rendered && p.scrollTarget > 1 ? [...p.rendered.toc].reverse().find((t) => t.line && t.line <= p.scrollTarget) : null;
  if (p.renderedError && !p.rendered) {
    body.replaceChildren(h("div", { class: "empty" }, h("span", { class: "glyph" }, "!"), h("h3", {}, "渲染视图加载失败"), h("p", { class: "mono", style: { whiteSpace: "pre-wrap", wordBreak: "break-all" } }, p.renderedError),
      h("div", { class: "row" }, h("button", { class: "btn btn--primary", onclick: () => loadRendered(p.docId) }, icon("refresh", 14), "重试"), h("button", { class: "btn", onclick: () => switchTab("code") }, "改看源码"))));
  } else if (p.renderedLoading && !p.rendered) {
    body.replaceChildren(h("div", { class: "empty" }, h("div", { class: "skel" }), h("div", { class: "skel" }), h("div", { class: "skel" }), h("p", { class: "muted", style: { fontSize: 12 } }, "正在渲染 Markdown…（大文档首次需要几秒，之后会缓存）")));
  } else if (p.rendered) {
    const toc = p.rendered.toc || [];
    const wrap = body.firstElementChild;
    // 同一篇、同一份渲染结果已经显示着：不重建 DOM（重建会把滚动位置重置掉），只刷新下面的脚注
    if (!(wrap && wrap.classList.contains("md-wrap") && wrap.dataset.doc === p.docId && wrap.dataset.key === String(p.rendered.key))) {
      const outline = toc.length ? h("nav", { class: "md-outline" }, h("div", { class: "md-outline__title" }, "目录"),
        ...toc.map((t) => h("a", { "data-level": Math.min(t.level, 6), href: "#", onclick: (e) => { e.preventDefault(); const el2 = headingEl(document.querySelector("#drawer .md-view"), toc, t); if (el2) { el2.classList.add("anchor-target"); el2.scrollIntoView({ block: "start" }); } } },
          h("span", { class: "t" }, t.text), t.line ? h("span", { class: "ln" }, `L${t.line}`) : null))) : null;
      body.replaceChildren(h("div", { class: "md-wrap" + (toc.length ? "" : " no-outline"), dataset: { doc: p.docId, key: p.rendered.key } }, outline, h("article", { class: "md-view", html: p.rendered.html })));
      requestAnimationFrame(afterRender);
    }
  } else {
    body.replaceChildren();
  }
  footEl.replaceChildren(...kids([
    h("span", {}, [p.rendered ? `${p.rendered.chars.toLocaleString()} 字符` : "", section ? `命中位置在章节「${section.text}」` : "", p.hlLines.length ? `L${p.hlLines[0]}–${p.hlLines[p.hlLines.length - 1]}` : ""].filter(Boolean).join(" · ")),
    h("div", { style: { marginLeft: "auto", display: "flex", gap: 6 } },
      p.hlLines.length ? h("button", { class: "btn btn--sm", onclick: () => switchTab("code") }, icon("chevron", 13), "在源码中查看命中行") : null,
      p.data?.raw_available ? h("a", { class: "btn btn--sm", href: `/api/documents/${encodeURIComponent(p.docId)}/raw`, target: "_blank" }, icon("external", 13), "打开原文件") : null),
  ]));
}

function range(a, b) {
  const out = [];
  for (let i = a; i <= b; i++) out.push(i);
  return out;
}

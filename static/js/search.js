/* 顶部搜索框 + 检索结果 */

import { api, errMsg } from "./api.js";
import { icon } from "./icons.js";
import { state, setState } from "./state.js";
import { h, kids, markTerms, splitPath } from "./util.js";
import { copyOrShow } from "./dialogs.js";
import { openPreview } from "./preview.js";

export function Topbar() {
  const input = h("input", { type: "search", placeholder: "搜索问题、关键词、代码片段…", "aria-label": "搜索", autocomplete: "off" });
  const scope = h("select", { class: "scope", "aria-label": "检索范围", onchange: () => { setState({ search: { ...state.search, scope: scope.value } }); if (state.view === "search") runSearch(state.search.query); } });
  const go = h("button", { class: "btn btn--primary btn-search", onclick: () => runSearch(input.value) }, icon("search", 15), "检索");
  const el = h("header", { class: "topbar" },
    h("button", { class: "icon-btn only-sm", "aria-label": "菜单", onclick: () => setState({ sidebarOpen: !state.sidebarOpen }) }, icon("menu", 18)),
    h("div", { class: "searchbar" }, icon("search", 17), input, h("kbd", {}, "Ctrl K"), scope, go),
    h("button", { class: "icon-btn", title: "后台任务", onclick: () => { setState({ jobsOpen: true }); window.dispatchEvent(new CustomEvent("kb:job")); } }, icon("clock", 18)));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runSearch(input.value);
    if (e.key === "Escape") { input.value = ""; input.blur(); }
  });
  input.addEventListener("input", () => { if (!input.value.trim() && state.view === "search") setState({ view: "library" }); });
  return { el, input, scope, render: () => { scope.replaceChildren(h("option", { value: "__all__", selected: state.search.scope === "__all__" || null }, "全部知识库"),
    ...flattenGroups().map(([g, depth]) => h("option", { value: g.id, selected: state.search.scope === g.id || null }, "\u00a0".repeat(depth * 2) + g.name)));
    if (!input.value && state.search.query) input.value = state.search.query;
  } };
}

function flattenGroups(parent = "default", depth = 0, out = []) {
  // 根目录本身就是「全部知识库」（上面已有 __all__ 选项），这里只列它的子孙，避免下拉里出现两个等价项
  const kids = state.groups.filter((g) => g.parent === parent).sort((a, b) => a.name.localeCompare(b.name, "zh"));
  for (const g of kids) { out.push([g, depth]); flattenGroups(g.id, depth + 1, out); }
  return out;
}

let seq = 0;
export async function runSearch(query) {
  query = (query || "").trim();
  if (!query) { setState({ view: "library", search: { ...state.search, query: "", results: null } }); return; }
  const scope = state.search.scope;
  const my = ++seq;
  setState({ view: "search", sidebarOpen: false, search: { query, scope, results: null, took: 0, total: 0, loading: true, error: null } });
  try {
    const res = await api.search(query, 20, scope !== "__all__" ? scope : null);
    if (my !== seq) return;
    setState({ search: { query, scope, results: res.results, took: res.took_ms, total: res.total_chunks, loading: false, error: null } });
  } catch (e) {
    if (my !== seq) return;
    setState({ search: { ...state.search, loading: false, error: errMsg(e) } });
  }
}

export function ResultsView() {
  const el = h("section", { class: "results" });
  return { el, render: () => { el.replaceChildren(...kids(render())); } };
}

function render() {
  const s = state.search;
  if (s.loading) return [h("div", { class: "results-head" }, h("h2", {}, "检索中…")), ...Array.from({ length: 5 }, () => h("div", { class: "skel" }))];
  if (s.error) return [h("div", { class: "empty" }, h("span", { class: "glyph" }, "!"), h("h3", {}, "检索失败"), h("p", {}, s.error))];
  const results = s.results || [];
  const scopeName = s.scope === "__all__" ? "全部知识库" : state.groups.find((g) => g.id === s.scope)?.path || "";
  const head = h("div", { class: "results-head" },
    h("h2", {}, "「", h("em", {}, s.query), "」", results.length ? ` 的相关片段` : ""),
    h("span", { class: "took" }, `${results.length} 条 · ${s.took} ms · 范围 ${scopeName} · 共 ${s.total} 段`),
    h("div", { class: "right" }, h("button", { class: "btn btn--ghost btn--sm", onclick: () => setState({ view: "library" }) }, icon("chevron", 14), "返回文档列表")));
  if (!results.length) return [head, h("div", { class: "empty" }, h("span", { class: "glyph" }, "空"), h("h3", {}, "没有找到相关内容"), h("p", {}, "试试换个说法、减少限定词，或把范围切换为「全部知识库」。"))];
  const list = h("div", { class: "stagger" }, ...results.map((r, i) => hitCard(r, s.query, i)));
  return [head, list];
}

function hitCard(r, query, i) {
  const { dir, file } = splitPath(r.name);
  const lines = r.lines;
  const pre = h("pre", { html: r.html || "" }); // 服务端 Pygments 已转义
  const body = h("div", { class: "hit__body" }, pre);
  requestAnimationFrame(() => markTerms(body, query));
  const head = h("div", { class: "hit__meta" },
    h("span", { class: "hit__score", title: "相关度" }, h("i", {}), r.score.toFixed(2)),
    h("a", { class: "hit__path", onclick: () => openPreview(r.doc_id, { lines, name: r.name }) }, dir ? h("span", { class: "dir" }, dir) : null, h("span", { class: "file" }, file)),
    lines ? h("span", { class: "hit__lines" }, `L${lines[0]}–${lines[1]}`) : null,
    r.heading ? h("span", { class: "hit__heading", title: r.heading }, r.heading) : null,
    h("span", { class: "hit__group" }, r.group_path || "根目录"));
  const foot = h("div", { class: "hit__foot" },
    h("button", { class: "btn", onclick: () => openPreview(r.doc_id, { lines, name: r.name }) }, icon("eye", 14), "打开文件"),
    h("button", { class: "btn", onclick: () => copyOrShow(r.text || "") }, icon("copy", 14), "复制"),
    r.duplicates > 1 ? h("span", { class: "hit__dup" }, `同样的内容还出现在另外 ${r.duplicates - 1} 个文档中`) : null);
  return h("article", { class: "hit", style: { "--score": r.score, animationDelay: `${Math.min(i, 12) * 35}ms` } }, head, body, foot);
}

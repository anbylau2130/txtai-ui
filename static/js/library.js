/* 文档列表（库视图） */

import { api, errMsg } from "./api.js";
import { modal } from "./dialogs.js";
import { icon } from "./icons.js";
import { openPreview } from "./preview.js";
import { groupMenu, selectGroup } from "./sidebar.js";
import { state, setState } from "./state.js";
import { toast } from "./toast.js";
import { debounce, extOf, fmtSize, fmtTime, h, kids, splitPath } from "./util.js";

export async function loadDocs() {
  const d = state.docs;
  setState({ docs: { ...d, loading: true } });
  try {
    const q = new URLSearchParams({ page: d.page, page_size: d.pageSize, sort: d.sort, desc: d.desc, group_id: state.selectedGroup || "", q: d.q, kind: d.kind });
    const res = await api.get(`/api/documents?${q}`);
    setState({ docs: { ...state.docs, items: res.items, total: res.total, loading: false } });
  } catch (e) {
    toast(errMsg(e), "err");
    setState({ docs: { ...state.docs, loading: false } });
  }
}

function patch(p) {
  setState({ docs: { ...state.docs, ...p } });
  loadDocs();
}

const KINDS = [["", "全部"], ["dir", "目录扫描"], ["upload", "上传"], ["note", "笔记"]];
const SORTS = [["time", "最近更新"], ["name", "名称"], ["size", "大小"], ["chunks", "片段数"]];
const KIND_LABEL = { dir: "目录", upload: "上传", note: "笔记" };

export function LibraryView() {
  const el = h("section", { class: "library" });
  return { el, render: () => el.replaceChildren(...kids(render())) };
}

function render() {
  const d = state.docs;
  const g = state.selectedGroup ? state.groups.find((x) => x.id === state.selectedGroup) : null;
  const crumbs = g ? pathCrumbs(g) : [h("h1", {}, "全部知识库")];
  const meta = h("div", { class: "meta" }, `${d.total} 个文档`, state.selectedGroup ? ` · ${g.chunks} 段` : ` · ${state.stats?.chunks ?? 0} 段`, g?.source?.dir ? [h("span", { class: "src" }, "∕ ", g.source.dir), g.scanned ? ` 扫描于 ${fmtTime(g.scanned)}` : ""] : null);
  const head = h("div", { class: "page-head" },
    h("div", {}, h("div", { class: "crumbs" }, ...crumbs), meta),
    h("div", { class: "actions" },
      h("button", { class: "btn btn--primary", onclick: () => import("./dialogs.js").then((m) => m.dialogUpload()) }, icon("upload", 15), "上传"),
      h("button", { class: "btn", onclick: () => import("./dialogs.js").then((m) => m.dialogNote()) }, icon("note", 15), "笔记"),
      h("button", { class: "btn", onclick: () => import("./dialogs.js").then((m) => m.dialogScan()) }, icon("folderScan", 15), "扫描目录"),
      h("button", { class: "btn", title: `编辑「${g ? g.name : "根目录"}」这个分组的导入规则（未单独设置的子分组会继承它）`, onclick: () => import("./dialogs.js").then((m) => m.dialogIgnoreRules({ gid: state.selectedGroup || "default" })) }, icon("filter", 15), "导入规则"),
      g ? h("button", { class: "icon-btn", title: "分组操作", onclick: (e) => { const r = e.currentTarget.getBoundingClientRect(); groupMenu(r.left, r.bottom + 4, g); } }, icon("more", 18)) : null));
  const filter = h("input", { class: "input", placeholder: "筛选文档名…", value: d.q, style: { width: 220 } });
  filter.addEventListener("input", debounce(() => patch({ q: filter.value, page: 1 }), 250));
  const toolbar = h("div", { class: "toolbar" }, filter,
    h("div", { class: "seg" }, KINDS.map(([k, l]) => h("button", { class: d.kind === k ? "on" : "", onclick: () => patch({ kind: k, page: 1 }) }, l))),
    h("select", { class: "select", style: { height: 32 }, onchange: (e) => patch({ sort: e.target.value }) }, SORTS.map(([k, l]) => h("option", { value: k, selected: d.sort === k || null }, l))),
    h("button", { class: "icon-btn", title: "切换升降序", onclick: () => patch({ desc: !d.desc }) }, icon(d.desc ? "chevron" : "chevron", 15)),
    h("div", { class: "spacer" }),
    d.selected.size ? h("span", { class: "sel" }, `已选 ${d.selected.size} 项`) : null,
    d.selected.size ? h("button", { class: "btn btn--danger btn--sm", onclick: () => deleteSelected([...d.selected]) }, icon("trash", 14), "删除") : null,
    d.selected.size ? h("button", { class: "btn btn--ghost btn--sm", onclick: () => setState({ docs: { ...state.docs, selected: new Set() } }) }, "取消") : null);
  if (!d.loading && !d.items.length) {
    return [head, toolbar, h("div", { class: "empty" },
      h("span", { class: "glyph" }, d.q || d.kind ? "筛" : "书"),
      h("h3", {}, d.q || d.kind ? "没有匹配的文档" : g?.source?.dir ? "这个目录扫描还没有入库文档" : "这里还没有文档"),
      h("p", {}, d.q || d.kind ? "换个关键字或清除类型筛选试试。" : "扫描一个项目目录、上传文件，或者直接粘贴一段笔记。"),
      h("div", { class: "row" }, h("button", { class: "btn btn--primary", onclick: () => import("./dialogs.js").then((m) => m.dialogScan()) }, icon("folderScan", 15), "扫描目录"),
        h("button", { class: "btn", onclick: () => import("./dialogs.js").then((m) => m.dialogUpload()) }, icon("upload", 15), "上传"),
        h("button", { class: "btn", onclick: () => import("./dialogs.js").then((m) => m.dialogNote()) }, icon("note", 15), "笔记")))];
  }
  // 根目录下混排所有分组的文档，最需要「分组」列；选中具体分组时才隐藏
  const showGroup = !state.selectedGroup || state.selectedGroup === "default";
  const allChecked = d.items.length && d.items.every((x) => d.selected.has(x.id));
  const table = h("table", { class: "table" },
    h("thead", {}, h("tr", {},
      h("th", { style: { width: 36 } }, h("input", { type: "checkbox", class: "check", checked: allChecked || null, onchange: (e) => toggleAll(e.target.checked) })),
      sortTh("名称", "name", showGroup), showGroup ? h("th", { class: "hide-sm" }, "分组") : null,
      sortTh("片段", "chunks", false, "hide-sm"), h("th", { class: "hide-sm" }, "行数"), sortTh("大小", "size", false, "hide-sm"), sortTh("更新时间", "time", false, "hide-sm"), h("th", { style: { width: 80 } }))),
    h("tbody", {}, d.items.map((x) => row(x, showGroup))));
  const pages = Math.max(1, Math.ceil(d.total / d.pageSize));
  const pager = h("div", { class: "pager" },
    h("span", {}, `第 ${d.page} / ${pages} 页`),
    h("button", { class: "btn btn--sm", disabled: d.page <= 1 || null, onclick: () => patch({ page: d.page - 1 }) }, h("span", { style: { display: "inline-flex", transform: "rotate(180deg)" } }, icon("chevron", 14)), "上一页"),
    h("button", { class: "btn btn--sm", disabled: d.page >= pages || null, onclick: () => patch({ page: d.page + 1 }) }, "下一页", icon("chevron", 14)));
  return [head, toolbar, d.loading && !d.items.length ? h("div", { class: "skel" }) : table, d.total > d.pageSize ? pager : null];
}

function sortTh(label, key, showGroup, cls = "") {
  const d = state.docs;
  return h("th", { class: `sortable ${cls}` + (d.sort === key ? " on" : ""), onclick: () => patch(d.sort === key ? { desc: !d.desc } : { sort: key, desc: key !== "name" }) }, label, d.sort === key ? (d.desc ? " ↓" : " ↑") : "");
}

function pathCrumbs(g) {
  const chain = [];
  let cur = g;
  while (cur) { chain.unshift(cur); cur = cur.parent ? state.groups.find((x) => x.id === cur.parent) : null; }
  return chain.flatMap((x, i) => [...(i ? [h("span", { class: "sep" }, "›")] : []), h("a", { onclick: () => selectGroup(x.id) }, x.name)]);
}

const EXT_ICON = { json: "{}", yaml: "yml", yml: "yml", markdown: "md", razor: "rzb", cshtml: "cshtml", csproj: "csproj", powershell: "ps1", typescript: "ts" };
function extLabel(ext) {
  return EXT_ICON[ext] || (ext.length > 4 ? ext.slice(0, 3) : ext);
}

function row(x, showGroup) {
  const { dir, file } = splitPath(x.name);
  const ext = extOf(x.name) || "txt";
  const sel = state.docs.selected.has(x.id);
  return h("tr", { class: sel ? "selected" : "" },
    h("td", {}, h("input", { type: "checkbox", class: "check", checked: sel || null, onchange: (e) => toggle(x.id, e.target.checked) })),
    h("td", {}, h("div", { class: "docname", onclick: () => openPreview(x.id, { name: x.name }) },
      h("span", { class: "ficon", "data-lang": ext }, extLabel(ext)),
      h("span", { class: "name", title: x.name }, dir ? h("span", { class: "dir" }, dir) : null, file),
      x.kind === "note" ? h("span", { class: "tag" }, "笔记") : x.kind === "upload" ? h("span", { class: "tag" }, "上传") : null)),
    showGroup ? h("td", { class: "hide-sm muted", style: { fontSize: 12, whiteSpace: "nowrap" }, title: x.group_path }, x.group_path) : null,
    h("td", { class: "num hide-sm" }, x.chunks),
    h("td", { class: "num hide-sm" }, x.lines ? x.lines.toLocaleString() : "—"),
    h("td", { class: "num hide-sm" }, fmtSize(x.size)),
    h("td", { class: "time hide-sm" }, fmtTime(x.time)),
    h("td", {}, h("div", { class: "rowacts" },
      h("button", { class: "icon-btn", style: { width: 28, height: 28 }, title: "预览", onclick: () => openPreview(x.id, { name: x.name }) }, icon("eye", 14)),
      h("button", { class: "icon-btn", style: { width: 28, height: 28 }, title: "删除", onclick: () => deleteSelected([x.id], x.name) }, icon("trash", 14)))));
}

function toggle(id, on) {
  const s = new Set(state.docs.selected);
  on ? s.add(id) : s.delete(id);
  setState({ docs: { ...state.docs, selected: s } });
}
function toggleAll(on) {
  const s = new Set(state.docs.selected);
  for (const x of state.docs.items) on ? s.add(x.id) : s.delete(x.id);
  setState({ docs: { ...state.docs, selected: s } });
}

export function deleteSelected(ids, name) {
  const m = modal({
    title: name ? `删除「${name}」` : `删除 ${ids.length} 个文档`,
    body: [h("div", { class: "confirm" }, h("p", {}, "文档及其全部片段会从知识库中移除，不可恢复。"), name ? null : h("p", { class: "muted" }, "上传的原始文件也会一并删除。") )],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), h("button", { class: "btn btn--danger", onclick: async () => {
      try { const r = await api.del("/api/documents", { ids }); toast(`已删除 ${r.deleted} 个文档`, "ok"); m.close(); setState({ docs: { ...state.docs, selected: new Set() } }); window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { docs: true, groups: true, stats: true } })); }
      catch (e) { toast(errMsg(e), "err"); }
    } }, icon("trash", 14), "删除")],
  });
}

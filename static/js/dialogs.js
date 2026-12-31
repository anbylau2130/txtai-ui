/* 对话框：新建/编辑分组、上传、笔记、目录选择、删除确认、关于/MCP 配置 */

import { api, ApiError, errMsg } from "./api.js";
import { icon } from "./icons.js";
import { copyText, fmtDur, fmtSize, h, kids, splitPath } from "./util.js";
import { setState, state } from "./state.js";
import { toast } from "./toast.js";

let z = 60;

export function modal({ title, body, footer, wide, onClose }) {
  const closeBtn = h("button", { class: "icon-btn", "aria-label": "关闭", onclick: () => close() }, icon("x", 18));
  const box = h("div", { class: "modal" + (wide ? " modal--wide" : ""), role: "dialog", "aria-modal": "true" },
    h("div", { class: "modal__head" }, h("h2", {}, title), closeBtn),
    h("div", { class: "modal__body" }, body),
    footer ? h("div", { class: "modal__foot" }, footer) : null);
  const bg = h("div", { class: "modal-bg", style: { zIndex: ++z }, onclick: (e) => { if (e.target === bg) close(); } }, box);
  document.getElementById("modal-root").append(bg);
  // Esc 关闭。输入法正在组字时的 Esc（取消候选 / 切英文）不能关：isComposing / keyCode 229 都是浏览器标记的“这个键被输入法消费了”
  const onKey = (e) => { if (e.key === "Escape" && !e.isComposing && e.keyCode !== 229) { e.stopPropagation(); close(); } };
  window.addEventListener("keydown", onKey, true);
  const prevFocus = document.activeElement;
  (box.querySelector("input:not([type=file]),textarea,select") || closeBtn).focus();
  function close() {
    window.removeEventListener("keydown", onKey, true);
    bg.remove();
    onClose?.();
    prevFocus?.focus?.();
  }
  return { close, el: box };
}

/** 右键/更多菜单风格的弹出菜单 */
export function showMenu(x, y, items) {
  const el = h("div", { class: "menu", style: { position: "fixed", zIndex: 90, left: 0, top: 0 } },
    items.filter(Boolean).map((it) => it === "-" ? h("div", { class: "menu__sep" }) :
      h("button", { class: "menu__item" + (it.danger ? " danger" : ""), onclick: () => { dismiss(); it.onClick?.(); } }, icon(it.icon || "chevron", 14), it.label)));
  document.body.append(el);
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.min(x, window.innerWidth - r.width - 8)}px`;
  el.style.top = `${Math.min(y, window.innerHeight - r.height - 8)}px`;
  const dismiss = () => { el.remove(); window.removeEventListener("pointerdown", outside, true); window.removeEventListener("keydown", esc, true); };
  const outside = (e) => { if (!el.contains(e.target)) dismiss(); };
  const esc = (e) => { if (e.key === "Escape" && !e.isComposing && e.keyCode !== 229) dismiss(); };
  setTimeout(() => { window.addEventListener("pointerdown", outside, true); window.addEventListener("keydown", esc, true); }, 0);
}

export function refresh(what = { groups: true, docs: true, stats: true }) {
  window.dispatchEvent(new CustomEvent("kb:refresh", { detail: what }));
}

/* ------------------------------------------------------------------ 分组选择器 */
export function groupSelect(value, { id = "", exclude } = {}) {
  const sel = h("select", { class: "select", id, name: "group_id" });
  const skip = exclude ? new Set([exclude, ...descendants(exclude)]) : null;
  const walk = (parent, depth) => {
    const kids = state.groups.filter((g) => g.parent === parent && !skip?.has(g.id)).sort((a, b) => a.name.localeCompare(b.name, "zh"));
    for (const g of kids) {
      sel.append(h("option", { value: g.id, selected: g.id === value || null }, "\u00a0".repeat(depth * 2) + g.name));
      walk(g.id, depth + 1);
    }
  };
  const root = state.groups.find((g) => g.id === "default");
  if (root && !skip?.has(root.id)) sel.append(h("option", { value: root.id, selected: root.id === value || null }, root.name));
  walk("default", 1);
  return sel;
}

export function descendants(gid) {
  const out = [];
  const walk = (p) => state.groups.filter((g) => g.parent === p).forEach((g) => { out.push(g.id); walk(g.id); });
  walk(gid);
  return out;
}

/* ------------------------------------------------------------------ 分组：新建 / 编辑 / 删除 */
export function dialogGroupNew(parentId = null) {
  const name = h("input", { class: "input", placeholder: "例如：支付模块", maxlength: 80, required: true });
  const parent = groupSelect(parentId || state.selectedGroup || "default", { id: "parent" });
  if (!parent.value) parent.value = "default";
  const err = h("div", { class: "form-error" });
  const ok = h("button", { class: "btn btn--primary", onclick: submit }, icon("check"), "创建");
  const m = modal({
    title: "新建分组",
    body: [field("名称", name), field("父分组", parent, "分组可以嵌套；检索父分组时会包含其所有子分组。"), err],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok],
  });
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  async function submit() {
    err.textContent = "";
    ok.disabled = true;
    try {
      const g = await api.post("/api/groups", { name: name.value.trim(), parent_id: parent.value || "default" });
      toast(`已创建分组「${g.name}」`, "ok");
      m.close();
      state.expanded.add(parent.value || "default");
      refresh({ groups: true, stats: true });
    } catch (e) { err.textContent = errMsg(e); ok.disabled = false; }
  }
}

export function dialogGroupEdit(g) {
  const name = h("input", { class: "input", value: g.name, maxlength: 80, required: true });
  const parent = g.id === "default" ? null : groupSelect(g.parent, { id: "parent", exclude: g.id });
  const err = h("div", { class: "form-error" });
  const ok = h("button", { class: "btn btn--primary", onclick: submit }, icon("check"), "保存");
  const m = modal({
    title: "编辑分组",
    body: [field("名称", name), parent ? field("移动到", parent) : null, err],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok],
  });
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  async function submit() {
    err.textContent = "";
    ok.disabled = true;
    try {
      await api.patch(`/api/groups/${g.id}`, parent ? { name: name.value.trim(), move_to: parent.value || "root" } : { name: name.value.trim() });
      toast("已保存", "ok");
      m.close();
      refresh({ groups: true, docs: true });
    } catch (e) { err.textContent = errMsg(e); ok.disabled = false; }
  }
}

export function dialogGroupDelete(g) {
  const kids = descendants(g.id).length;
  let move = true;
  const radios = h("div", { class: "field" },
    h("label", {}, "其中的文档如何处理？"),
    h("div", { class: "radio-row" },
      h("label", { class: "radio" }, h("input", { type: "radio", name: "delmode", checked: true, onchange: () => (move = true) }), `移动到「${state.groups.find((x) => x.id === g.parent)?.name || "根目录"}」（保留 ${g.docs} 个文档）`),
      h("label", { class: "radio" }, h("input", { type: "radio", name: "delmode", onchange: () => (move = false) }), `一并删除 ${g.docs} 个文档和 ${g.chunks} 个片段`)),
  );
  const ok = h("button", { class: "btn btn--danger", onclick: submit }, icon("trash"), "删除分组");
  const m = modal({
    title: `删除分组「${g.name}」`,
    body: [kids ? h("p", { class: "muted" }, `该分组下还有 ${kids} 个子分组，会一并删除。`) : null, radios],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok],
  });
  async function submit() {
    ok.disabled = true;
    try {
      const r = await api.del(`/api/groups/${g.id}${move ? `?move_docs_to=${g.parent || "default"}` : ""}`);
      toast(move ? "已删除分组，文档已移动" : `已删除分组及 ${r.deleted_docs} 个文档`, "ok");
      m.close();
      if (state.selectedGroup && (state.selectedGroup === g.id || descendants(g.id).includes(state.selectedGroup))) setState({ selectedGroup: null, view: "library" });
      refresh();
    } catch (e) { toast(errMsg(e), "err"); ok.disabled = false; }
  }
}

/* ------------------------------------------------------------------ 上传 */
/** 递归读取拖放进来的文件/文件夹（DataTransferItemEntry），返回 [{ file, path }] */
async function entriesToItems(items) {
  const out = [];
  async function walk(entry, prefix) {
    if (!entry) return;
    if (entry.isFile) {
      const file = await new Promise((res) => entry.file(res, () => res(null)));
      if (file) out.push({ file, path: prefix + file.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do {  // readEntries 每次最多返回 100 个，要读到空数组为止
        batch = await new Promise((res) => reader.readEntries(res, () => res([])));
        await Promise.all(batch.map((c) => walk(c, `${prefix}${entry.name}/`)));
      } while (batch.length);
    }
  }
  const entries = items.map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
  await Promise.all(entries.map((e) => walk(e, "")));
  return out;
}

/** <input webkitdirectory> 选中的文件自带 webkitRelativePath（"文件夹/子目录/文件"） */
function pickedToItems(fileList) {
  return [...fileList].map((f) => ({ file: f, path: f.webkitRelativePath || f.name }));
}

export function dialogUpload() {
  const groupId = state.selectedGroup;
  const input = h("input", { type: "file", multiple: true, accept: ACCEPT });
  const dirInput = h("input", { type: "file", multiple: true, webkitdirectory: true, directory: true });
  // 两个选择按钮放在拖放区内部：未选文件时是大块提示区，选了之后拖放区收成一行，把高度让给文件列表。
  // 点按钮要拦住冒泡，否则拖放区的 onclick 会再弹一次「选择文件」框
  const pick = (target) => (e) => { e.preventDefault(); e.stopPropagation(); target.click(); };
  const pickFiles = h("button", { class: "btn", onclick: pick(input) }, icon("file", 15), "选择文件");
  const pickDir = h("button", { class: "btn", onclick: pick(dirInput) }, icon("folder", 15), "选择文件夹");
  const actions = h("div", { class: "dropzone__actions" }, pickFiles, pickDir);
  const hero = h("div", { class: "dropzone__hero" }, icon("upload", 22), h("div", {}, "把文件或文件夹拖到这里"),
    h("div", { class: "muted", style: { fontSize: 12, marginTop: 4 } }, "txt / md / pdf / docx / 各类代码文件，保留文件夹内的目录结构"), actions);
  const bar = h("div", { class: "dropzone__bar" }, icon("upload", 16), h("span", {}, "拖放更多文件或文件夹到此处，或"));
  const zone = h("div", { class: "dropzone", onclick: () => input.click() }, hero, bar);
  const list = h("div", { class: "filelist" });
  const group = groupSelect(groupId);
  const total = h("div", { class: "upload-total", hidden: true });
  const ok = h("button", { class: "btn btn--primary", onclick: submit, disabled: true }, icon("upload"), "开始入库");
  const m = modal({ title: "上传文档", body: [zone, list, total, field("入库到分组", group, "会按这个分组的导入规则过滤；文件夹的目录结构会保留在文档名里（如 Services/PayService.cs）")], footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok] });
  m.el.append(dirInput, input);  // 隐藏的两个选择器，必须挂在文档里才能弹出系统对话框
  let items = [];  // [{ file, path }]
  const limits = state.stats?.limits || {};
  const rate = state.stats?.rate;
  const est = (f) => (rate ? fmtDur(Math.round(f.size / 900 / rate)) : null);
  function render() {
    list.replaceChildren(...items.map((it, i) => {
      const large = it.file.size > (limits.large_mb || 1) * 1048576;
      const { dir, file } = splitPath(it.path);
      return h("div", { class: "f" + (large ? " large" : ""), title: it.path },
        h("span", { style: { overflow: "hidden", textOverflow: "ellipsis" } }, dir ? h("span", { class: "muted" }, dir) : null, file), h("span", { class: "sz" }, fmtSize(it.file.size)),
        large ? h("span", { class: "est" }, `约 ${Math.max(1, Math.round(it.file.size / 900))} 段${est(it.file) ? "，" + est(it.file) : ""}`) : h("button", { class: "icon-btn", style: { width: 26, height: 26 }, onclick: () => { items.splice(i, 1); render(); } }, icon("x", 14)));
    }));
    const has = items.length > 0;
    zone.classList.toggle("has-items", has);
    (has ? bar : hero).append(actions);  // 同一对按钮在「大块提示区」和「紧凑一行」之间搬动
    pickFiles.classList.toggle("btn--sm", has);
    pickDir.classList.toggle("btn--sm", has);
    // 散文件的目录名是空串，不算目录
    const folders = new Set(items.map((it) => it.path.split("/").slice(0, -1).join("/")).filter(Boolean));
    total.hidden = !has;
    total.textContent = has ? `共 ${items.length} 个文件${folders.size ? `，来自 ${folders.size} 个目录` : ""}，${fmtSize(items.reduce((s, it) => s + it.file.size, 0))}${rate ? "" : "（首次入库后才能估算耗时）"}` : "";
    ok.disabled = !has;
  }
  const add = (list0) => {
    for (const it of list0) if (!items.some((x) => x.path === it.path && x.file.size === it.file.size)) items.push(it);
    items.sort((a, b) => a.path.localeCompare(b.path));
    render();
  };
  input.addEventListener("change", () => { add(pickedToItems(input.files)); input.value = ""; });
  dirInput.addEventListener("change", () => { add(pickedToItems(dirInput.files)); dirInput.value = ""; });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", async (e) => {
    e.preventDefault(); zone.classList.remove("over");
    const its = e.dataTransfer.items && e.dataTransfer.items.length ? await entriesToItems([...e.dataTransfer.items]) : pickedToItems(e.dataTransfer.files);
    add(its);
  });
  async function submit() {
    ok.disabled = true;
    try {
      const job = await api.upload(items, group.value);
      toast("已加入后台任务，入库期间可以继续使用", "ok");
      window.dispatchEvent(new CustomEvent("kb:job", { detail: job }));
      m.close();
    } catch (e) { toast(errMsg(e), "err"); ok.disabled = false; }
  }
}

const ACCEPT = [".txt", ".md", ".markdown", ".rst", ".pdf", ".docx", ".cs", ".razor", ".json", ".xml", ".config", ".yaml", ".yml", ".sql", ".sh", ".ps1", ".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".java", ".kt", ".go", ".c", ".h", ".cpp", ".rs", ".php", ".rb", ".swift", ".css", ".scss", ".html", ".htm"].join(",");

/* ------------------------------------------------------------------ 笔记 */
export function dialogNote() {
  const name = h("input", { class: "input", placeholder: "标题（可选）", maxlength: 120 });
  const text = h("textarea", { class: "textarea", placeholder: "粘贴或输入文本内容，支持 Markdown 标题、列表、代码块…", required: true });
  const group = groupSelect(state.selectedGroup);
  const err = h("div", { class: "form-error" });
  const ok = h("button", { class: "btn btn--primary", onclick: submit, disabled: true }, icon("check"), "保存并入库");
  const m = modal({ title: "添加笔记", body: [h("div", { class: "notebox" }, field("标题", name), field("内容", text)), field("入库到分组", group), err], footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok], wide: true });
  text.addEventListener("input", () => (ok.disabled = !text.value.trim()));
  async function submit() {
    ok.disabled = true;
    try {
      const job = await api.post("/api/ingest/note", { name: name.value.trim(), text: text.value, group_id: group.value });
      toast("笔记已加入入库队列", "ok");
      window.dispatchEvent(new CustomEvent("kb:job", { detail: job }));
      m.close();
    } catch (e) { err.textContent = errMsg(e); ok.disabled = false; }
  }
  setTimeout(() => text.focus(), 30);
}

/* ------------------------------------------------------------------ 目录扫描 */
export function dialogScan() {
  let path = "";
  let preview = null;
  // 这次扫描的规则：null = 不设置（新建的分组继承父分组）；数组 = 写入新分组自己的规则
  let rules = null;
  let maxMb = null;
  const crumbs = h("div", { class: "picker__crumbs" });
  const listEl = h("div", { class: "picker__list" });
  const info = h("div", { class: "picker__info" });
  const name = h("input", { class: "input", placeholder: "留空则使用目录名", maxlength: 80 });
  const group = groupSelect(state.selectedGroup);
  group.addEventListener("change", () => refreshPreview());  // 父分组变了 → 继承的规则可能变，重新预览
  const rulesLabel = h("span", { class: "muted", style: { fontSize: 12 } });
  const rulesBtn = h("button", { class: "btn btn--sm", onclick: () => dialogScanRules() }, icon("filter", 13), "导入规则");
  const maxInput = h("input", { class: "input", type: "number", min: 1, max: 1024, step: 1, placeholder: "继承父分组", style: { width: 150 }, onchange: () => { const v = parseFloat(maxInput.value); maxMb = v > 0 ? v : null; refreshPreview(); } });
  const ok = h("button", { class: "btn btn--primary", onclick: submit, disabled: true }, icon("folderScan"), "开始扫描并入库");
  const m = modal({
    title: "扫描项目目录", wide: true,
    body: [
      h("div", { class: "picker" }, h("div", { class: "picker__nav" }, crumbs, listEl), info),
      field("分组名称", name, "扫描结果放进这个分组；以后可一键重新扫描，只会处理变化的文件。"),
      h("div", { class: "field" }, h("label", {}, "父分组"),
        h("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } }, group, rulesBtn, rulesLabel),
        h("div", { class: "hint" }, "新分组默认继承父分组的导入规则；点「导入规则」可以为它单独设置（比如这个目录只收 .cs），保存进新分组。")),
      h("div", { class: "field" }, h("label", {}, "单文件大小上限（MB）"), maxInput,
        h("div", { class: "hint" }, "留空则继承父分组 / 全局设置。代码项目建议 2，文档库可以放大。")),
    ],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok],
  });
  const updateRulesLabel = () => {
    const n = (rules || []).filter((l) => l.trim() && !l.trim().startsWith("#")).length;
    rulesLabel.textContent = rules ? `（已为本次扫描单独设置 ${n} 条规则）` : "（继承父分组）";
  };
  /** 为这次要新建的分组编辑规则。只改本地变量 + 预览，不落盘；提交扫描时才写入新分组。 */
  function dialogScanRules() {
    const parentGid = group.value || "default";
    const ta = h("textarea", { class: "textarea", spellcheck: false, style: { minHeight: 220, fontFamily: "var(--font-mono)", fontSize: 12, lineHeight: 1.6 } });
    const err = h("div", { class: "form-error" });
    const inheritBtn = h("button", { class: "btn", onclick: async () => { try { const r = await api.get(`/api/settings/ignore?group_id=${encodeURIComponent(parentGid)}`); ta.value = (r.effective || []).join("\n"); } catch (e) { toast(errMsg(e), "err"); } } }, "填入父分组当前规则");
    const clearBtn = h("button", { class: "btn", title: "清空编辑框；直接「使用这些规则」= 不单独设置，新分组跟随父分组", onclick: () => { ta.value = ""; } }, "清空");
    const saveBtn = h("button", { class: "btn btn--primary", onclick: () => { rules = ta.value.split("\n"); updateRulesLabel(); rm.close(); refreshPreview(); } }, icon("check"), "使用这些规则");
    const rm = modal({
      title: "本次扫描的导入规则", wide: true,
      body: [
        h("p", { class: "muted", style: { margin: "0 0 8px", fontSize: 12 } }, "这些规则会保存到新建的分组上，之后重扫也用它；留空则继承父分组「", state.groups.find((g) => g.id === parentGid)?.path || "根目录", "」。"),
        h("p", { class: "muted", style: { margin: "0 0 10px", fontSize: 12 } }, "只收某类文件用「全部忽略 + 例外」：", h("code", {}, "*"), " → ", h("code", {}, "!*/"), " → ", h("code", {}, "!*.cs"), "。"),
        ta, err],
      footer: [inheritBtn, clearBtn, h("button", { class: "btn", onclick: () => rm.close() }, "取消"), saveBtn],
    });
    // 先显示父分组生效的规则作为起点（若之前已设置过则用之前的）
    if (rules) ta.value = rules.join("\n");
    else api.get(`/api/settings/ignore?group_id=${encodeURIComponent(parentGid)}`).then((r) => { if (!rules) ta.value = (r.effective || []).join("\n"); }).catch(() => {});
  }
  updateRulesLabel();
  async function navigate(p) {
    path = p;
    name.value = p ? p.split("/").slice(-1)[0] : "";
    crumbs.replaceChildren(...renderCrumbs());
    listEl.replaceChildren(h("div", { class: "muted", style: { padding: 10 } }, "加载中…"));
    info.replaceChildren();
    ok.disabled = true;
    await refreshPreview();
  }
  async function refreshPreview() {
    if (!path && path !== "") return;
    info.replaceChildren(h("div", { class: "muted", style: { padding: 10 } }, "加载中…"));
    try {
      const params = new URLSearchParams({ path, group_id: group.value || "default" });
      if (rules) params.set("ignore_rules", rules.join("\n"));
      if (maxMb) params.set("scan_max_mb", String(maxMb));
      const [dirs, pv] = await Promise.all([api.get(`/api/projects/dirs?path=${encodeURIComponent(path)}`), api.get(`/api/projects/preview?${params}`)]);
      preview = pv;
      listEl.replaceChildren(...kids([
        path ? h("div", { class: "dir up", onclick: () => navigate(path.split("/").slice(0, -1).join("/")) }, icon("up", 16), "返回上级") : null,
        dirs.dirs.length ? dirs.dirs.map((d) => h("div", { class: "dir", onclick: () => navigate(d.path) }, icon("folder", 16), d.name, h("span", { class: "muted", style: { marginLeft: "auto", fontFamily: "var(--font-mono)", fontSize: 11 } }, "▸"))) : h("div", { class: "muted", style: { padding: 10 } }, path ? "没有子目录" : "项目根目录下没有子目录（请检查 projects 挂载）"),
      ]));
      info.replaceChildren(...kids(renderInfo(pv)));
      ok.disabled = !(pv.files > 0);
    } catch (e) {
      listEl.replaceChildren(h("div", { class: "form-error", style: { padding: 10 } }, errMsg(e)));
    }
  }
  function renderCrumbs() {
    const root = state.stats?.project_root || "/projects";
    const parts = path.split("/").filter(Boolean);
    return [h("a", { onclick: () => navigate("") }, root), ...parts.flatMap((part, i) => [h("span", { class: "sep" }, "/"), h("a", { onclick: () => navigate(parts.slice(0, i + 1).join("/")) }, part)])];
  }
  function renderInfo(pv) {
    const rate = state.stats?.rate;
    const secs = pv.est_seconds ?? (rate ? Math.round(pv.est_chunks / rate) : null);
    return [
      h("div", { class: "big" }, pv.files, h("span", { style: { fontSize: 13, fontFamily: "var(--font-ui)", fontWeight: 400, color: "var(--ink-3)", marginLeft: 8 } }, "个文件待入库")),
      h("dl", {},
        h("dt", {}, "目录"), h("dd", {}, pv.name), h("dt", {}, "总大小"), h("dd", {}, fmtSize(pv.bytes)),
        h("dt", {}, "预计片段"), h("dd", {}, `约 ${pv.est_chunks} 段`),
        h("dt", {}, "预计耗时"), h("dd", {}, secs != null ? fmtDur(secs) || `${secs} 秒` : rate == null ? "首次入库后可估算" : "—"),
        h("dt", {}, "规则跳过"), h("dd", {}, `${pv.skipped_rules} 个（锁文件、压缩文件等）`),
        h("dt", {}, `超过 ${pv.limit_mb}MB`), h("dd", {}, `${pv.skipped_large_count} 个未入库`)),
      pv.skipped_large_count ? h("details", {}, h("summary", {}, "查看被跳过的大文件"), h("ul", {}, pv.skipped_large.map((x) => h("li", {}, x)), pv.skipped_large_count > pv.skipped_large.length ? h("li", { class: "muted" }, `… 以及其他 ${pv.skipped_large_count - pv.skipped_large.length} 个`) : null)) : null,
    ];
  }
  async function submit() {
    ok.disabled = true;
    try {
      const job = await api.post("/api/ingest/scan", { path, name: name.value.trim() || null, parent_id: group.value || null,
        ignore_rules: rules === null ? null : rules.filter((l) => l !== ""), scan_max_mb: maxMb });
      toast("扫描任务已开始，进度见右下角", "ok");
      window.dispatchEvent(new CustomEvent("kb:job", { detail: job }));
      m.close();
    } catch (e) { toast(errMsg(e), "err"); ok.disabled = false; }
  }
  navigate("");
}

export function dialogRescan(g, force = false) {
  const dir = g.source?.dir;
  const m = modal({
    title: force ? "全量重建此分组" : "重新扫描目录",
    body: [h("p", { style: { margin: "0 0 10px" } }, `目录：`, h("code", { class: "mono" }, dir)),
      h("p", { class: "muted", style: { margin: 0 } }, force ? "忽略缓存，重新处理全部文件。用于排查问题时。" : "只会处理新增或内容有变化的文件，其余直接复用已有向量；目录里已删除的文件会从知识库移除。")],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"), h("button", { class: "btn btn--primary", onclick: async () => { try { const job = await api.post("/api/ingest/scan", { group_id: g.id, force }); window.dispatchEvent(new CustomEvent("kb:job", { detail: job })); toast("已开始，进度见右下角", "ok"); m.close(); } catch (e) { toast(errMsg(e), "err"); } } }, icon("refresh"), "开始")],
  });
}

/* ------------------------------------------------------------------ 导入规则（gitignore 风格，按分组继承） */
/** 编辑某个分组自己的导入规则。gid：目标分组（省略 = 当前选中分组，再省略 = 根目录） */
export function dialogIgnoreRules({ gid = null } = {}) {
  const target = gid || state.selectedGroup || "default";
  const ta = h("textarea", { class: "textarea", spellcheck: false, style: { minHeight: 240, fontFamily: "var(--font-mono)", fontSize: 12, lineHeight: 1.6 } });
  const count = h("div", { class: "hint" });
  const err = h("div", { class: "form-error" });
  const status = h("div", { class: "hint", style: { marginTop: 6 } });
  const ok = h("button", { class: "btn btn--primary", onclick: submit }, icon("check"), "保存");
  let loaded = null; // GET 的返回：rules（自己的）/ effective（实际生效的）/ env_rules（环境变量的）/ inherited / source
  const fillDefault = h("button", { class: "btn", title: "用系统默认规则替换编辑框内容（需点保存才生效）", onclick: () => { if (loaded) { ta.value = (loaded.default || []).join("\n"); updateCount(); } } }, "填入默认规则");
  const useInherit = h("button", { class: "btn", title: "清空这个分组自己的规则，回到跟随父分组（根目录则回到默认规则）", onclick: async () => {
    err.textContent = "";
    try {
      await save([]);
      toast(`已恢复：「${state.groups.find((g) => g.id === target)?.path || "根目录"}」现在跟随父分组 / 默认规则`, "ok");
      m.close();
      window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { groups: true } }));
    } catch (e) { err.textContent = errMsg(e); }
  } }, "恢复继承");
  const m = modal({
    title: "导入规则",
    wide: true,
    body: [
      h("p", { class: "muted", style: { margin: "0 0 8px", fontSize: 12 } },
        "作用分组：", h("b", { style: { color: "var(--ink)" } }, state.groups.find((g) => g.id === target)?.path || "根目录"), status),
      h("p", { class: "muted", style: { margin: "0 0 10px", fontSize: 12 } },
        "gitignore 语法：每行一条规则。", h("code", {}, "*.dll"), " 排除扩展名；", h("code", {}, "bin/"), " 只排除目录；",
        h("code", {}, "/build"), " 锚定到扫描目录的根；", h("code", {}, "**/temp"), " 跨目录匹配；", h("code", {}, "!keep.log"), " 表示例外（重新包含）；",
        h("code", {}, "#"), " 开头是注释。只收某类文件：", h("code", {}, "*"), " → ", h("code", {}, "!*/"), " → ", h("code", {}, "!*.cs"), "。"),
      ta, count, err,
      h("div", { class: "copyrow", style: { marginTop: 10 } },
        h("span", { class: "muted", style: { fontSize: 12 } }, "当前支持入库的扩展名："),
        h("span", { class: "muted mono", style: { fontSize: 11 } }, (state.stats?.limits?.exts || []).join(" "))),
    ],
    footer: [
      fillDefault,
      useInherit,
      h("button", { class: "btn", onclick: () => m.close() }, "取消"), ok],
  });
  const updateCount = () => {
    const lines = ta.value.split("\n").filter((l) => l.trim() && !l.trim().startsWith("#"));
    count.textContent = lines.length ? `${lines.length} 条规则` : "编辑框为空：保存 = 清除这个分组自己的规则，回到跟随父分组 / 默认规则";
  };
  ta.addEventListener("input", updateCount);
  async function load() {
    try {
      const r = await api.get(`/api/settings/ignore?group_id=${encodeURIComponent(target)}`);
      loaded = r;
      const isRoot = target === "default";
      if (r.source === "env") {
        // 环境变量是部署级覆盖，界面里改不了。编辑框要显示「真正生效的」那套规则，而不是一套并没生效的分组规则
        ta.value = (r.env_rules || []).join("\n");
        ta.disabled = true; ok.disabled = true; fillDefault.disabled = true; useInherit.disabled = true;
        status.append(h("span", {}, "（只读：由容器环境变量 SCAN_IGNORE 控制）"));
        err.textContent = "规则由容器环境变量 SCAN_IGNORE 统一控制，这里改不了。想在界面里按分组管理规则：删掉 .env 里的 SCAN_IGNORE 这一行，再执行 docker compose up -d 重建容器。";
      } else {
        // 打开即显示“当前实际生效的规则”（自己设的就是自己的，否则是继承 / 默认的），用户在它基础上直接改。
        // 保存时把编辑框内容存成本分组自己的规则；想回到跟随父分组用「恢复继承」。
        ta.value = (r.inherited ? r.effective : r.rules || []).join("\n");
        if (!r.inherited) status.append(h("span", {}, "（这个分组自己设置的规则）"));
        else status.append(h("span", {}, isRoot ? "（当前使用系统默认规则）" : "（当前跟随父分组 / 默认规则，保存后变成本分组自己的规则）"));
        useInherit.disabled = r.inherited;  // 本来就在跟随，没什么可恢复的
      }
      updateCount();
    } catch (e) { err.textContent = errMsg(e); }
  }
  async function save(rules) {
    const res = await fetch(`/api/settings/ignore?group_id=${encodeURIComponent(target)}`, { method: "PUT", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-Requested-With": "kb" }, body: JSON.stringify({ rules }) });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, data?.detail || res.statusText);
    return data;
  }
  async function submit() {
    err.textContent = "";
    ok.disabled = true;
    try {
      await save(ta.value.split("\n"));
      toast("导入规则已保存，该分组的扫描 / 上传即生效", "ok");
      m.close();
      window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { groups: true } }));
    } catch (e) { err.textContent = errMsg(e); ok.disabled = false; }
  }
  load();
}

/* ------------------------------------------------------------------ 重建索引 / 关于 */
export function dialogReindex() {
  const m = modal({
    title: "重建向量索引",
    body: [h("p", { style: { margin: "0 0 10px" } }, "只补齐缺失的向量；切换嵌入模型后需要执行一次。已有的片段若向量仍在则不会重算。"),
      h("div", { class: "warnbox" }, "耗时与需要重新编码的片段数成正比，期间可以继续检索。")],
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "取消"),
      h("button", { class: "btn", onclick: async () => { m.close(); try { const job = await api.post("/api/reindex", { force: true }); window.dispatchEvent(new CustomEvent("kb:job", { detail: job })); toast("已开始全量重建", "ok"); } catch (e) { toast(errMsg(e), "err"); } } }, "全量重建"),
      h("button", { class: "btn btn--primary", onclick: async () => { m.close(); try { const job = await api.post("/api/reindex", { force: false }); window.dispatchEvent(new CustomEvent("kb:job", { detail: job })); toast("已开始", "ok"); } catch (e) { toast(errMsg(e), "err"); } } }, "补齐缺失")],
  });
}

export function dialogAbout() {
  const s = state.stats || {};
  const origin = location.origin;
  const pass = "••••••";
  const snippets = {
    json: JSON.stringify({ mcpServers: { "txtai-kb": { url: `${origin}/mcp`, headers: { Authorization: `Bearer ${pass}` } } } }, null, 2),
    claude: `claude mcp add --transport http txtai-kb ${origin}/mcp --header "Authorization: Bearer ${pass}"`,
    curl: `curl -u admin:${pass} -X POST ${origin}/api/search \\\n  -H "Content-Type: application/json" \\\n  -d '{"query":"支付超时怎么处理","limit":5}'`,
  };
  const pre = h("pre", {}, snippets.json);
  const tabs = h("div", { class: "tabs" });
  for (const [k, label] of [["json", "通用 JSON"], ["claude", "Claude Code"], ["curl", "curl 调用 REST"]]) {
    const b = h("button", { class: k === "json" ? "on" : "", onclick: () => { pre.textContent = snippets[k]; tabs.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); } }, label);
    tabs.append(b);
  }
  const body = h("div", { class: "about" },
    h("dl", {},
      h("dt", {}, "嵌入后端"), h("dd", {}, s.backend || "—"),
      h("dt", {}, "片段 / 文档"), h("dd", {}, `${s.chunks ?? 0} / ${s.docs ?? 0}`),
      h("dt", {}, "编码速度"), h("dd", {}, s.rate ? `${s.rate.toFixed(1)} 段/秒` : "尚未测得"),
      // 「界面 vN」= 前端资源版本号（static/index.html 的 v=N），升级后在这里核对浏览器拿到的是不是新版
      h("dt", {}, "版本"), h("dd", { title: "「界面 vN」是前端资源版本号，与仓库 static/index.html 里的 v=N 一致；升级后在这里核对是否已是新版" },
        s.version || "", s.ui ? h("span", { class: "muted", style: { marginLeft: 8 } }, `界面 ${s.ui}`) : null)),
    h("div", { class: "copyrow" }, h("b", {}, "MCP 服务（给其他大模型用）"), h("span", { class: "muted mono" }, `${origin}/mcp`)),
    h("p", { class: "muted", style: { margin: "0 0 8px", fontSize: 12 } }, "在 Cursor / Cherry Studio / Claude Code / Cline 等客户端中添加：传输方式选 Streamable HTTP，地址如上，请求头 Authorization: Bearer <你的 KB_PASSWORD>。提供 4 个工具：kb_search、kb_list_groups、kb_list_documents、kb_read_document。"),
    tabs,
    h("div", { class: "copyrow" }, h("span", { class: "muted", style: { fontSize: 12 } }, "把 •••••• 替换成 KB_PASSWORD"),
      h("button", { class: "btn btn--sm", onclick: async () => { if (await copyText(pre.textContent)) toast("已复制", "ok"); else dialogManualCopy(pre.textContent); } }, icon("copy", 14), "复制")),
    pre,
  );
  modal({ title: "关于 / 接入", body, wide: true, footer: [h("button", { class: "btn", onclick: () => close() }, "关闭")] });
  function close() { document.querySelector(".modal-bg:last-of-type .icon-btn")?.click(); }
}

/** 无 Clipboard API 时（http 访问）的手动复制框 */
export function dialogManualCopy(text) {
  const ta = h("textarea", { class: "textarea", readonly: true, style: { minHeight: 160, fontFamily: "var(--font-mono)", fontSize: 12 } }, text);
  const m = modal({ title: "请按 Ctrl+C 复制", body: [h("p", { class: "muted", style: { margin: "0 0 8px", fontSize: 12 } }, "当前通过 http 访问，浏览器不提供剪贴板接口，已为你全选内容。"), ta], footer: [h("button", { class: "btn", onclick: () => m.close() }, "关闭")] });
  setTimeout(() => { ta.focus(); ta.select(); }, 30);
}

/** 复制：优先 Clipboard API，不可用时弹手动复制框 */
export async function copyOrShow(text) {
  if (await copyText(text)) toast("已复制", "ok");
  else dialogManualCopy(text);
}

function field(label, control, hint) {
  return h("div", { class: "field" }, h("label", {}, label), control, hint ? h("div", { class: "hint" }, hint) : null);
}

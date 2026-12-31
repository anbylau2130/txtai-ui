/* 侧栏：知识库分组树 + 状态 */

import { showMenu, dialogAbout, dialogGroupDelete, dialogGroupEdit, dialogGroupNew, dialogIgnoreRules, dialogReindex, dialogRescan } from "./dialogs.js";
import { icon } from "./icons.js";
import { groupsTree, setState, state } from "./state.js";
import { fmtSize, h, kids } from "./util.js";

export function selectGroup(gid) {
  const target = gid || "default";
  setState({
    selectedGroup: target, view: "library", sidebarOpen: false,
    expanded: expandedWithAncestors(target),
    docs: { ...state.docs, page: 1, q: "", selected: new Set() },
    search: { ...state.search, scope: target === "default" ? "__all__" : target }, // 根目录 = 全部知识库
  });
  window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { docs: true } }));
}

export function Sidebar() {
  const treeEl = h("div", { class: "tree", role: "tree" });
  const footEl = h("div", { class: "sidebar__foot" });
  const el = h("aside", { class: "sidebar", id: "sidebar" },
    h("div", { class: "brand" },
      h("div", { class: "brand__mark" }, "知"),
      h("div", {}, h("div", { class: "brand__title" }, state.stats?.title || "知识库"), h("div", { class: "brand__sub" }, "TXTAI · LOCAL KB"))),
    treeEl, footEl);
  return {
    el,
    render: () => {
      const active = document.activeElement;
      const focusGid = treeEl.contains(active) ? active.closest("[data-gid]")?.dataset.gid : null;
      const focusToggle = focusGid && active.classList.contains("tree__toggle");
      treeEl.replaceChildren(...kids(buildTree()));
      footEl.replaceChildren(...kids(buildFoot()));
      el.classList.toggle("open", state.sidebarOpen);
      if (focusGid) {
        const row = treeEl.querySelector(`[data-gid="${CSS.escape(focusGid)}"]`);
        (focusToggle ? row?.querySelector(".tree__toggle") : row)?.focus();
      } else if (treeEl.contains(active)) {
        (treeEl.querySelector(".tree__item.active") || treeEl.querySelector(".tree__item"))?.focus();
      }
    },
  };
}

function buildTree() {
  const byParent = groupsTree();
  // 根目录（default）是唯一顶层，所有分组都挂在它下面；整行可点击选中，有子分组的行前面是 +/−
  const items = [];
  const walk = (parent) => {
    const rows = [];
    for (const g of byParent.get(parent) || []) {
      const hasKids = byParent.has(g.id);
      const open = state.expanded.has(g.id);
      rows.push(h("div", { class: "tree__item" + (state.selectedGroup === g.id ? " active" : ""), dataset: { gid: g.id, kind: g.source?.dir ? "dir" : "" }, role: "treeitem", "aria-expanded": hasKids ? String(open) : null, tabindex: 0, title: g.path,
        onclick: () => selectGroup(g.id), onkeydown: enterKey(() => selectGroup(g.id)) },
        hasKids
          ? h("button", { type: "button", class: "tree__toggle" + (open ? " open" : ""), "aria-label": open ? `收起「${g.name}」` : `展开「${g.name}」`, onclick: (e) => { e.stopPropagation(); toggle(g.id); } }, icon(open ? "minus" : "plus", 13))
          : h("span", { class: "tree__toggle placeholder" }),
        h("span", { class: "tree__dot" }),
        h("span", { class: "tree__name" }, g.name),
        h("span", { class: "tree__count" }, g.docs),
        h("span", { class: "tree__actions" },
          h("button", { type: "button", class: "tree__btn", title: "新建子分组", onclick: (e) => { e.stopPropagation(); if (!open) toggle(g.id); dialogGroupNew(g.id); } }, icon("plus", 13)),
          h("button", { type: "button", class: "tree__btn", title: "更多", onclick: (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); groupMenu(r.left, r.bottom + 4, g); } }, icon("more", 14)))));
      if (open && hasKids) rows.push(h("div", { class: "tree__children" }, walk(g.id)));
    }
    return rows;
  };
  items.push(...walk(null));
  items.push(h("button", { type: "button", class: "tree__new", onclick: () => dialogGroupNew(null) }, icon("plus", 14), "新建分组"));
  return items;
}

function enterKey(fn) {
  return (e) => {
    if (e.target.closest("button, a, input, select, textarea") || (e.key !== "Enter" && e.key !== " ")) return;
    e.preventDefault();
    fn();
  };
}

function toggle(gid) {
  const s = new Set(state.expanded);
  s.has(gid) ? s.delete(gid) : s.add(gid);
  setState({ expanded: s });
}

/** 返回包含 gid 所有祖先的展开集合，保证选中项可见 */
function expandedWithAncestors(gid) {
  const s = new Set(state.expanded);
  let cur = state.groups.find((g) => g.id === gid);
  while (cur?.parent) {
    s.add(cur.parent);
    cur = state.groups.find((g) => g.id === cur.parent);
  }
  return s;
}

export function groupMenu(x, y, g) {
  showMenu(x, y, [
    { label: "新建子分组", icon: "plus", onClick: () => dialogGroupNew(g.id) },
    { label: "重命名 / 移动", icon: "edit", onClick: () => dialogGroupEdit(g) },
    { label: "导入规则" + (g.ignore_rules?.length ? "（已单独设置）" : g.id === "default" ? "（默认）" : "（继承父分组）"), icon: "filter", onClick: () => dialogIgnoreRules({ gid: g.id }) },
    g.source?.dir ? { label: "重新扫描目录", icon: "refresh", onClick: () => dialogRescan(g) } : null,
    g.source?.dir ? { label: "全量重建（忽略缓存）", icon: "layers", onClick: () => dialogRescan(g, true) } : null,
    "-",
    g.id === "default" ? null : { label: "删除分组", icon: "trash", danger: true, onClick: () => dialogGroupDelete(g) },
  ]);
}

function buildFoot() {
  const s = state.stats;
  if (!s) return [];
  const themeBtn = h("button", { class: "foot-btn", title: "切换深浅色", onclick: () => window.dispatchEvent(new CustomEvent("kb:theme")) }, icon(state.theme === "light" ? "moon" : "sun", 14), state.theme === "light" ? "深色" : "浅色");
  return [
    s.need_rebuild ? h("div", { class: "need-rebuild" }, icon("alert", 14), h("span", {}, "有片段缺少向量"), h("button", { class: "btn btn--sm", onclick: () => dialogReindex() }, "重建")) : null,
    h("div", { class: "status" },
      h("span", {}, "文档 / 片段"), h("b", {}, `${s.docs} / ${s.chunks}`),
      h("span", {}, "索引占用"), h("b", {}, fmtSize(s.index_bytes)),
      h("span", {}, "编码速度"), h("b", {}, s.rate ? `${s.rate.toFixed(1)} 段/秒` : "—"),
      h("span", {}, "后端"), h("b", { title: s.backend }, s.cloud ? `☁ ${s.cloud.model}` : s.backend.split(" · ")[0])),
    h("div", { class: "links" }, themeBtn,
      h("button", { class: "foot-btn", title: "接入信息 / MCP 配置", onclick: () => dialogAbout() }, icon("link", 14), "接入"),
      s.auth ? h("button", { class: "foot-btn", title: "退出登录", onclick: async () => { await fetch("/api/auth/logout", { method: "POST", headers: { "X-Requested-With": "kb" } }); location.reload(); } }, icon("logout", 14), "退出") : null),
  ];
}

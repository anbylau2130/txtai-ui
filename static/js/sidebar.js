/* 侧栏：知识库分组树 + 状态 */

import { showMenu, dialogAbout, dialogGroupDelete, dialogGroupEdit, dialogGroupNew, dialogReindex, dialogRescan } from "./dialogs.js";
import { icon } from "./icons.js";
import { groupsTree, setState, state } from "./state.js";
import { fmtSize, h, kids } from "./util.js";

export function selectGroup(gid) {
  setState({ selectedGroup: gid, view: "library", sidebarOpen: false, docs: { ...state.docs, page: 1, q: "", selected: new Set() }, search: { ...state.search, scope: gid || "__all__" } });
  window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { docs: true } }));
}

export function Sidebar() {
  const treeEl = h("div", { class: "tree" });
  const footEl = h("div", { class: "sidebar__foot" });
  const el = h("aside", { class: "sidebar", id: "sidebar" },
    h("div", { class: "brand" },
      h("div", { class: "brand__mark" }, "知"),
      h("div", {}, h("div", { class: "brand__title" }, state.stats?.title || "知识库"), h("div", { class: "brand__sub" }, "TXTAI · LOCAL KB"))),
    treeEl, footEl);
  return { el, render: () => { treeEl.replaceChildren(...kids(buildTree())); footEl.replaceChildren(...kids(buildFoot())); el.classList.toggle("open", state.sidebarOpen); } };
}

function buildTree() {
  const byParent = groupsTree();
  const total = state.stats || {};
  const items = [h("div", { class: "tree__item" + (state.selectedGroup === null ? " active" : ""), dataset: { kind: "all" }, onclick: () => selectGroup(null), title: "查看全部文档" },
    h("span", { class: "tree__caret empty" }, icon("chevron", 12)), h("span", { class: "tree__dot" }),
    h("span", { class: "tree__name" }, "全部知识库"), h("span", { class: "tree__count" }, total.docs ?? 0))];
  const walk = (parent, depth) => {
    for (const g of byParent.get(parent) || []) {
      const kids = byParent.get(g.id);
      const open = state.expanded.has(g.id);
      items.push(h("div", { class: "tree__item" + (state.selectedGroup === g.id ? " active" : ""), dataset: { kind: g.source?.dir ? "dir" : "" }, title: g.path },
        h("span", { class: "tree__caret" + (open ? " open" : "") + (kids ? "" : " empty"), onclick: (e) => { e.stopPropagation(); toggle(g.id); } }, icon("chevron", 12)),
        h("span", { class: "tree__dot" }),
        h("span", { class: "tree__name", onclick: () => selectGroup(g.id) }, g.name),
        h("span", { class: "tree__count" }, g.docs),
        h("span", { class: "tree__actions" },
          h("button", { class: "tree__btn", title: "新建子分组", onclick: (e) => { e.stopPropagation(); if (!open) toggle(g.id); dialogGroupNew(g.id); } }, icon("plus", 13)),
          h("button", { class: "tree__btn", title: "更多", onclick: (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); groupMenu(r.left, r.bottom + 4, g); } }, icon("more", 14)))));
      if (open) items.push(h("div", { class: "tree__children" }, walk(g.id, depth + 1)));
    }
    return items;
  };
  walk(null, 0);
  items.push(h("button", { class: "tree__new", onclick: () => dialogGroupNew(null) }, icon("plus", 14), "新建分组"));
  return items;
}

function toggle(gid) {
  const s = new Set(state.expanded);
  s.has(gid) ? s.delete(gid) : s.add(gid);
  setState({ expanded: s });
}

export function groupMenu(x, y, g) {
  showMenu(x, y, [
    { label: "新建子分组", icon: "plus", onClick: () => dialogGroupNew(g.id) },
    { label: "重命名 / 移动", icon: "edit", onClick: () => dialogGroupEdit(g) },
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

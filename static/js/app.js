/* 入口：启动、登录、应用骨架、状态分发 */

import { api, errMsg } from "./api.js";
import { refresh } from "./dialogs.js";
import { icon } from "./icons.js";
import { Jobs } from "./jobs.js";
import { loadDocs, LibraryView } from "./library.js";
import { close as closeDrawer, Drawer, invalidateRendered } from "./preview.js";
import { ResultsView, Topbar } from "./search.js";
import { Sidebar } from "./sidebar.js";
import { setState, state, subscribe } from "./state.js";
import { toast } from "./toast.js";
import { h } from "./util.js";

const root = document.getElementById("app");

/* ------------------------------------------------------------------ 主题 */
function applyTheme(t) {
  state.theme = t;
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("kb-theme", t); } catch {}
}
applyTheme((() => {
  try {
    const saved = localStorage.getItem("kb-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {}
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
})());

/* ------------------------------------------------------------------ 启动 */
async function boot() {
  window.addEventListener("kb:theme", () => applyTheme(state.theme === "light" ? "dark" : "light"));
  let me;
  try {
    me = await api.get("/api/auth/me");
  } catch (e) {
    showDown(errMsg(e));
    return;
  }
  if (!me.ready) {
    showBoot("正在加载模型与索引…");
    const err = await waitReady();
    if (err) { showDown(err); return; }
    me = await api.get("/api/auth/me");
  }
  if (me.auth_enabled && !me.authenticated) showLogin();
  else showApp(me);
}

function showBoot(msg) {
  root.replaceChildren(h("div", { class: "boot" }, h("div", { class: "boot__mark" }, "知"), h("p", {}, msg)));
}

function showDown(msg) {
  root.replaceChildren(h("div", { class: "login" }, h("div", { class: "login__card" },
    h("div", { class: "login__mark" }, "知"), h("h1", {}, "服务暂不可用"), h("div", { class: "sub" }, msg),
    h("button", { class: "btn btn--primary", onclick: () => location.reload() }, "重试"))));
}

async function waitReady() {
  for (let i = 0; i < 900; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    try {
      const hlt = await api.get("/api/health");
      if (hlt.status === "ok") return null;
      if (hlt.status === "error") return hlt.detail || "初始化失败";
      showBoot(hlt.status === "starting" ? "正在加载模型与索引…（首次启动需要下载模型）" : "准备中…");
    } catch {}
  }
  return "启动超时，请查看容器日志";
}

/* ------------------------------------------------------------------ 登录 */
function showLogin() {
  const user = h("input", { class: "input", placeholder: "账号", autocomplete: "username", value: "admin" });
  const pass = h("input", { class: "input", type: "password", placeholder: "密码", autocomplete: "current-password" });
  const err = h("div", { class: "login__err" });
  const ok = h("button", { class: "btn btn--primary" }, icon("check"), "登录");
  const card = h("div", { class: "login__card" },
    h("div", { class: "login__mark" }, "知"), h("h1", {}, state.stats?.title || "知识库"), h("div", { class: "sub" }, "TXTAI · LOCAL KNOWLEDGE BASE"),
    h("form", { onsubmit: async (e) => { e.preventDefault(); ok.disabled = true; err.textContent = ""; try { await api.post("/api/auth/login", { username: user.value.trim(), password: pass.value }); showApp(await api.get("/api/auth/me")); } catch (ex) { err.textContent = errMsg(ex); ok.disabled = false; pass.select(); } } },
      h("div", { class: "field" }, h("label", {}, "账号"), user), h("div", { class: "field" }, h("label", {}, "密码"), pass), err, ok));
  root.replaceChildren(h("div", { class: "login" }, card));
  setTimeout(() => pass.focus(), 50);
}

/* ------------------------------------------------------------------ 应用骨架 */
async function showApp(me) {
  setState({ ready: true, authenticated: true, authEnabled: me.auth_enabled, user: me.username });
  const sidebar = Sidebar(), topbar = Topbar(), drawer = Drawer(), jobs = Jobs();
  const content = h("section", { class: "content", id: "content" });
  const library = LibraryView(), results = ResultsView();
  root.replaceChildren(h("div", { class: "shell" }, sidebar.el, h("main", { class: "main" }, topbar.el, content)), drawer.el, jobs.el);

  const renderContent = () => {
    if (state.view === "search") { content.replaceChildren(results.el); results.render(); }
    else { content.replaceChildren(library.el); library.render(); }
  };
  subscribe((keys) => {
    if (keys.some((k) => ["groups", "stats", "selectedGroup", "expanded", "sidebarOpen", "theme", "need"].includes(k))) sidebar.render();
    if (keys.some((k) => ["groups", "search"].includes(k))) topbar.render();
    if (keys.some((k) => ["view", "search", "docs", "selectedGroup"].includes(k))) renderContent();
    if (keys.includes("preview")) drawer.render();
    if (keys.some((k) => ["jobs", "activeJob", "jobsOpen"].includes(k))) jobs.render();
  });

  window.addEventListener("kb:refresh", (e) => {
    const d = e.detail || {};
    if (d.groups) loadGroups();
    if (d.docs) { invalidateRendered(); loadDocs(); }
    if (d.stats) loadStats();
  });
  window.addEventListener("kb:job", () => jobs.kick());
  window.addEventListener("kb:unauthorized", () => { toast("登录已过期，请重新登录", "warn"); showLogin(); });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); topbar.input.focus(); topbar.input.select(); }
    if (e.key !== "Escape" || document.querySelector(".modal-bg") || document.querySelector(".menu")) return;
    if (state.preview.open) closeDrawer();
    else if (state.jobsOpen) setState({ jobsOpen: false });
    else if (state.sidebarOpen) setState({ sidebarOpen: false });
  });
  document.addEventListener("pointerdown", (e) => {
    if (state.jobsOpen && !e.target.closest(".jobpanel, .jobpill, [title='后台任务']")) setState({ jobsOpen: false });
    if (state.sidebarOpen && !e.target.closest(".sidebar, .only-sm")) setState({ sidebarOpen: false });
  });

  await Promise.all([loadStats(), loadGroups()]);
  topbar.render();
  renderContent();
  loadDocs();
}

async function loadStats() {
  try {
    const s = await api.get("/api/stats");
    setState({ stats: s });
    document.title = s.title || "知识库";
  } catch (e) { toast(errMsg(e), "err"); }
}

let firstGroups = true;
async function loadGroups() {
  try {
    const r = await api.get("/api/groups");
    const groups = r.groups || [];
    const selected = state.selectedGroup && groups.some((g) => g.id === state.selectedGroup) ? state.selectedGroup : "default";
    const patch = { groups, selectedGroup: selected };
    // 首次加载：根目录默认展开，否则侧栏只有一行折叠的「根目录」，看不出有哪些分组
    if (firstGroups) {
      firstGroups = false;
      if (!state.expanded.size && groups.some((g) => g.parent === "default")) patch.expanded = new Set(["default"]);
    }
    setState(patch);
  } catch (e) { toast(errMsg(e), "err"); }
}

boot();

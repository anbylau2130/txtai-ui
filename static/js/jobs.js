/* 后台任务：轮询、右下角进度条、任务面板 */

import { api } from "./api.js";
import { icon } from "./icons.js";
import { state, setState } from "./state.js";
import { fmtDur, h, kids, timeAgo } from "./util.js";
import { toast } from "./toast.js";

const seen = new Map(); // job id -> 上次状态
let timer = null;
let dirty = true;

export function Jobs() {
  const pill = h("div", { class: "jobpill hidden", role: "status" });
  const panel = h("div", { class: "jobpanel hidden" });
  pill.addEventListener("click", () => setState({ jobsOpen: true }));
  start();
  return { el: h("div", {}, pill, panel), render: () => { renderPill(pill); renderPanel(panel); }, kick };
}

export function kick() {
  dirty = true;
  tick();
}

function start() {
  if (timer) return;
  timer = setInterval(tick, 1000);
}

async function tick() {
  if (document.hidden) return;
  const active = state.jobs.some((j) => j.status === "running" || j.status === "queued");
  if (!active && !dirty) return;
  dirty = false;
  let res;
  try {
    res = await api.get("/api/jobs");
  } catch {
    return;
  }
  const jobs = res.jobs || [];
  let finished = false;
  for (const j of jobs) {
    const prev = seen.get(j.id);
    if (prev && prev !== j.status && ["done", "error", "cancelled"].includes(j.status)) {
      finished = true;
      if (j.status === "done") toast(`${j.title} · ${summary(j)}`, "ok", 5000);
      else if (j.status === "error") toast(`${j.title} 失败：${j.error || "未知错误"}`, "err", 8000);
      else toast(`${j.title} 已取消`, "warn");
    }
    seen.set(j.id, j.status);
  }
  const patch = { jobs };
  if (!state.activeJob || !jobs.some((j) => j.id === state.activeJob)) {
    const act = jobs.find((j) => j.status === "running" || j.status === "queued") || jobs[0];
    patch.activeJob = act?.id || null;
  }
  setState(patch);
  if (finished) window.dispatchEvent(new CustomEvent("kb:refresh", { detail: { groups: true, docs: true, stats: true } }));
}

export function summary(j) {
  const r = j.result || {};
  switch (j.kind) {
    case "upload": return `入库 ${r.files ?? 0} 个文件，新增 ${r.chunks_new ?? 0} 段`;
    case "scan": return `处理 ${r.indexed ?? 0} 个，未变化 ${r.unchanged ?? 0}，移除 ${r.removed ?? 0}，新增 ${r.chunks_new ?? 0} 段`;
    case "note": return `笔记已入库（${r.chunks ?? 0} 段）`;
    case "rebuild": return `重建 ${r.chunks ?? 0} 段向量`;
    default: return "完成";
  }
}

function progress(j) {
  if (j.chunks_total) return Math.min(1, j.chunks_done / j.chunks_total);
  if (j.total) return Math.min(1, j.done / j.total);
  return 0;
}

function renderPill(el) {
  const j = state.jobs.find((x) => x.status === "running" || x.status === "queued");
  if (!j) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const pct = progress(j);
  const eta = j.eta ? ` · 剩余约 ${fmtDur(j.eta)}` : "";
  const chunks = j.chunks_total ? `${j.chunks_done.toLocaleString()} / ${j.chunks_total.toLocaleString()} 段${j.rate ? ` · ${j.rate.toFixed(1)} 段/秒` : ""}${eta}` : `${j.done} / ${j.total}${eta}`;
  el.replaceChildren(
    h("div", { class: "jobpill__title" }, h("span", { class: "spinner" }), j.title, h("span", { class: "pct" }, `${Math.round(pct * 100)}%`)),
    h("div", { class: "jobpill__sub", title: j.message }, j.chunks_total ? j.message || "" : chunks, j.chunks_total ? chunks : ""),
    h("div", { class: "jobpill__bar" }, h("i", { style: { width: `${Math.max(2, pct * 100)}%` } })));
}

function renderPanel(el) {
  if (!state.jobsOpen) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const cur = state.jobs.find((j) => j.id === state.activeJob) || state.jobs[0];
  el.replaceChildren(...kids([
    h("div", { class: "jobpanel__head" }, icon("clock", 16), h("h3", {}, "后台任务"), h("span", { class: "muted", style: { fontSize: 12 } }, `${state.jobs.length} 个`), h("button", { class: "icon-btn", style: { marginLeft: "auto" }, onclick: () => setState({ jobsOpen: false }) }, icon("x", 18))),
    h("div", { class: "jobpanel__list" }, state.jobs.slice(0, 30).map((j) => h("div", { class: "jobrow" + (j.id === cur?.id ? " on" : ""), onclick: () => setState({ activeJob: j.id }) },
      h("span", {}, j.title), h("span", { class: `st ${j.status}` }, { queued: "排队", running: "进行中", done: "完成", error: "失败", cancelled: "已取消" }[j.status]),
      h("span", { class: "sub" }, `${timeAgo(j.created)} · ${["done", "error", "cancelled"].includes(j.status) ? summary(j) : (j.chunks_total ? `${j.chunks_done}/${j.chunks_total} 段` : `${j.done}/${j.total}`)}${j.failed ? ` · 失败 ${j.failed}` : ""}`)))),
    cur ? h("div", { class: "joblog" }, cur.log.map((l) => h("div", { class: l.includes("❌") ? "bad" : l.includes("⚠️") ? "warn" : l.includes("✅") ? "ok" : "" }, l))) : h("div", { class: "joblog muted" }, "还没有任务"),
    cur && (cur.status === "running" || cur.status === "queued") ? h("div", { class: "modal__foot" }, h("button", { class: "btn btn--danger btn--sm", onclick: async () => { try { await api.post(`/api/jobs/${cur.id}/cancel`); } catch {} } }, icon("stop", 13), "取消任务")) : null]));
  const log = el.querySelector(".joblog");
  if (log) log.scrollTop = log.scrollHeight;
}

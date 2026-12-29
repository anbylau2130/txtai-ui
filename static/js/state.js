/* 极简状态管理：setState 合并顶层键并通知订阅者 */

const listeners = new Set();

export const state = {
  ready: false,
  error: null,
  authEnabled: true,
  authenticated: false,
  user: null,
  stats: null,
  groups: [],
  selectedGroup: "default",
  expanded: new Set(),
  view: "library", // library | search
  search: { query: "", scope: "__all__", results: null, took: 0, total: 0, loading: false, error: null },
  docs: { items: [], total: 0, page: 1, pageSize: 50, q: "", kind: "", sort: "time", desc: true, selected: new Set(), loading: false },
  preview: { open: false, docId: null, doc: null, tab: "code", data: null, loading: false, hlLines: [], target: null },
  jobs: [],
  activeJob: null,
  jobsOpen: false,
  theme: "light",
  sidebarOpen: false,
};

export function setState(patch) {
  Object.assign(state, patch);
  const keys = Object.keys(patch);
  for (const fn of listeners) fn(keys, patch);
}

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** 选取分组及其子孙的 id 集合（服务端 docs 接口已处理，这里只用于界面判断） */
export function groupsTree() {
  const byParent = new Map();
  for (const g of state.groups) {
    if (!byParent.has(g.parent)) byParent.set(g.parent, []);
    byParent.get(g.parent).push(g);
  }
  const sort = (a) => a.sort((x, y) => x.name.localeCompare(y.name, "zh"));
  for (const v of byParent.values()) sort(v);
  return byParent;
}

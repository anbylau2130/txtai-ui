/* API 封装：统一鉴权头、错误处理、401 跳转登录 */

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `请求失败 (${status})`);
    this.status = status;
  }
}

async function req(method, path, body) {
  const init = { method, credentials: "same-origin", headers: { "X-Requested-With": "kb" } };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new ApiError(0, "网络错误：无法连接服务");
  }
  if (res.status === 401) {
    window.dispatchEvent(new CustomEvent("kb:unauthorized"));
    throw new ApiError(401, "需要登录");
  }
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data?.detail || res.statusText);
  return data;
}

export const api = {
  get: (p) => req("GET", p),
  post: (p, b = {}) => req("POST", p, b),
  patch: (p, b) => req("PATCH", p, b),
  del: (p, b) => req("DELETE", p, b),
  /** items: [{ file, path }]，path 是文件在所选文件夹内的相对路径（单文件上传就是文件名） */
  upload(items, groupId) {
    const fd = new FormData();
    for (const it of items) {
      fd.append("files", it.file, it.file.name);
      fd.append("paths", it.path || it.file.name);
    }
    if (groupId) fd.append("group_id", groupId);
    return req("POST", "/api/ingest/upload", fd);
  },
  search(query, limit = 10, groupId = null) {
    return req("POST", "/api/search", { query, limit, group_id: groupId });
  },
  file(docId, params) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v != null && v !== "") q.set(k, v);
    return req("GET", `/api/documents/${encodeURIComponent(docId)}/file?${q}`);
  },
};

export function errMsg(e) {
  if (e instanceof ApiError) return e.message;
  return e?.message || String(e);
}

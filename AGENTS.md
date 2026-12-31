# AGENTS.md

## 结构与入口
- FastAPI + txtai 单页知识库 + MCP；无前端构建步骤。入口：`app/main.py:create_app()`（路由与 CSP）、`app/kb.py`（业务）、`app/store.py`（`data/kb.json` 元数据）、`app/engine.py`（嵌入/FAISS）、`static/index.html` + `static/js/*.js`（原生 ES modules）。
- 索引常驻内存，uvicorn **必须 `--workers 1`**；首次启动下载 `BAAI/bge-small-zh-v1.5`（约 95MB，默认 `HF_ENDPOINT=https://hf-mirror.com`）。

## 开发命令
- 用 `.venv\Scripts\python.exe`：系统 Python 缺 `txtai` 和 `pymdown-extensions`；单测全部通过（单测本身不依赖 txtai/torch，只需要 markdown、pymdown-extensions、pygments）。
- 单测：`.venv\Scripts\python.exe -m unittest discover -s tests -t .`；单文件：`.venv\Scripts\python.exe -m unittest tests.test_store`。
- 本地启动：设置 `DATA_DIR`、`PROJECT_ROOT`、`HF_HOME`、`KB_PASSWORD`（空=免鉴权），再运行 `.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 7860 --workers 1`；容器用 `docker compose up -d --build`。
- E2E（需服务已启动）：先 `python scripts/dev_fixture.py` 生成 `local-projects/demo`，再 `.venv\Scripts\python.exe scripts/e2e_check.py --password <密码>`。e2e 假定库是干净的（按文档名找文件、比对文件数）：在同一份数据上重复跑、或库里有同名文档（如另传过 README.md）会误报失败，重跑前清空数据目录并重启服务。
- 改 `static/js/*` 或 `static/css/*` 后必须递增 `static/index.html` 中统一的 `v=N` 并重启服务：`app/main.py:_csp()` 在启动时按内联 importmap 计算 CSP 哈希，不改版本号会被 CSP 拦截或命中旧缓存。importmap 的键必须是绝对路径（`/static/js/x.js`）：相对键按页面地址解析（`./api.js` → `/api.js`），匹配不到子模块发出的 `./api.js`，等于没加版本号。

## 分组树不变量
- `default` 分组（名「根目录」）是唯一顶层，禁止删除/移动；其他分组 `parent` 指向它或它的子孙，`store.load()` 会把旧的无父分组迁到它下面。
- `group_path()` 与 MCP 分组路径不带「根目录」前缀（如 `订单系统 › 支付模块`）；文档列表和检索用 `store.subtree()` 包含所有子孙分组。

## CI/CD 与代码图谱（已配置）
- CI：`.github/workflows/ci.yml`，push/PR 到 main 时在 ubuntu-latest 上安装 `requirements.txt`，运行 `python -m unittest discover -s tests -t .` 与 `docker build` 校验。
- 代码图谱：CodeGraph 0.9.9 与 graphify 0.8.35 已全局安装；`.codegraph/` 与 `graphify-out/` 已加入 `.gitignore`，本仓库已初始化索引。
- **每次提交代码后自动更新索引**：`.git/hooks/post-commit`（git 钩子，不随仓库提交）调用 `scripts/post-commit.ps1`，执行 `CODEGRAPH_TELEMETRY=0 codegraph sync` 与 `graphify update .`。换机器/新克隆后需重装钩子：复制该 hook 文件到 `.git/hooks/`，或直接 `pwsh -File scripts/post-commit.ps1` 手动同步。
- graphify 0.8.35 提示 skill 版本过旧（0.9.137），如需升级：`python -m pip install -U graphifyy` 后重跑 `graphify install`。
- 大范围改动前用 codegraph 查符号/调用/影响面，并用 `ast-grep` CLI 做结构化核对；先确认索引新鲜度。

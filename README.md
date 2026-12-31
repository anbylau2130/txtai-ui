# txtai 知识库（NAS 版）

本地知识库系统：**txtai 向量检索 + 单页管理界面 + MCP 服务**。纯检索，不依赖大模型。

```
浏览器   http://<NAS_IP>:7860          登录 → 分组 / 扫描目录 / 上传 / 检索 / 预览
脚本     REST API  /api/*              curl -u 账号:密码 …
大模型   MCP 服务  /mcp                Streamable HTTP，Bearer 鉴权
```

## 部署

```bash
# 1. 把代码目录放到 NAS，进入目录后创建配置文件并修改密码
cp .env.example .env
#    编辑 .env：必改 KB_PASSWORD；端口、模型、扫描参数等也都在这里调（见下方「导入规则」与「环境变量」）
# 2. 把要入库的代码/文档放到 ./projects（容器内为 /projects，只读）
# 3. 构建并启动
docker compose up -d --build
# 4. 看日志：首次启动会下载模型（约 95MB），KB_ONNX=1 时再导出量化模型（约 1 分钟）
docker compose logs -f txtai
```

浏览器打开 `http://<NAS_IP>:7860`（端口在 `.env` 的 `KB_PORT` 里改）。

升级代码并重建容器后，在侧栏左下角「接入」对话框的「版本」一栏能看到**界面版本号**（形如 `界面 v17`，数字与仓库 `static/index.html` 里的 `v=N` 一致），用它确认浏览器拿到的是新界面。

### 升级与离线更新

```bash
cd <项目目录>
git pull                        # 拉取最新代码
docker compose up -d --build    # 必须带 --build：代码是打进镜像的，只 restart / up -d 不会更新代码
```

升级后按 Ctrl+F5 刷新页面，到「接入」里核对界面版本号。如果还是旧版，先看 `git log --oneline -1` 是不是最新提交——**NAS 连不上 GitHub 时 `git pull` 会报错，而容器照常运行旧代码**，看起来就像“部署了但没变化”。这种情况用离线更新包：在能访问 GitHub 的电脑上执行 `git archive --format=zip -o txtai-ui.zip main`（或下载仓库 ZIP），拷到 NAS 的项目目录后：

```bash
unzip -o txtai-ui.zip           # 只覆盖代码文件，不会动 .env / data / models / projects
docker compose up -d --build
```

`docker-compose.yml` 只保留结构定义（镜像、端口、卷挂载），所有可调参数都在 `.env`：compose 会自动把它注入容器环境，并用于文件内的 `${VAR}` 替换。`.env` 含密码、已被 `.gitignore` 排除，仓库只提交 `.env.example` 模板；升级代码后 `git pull` 不会碰你的 `.env`，若模板新增了变量，对照 `.env.example` 补充即可。

### 构建加速：依赖离线包（可选）

NAS 访问 PyPI / PyTorch 源慢时，可在有网络的电脑上把依赖提前下载成 wheel 包，构建时完全离线安装：

```bash
# 在有网络的电脑上、用仓库自带的 Python 3.12 运行（Windows/Linux 均可）
.venv/Scripts/python.exe scripts/download_wheels.py
```

生成的 `wheels/`（约 400MB，含 Linux 版 torch）随代码一起拷到 NAS，`docker compose up -d --build` 时检测到 `wheels/.complete` 就不再访问 PyPI / PyTorch 源，直接本地安装；**没有 `wheels/` 时构建自动回退在线安装**，行为与之前完全一致。`requirements.txt` 升级依赖后重跑一次脚本（`wheels/` 已在 `.gitignore` 中，不会提交；注意它会让构建上下文变大，属正常现象）。下载源可用环境变量覆盖：`WHEELS_PYPI_INDEX`、`WHEELS_TORCH_INDEX`。

旧版（Gradio 版）数据与新版格式不兼容：首次启动会把 `data/` 下的 `documents.json`、`groups.json`、`index/`、`uploads/` 整体移入 `data/legacy-<时间>/` 保留，不会删除。重新扫描一次目录即可，之后都是增量。

## 界面功能

- **分组树**：单一「根目录」下的多级分组，检索父分组自动包含子分组；有子分组的行前是 `+ / −`，点它展开/收起，点行选中
- **目录扫描**：逐级浏览选择目录；扫描前显示文件数、大小、预计耗时、会被跳过的文件；增量扫描只处理变化的文件
- **导入规则**：gitignore 语法的排除规则，**按分组设置、沿分组树继承**——代码项目只收 `.cs`、文档库收 `.md` 可以各管各的；也可在扫描目录时就地为新分组设置。命中规则的文件在上传和扫描时都会被跳过，重新扫描时已入库的命中文档会被移除。详见下方[导入规则](#导入规则gitignore-语法按分组继承)一节与 [docs/import-rules.md](docs/import-rules.md)
- **上传 / 笔记**：txt / md / pdf / docx / 各类代码文件；**可以选整个文件夹、或把文件夹直接拖进来**，子目录会递归读取、目录结构保留在文档名里（如 `Services/PayService.cs`）；按目标分组的导入规则和大小上限过滤；大文件入库前提示预计耗时
- **检索**：结果带文件路径、行号范围、所在方法/章节、相关度；代码高亮；一键打开文件并定位到命中行
- **预览**：Markdown 有「阅读」视图（渲染后的页面 + 可点击目录，检索命中时自动滚到所在章节）和「源码」视图（行号 + 语法高亮，命中行高亮）；其他文件只有源码；大文件分页加载。正文里的链接：页内锚点直接滚到对应标题；指向知识库里其他文档的相对链接（如 `./config.md`、`../README.md`）在预览窗口里直接打开，标题栏的「返回」回到上一篇；外部网址仍在新标签页打开
- **后台任务**：右下角实时进度、速度、剩余时间，可取消；入库期间可以继续检索

## 导入规则（gitignore 语法，按分组继承）

**规则是按分组设置的**：每个分组（对应一个扫描目录 / 知识库）可以有自己的规则；没设置的分组**继承父分组**的规则，一直向上到根目录；根目录也没设置就用默认规则。所以“代码项目只收 `.cs`、文档库收 `.md`、根目录兜底排除编译产物”可以同时成立、互不干扰。

**在哪配置**：

- **给某个分组设规则**：侧栏选中该分组 → 库视图 → **「导入规则」**；或在该分组的 `⋯` 菜单里选「导入规则」（菜单会标注“已单独设置 / 继承父分组”）。保存即生效，**不需要重启**
- **扫描新目录时设置**：「扫描目录」对话框里点 **「导入规则」**，规则会保存到新建的分组上（之后重扫也用它）；还能顺便设该分组的**单文件大小上限**。预览会按你设的规则实时刷新
- 对话框只显示该分组**自己的**规则。留空保存（或点「恢复继承」）= 清除自己的规则、回到继承；「复制当前生效的规则」可把继承来的规则填进来再改
- 环境变量 `SCAN_IGNORE` 是部署级覆盖：设置后**所有分组**都用它，界面变只读。多行内容用 `\n` 分隔，例如 `SCAN_IGNORE=*.dll\n*.pdb\nmydir/`

`/build` 这类锚定规则相对**该分组扫描目录的根**，与分组嵌套深度无关。

**语法速查**（与 gitignore 一致）：

| 写法 | 含义 |
|---|---|
| `*.dll` | 排除某扩展名（`*` 段内通配，不跨 `/`） |
| `bin/` | 只排除目录（尾 `/`） |
| `/build` | 锚定到扫描目录的根（不带 `/` 则在任意层级生效） |
| `**/temp`、`a/**/b` | 跨目录匹配 |
| `!keep.log` | 例外：重新包含（写在后面的规则覆盖前面的） |
| `\#hash`、`\!bang`、`\*x` | 反斜杠转义字面量（`\*` 表示文件名里真的有 `*`） |
| `# 注释`、空行 | 忽略 |

**默认规则**（分组链上都没设置时使用）：排除常见编译产物（`*.dll` `*.exe` `*.pdb` `*.class` `*.jar` `*.pyc` `*.o` `*.so` `*.wasm` `*.bin` `*.dat` 等）和依赖/构建目录（`node_modules/` `dist/` `build/` `out/` `target/` `vendor/`）。另外 `.git`、`node_modules`、`bin`、`obj`、`packages`、`dist`、`build`、`target` 等目录和点开头文件在扫描时始终被跳过，与规则无关。

**生效范围**（按分组）——

- 目录扫描 / 重扫：按目标分组的规则。命中的文件不入库，计入扫描预览的「规则跳过」；重新扫描时，**已入库但命中规则的文档会被移除**（任务日志写「已按导入规则移除 N 个文档」）；规则放宽后之前被挡的文件会重新入库
- 上传：按目标分组的规则（含目录规则）和大小上限过滤。命中规则的文件**只跳过它自己**、其余照常入库，任务日志里说明跳过了几个；全部命中则整批拒绝并说明原因。选文件夹上传时按文件在文件夹内的相对路径匹配
- 单文件大小上限同样按分组继承（扫描对话框里设；代码项目建议 2MB，文档库可放大），全局兜底值是 `.env` 的 `SCAN_MAX_MB`

### 常用配置：只导入指定类型

规则是排除语义，想「只导入某几类」要用「全部忽略 + 例外」来表达。

**只导入 `.cs`**：

```gitignore
# 先忽略一切
*
# 恢复所有目录（否则目录被忽略后，里面的 .cs 也救不回来）
!*/
# 恢复 .cs
!*.cs
# 依赖目录要放在 !*/ 之后重新排除，否则会被 !*/ 救回来
node_modules/
vendor/
```

**只导入 `.cs` 和 `.sql`**：

```gitignore
*
!*/
!*.cs
!*.sql
node_modules/
vendor/
```

想再加类型就照着多写一行 `!*.md`、`!*.java`…… 想回到继承，点对话框里的「恢复继承」；想从默认规则起步，点「填入默认规则」。

**典型用法：不同目录不同规则**

```
根目录          （不设规则 → 默认：排除编译产物和依赖目录）
├── 代码项目     （自己的规则：*  !*/  !*.cs        → 只收 .cs，大小上限 2MB）
│   └── 支付模块 （不设 → 继承「代码项目」，也只收 .cs）
└── 文档库       （自己的规则：*  !*/  !*.md        → 只收 .md，大小上限 20MB）
```

给「代码项目」设好规则后，它下面再扫描进来的子分组不用管，自动只收 `.cs`；哪个子项目特殊，就单独给它设一份。

注意事项：

- 三行的**顺序很重要**：`*` 在前，`!*/` 和类型例外在后；要继续排除的目录必须写在 `!*/` 之后
- `node_modules/`、`bin/`、`obj/`、`dist/`、`build/`、`out/`、`target/` 等本来就会被内置跳过目录剪枝，重新列出主要针对 `vendor/` 这类不在内置清单里的目录
- 对话框里显示的只是该分组**自己**的规则；继承来的规则不会被自动写进去（否则之后父分组改了它不会跟着变）
- 只想限制**目录扫描**、不管上传的话，也可以不改规则，直接用环境变量 `SCAN_EXTS=cs,sql`（逗号分隔扩展名，全局生效，需重启容器）
- 改完规则可以先点「扫描目录」看预览：待入库文件数和「规则跳过」数能立刻反映规则是否符合预期

完整实现说明（含语义细节、性能与审查修复记录）见 [docs/import-rules.md](docs/import-rules.md)。

## 入库速度

入库耗时 ≈ 文本 token 量 × CPU 编码速度，所以做了四件事：

1. **默认跳过无价值大文件**（锁文件、压缩 JS/CSS、sourcemap、生成代码、`.env`；目录扫描中超过 `SCAN_MAX_MB` 的文件）
2. **片段级去重**：相同内容的片段全库只编码一次
3. **内容定义切块**：文件改一行只重算变化的那几段，重扫一个项目通常只需几秒
4. **ONNX int8 量化**（`KB_ONNX=1`，推荐 N150 等 x86 NAS 开启）：按通道量化，向量一致性 0.993，速度数倍于 PyTorch

在 NAS 上实测两种后端的速度：

```bash
docker compose exec txtai python scripts/benchmark_encoder.py --chunks 64
```

还不够快时的两个可选项：

- **云端嵌入 API**（`EMBED_BACKEND=openai`，OpenAI 兼容接口，如硅基流动 `BAAI/bge-m3`、智谱 `embedding-3`）：3MB 文本约半分钟，但**文件内容会发送到第三方**。
- **有显卡的电脑先建索引**：索引文件与机器无关，在 PC 上跑一遍后把 `data/` 拷回 NAS。

## MCP 接入（给其他大模型用）

地址：`http://<NAS_IP>:7860/mcp`，传输：Streamable HTTP，请求头：`Authorization: Bearer <KB_PASSWORD>`。

```json
{
  "mcpServers": {
    "txtai-kb": {
      "url": "http://<NAS_IP>:7860/mcp",
      "headers": { "Authorization": "Bearer <KB_PASSWORD>" }
    }
  }
}
```

Claude Code：`claude mcp add --transport http txtai-kb http://<NAS_IP>:7860/mcp --header "Authorization: Bearer <KB_PASSWORD>"`

| 工具 | 作用 |
|---|---|
| `kb_search(query, group?, limit=5)` | 语义检索，返回片段 + 文件路径 + 行号 + 分组 |
| `kb_list_groups()` | 分组树与文档数 |
| `kb_list_documents(group?, keyword?)` | 文档清单 |
| `kb_read_document(document, start_line?, end_line?)` | 带行号读原文，支持分段 |

`group` 可填分组名或路径（如 `订单系统/支付模块`），`document` 可填文件路径或 id。

## REST API

```bash
# 检索（与旧版 /api/search 兼容）
curl -u admin:密码 -X POST http://<NAS_IP>:7860/api/search \
  -H "Content-Type: application/json" -d '{"query":"支付超时怎么处理","limit":5,"group_id":null}'
# 健康检查（无需鉴权）
curl http://<NAS_IP>:7860/api/health
```

主要接口：`/api/groups`、`/api/documents`、`/api/documents/lookup`（把 Markdown 里的相对链接解析成库里的文档）、`/api/documents/{id}/file`、`/api/ingest/scan|upload|note`、`/api/jobs`、`/api/reindex`、`/api/stats`。

## 环境变量

统一在 `.env` 里设置（`cp .env.example .env`，全部变量带注释见该模板）；下表是速查，"默认"指未设置时的行为。`PROJECT_ROOT=/projects`、`HF_HOME=/models` 是跟随卷挂载的容器内部路径，固定写在 `docker-compose.yml` 里。

| 变量 | 默认 | 说明 |
|---|---|---|
| `KB_USERNAME` / `KB_PASSWORD` | admin / 空 | 登录账号；**密码为空则关闭鉴权**（仅建议可信内网） |
| `MODEL_NAME` | BAAI/bge-small-zh-v1.5 | 本地嵌入模型（HF 名称） |
| `KB_ONNX` | 0 | `1` = int8 量化；`fp32` = 不量化；`0` = PyTorch |
| `EMBED_BACKEND` | local | `openai` 启用云端嵌入，需同时设置 `EMBED_API_BASE/KEY/MODEL`，可选 `EMBED_API_BATCH` |
| `EMBED_API_ALLOW_PRIVATE` | 0 | 云端地址指向内网/本机时需显式设为 1 |
| `CHUNK_TMIN` / `CHUNK_TMAX` | 60 / 450 | 每段 token 数的下限 / 上限 |
| `SCAN_MAX_MB` | 代码默认 2 | 目录扫描跳过的文件大小上限。**注意：自带的 `.env` 里设为 10**——10MB 文本约 1.1 万段，在低功耗 NAS 上单个文件要几十分钟，入库慢时优先把它调回 2 |
| `SCAN_IGNORE` | 未设 | 部署级导入规则（gitignore 语法，多行用 `\n` 分隔）。设置后界面里的规则不再生效：规则对话框变为只读并显示这套规则；想在界面里按分组改，删掉它并重建容器 |
| `LARGE_FILE_MB` | 1 | 上传时超过此大小提示预计耗时 |
| `SCAN_EXTS` / `SCAN_SKIP_GLOBS` / `SCAN_SKIP_DIRS` | 内置 | 自定义扩展名 / 跳过规则（逗号分隔） |
| `OMP_NUM_THREADS` | 自动 | 不设则用满全部核心 |
| `HF_ENDPOINT` / `HF_HOME` | hf-mirror / /models | 模型镜像与缓存位置 |
| `HF_HUB_OFFLINE` | 未设 | 模型下载完成后可设为 1，跳过启动时的在线检查 |

切换 `MODEL_NAME`、`KB_ONNX` 或 `EMBED_BACKEND` 后，向量不再兼容，服务会自动提交一次「重建向量索引」任务（界面右下角可见进度）。

## 开发

```bash
python -m unittest discover -s tests -t .          # 单元测试（切块 / 存储 / 导入规则匹配器 / Markdown 渲染与净化）
python scripts/e2e_check.py --password <密码>      # 端到端检查（需服务已启动）
```

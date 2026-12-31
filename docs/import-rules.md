# 导入规则（gitignore 风格排除配置，按分组继承）

> 提交：`9330125`（2026-12-29，初版全局规则）· 审查修复 `867508c`（2026-12-30）· **按分组继承**（2026-12-31） · 影响：扫描 / 上传 / 重扫 / 设置界面 / 分组菜单

## 背景

目录扫描此前只有「白名单」（`SCAN_EXTS`）和固定跳过目录（`SKIP_DIRS`），用户无法查看和调整哪些文件类型不入库。本功能引入 gitignore 风格的声明式规则，默认排除各语言编译产物（.NET 的 dll/exe/pdb、Java 的 class/jar、Python 的 pyc 等）与依赖构建目录（node_modules、dist、build 等）。

初版的规则是**全局**的：一个知识库里既想“代码项目只收 .cs”、又想“文档库收 .md”，只能来回改。现在规则**挂在分组上、沿分组树继承**——每个分组（对应一个扫描目录）可以有自己的规则和单文件大小上限。

## 架构

```
kb.json  groups[gid].ignore_rules / scan_max_mb          SCAN_IGNORE 环境变量
        │（分组自己的；没有则沿 parent 向上找）                       │
        ▼                                                          ▼
   Store.effective_ignore_rules(gid)  /  kb.scan_limit(gid)   Config.ignore_rules_env
        │                                                          │
        └──────────────────┬───────────────────────────────────────┘
                           ▼
              KnowledgeBase.ignore(group_id)   ← 按 (来源, 分组, 规则签名) 缓存编译结果
                           │
        ┌──────────┬───────┴───────┬──────────────┐
        ▼          ▼               ▼              ▼
   _collect()  submit_upload()  _scan() 收尾   scan_preview()
   扫描过滤    上传拒绝         重扫移除       预览（可传临时规则）
   （目标分组）  （目标分组）     （目标分组）
```

**继承规则**：`effective_ignore_rules(gid)` 从 gid 出发沿 `parent` 向上，取**第一个自己配置了规则的分组**；到根目录都没配置则用 `DEFAULT_IGNORE_RULES`。单文件大小上限 `scan_limit(gid)` 同理，兜底是全局 `SCAN_MAX_MB`。兄弟分组互不影响。

**匹配对象**仍是相对**该分组扫描目录根**的 POSIX 路径——所以 `/build` 这类锚定规则在每个目录里都相对它自己的根，与分组嵌套深度无关。

## 模块

### `app/gitignore.py`（新增）

完整 gitignore 语法匹配器，无第三方依赖：

| 语法 | 示例 | 行为 |
|---|---|---|
| 注释 / 空行 | `# 说明` | 忽略 |
| 通配符 | `*.dll`、`*.[oa]` | `*` 段内通配、**不跨** `/`；`?` 单字符；`[abc]` / `[!a]` 字符类（非法的类如 `[z-a]` 在保存时即被拒绝） |
| 目录规则 | `bin/` | 只匹配目录；其下内容一律忽略 |
| 锚定 | `/build` | 含 `/` 即锚定到规则所在层级 |
| 跨目录 | `a/**/b`、`**/temp`、`dist/**` | `**` 吞任意层数目录段 |
| 例外 | `!keep.log` | 重新包含（后面的规则覆盖前面的） |
| 转义 | `\#hash`、`\!bang`、`\*literal` | 反斜杠后的字符按字面量处理（包括被转义的 `*` `?` `[`） |

**关键语义（与 git 一致）：**

- 规则**从后往前**应用，最后一条匹配的规则决定结果。
- 匹配对象是**相对扫描根的 POSIX 路径**。
- **父目录被忽略 → 其下文件一律忽略，`!` 无法翻案**（`build/` + `!build/keep.txt` 时 `build/keep.txt` 仍被忽略）。
- 未闭合的 `[` 按字面量处理；段内连续 `*` 按单 `*` 处理。
- 性能：规则段在解析时预编译，目录是否被忽略按目录路径缓存（扫描时成千上万个文件只共享几十个目录）。2.5 万个路径约 1 秒（修复前 15–35 秒）。

公开接口：

- `parse(rules)` → `IgnoreRules`（规则文本或行列表）；非法规则抛 `ValueError`
- `IgnoreRules.ignored(relpath, is_dir=False)` / `ignored_dir(relpath)` → 是否被忽略
- `IgnoreRules.matched_rule(relpath, is_dir=False)` → **导致该路径被忽略**的规则原文；未被忽略（包括被 `!` 例外重新包含）返回 `None`
- `IgnoreRules.match_name(name)` → 上传场景按文件名求值，语义同上
- `DEFAULT_IGNORE_RULES` → 内置默认规则文本

### `app/store.py`

- 规则存在 **分组记录** 上：`groups[gid]["ignore_rules"]`（字符串列表）、`groups[gid]["scan_max_mb"]`（数字）。没有这两个键 = 未设置 → 继承。
- `ignore_rules(gid)`：该分组**自己**的规则（未配置返回 `[]`，不包含继承来的）。
- `effective_ignore_rules(gid)`：**实际生效**的规则——沿 `parent` 向上取第一个自己配置了规则的分组；到根目录都没配置则返回 `DEFAULT_IGNORE_RULES`。
- `set_ignore_rules(rules, gid)` / `set_scan_settings(gid, ignore_rules, scan_max_mb)`：写入/清除（传空列表或 0 = 删除键、恢复继承），保存即落盘。
- 迁移：旧版把规则放在 `kb.json` 顶层的 `ignore_rules`。`load()` 时若该键存在且**与默认规则不同**（说明是用户改过的），搬到根目录分组上；与默认相同的不搬（让根目录保持“未配置”，自然回落默认）。迁移后顶层键不再保留。
- 未知 gid：`effective_ignore_rules` 回落默认规则；写入接口对未知 gid 返回 404。

### `app/kb.py`

- `KnowledgeBase.ignore(group_id)`：取该分组实际生效的规则并编译。`SCAN_IGNORE` 环境变量非空时**忽略分组、全局覆盖**。编译结果按 `(来源, 分组id, 规则签名)` 缓存，规则或继承链变了自动重编译。
- `scan_limit(group_id)`：该分组生效的单文件大小上限（同样沿树继承），兜底全局 `SCAN_MAX_MB`。
- `_collect(target, group_id)`（扫描）：按目标分组的规则和上限——
  - 目录规则命中 → `os.walk` 剪枝（计入 `skipped`）；
  - 文件相对路径命中 → 跳过（计入 `skipped`）；
  - 跳过数进入扫描预览的「规则跳过」统计。
- `submit_upload(files, group_id, paths)`（上传）：按**目标分组**的规则，且用文件在所选文件夹内的**相对路径**匹配（选文件夹上传时目录规则如 `node_modules/` 同样生效）。命中的文件**只跳过它自己**，其余照常入库，任务日志写「N 个文件被分组导入规则 / 跳过规则过滤」；全部命中则整批拒绝（400）并说明原因。大小上限同样取分组的。目录规则对单文件上传无意义，不参与。被 `!` 例外重新包含的文件不会被跳过。
- `submit_scan(..., ignore_rules=None, scan_max_mb=None)`：提交扫描；这两个参数给出时写入目标分组（新建或重扫均可），非法规则在这里就抛 `ValueError`（接口 → 400），不会等任务跑起来才报错。
- `scan_preview(rel, group_id, ignore_rules, scan_max_mb)`：按分组预览；也可传**临时**规则/上限预览尚未保存的设置——只影响本次 `_collect`，不写任何分组。
- `_scan()`（重扫收尾）：按目标分组的规则，把这次没有入库的历史文档分三类移除（都走 `remove_docs` → `engine.remove` → 删文件路径），任务日志分别报告：
  - 「不存在的文件」：文件已从磁盘消失；
  - 「按导入规则移除」：文件还在，但命中了该分组的导入规则（规则可能是在入库之后才加的）；
  - 「不再符合扫描条件」：扩展名白名单、分组大小上限、`SCAN_SKIP_GLOBS` 等。
  规则放宽后，之前被挡在外面的文件会在这次重扫中**重新入库**。

### `app/config.py`

- 新增 `ignore_rules_env` 字段，读 `SCAN_IGNORE` 环境变量（支持 `\n` 字面量转义，方便 docker-compose 单行书写）。

### `app/api.py`

- `GET /api/settings/ignore?group_id=`（省略 = 根目录）→ `{ group_id, group_path, rules, effective, env_rules, inherited, default, source, exts }`
  - `rules` 是该分组**自己**的规则，`effective` 是实际生效的（继承后的），`inherited` = 自己没配置；`source === "env"` 时真正生效的是 `env_rules`（来自 `SCAN_IGNORE`）
- `PUT /api/settings/ignore?group_id=` body `{ rules: [...] }` → 校验（≤500 行、单行 ≤500 字符、**每条规则都能编译**——非法字符类如 `[z-a]` 返回 400 并指出是哪条）后保存；`rules: []` = 清除、恢复继承
- `POST /api/ingest/scan` 新增可选 `ignore_rules` / `scan_max_mb`，随扫描写入目标分组
- `POST /api/ingest/upload` 新增可选 `paths`（与 `files` 一一对应的表单项）：选文件夹上传时是文件在文件夹内的相对路径，用来保留目录结构并按分组规则匹配；单文件上传可不传
- `GET /api/projects/preview` 新增 `group_id` / `ignore_rules` / `scan_max_mb`，支持按分组或按临时规则预览
- 均带 `guard` 鉴权。

### 前端

- `static/js/dialogs.js` `dialogIgnoreRules({ gid })`：编辑**某个分组自己**的规则
  - 标题下显示“作用分组：A › B”，未单独设置时注明“当前继承父分组 / 默认规则”；
  - textarea 只显示该分组自己的规则（不把继承来的写进去，否则之后父分组改了它不会跟着变）；
  - 「填入默认规则」「复制当前生效的规则」（把继承来的填进来再改）「恢复继承」（清空并保存）；
  - `source === "env"`（容器设置了 `SCAN_IGNORE`）时编辑框只读，**显示的是环境变量里的那套规则**（真正生效的），并提示：删掉 `.env` 里的 `SCAN_IGNORE`、重建容器后才能在界面里改。
- `static/js/dialogs.js` `dialogScan()`：扫描对话框新增「导入规则」按钮和「单文件大小上限」输入
  - 规则编辑是**本地**的：只改预览，不落盘；点「开始扫描并入库」时随请求写入**新建的分组**；
  - 预览按当前父分组（或你填的规则/上限）实时刷新，标注“继承父分组 / 已为本次扫描单独设置 N 条规则”。
- `static/js/library.js`：「导入规则」按钮作用于当前选中的分组；`static/js/sidebar.js`：分组 `⋯` 菜单新增「导入规则」项，并标注“已单独设置 / 继承父分组”。
- `static/index.html`：`v=11 → v=12`（CSP 哈希要求，改 static 必须递增）。

## 配置方式

### 界面（默认）

- **给已有分组设规则**：选中分组 → 库视图「导入规则」，或分组 `⋯` 菜单 →「导入规则」。对该分组之后的扫描 / 上传生效；重新扫描时同步移除命中规则的已入库文档。
- **扫描新目录时设规则**：「扫描目录」→「导入规则」→ 编辑 →「使用这些规则」→ 预览刷新 → 开始扫描。规则保存到新建的分组上。
- 继承：子分组没设置就沿用父分组。所以给上层分组（如「代码项目」）设一次，它下面再扫进来的子目录都自动沿用；哪个子目录特殊就单独设。

### 环境变量（部署级覆盖）

```yaml
# .env
SCAN_IGNORE=*.dll\n*.pdb\nmydir/
```

设置后**所有分组**都用这套规则，界面里的规则失效（显示只读提示），适合镜像/编排层统一管理。

## 默认规则

```gitignore
# .NET 编译产物
*.dll  *.exe  *.pdb  *.nupkg  *.snupkg
# Java / Kotlin
*.class  *.jar  *.war  *.ear
# Python
*.pyc  *.pyo  *.pyd
# C / C++ / 原生
*.o  *.obj  *.a  *.lib  *.so  *.dylib
# 其他二进制
*.wasm  *.bin  *.dat
# 依赖与构建目录
node_modules/  dist/  build/  out/  target/  vendor/
```

注意：`node_modules`、`dist`、`build`、`out`、`target` 等目录名同时存在于 `SKIP_DIRS`（`config.py`），两条路径都会剪枝，语义一致不冲突。

## 测试

- `tests/test_gitignore.py`（18 项）：通配符、字符类、锚定、目录规则、`**`、`!` 例外、规则覆盖顺序、父目录忽略不可翻案、转义（含转义通配符为字面量）、`matched_rule` 提示、上传 `match_name`（含被例外文件不拒绝）、非法字符类解析时拒绝、目录缓存不串扰、性能下限。
- `tests/test_store.py`：`ignore_rules` 默认值与持久化往返、旧数据（无该键）自动迁移；根目录可改名但不能移动。
- 全套：`python -m unittest discover -s tests -t .`。

## 审查修复记录（2026-12-30）

对 `9330125` 做代码审查后修复了 4 个问题，设计不变：

| 问题 | 修复 |
|---|---|
| 被上传文件命中 `!` 例外规则时被误拒（`match_name` 返回了"最后命中的规则"，例外也算） | `matched_rule` / `match_name` 只在路径**确实被忽略**时返回规则原文，否则 `None` |
| 匹配器慢（每次比较重建正则段、每个文件重新判定全部父目录；本机仅 700–1700 路径/秒，N150 上万级文件项目要卡几十秒） | 解析时预编译 + 目录判定缓存，2.5 万路径约 1 秒；单测里有性能下限 |
| 非法字符类（如 `[z-a]`）保存时不报错，到扫描时抛 `re.error` 导致任务失败、上传 500 | 解析时抛 `ValueError`，`PUT /api/settings/ignore` 返回 400 并指出规则 |
| 重扫收尾的「按导入规则移除」分支永远为空（`_collect` 已过滤掉这些文件，它们落在「不存在」里），日志误导 | 按原因分三类统计并分别写日志 |

顺带：转义后的通配符（`\*`）按字面量处理；文档纠正了"`*` 可跨 `/`"的错误描述（实现和 git 语义都是不跨）。

## 已知边界 / 后续可做

- Go 编译产物常无扩展名，无法按扩展名排除；可后续支持按文件名规则（当前 `*.dll` 这类模式已可匹配具体文件名）。
- 上传只有文件名上下文，目录规则不参与求值（有意为之）。
- 规则修改不会主动清理已有文档，只在「重新扫描该目录」时同步移除（有意保守，避免误删）。
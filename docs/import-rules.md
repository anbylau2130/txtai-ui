# 导入规则（gitignore 风格排除配置）

> 提交：`9330125`（2026-12-29）· 影响：扫描 / 上传 / 重扫 / 新增设置界面

## 背景

目录扫描此前只有「白名单」（`SCAN_EXTS`）和固定跳过目录（`SKIP_DIRS`），用户无法查看和调整哪些文件类型不入库。本功能引入 gitignore 风格的声明式规则，默认排除各语言编译产物（.NET 的 dll/exe/pdb、Java 的 class/jar、Python 的 pyc 等）与依赖构建目录（node_modules、dist、build 等）。

## 架构

```
kb.json (ignore_rules)          SCAN_IGNORE 环境变量
        │                                │
        ▼                                ▼
   Store.ignore_rules()          Config.ignore_rules_env
        │                                │
        └──────────┬─────────────────────┘
                   ▼
          KnowledgeBase.ignore()      ← 缓存编译后的 IgnoreRules（签名变化才重编译）
                   │
        ┌──────────┼──────────────┐
        ▼          ▼              ▼
   _collect()  submit_upload()  _scan() 收尾
   扫描过滤    上传拒绝         重扫移除历史文档
```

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

- `kb.json` 新增 `ignore_rules` 键（字符串列表）。
- `load()` 时旧数据（无该键或类型不对）自动填充 `DEFAULT_IGNORE_RULES` 并标脏。
- 新增 `ignore_rules()` / `set_ignore_rules(rules)`（保存即落盘）。

### `app/kb.py`

- `KnowledgeBase.ignore()`：统一入口。`SCAN_IGNORE` 环境变量非空时**完全替代**界面规则（部署级覆盖），否则用 store 里的；按签名缓存编译结果。
- `_collect()`（扫描）：
  - 目录规则命中 → `os.walk` 剪枝（计入 `skipped`）；
  - 文件相对路径命中 → 跳过（计入 `skipped`）；
  - 跳过数进入扫描预览的「规则跳过」统计。
- `submit_upload()`（上传）：文件名命中规则（`match_name`）直接拒绝，错误信息带上导致忽略的规则原文。目录规则对上传无意义，不参与。被 `!` 例外重新包含的文件不会被拒绝。
- `_scan()`（重扫收尾）：这次没有入库的历史文档按原因分三类移除（都走 `remove_docs` → `engine.remove` → 删文件路径），任务日志分别报告：
  - 「不存在的文件」：文件已从磁盘消失；
  - 「按导入规则移除」：文件还在，但命中了导入规则（规则可能是在入库之后才加的）；
  - 「不再符合扫描条件」：扩展名白名单、`SCAN_MAX_MB` 大小上限、`SCAN_SKIP_GLOBS` 等。

### `app/config.py`

- 新增 `ignore_rules_env` 字段，读 `SCAN_IGNORE` 环境变量（支持 `\n` 字面量转义，方便 docker-compose 单行书写）。

### `app/api.py`

- `GET /api/settings/ignore` → `{ rules, default, source: "ui"|"env", exts }`
- `PUT /api/settings/ignore` body `{ rules: [...] }` → 校验（≤500 行、单行 ≤500 字符、**每条规则都能编译**——非法字符类如 `[z-a]` 返回 400 并指出是哪条）后保存并使缓存失效。
- 均带 `guard` 鉴权。

### 前端

- `static/js/dialogs.js` 新增 `dialogIgnoreRules()`：
  - textarea 直接编辑规则文本（gitignore 体验），实时显示生效规则数；
  - 「恢复默认」按钮从 `GET` 接口的 `default` 填充；
  - 底部只读展示当前支持入库的扩展名清单；
  - `source === "env"` 时禁用编辑并提示改环境变量后重启。
- `static/js/library.js`：库视图工具栏新增「导入规则」按钮（filter 图标）。
- `static/js/icons.js`：新增 `filter` 图标。
- `static/index.html`：`v=9 → v=10`（CSP 哈希要求，改 static 必须递增）。

## 配置方式

### 界面（默认）

库视图 → 「导入规则」按钮 → 编辑规则文本 → 保存。对之后的扫描 / 上传生效；重新扫描目录时同步移除命中规则的已入库文档。

### 环境变量（部署级覆盖）

```yaml
# docker-compose.yml
- SCAN_IGNORE=*.dll\n*.pdb\nmydir/
```

设置后界面规则失效（界面显示只读提示），适合镜像/编排层统一管理。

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
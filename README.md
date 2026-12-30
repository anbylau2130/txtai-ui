# txtai 知识库（NAS 版）

本地知识库系统：**txtai 向量检索 + 单页管理界面 + MCP 服务**。纯检索，不依赖大模型。

```
浏览器   http://<NAS_IP>:7860          登录 → 分组 / 扫描目录 / 上传 / 检索 / 预览
脚本     REST API  /api/*              curl -u 账号:密码 …
大模型   MCP 服务  /mcp                Streamable HTTP，Bearer 鉴权
```

## 部署

```bash
# 1. 把代码目录放到 NAS，编辑 docker-compose.yml 里的 KB_PASSWORD
# 2. 把要入库的代码/文档放到 ./projects（容器内为 /projects，只读）
# 3. 构建并启动
docker compose up -d --build
# 4. 看日志：首次启动会下载模型（约 95MB），KB_ONNX=1 时再导出量化模型（约 1 分钟）
docker compose logs -f txtai
```

浏览器打开 `http://<NAS_IP>:7860`。

旧版（Gradio 版）数据与新版格式不兼容：首次启动会把 `data/` 下的 `documents.json`、`groups.json`、`index/`、`uploads/` 整体移入 `data/legacy-<时间>/` 保留，不会删除。重新扫描一次目录即可，之后都是增量。

## 界面功能

- **分组树**：单一「根目录」下的多级分组，检索父分组自动包含子分组；有子分组的行前是 `+ / −`，点它展开/收起，点行选中
- **目录扫描**：逐级浏览选择目录；扫描前显示文件数、大小、预计耗时、会被跳过的文件；增量扫描只处理变化的文件
- **导入规则**：gitignore 语法的排除规则（默认排除编译产物与 `node_modules/`、`dist/`、`bin/` 等），界面里可改；命中规则的上传被拒绝，重新扫描时已入库的命中文档会被移除。详见 [docs/import-rules.md](docs/import-rules.md)
- **上传 / 笔记**：txt / md / pdf / docx / 各类代码文件；大文件入库前提示预计耗时
- **检索**：结果带文件路径、行号范围、所在方法/章节、相关度；代码高亮；一键打开文件并定位到命中行
- **预览**：Markdown 有「阅读」视图（渲染后的页面 + 可点击目录，检索命中时自动滚到所在章节）和「源码」视图（行号 + 语法高亮，命中行高亮）；其他文件只有源码；大文件分页加载
- **后台任务**：右下角实时进度、速度、剩余时间，可取消；入库期间可继续检索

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

主要接口：`/api/groups`、`/api/documents`、`/api/documents/{id}/file`、`/api/ingest/scan|upload|note`、`/api/jobs`、`/api/reindex`、`/api/stats`。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `KB_USERNAME` / `KB_PASSWORD` | admin / 空 | 登录账号；**密码为空则关闭鉴权**（仅建议可信内网） |
| `MODEL_NAME` | BAAI/bge-small-zh-v1.5 | 本地嵌入模型（HF 名称） |
| `KB_ONNX` | 0 | `1` = int8 量化；`fp32` = 不量化；`0` = PyTorch |
| `EMBED_BACKEND` | local | `openai` 启用云端嵌入，需同时设置 `EMBED_API_BASE/KEY/MODEL`，可选 `EMBED_API_BATCH` |
| `EMBED_API_ALLOW_PRIVATE` | 0 | 云端地址指向内网/本机时需显式设为 1 |
| `CHUNK_TMIN` / `CHUNK_TMAX` | 60 / 450 | 每段 token 数的下限 / 上限 |
| `SCAN_MAX_MB` | 代码默认 2 | 目录扫描跳过的文件大小上限。**注意：仓库自带的 compose 里设为 10**——10MB 文本约 1.1 万段，在低功耗 NAS 上单个文件要几十分钟，入库慢时优先把它调回 2 |
| `SCAN_IGNORE` | 未设 | 部署级导入规则（gitignore 语法，多行用 `\n` 分隔）。设置后界面里的规则不再生效 |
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

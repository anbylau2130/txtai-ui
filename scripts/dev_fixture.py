"""生成本地测试用的示例项目 local-projects/demo（开发用，不参与部署）。"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "local-projects" / "demo"

CS = """using System;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;

namespace Demo.Services;

public class {cls}
{{
    private readonly IPaymentGateway _gateway;
    private readonly ILogger<{cls}> _logger;

    public {cls}(IPaymentGateway gateway, ILogger<{cls}> logger)
    {{
        _gateway = gateway;
        _logger = logger;
    }}

{methods}}}

public interface IPaymentGateway
{{
    Task<ChargeResponse> ChargeAsync(string method, decimal amount, CancellationToken token);
}}

public record ChargeResponse(bool Succeeded, string TransactionId);
"""

METHOD = """    [HttpGet("{route}")]
    public async Task<Result> {name}(int id, CancellationToken token)
    {{
        if (id <= 0)
        {{
            throw new ArgumentException("编号必须大于 0", nameof(id));
        }}
        var attempt = 0;
        while (attempt < _options.MaxRetries)
        {{
            attempt++;
            try
            {{
                var response = await _gateway.ChargeAsync("wechat", id, token);
                if (response.Succeeded)
                {{
                    _logger.LogInformation("处理成功 {{Id}}", id);
                    return Result.Ok(response.TransactionId);
                }}
            }}
            catch (PaymentException ex) when (ex.IsRetryable)
            {{
                _logger.LogWarning(ex, "支付重试 {{Attempt}}", attempt);
            }}
        }}
        return Result.Failed("支付失败");
    }}

"""


def main() -> None:
    (ROOT / "Services").mkdir(parents=True, exist_ok=True)
    (ROOT / "docs").mkdir(parents=True, exist_ok=True)
    (ROOT / "node_modules" / "pkg").mkdir(parents=True, exist_ok=True)
    (ROOT / "Properties").mkdir(parents=True, exist_ok=True)
    (ROOT / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", "utf-8")
    (ROOT / "app.min.js").write_text("!function(){{}}();" * 50, "utf-8")
    (ROOT / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "demo"}}}), "utf-8")
    (ROOT / "big.json").write_text(json.dumps([{"id": i, "name": f"项{i}", "value": "x" * 40} for i in range(30000)], ensure_ascii=False), "utf-8")
    (ROOT / "Properties" / "launchSettings.json").write_text(json.dumps({"profiles": {"http": {"commandName": "Project", "launchBrowser": True}}}), "utf-8")

    for cls, names in {
        "PayService": ["PayAsync", "RefundAsync", "QueryPaymentAsync"],
        "OrderService": ["CreateOrderAsync", "CancelOrderAsync", "TimeoutOrdersAsync"],
        "InventoryService": ["DeductStockAsync", "RestoreStockAsync"],
    }.items():
        methods = "".join(METHOD.format(name=n, route=f"api/{n.lower()}/{{id}}") for n in names)
        (ROOT / "Services" / f"{cls}.cs").write_text(CS.format(cls=cls, methods=methods), "utf-8")

    # GBK 编码的源文件
    gbk = "using System;\n\nnamespace Demo.Utils;\n\npublic static class LegacyHelper\n{\n    // 这是一个 GBK 编码的旧文件，包含中文注释\n    public static bool IsEmpty(string s) => string.IsNullOrEmpty(s);\n}\n"
    (ROOT / "LegacyHelper.cs").write_bytes(gbk.encode("gb18030"))

    readme = """# Demo 订单系统

这是一个用于测试知识库的示例项目。

## 目录结构

| 目录 | 说明 |
|---|---|
| Services | 业务服务 |
| docs | 文档 |

## 本地运行

```bash
dotnet run --project Demo
```

## 配置

在 `appsettings.json` 中设置数据库连接：

```json
{ "ConnectionStrings": { "Default": "Server=localhost;Database=demo" } }
```

# 部署说明

## Docker 部署

1. 构建镜像：`docker build -t demo .`
2. 启动：`docker run -p 8080:8080 demo`

### 环境变量

- `ASPNETCORE_ENVIRONMENT`：运行环境
- `ConnectionStrings__Default`：数据库连接

## Nginx 反向代理

```nginx
server {
    listen 80;
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
    }
}
```
"""
    (ROOT / "README.md").write_text(readme, "utf-8")
    (ROOT / ".env").write_text("SECRET=should-be-skipped\n", "utf-8")

    # 一份较长的中文文档（约 120KB）
    parts = ["# 运维手册\n"]
    for i in range(1, 61):
        parts.append(f"\n## 第{i}章 日常运维事项 {i}\n\n本章介绍第 {i} 类运维事项。")
        for k in range(1, 9):
            parts.append(f"\n### {i}.{k} 操作步骤\n\n" + f"这是第 {i} 章第 {k} 节的内容，描述知识库部署、备份、恢复、监控、告警处理等流程。" * 6 + "\n")
            if k % 4 == 0:
                parts.append("```bash\ndocker compose ps\ndocker compose logs --tail 200 txtai\n```\n")
    (ROOT / "docs" / "运维手册.md").write_text("".join(parts), "utf-8")

    # PDF（手工构造的最小 PDF，含一段中文 PDF 需要字体，这里用英文文本）与 DOCX
    pdf_text = "BT /F1 18 Tf 72 720 Td (Deployment Guide) Tj ET\n" + "".join(
        f"BT /F1 11 Tf 72 {700 - i * 16} Td (Section {i}: how to deploy the knowledge base on NAS step by step.) Tj ET\n" for i in range(1, 40)
    )
    stream = f"stream\n{pdf_text}endstream".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\n" + stream,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    (ROOT / "docs" / "部署指南.pdf").write_bytes(bytes(out))

    import docx

    document = docx.Document()
    document.add_heading("接口说明", 0)
    for i in range(1, 30):
        document.add_heading(f"{i}. 接口{['查询订单', '创建支付', '取消订单', '库存扣减'][i % 4]}", level=1)
        document.add_paragraph(f"第 {i} 节：该接口用于处理订单系统中的业务逻辑，请求参数包括订单编号与时间戳，返回处理结果。" * 3)
    table = document.add_table(rows=3, cols=2)
    for r, (a, b) in enumerate([("字段", "类型"), ("id", "int"), ("status", "string")]):
        table.cell(r, 0).text, table.cell(r, 1).text = a, b
    document.save(str(ROOT / "docs" / "接口说明.docx"))
    print("fixture ready:", ROOT)


if __name__ == "__main__":
    main()

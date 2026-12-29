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
    print("fixture ready:", ROOT)


if __name__ == "__main__":
    main()

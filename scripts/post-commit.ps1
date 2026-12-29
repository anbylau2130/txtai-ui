# git post-commit hook: 提交后同步 CodeGraph 与 graphify 索引（不改动工作区）
# 供 CI / 手动调用：pwsh -File scripts/post-commit.ps1
$ErrorActionPreference = 'Continue'
$env:CODEGRAPH_TELEMETRY = '0'

$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (Get-Command codegraph -ErrorAction SilentlyContinue) {
        Write-Host '[post-commit] codegraph sync ...'
        codegraph sync
    } else {
        Write-Warning 'codegraph 未安装，跳过 sync'
    }

    if (Get-Command graphify -ErrorAction SilentlyContinue) {
        Write-Host '[post-commit] graphify update ...'
        graphify update .
    } else {
        Write-Warning 'graphify 未安装，跳过 update'
    }
} finally {
    Pop-Location
}
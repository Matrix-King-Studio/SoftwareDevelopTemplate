#Requires -Version 7.0

param([switch]$Bootstrap)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$repoRoot = Split-Path -Parent $PSScriptRoot
$git = (Get-Command git -CommandType Application -TotalCount 1).Source

$prefix = & $git -C $repoRoot rev-parse --show-prefix 2>$null
if ($LASTEXITCODE -ne 0 -or $prefix -or -not (Test-Path -LiteralPath (Join-Path $repoRoot '.git'))) {
    throw '请在本项目的 Git 工作树中运行安装脚本。'
}

foreach ($name in @('pre-commit', 'commit-msg', 'pre-push', 'checks.py', 'run-python.sh')) {
    $file = Join-Path $repoRoot ".githook/$name"
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "缺少 Hook 文件 .githook/$name。"
    }
}

# 已启用 extensions.worktreeConfig 的仓库将配置写入当前工作树。
& $git -C $repoRoot config --worktree --replace-all core.hooksPath .githook
if ($LASTEXITCODE -ne 0) {
    throw '写入仓库的 core.hooksPath 失败。'
}
Write-Output '已配置 Git hooks（core.hooksPath=.githook）。'

$activePath = & $git -C $repoRoot config --get core.hooksPath
if ($LASTEXITCODE -ne 0 -or $activePath -cne '.githook') {
    Write-Warning '当前 Git 命令有更高优先级的 hooksPath，请确认它会转发到仓库 Hook。'
}

if ($Bootstrap) {
    Write-Output '' '按需安装各模块依赖。' '  Frontend 目录运行 npm ci' '  Backend 目录运行 uv sync'
}

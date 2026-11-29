# 把代理 version.dll 装进 / 移出游戏目录。游戏必须先退出。
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 install
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 uninstall
param(
    [Parameter(Mandatory)][ValidateSet('install', 'uninstall', 'status')][string]$Action,
    [string]$GameDir = $(if ($env:STELLARIS_GAME_DIR) { $env:STELLARIS_GAME_DIR } else { 'D:\SteamLibrary\steamapps\common\Stellaris' })
)
$ErrorActionPreference = 'Stop'
$built = Join-Path $PSScriptRoot 'build\version.dll'
$target = Join-Path $GameDir 'version.dll'

function Test-IsOurs([string]$path) {
    # 用 DLL 里的日志字符串当标记，避免误删别人放的 version.dll（比如其他 mod 加载器）
    $bytes = [IO.File]::ReadAllBytes($path)
    $s = [Text.Encoding]::ASCII.GetString($bytes)
    return $s.Contains('==== mcp_bridge M')
}

if (Get-Process stellaris -ErrorAction SilentlyContinue) {
    if ($Action -ne 'status') { throw '游戏还在运行（stellaris.exe），请先退出游戏再操作。' }
}

switch ($Action) {
    'status' {
        if (Test-Path $target) { "已安装：$target（ours=$(Test-IsOurs $target)）" } else { "未安装：$target 不存在" }
        $log = Join-Path $GameDir 'mcp_bridge.log'
        if (Test-Path $log) { "--- $log 末尾 ---"; Get-Content $log -Tail 8 }
    }
    'install' {
        if (-not (Test-Path $built)) { throw "没找到构建产物 $built，先运行 native\build.cmd" }
        if ((Test-Path $target) -and -not (Test-IsOurs $target)) {
            throw "$target 已存在且不是本项目的 DLL（可能是别的 mod 加载器），不覆盖。"
        }
        Copy-Item $built $target -Force
        "已安装：$target"
    }
    'uninstall' {
        if (-not (Test-Path $target)) { "未安装，无需卸载"; break }
        if (-not (Test-IsOurs $target)) { throw "$target 不是本项目的 DLL，不删除。" }
        Remove-Item $target
        "已卸载：$target（mcp_bridge.log 保留）"
    }
}

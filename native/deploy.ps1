# 把桥接 DLL 装进 / 移出游戏目录（M4：加载器 version.dll + 核心 bridge_core.dll）。
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 install    # 装加载器 + 核心（游戏必须先退出）
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 core       # 只换核心文件（游戏运行中也可以）；
#                                                                           之后用 tools\reload_core.py 触发热更换
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 uninstall  # 卸载（游戏必须先退出）
#   powershell -ExecutionPolicy Bypass -File native\deploy.ps1 status
param(
    [Parameter(Mandatory)][ValidateSet('install', 'core', 'uninstall', 'status')][string]$Action,
    [string]$GameDir = $(if ($env:STELLARIS_GAME_DIR) { $env:STELLARIS_GAME_DIR } else { 'D:\SteamLibrary\steamapps\common\Stellaris' })
)
$ErrorActionPreference = 'Stop'
$builtLoader = Join-Path $PSScriptRoot 'build\version.dll'
$builtCore = Join-Path $PSScriptRoot 'build\bridge_core.dll'
$loader = Join-Path $GameDir 'version.dll'
$core = Join-Path $GameDir 'bridge_core.dll'

function Test-IsOurs([string]$path) {
    # 用 DLL 里的日志字符串当标记，避免误删别人放的 version.dll（比如其他 mod 加载器）
    $s = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($path))
    return $s.Contains('==== mcp_bridge M') -or $s.Contains('==== bridge_core attached')
}

$running = [bool](Get-Process stellaris -ErrorAction SilentlyContinue)
if ($running -and $Action -in @('install', 'uninstall')) {
    throw '游戏还在运行（stellaris.exe），请先退出游戏再操作。（只换核心用 core，可以不退出）'
}

switch ($Action) {
    'status' {
        foreach ($f in @($loader, $core)) {
            if (Test-Path $f) { "已安装：$f（ours=$(Test-IsOurs $f)）" } else { "未安装：$f" }
        }
        Get-ChildItem (Join-Path $GameDir 'bridge_core.live*.dll') -ErrorAction SilentlyContinue | ForEach-Object { "运行中副本：$($_.Name)" }
        $log = Join-Path $GameDir 'mcp_bridge.log'
        if (Test-Path $log) { "--- $log 末尾 ---"; Get-Content $log -Tail 8 }
    }
    'install' {
        foreach ($f in @($builtLoader, $builtCore)) { if (-not (Test-Path $f)) { throw "没找到构建产物 $f，先运行 native\build.cmd" } }
        if ((Test-Path $loader) -and -not (Test-IsOurs $loader)) {
            throw "$loader 已存在且不是本项目的 DLL（可能是别的 mod 加载器），不覆盖。"
        }
        Copy-Item $builtLoader $loader -Force
        Copy-Item $builtCore $core -Force
        "已安装：$loader + $core"
    }
    'core' {
        if (-not (Test-Path $builtCore)) { throw "没找到构建产物 $builtCore，先运行 native\build.cmd" }
        if (-not (Test-Path $loader) -or -not (Test-IsOurs $loader)) { throw "游戏目录里没有本项目的加载器，先 install（需要退出游戏）" }
        # 运行中加载的是 bridge_core.live<tick>.dll 副本，原文件没被锁，可以直接覆盖
        Copy-Item $builtCore $core -Force
        "已更新核心文件：$core$(if ($running) { '（游戏运行中：用 tools\reload_core.py 触发热更换）' })"
    }
    'uninstall' {
        foreach ($f in @($loader, $core)) {
            if (-not (Test-Path $f)) { continue }
            if (-not (Test-IsOurs $f)) { throw "$f 不是本项目的 DLL，不删除。" }
            Remove-Item $f
            "已删除：$f"
        }
        Get-ChildItem (Join-Path $GameDir 'bridge_core.live*.dll') -ErrorAction SilentlyContinue | Remove-Item
        "已卸载（mcp_bridge.log 保留）"
    }
}

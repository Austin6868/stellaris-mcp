; AutoHotkey v2 版 manual 模式触发器（备用；推荐用不需要安装的 tools\trigger_hotkey.py）。
; 只在 Stellaris 窗口激活时生效：F9 → ` → 敲 "run mcp_cmd.txt" → Enter → `
; 未验证：群星（SDL 窗口）是否接收 AHK 发出的键。按扫描码发送（sc029 = `），SDL 游戏一般认扫描码。
; 不用 ↑ 调历史命令：实测历史里可能是一条输错的命令。
#Requires AutoHotkey v2.0
#SingleInstance Force

SetKeyDelay 20, 20

#HotIf WinActive("ahk_exe stellaris.exe")
F9:: {
    KeyWait "F9"
    SendEvent "{sc029}"            ; 打开控制台
    Sleep 150
    SendEvent "{Text}run mcp_cmd.txt"
    SendEvent "{Enter}"
    Sleep 150
    SendEvent "{sc029}"            ; 关闭控制台
}
#HotIf

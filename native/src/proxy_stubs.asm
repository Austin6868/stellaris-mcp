; 代理跳板：每个导出函数只做一件事——跳到真实 version.dll 里的同名函数。
; 不碰任何寄存器和栈，所以与函数签名无关（包括未公开的 GetFileVersionInfoByHandle）。
; g_real 表由 dllmain.cpp 在 DLL_PROCESS_ATTACH 时填好，顺序必须和 dllmain.cpp 里的 kProxyNames 一致。

EXTERN g_real:QWORD

.code

STUB MACRO name, index
PUBLIC proxy_&name
proxy_&name PROC
    jmp qword ptr [g_real + index * 8]
proxy_&name ENDP
ENDM

STUB GetFileVersionInfoA,          0
STUB GetFileVersionInfoByHandle,   1
STUB GetFileVersionInfoExA,        2
STUB GetFileVersionInfoExW,        3
STUB GetFileVersionInfoSizeA,      4
STUB GetFileVersionInfoSizeExA,    5
STUB GetFileVersionInfoSizeExW,    6
STUB GetFileVersionInfoSizeW,      7
STUB GetFileVersionInfoW,          8
STUB VerFindFileA,                 9
STUB VerFindFileW,                 10
STUB VerInstallFileA,              11
STUB VerInstallFileW,              12
STUB VerQueryValueA,               13
STUB VerQueryValueW,               14

END

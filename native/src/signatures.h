#pragma once
// AOB（Array of Bytes）特征码集中放这里。禁止写死偏移。
// 目标游戏版本：Stellaris v4.6.0（Corona Borealis，buildid 26639410）。版本一变，所有特征码都要重新验证：
//   .venv\Scripts\python tools\re\make_sig.py <stellaris.exe> <起始RVA> <结束RVA>
#include <cstdint>

namespace bridge::sig {

// ---------------------------------------------------------------------------------------------
// 锚点：ConsoleExecuteString —— 游戏里"把一个 C 字符串当控制台命令执行"的代码段
// （v4.6.0 中位于 RVA 0x1cd5a4a，所在函数 0x1cd59d0；静态分析得出，2026-11-29）。
// 这段代码依次调用：赋值字符串 → 按空格切分 → 释放字符串 → 取控制台管理器 → 执行 → 析构参数列表。
// 下面所有函数地址都从锚点里的 call / lea 的 rel32 解出来（字段偏移相对锚点起点，由 make_sig.py 输出）。
// 在 v4.6.0 的 .text 中唯一匹配。
// ---------------------------------------------------------------------------------------------
inline constexpr const char* kConsoleExecAnchor =
    "48 8D 4D EF E8 ?? ?? ?? ?? 90 48 8D 35 ?? ?? ?? ?? 48 89 75 D7 48 89 7D DF 48 89 7D E7 C7 45 67 03 00 00 00 "
    "41 B0 20 48 8D 55 D7 48 8D 4D EF E8 ?? ?? ?? ?? 90 48 83 7D 17 10 72 ?? 83 7D EF 01 74 ?? 48 8B 4D FF E8 ?? "
    "?? ?? ?? 66 0F 6F 05 ?? ?? ?? ?? F3 0F 7F 45 0F C6 45 FF 00 E8 ?? ?? ?? ?? 4C 8D 45 D7 48 8D 55 1F 48 8B C8 "
    "E8 ?? ?? ?? ?? 48 83 7D 4F 10 72 ?? 83 7D 27 01 74 ?? 48 8B 4D 37 E8 ?? ?? ?? ?? 84 DB 75 ?? 48 8B 1D ?? ?? "
    "?? ?? 48 8B 8B 10 01 00 00 48 83 C1 38 48 8B 01 FF 50 78 C6 43 60 00 48 89 75 D7 48 8D 4D D7 E8 ?? ?? ?? ?? "
    "48 8B 4D DF 48 85 C9 74 ?? E8 ?? ?? ?? ??";

// rel32 字段相对锚点起点的偏移
inline constexpr int kFieldStrAssign = 0x05;   // call  sub_173dd0  PdxString::assign(this, const char*, size_t)
inline constexpr int kFieldTokVtbl = 0x0d;     // lea   rdata 0x24d3270  参数列表（token list）的虚表
inline constexpr int kFieldTokenize = 0x30;    // call  sub_172dc0  Tokenize(const PdxString*, TokenList*, char sep)
inline constexpr int kFieldStrFree = 0x47;     // call  sub_1d1c5d0 释放字符串堆内存（游戏自己的分配器）
inline constexpr int kFieldGetManager = 0x5d;  // call  sub_1837c0  取控制台管理器单例（为空时创建）
inline constexpr int kFieldExecute = 0x6d;     // call  sub_1cf6920 执行一条已切分的命令 —— 即 ConsoleExecuteLine 核心
inline constexpr int kFieldStrFree2 = 0x83;    // call  sub_1d1c5d0（同 kFieldStrFree，用于交叉校验）
inline constexpr int kFieldTokDtor = 0xb0;     // call  sub_173220  参数列表析构
inline constexpr int kFieldTokFree = 0xbe;     // call  sub_21da1ac 释放参数列表的数据数组

// 钩子目标（Execute）开头 15 字节：三条 mov [rsp+x], reg，无 rip 相对寻址，可原样搬进跳板。
// 挂钩前逐字节比对，不一致就不挂。
inline constexpr uint8_t kExecutePrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74,
                                                 0x24, 0x10, 0x48, 0x89, 0x7C, 0x24, 0x18};

// ---------------------------------------------------------------------------------------------
// PostCommand（v4.6.0 RVA 0x68d690）：所有玩家命令对象的统一投递入口，600 处调用 / 515 个函数（2026-11-29 静态分析）。
// void PostCommand(Command* cmd, bool force)：
//   取当前玩家国家；force=false 时先调 cmd->vtbl[0xb0]（命令自检）和国家权限检查；通过后经会话对象 +0x140 → vtbl[0x70]
//   → sub_1c0bd90(session, cmd) 入队（联机同步）；未被接收则 cmd->vtbl[0](cmd, 1) 销毁。命令对象所有权交给队列。
// 命令对象公共头（0x20 字节，见控制台 peace 命令的构造代码 0xfe0c41）：+0 vtbl，+8 int -1，+0xc int，+0x10 0xffff0000，
//   +0x14 u16 0，+0x16 u8 0，+0x18 int；各命令自己的字段从 +0x20 开始。
inline constexpr const char* kPostCommand =
    "48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 30 0F B6 EA 48 8B F9 48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 "
    "0F B6 35 ?? ?? ?? ?? 40 88 74 24 28 C6 05 ?? ?? ?? ?? 01 C6 44 24 29 01 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 4C 8B "
    "05 ?? ?? ?? ?? 4D 85 C0 74 ?? 8B 50 5C 8B C2 25 FF FF FF 00 41 3B 40 20 73 ?? 8B C8 48 03 C9 49 8B 40 18 48 8B 5C "
    "C8 08 48 85 DB 74 ?? 39 53 20 74 ?? 48 8B 1D ?? ?? ?? ?? 40 88 35 ?? ?? ?? ?? 40 84 ED 75 ?? 48 8B 07 48 8B CF FF "
    "90 B0 00 00 00";
// 开头 15 字节：mov [rsp+8],rbx / mov [rsp+10h],rbp / mov [rsp+18h],rsi
inline constexpr uint8_t kPostCommandPrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C,
                                                     0x24, 0x10, 0x48, 0x89, 0x74, 0x24, 0x18};

// ---------------------------------------------------------------------------------------------
// EnqueueCommand（v4.6.0 RVA 0x1c0bd90）：命令真正入队的地方。bool Enqueue(Session* s, Command* cmd)
//   会写 cmd+8 = s+0x94（发送方玩家编号）、cmd+0x12 = min(s+0x6c, 0x7fff)，再调 s+0x60 → vtbl[0x28](cmd)。
//   PostCommand 只是它 13 个调用方之一；【已验证】科学船"自动化"按钮不经过 PostCommand，所以录制钩在这里。
inline constexpr const char* kEnqueueCommand =
    "48 89 5C 24 08 57 48 83 EC 20 48 83 79 60 00 48 8B DA 48 8B F9 74 ?? 48 85 D2 74 ?? 80 B9 08 0A 00 00 00 75 ?? "
    "80 B9 10 0A 00 00 00 75 ?? 48 8B 02 48 8B CA FF 50 78 84 C0 75 ?? 48 8B 03 48 8B CB FF 50 58 84 C0 74 ?? 8B 87 "
    "94 00 00 00 B9 FF 7F 00 00 89 43 08 48 8B D3 8B 47 6C 3B C1 66 0F 4C C8 66 89 4B 12 48 8B 4F 60 48 8B 01 FF 50 28";
// mov [rsp+8],rbx / push rdi / sub rsp,20h / cmp qword [rcx+60h],0
inline constexpr uint8_t kEnqueuePrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83,
                                                 0xEC, 0x20, 0x48, 0x83, 0x79, 0x60, 0x00};

// ---------------------------------------------------------------------------------------------
// 玩家命令构造代码（录制 + 静态分析，2026-11-29，v4.6.0）。字段偏移相对各自特征码起点，均由 make_sig.py 输出。

// 选研究：UI 研究按钮处理函数 0x10f5510 内的一段（锚点 0x10f554e）。命令 0x30 字节：+0x20 国家 ID，+0x28 科技对象指针。
inline constexpr const char* kResearchBuilder =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 BB FF FF FF FF 74 ?? 8B 58 20 C7 44 24 28 FF FF FF FF 33 ED 89 6C 24 "
    "2C C7 44 24 30 00 00 FF FF 66 89 6C 24 34 40 88 6C 24 36 89 6C 24 38 4C 8D 3D ?? ?? ?? ?? 4C 89 7C 24 20 89 5C 24 "
    "40 48 89 7C 24 48 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 8B C3 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 "
    "18 48 8B 4C C8 08 48 85 C9 74 ?? 39 59 20 74 ?? 48 8B 0D ?? ?? ?? ?? 48 81 C1 A0 1A 00 00 45 33 C0 48 8B D7 E8 ?? "
    "?? ?? ?? 84 C0 74 ?? B9 30 00 00 00 E8 ?? ?? ?? ?? 48 89 44 24 70 C7 40 08 FF FF FF FF 89 68 0C C7 40 10 00 00 FF "
    "FF 66 C7 40 14 00 00 C6 40 16 00 89 68 18 4C 89 38 89 58 20 48 89 78 28 33 D2 48 8B C8 E8 ?? ?? ?? ??";
inline constexpr int kRbPlayerMgr = 0x03;       // mov rcx,[rip+]  全局：玩家管理器（0x3340908）
inline constexpr int kRbGetPlayer = 0x08;       // call sub_302220 取当前玩家（+0x20 = 国家 ID）
inline constexpr int kRbVtbl = 0x40;            // lea r15, 研究命令虚表（0x2573238）
inline constexpr int kRbCountryTbl = 0x55;      // mov rdx,[rip+]  全局：国家表（0x3340f38）
inline constexpr int kRbDefaultCountry = 0x85;  // mov rcx,[rip+]  全局：查不到时的默认国家（0x333ee98）
inline constexpr int kRbCanResearch = 0x97;     // call sub_8f9b10(country+0x1aa0, tech, 0) 能否研究
inline constexpr int kRbAlloc = 0xa5;           // call sub_21da170 游戏的 operator new
inline constexpr int kRbPost = 0xdc;            // call PostCommand（0x68d690）

// 科技数据库：控制台 research_technology 的内联查找（锚点 0xfd84d3）
inline constexpr const char* kTechDb =
    "4C 8B 05 ?? ?? ?? ?? 41 8B 48 7C 49 8B 50 70 41 0F B6 80 80 00 00 00 FF C1 03 C8 48 63 D9 48 C1 E3 06 48 03 DA "
    "80 7B 04 FF 74 ?? 48 8B 4B 38 80 79 71 00 74 ??";
inline constexpr int kTdGlobal = 0x03;  // mov r8,[rip+]  全局：科技数据库（0x333e580）

// 建前哨：建造船"建恒星基地"后选目标的处理函数 0x1160580（锚点 0x1160594）。
// 命令 0x40 字节：+0x20 舰队 ID，+0x28 建造类型常量，+0x30 3，+0x34 -1，+0x38 目标星系 ID，+0x3c UI 字节，+0x3d/+0x3e 修饰键
inline constexpr const char* kOutpostBuilder =
    "48 8B FA 48 8B F1 B9 40 00 00 00 E8 ?? ?? ?? ?? 48 8B D8 48 89 44 24 40 4C 8B 05 ?? ?? ?? ?? 49 8B 88 00 01 00 00 "
    "4C 8B 01 41 FF 50 38 0F B6 E8 48 8B 0D ?? ?? ?? ?? 48 8B 89 00 01 00 00 48 8B 11 FF 52 28 0F B6 D0 44 0F B6 46 70 "
    "48 85 FF B9 FF FF FF FF 74 ?? 8B 4F 08 48 8B 46 10 8B 00 C7 43 08 FF FF FF FF 45 33 D2 44 89 53 0C C7 43 10 00 00 "
    "FF FF 66 44 89 53 14 44 88 53 16 44 89 53 18 4C 8D 0D ?? ?? ?? ?? 4C 89 0B 89 43 20 48 8D 05 ?? ?? ?? ?? 48 89 43 "
    "28 C7 43 30 03 00 00 00 C7 43 34 FF FF FF FF 89 4B 38 44 88 43 3C 88 53 3D 40 88 6B 3E 48 8B 03 4C 8B 40 40 48 8D "
    "05 ?? ?? ?? ?? 33 D2 48 8B CB 4C 3B C0 75 ?? E8 ?? ?? ?? ?? EB ?? 41 FF D0 48 8B CB 84 C0 75 ?? 48 8B 03 BA 01 00 "
    "00 00 FF 10 EB ?? 33 D2 E8 ?? ?? ?? ??";
inline constexpr int kObVtbl = 0x84;  // lea r9, 前哨命令虚表（0x259add0）
inline constexpr int kObKind = 0x91;  // lea rax, 建造类型常量对象（0x2513780）

// 舰队自动化：科学船"Automate"按钮的辅助函数 0x139c440（锚点 0x139c4a1）。命令在栈上组装后 validate → clone → PostCommand。
// 字段：+0x20 指令模式（sub_1152bb0：0/1/2，录制为 2），+0x24 player country id (2026-12-24: the old note "automation type id"
// was wrong - validate compares it with fleet+0x448, the owner), +0x28 舰队 ID，+0x30 设置对象指针 / fleet order object.
// This is the generic fleet-order command: the Repair button posts the same class with a repair order (kRepairBuilder).
inline constexpr const char* kAutomationBuilder =
    "C7 44 24 28 FF FF FF FF 45 33 C0 44 89 44 24 2C C7 44 24 30 00 00 FF FF 66 44 89 44 24 34 44 88 44 24 36 44 89 44 "
    "24 38 48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 89 54 24 40 48 85 FF 75 ?? C7 44 24 44 FF FF FF FF EB ?? 8B 47 20 89 44 "
    "24 44 48 85 C9 75 ?? C7 44 24 48 FF FF FF FF EB ?? 8B 41 30 89 44 24 48 48 8B 05 ?? ?? ?? ?? 48 85 F6 48 0F 45 C6 "
    "48 89 44 24 50 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ?? 84 C0 74 ?? 48 8D 4C 24 20 E8 ?? ?? ?? ?? 48 8B C8 33 D2 E8 ?? "
    "?? ?? ??";
inline constexpr int kAbVtbl = 0x2b;             // lea rax, 自动化命令虚表（0x259a230）
inline constexpr int kAbDefaultSettings = 0x67;  // mov rax,[rip+]  全局：默认自动化设置（0x333ef58）
inline constexpr int kAbValidate = 0x7f;         // call sub_b58bc0(&cmd, 0)
inline constexpr int kAbClone = 0x8d;            // call sub_b65bd0(&cmd) → 堆上副本

// Fleet "Repair" button (FLEET_VIEW_REPAIR) click handler 0x16d60d0, anchor 0x16d6172 (4.6.2, static, 2026-12-24).
// The game news a 0x30-byte repair order: +0 vtbl, +8 = [global default sub-object], +0x10 u16 0x100, +0x12 i32 -1,
// +0x18 i32 0x3052, +0x1c i32 -1, +0x20 u8 0, +0x28 u8 modifier-key state (0 = none), +0x29 u8 0. It then builds the
// generic fleet-order command on the stack - the SAME class as kAutomationBuilder (vtbl / validate / clone): +0x20 mode
// (2 = no modifier keys), +0x24 player country id, +0x28 fleet id, +0x30 order ptr; validate(&cmd, reason PdxString*)
// -> clone -> PostCommand. Afterwards the UI destroys its own order: if order->vf[0x38]() then order->vf[0](order, 1).
inline constexpr const char* kRepairBuilder =
    "B9 30 00 00 00 E8 ?? ?? ?? ?? 48 8B F0 48 89 44 24 78 48 8B 0D ?? ?? ?? ?? 48 8B 89 00 01 00 00 48 8B 11 FF 52 38 "
    "48 8B 0D ?? ?? ?? ?? 48 89 4E 08 66 C7 46 10 00 01 C7 46 12 FF FF FF FF C7 46 18 52 30 00 00 C7 46 1C FF FF FF FF "
    "C6 46 20 00 88 46 28 C6 46 29 00 48 8D 05 ?? ?? ?? ?? 48 89 06 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? C7 44 24 28 FF "
    "FF FF FF 89 6C 24 2C C7 44 24 30 00 00 FF FF 66 C7 44 24 34 00 00 C6 44 24 36 00 89 6C 24 38 48 8D 0D ?? ?? ?? ?? "
    "48 89 4C 24 20 89 7C 24 40 48 85 C0 75 ?? C7 44 24 44 FF FF FF FF EB ?? 8B 40 20 89 44 24 44 48 85 DB 75 ?? C7 44 "
    "24 48 FF FF FF FF EB ?? 8B 43 30 89 44 24 48 48 89 74 24 50 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ?? 84 C0 74 ?? 48 8D "
    "4C 24 20 E8 ?? ?? ?? ?? 48 8B C8 33 D2 E8 ?? ?? ?? ??";
inline constexpr int kRpAlloc = 0x06;       // call operator new(0x30)  (must equal the research builder's alloc)
inline constexpr int kRpDefaultSub = 0x29;  // mov rcx,[rip+] global default sub-object -> order+8 (0x3358200)
inline constexpr int kRpOrderVtbl = 0x5a;   // lea rax, repair order vtbl (0x25c6520)
inline constexpr int kRpCmdVtbl = 0x94;     // lea rcx, fleet-order command vtbl (must equal kAutomationBuilder's)
inline constexpr int kRpValidate = 0xda;    // call validate(&cmd, reason)
inline constexpr int kRpClone = 0xe8;       // call clone(&cmd)
inline constexpr int kRpPost = 0xf2;        // call PostCommand(clone, 0)

// 同一辅助函数开头（锚点 0x139c44b）：call sub_139c140(rcx 未用, edx = 舰队 ID, r8 = 自动化面板模型) → 新建的设置对象（0x78 字节）。
// 面板模型布局（2026-11-29 录制 + 静态分析）：+0x00 CVector B（data +0x08，count +0x14），+0x18 CVector A（data +0x20，count +0x2c），
// +0x30 u16（录制为 3），+0x32 u8（仅 fleet+0x1280==0xe 分支用），+0x38 CVector C = 勾选项字符串（data +0x40，count +0x4c，
// 元素 0x30 字节 PdxString，如 "AUTOMATION_EXPLORE" / "AUTOMATION_SURVEY"）。B、A 录制时为空。
inline constexpr const char* kAutomationHelper =
    "48 83 EC 60 41 8B D8 48 8B FA 4D 8B C1 8B D3 E8 ?? ?? ?? ?? 48 8B F0 E8 ?? ?? ?? ?? 8B D0 4C 8B 05 ?? ?? ?? ?? 4D 85 "
    "C0 74 ?? 8B C3 25 FF FF FF 00 41 3B 40 20 73 ?? 8B C8 48 03 C9 49 8B 40 18 48 8B 4C C8 08 48 85 C9 74 ?? 39 59 30 74 "
    "?? 48 8B 0D ?? ?? ?? ??";
inline constexpr int kAhMakeSettings = 0x10;  // call sub_139c140

// ---------------------------------------------------------------------------------------------
// 事件弹窗：按玩家事件开弹窗的工厂函数 sub_a3fcd0（v4.6.0），按 event_window_type 构造 CEventWindow / CDiplomaticEventWindow 等。
// 怎么找到的：CEventWindow 构造函数里 std::function<lambda_2> 的虚表（RTTI 名 "<lambda_2>@?1???0CEventWindow@@QEAA@AEAVCInGameIdler@@
// PEBVCEventHandle@@..."）→ 构造函数 sub_11ad480 → 它的调用方（还引用字符串 "EventWindow"）。
// 调用方：sub_3c3cd0（同一函数里还会投递录制器见过的 0x2589d00 命令）、sub_3beda0。4 个参数，无栈参数（只用到 r9 的 home 槽）。
inline constexpr const char* kEventWindowFactory =
    "48 89 5C 24 08 4C 89 4C 24 20 44 88 44 24 18 55 56 57 41 54 41 55 41 56 41 57 48 8D 6C 24 D9 48 81 EC 00 01 00 00 "
    "4C 8B F1 C7 44 24 50 00 00 00 00 4C 8B 62 08 49 8B 3C 24 4C 8D 6A 10 44 0F B6 BA 8C 01 00 00 44 88 7D 6F 8B B2 80 "
    "01 00 00 89 75 DF 80 BF AD 06 00 00 00 0F 85 ?? ?? ?? ?? 80 BF B3 06 00 00 00 0F 85 ?? ?? ?? ??";
// mov [rsp+8],rbx / mov [rsp+20h],r9 / mov [rsp+18h],r8b —— 三条完整指令，无 rip 相对寻址
inline constexpr uint8_t kEventWindowFactoryPrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x4C, 0x89, 0x4C,
                                                            0x24, 0x20, 0x44, 0x88, 0x44, 0x24, 0x18};

// 事件弹窗的选项按钮：sub_11aedf0(ctx, int 选项序号, option*)，只被 sub_11b23e0 的循环调用——循环对事件定义的【全部】选项
// （定义 +0x620：+8 数据、+0x14 条数、每格 16 字节、+0 为选项指针）逐个做条件判断 sub_b27a30，通过才调它建按钮，
// 序号是全部选项里的绝对序号。钩它 = 直接观察界面上实际显示了哪些选项。
inline constexpr const char* kEventOptionButton =
    "48 89 5C 24 08 48 89 74 24 10 48 89 7C 24 18 55 41 54 41 55 41 56 41 57 48 8D 6C 24 F0 48 81 EC 10 01 00 00 4D 8B "
    "E0 44 8B FA 48 8B F1 48 8B 41 08 8B 10 48 8D 4D 80 E8 ?? ?? ?? ?? 4C 8B C0 45 33 ED 44 89 6C 24 20 4C 89 6C 24 28 "
    "48 C7 44 24 48 0F 00 00 00 48 C7 44 24 40 0D 00 00 00 F2 0F 10 05 ?? ?? ?? ?? F2 0F 11 44 24 30";
inline constexpr uint8_t kEventOptionButtonPrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74,
                                                           0x24, 0x10, 0x48, 0x89, 0x7C, 0x24, 0x18};

// 选择事件选项：sub_9f3820(玩家事件记录*, int 选项序号)——界面点选项按钮（sub_11b0e10）调的就是它。
// 自己构造命令（虚表 0x258bc70；+0x20 事件定义 +8、+0x24 选项序号、+0x28 玩家事件编号、+0x2c 玩家编号、+0x30 作用域副本），
// 调 sub_aa6f40 校验 → sub_9fb1b0 复制到堆 → PostCommand。序号 < 0 走另一种命令（0x258bbb8，未研究，不用）。
// 界面找记录的方法（sub_11b0e10）：玩家管理器（全局 0x3340908）+0x180 = 记录指针数组，+0x18c = 条数，逐条比对记录 +0x180 编号。
inline constexpr const char* kEventChooseOption =
    "48 89 5C 24 10 48 89 74 24 18 48 89 7C 24 20 55 41 56 41 57 48 8D AC 24 40 FF FF FF 48 81 EC C0 01 00 00 8B FA 48 "
    "8B D9 48 83 79 08 00 0F 84 ?? ?? ?? ?? 48 8D 71 10 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 85 FF 0F 88 ?? ?? ?? ?? 44 "
    "8B 40 48 8B 93 80 01 00 00 48 8B 43 08 C7 44 24 28 FF FF FF FF 33 DB 89 5C 24 2C C7 44 24 30 00 00 FF FF 66 89 5C "
    "24 34 88 5C 24 36 89 5C 24 38 48 8D 0D ?? ?? ?? ?? 48 89 4C 24 20";
inline constexpr int kEcoPlayerMgr = 0x3a;  // mov rcx,[rip+]  全局：玩家管理器（0x3340908）
inline constexpr int kEcoVtbl = 0x7f;       // lea rcx, 选项命令虚表（0x258bc70）

// 采纳传统：传统界面确认框的回调 sub_12f5740（CTraditionsView::OnClickTraditionAdopt 的 lambda_1 → 它）。
// 命令 0x30 字节（虚表 0x251e0b0）：+0x20 国家 ID，+0x28 【传统类型】对象指针（不是类别）。执行函数（虚表槽 0x48 = sub_7928a0）
// 先 sub_515330 算花费、sub_8dc7f0 扣资源，再 sub_81db10(国家, 国家+0x3488, 传统)——它把 传统+0x88（所属类别）加进已采纳类别、
// 把传统本身加进已采纳传统。所以"采纳整棵树" = 采纳该树的 tr_xxx_adopt 这一项，树里单项走同一个命令。
// 投递前调 sub_516900(传统, 国家, 1, 0) 检查能否采纳（命令自己的 vtbl[0x40] 校验 sub_792830 也是它）。
inline constexpr const char* kTraditionAdopt =
    "48 89 5C 24 10 48 89 6C 24 18 56 57 41 56 48 83 EC 50 48 8B FA C6 81 F4 03 00 00 00 48 8B 0D ?? ?? ?? ?? E8 ?? ?? "
    "?? ?? C7 44 24 28 FF FF FF FF 33 F6 89 74 24 2C C7 44 24 30 00 00 FF FF 66 89 74 24 34 40 88 74 24 36 89 74 24 38 "
    "4C 8D 35 ?? ?? ?? ?? 4C 89 74 24 20 48 85 C0 BB FF FF FF FF 74 ?? 8B 58 20 89 5C 24 40 48 89 7C 24 48 48 8B 15 ?? "
    "?? ?? ?? 48 85 D2 74 ?? 8B C3 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B 54 C8 08 48 85 D2 74 "
    "?? 39 5A 20 74 ?? 48 8B 15 ?? ?? ?? ?? 45 33 C9 41 B0 01 48 8B CF E8 ?? ?? ?? ?? 84 C0 74 ?? B9 30 00 00 00 E8 ?? "
    "?? ?? ?? 48 89 44 24 70 C7 40 08 FF FF FF FF 89 70 0C C7 40 10 00 00 FF FF 66 C7 40 14 00 00 C6 40 16 00 89 70 18 "
    "4C 89 30 89 58 20 48 89 78 28 33 D2 48 8B C8 E8 ?? ?? ?? ?? 90";
inline constexpr int kTaVtbl = 0x4f;      // lea r14, 采纳传统命令虚表（0x251e0b0）
inline constexpr int kTaCanAdopt = 0xaf;  // call sub_516900(传统, 国家, 1, 0) 能否采纳

// 传统类型数据库：控制台 activate_tradition 处理函数 sub_1012b20 里的按名查找（另一个控制台处理函数 0x1012e74 有同一段，取第一处）。
// 全局 0x333e490 → +0x58 指针数组、+0x64 条数；每项 +0x20 名字 std::string，+0x71 非 0 = 无效。
inline constexpr const char* kTraditionDb =
    "83 7A 14 00 0F 8E ?? ?? ?? ?? 48 8B 72 08 48 8B 05 ?? ?? ?? ?? 33 DB 44 8B 70 64 45 85 F6 7E ?? 4C 8B 60 58 4C 8B "
    "4E 20 4C 89 8D B8 00 00 00 4C 8B 6E 28 66 0F 1F 84 00 00 00 00 00 48 63 C3 49 8B 3C C4 48 8D 56 10 49 83 FD 10 72 "
    "?? 48 8B 56 10 4C 8B 47 30 48 8D 4F 20 48 83 79 18 10 72 ?? 48 8B 09 4D 3B C1 75 ?? E8 ?? ?? ?? ?? 85 C0 74 ?? 4C "
    "8B 8D B8 00 00 00 FF C3 41 3B DE 7D ?? EB ?? 80 7F 71 00 74 ?? 48 8B 3D ?? ?? ?? ??";
inline constexpr int kTdbGlobal = 0x11;  // mov rax,[rip+]  全局：传统类型数据库（0x333e490）

// 采纳传统命令的执行函数 sub_7928a0（虚表 0x251e0b0 槽 0x48）开头：构造一个资源包（栈上），调 sub_515330(&包, 国家, 0) 算
// "下一项传统"的花费（不带传统参数：同一时刻所有传统花费相同），再 sub_8dc7f0 扣掉。资源包布局（照这段代码）：
//   +0x00 → +0x08；+0x08 数值数组指针；+0x10 / +0x14 条数；+0x18 → +0x20；+0x20 虚表 0x25212c0；+0x28 数值数组指针；+0x30 条数。
//   数组每格 8 字节，按资源数据库顺序（全局 0x333e858：+0x58 指针数组、+0x64 条数）。
// 4.6.2: pattern extended past the cost call (last line) to the two reads of the country's resource holder: mov rcx,[rbx+disp32],
// vtable slot 0x88 test, then the same read again. The holder moved from country+0x2f00 to country+0x2f40 with the 0x40
// growth of the country object, so the displacement is wildcarded and read at run time (kTeStockHolderOff / ...Off2).
inline constexpr const char* kTraditionExecute =
    "40 55 48 83 EC 60 48 8D 6C 24 20 48 89 5D 50 48 89 7D 58 48 8B F9 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 41 20 41 "
    "8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B 5C C8 08 48 85 DB 74 ?? 44 39 43 20 74 ?? 48 8B "
    "1D ?? ?? ?? ?? 48 8B 05 ?? ?? ?? ?? 4C 63 40 64 49 8B C0 48 C1 E0 03 48 8D 48 0F 48 3B C8 77 ?? 48 B9 F0 FF FF FF FF "
    "FF FF 0F 48 83 E1 F0 48 8B C1 E8 ?? ?? ?? ?? 48 2B E1 48 8D 54 24 20 45 85 C0 7E ?? 45 33 C9 41 8B C1 66 0F 1F 84 00 "
    "00 00 00 00 4C 89 0C C2 48 FF C0 49 3B C0 7C ?? 48 8D 45 08 48 89 45 00 48 8D 45 20 48 89 45 18 48 8D 05 ?? ?? ?? ?? "
    "48 89 45 20 48 89 55 28 44 89 45 30 48 89 55 08 44 89 45 10 44 89 45 14 45 33 C0 48 8B D3 48 8D 4D 00 E8 ?? ?? ?? ?? "
    "48 8B 8B ?? ?? 00 00 48 8B 01 FF 90 88 00 00 00 84 C0 48 8B 0D ?? ?? ?? ?? 74 07 48 8B 8B ?? ?? 00 00";
inline constexpr int kTeResourceDb = 0x56;  // mov rax,[rip+]  全局：资源数据库（0x333e858）
inline constexpr int kTeBundleVtbl = 0xbf;  // lea rax, 资源包虚表（0x25212c0）
inline constexpr int kTeCost = 0xe6;        // call sub_515330(&包, 国家, 0) 算花费
inline constexpr int kTeStockHolderOff = 0xed;    // mov rcx,[rbx+disp32]  country -> resource holder (0x2f00 -> 0x2f40 on 4.6.2)
inline constexpr int kTeStockHolderOff2 = 0x108;  // the second read of the same field: must agree with the first

// ---------------------------------------------------------------------------------------------
// 星球建造（2026-11-29，命令录制 + 静态分析）。4.x 建造系统统一：建筑 / 区划 / 舰船都是 CAddBuildableToQueueCommand
// （虚表 0x25a2038，0x30 字节）：+0x20 可建造项对象，+0x28 国家 ID，+0x2c 建造队列 ID。校验 sub_bd48f0(&cmd, 0)
// （vtbl[0x40]），执行 sub_bd4af0（日志 "CAddBuildableToQueueCommand id %u adding %s"），复制到堆 sub_bd4760(dst, src)。
// 【已验证，录制】界面建城市区划 / 研究实验室：+0x28 = 0，+0x2c = 0x87000001 = 存档里地球的 build_queue。
//
// 建区划：界面处理函数 sub_13337d0。星球对象 = 句柄解析 sub_de29c0 返回的子对象（表 0x33410d0 的项 +0x20）：
//   +0xc0 殖民地 ID，+0xc4 建造队列 ID（【已验证】地球：0x87000000 / 0x87000001），vtbl[0x58] 返回所有者国家 ID 的指针。
//   可建造项 0x18 字节：{虚表 0x2570718, +8 区划类型指针, +0x10 殖民地 ID}。
inline constexpr const char* kDistrictBuild =
    "48 89 5C 24 18 55 56 57 48 83 EC 50 48 8B E9 48 8B 89 18 02 00 00 48 8B 89 A0 00 00 00 E8 ?? ?? ?? ?? 48 8B D8 8B "
    "B0 C0 00 00 00 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 8B C6 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 "
    "48 8B 4C C8 08 48 85 C9 74 ?? 39 71 10 74 ?? 48 8B 0D ?? ?? ?? ?? 48 8B AD 98 02 00 00 48 8B 89 F8 10 00 00 E8 ?? "
    "?? ?? ?? 8B B8 C4 00 00 00 48 8B 03 48 8D 54 24 70 48 8B CB FF 50 58 8B 18 B9 18 00 00 00 E8 ?? ?? ?? ?? 48 89 68 "
    "08 89 70 10 48 8D 0D ?? ?? ?? ?? 48 89 08 C7 44 24 28 FF FF FF FF 33 D2 89 54 24 2C C7 44 24 30 00 00 FF FF 66 89 "
    "54 24 34 88 54 24 36 89 54 24 38 48 89 44 24 40 89 5C 24 48 89 7C 24 4C 48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 48 8D "
    "4C 24 20 E8 ?? ?? ?? ?? 84 C0 74 ?? B9 30 00 00 00 E8 ?? ?? ?? ?? 48 89 44 24 78 48 8D 54 24 20 48 8B C8 E8 ?? ?? "
    "?? ?? 90 33 D2 48 8B C8 E8 ?? ?? ?? ??";
inline constexpr int kDbColonyTbl = 0x2e;      // mov rdx,[rip+]  全局：殖民地表（0x33410f0，项 +0x10 = ID）
inline constexpr int kDbDistrictVtbl = 0x9f;   // lea rcx, 区划可建造项虚表（0x2570718）
inline constexpr int kDbCmdVtbl = 0xd9;        // lea rax, CAddBuildableToQueueCommand 虚表（0x25a2038）
inline constexpr int kDbValidate = 0xe8;       // call sub_bd48f0(&cmd, 0)
inline constexpr int kDbCopy = 0x108;          // call sub_bd4760(dst, src)

// Demolish one district level (static analysis of 4.6.2, 2026-12-18; docs/re_notes.md "District demolish"). The match is
// inside the UI's make-and-post helper sub_11b1f00(this, const u32* colony_id, DistrictType* const* type), called by the
// DESTROY_DISTRICT_DESC confirmation dialog. Command object 0x30: standard 0x20 header, +0x20 u32 colony id, +0x28
// district type pointer (the kDistrictDb entry). Vtable slots: 0x40 validate(this) -> bool, with no reason argument,
// checks only "the colony has a district of this type" and calls a virtual on the type pointer (never pass null);
// 0x48 execute removes exactly one level; 0x60 clone. The helper posts with PostCommand(obj, 0).
inline constexpr const char* kDistrictDemolishUi =
    "44 89 75 0B 44 88 75 0D 44 89 75 0F 4C 8D 25 ?? ?? ?? ?? 4C 89 65 F7 8B 1A 89 5D 17 48 89 75 1F 48 8B 06 48 8B CE";
inline constexpr int kDduVtbl = 0x0f;  // lea r12,[rip+]: the demolish command's vtable (0x2585110)

// 建建筑：界面处理函数 sub_16a36a0（区域里的建筑槽）。sub_bd5b60(&cmd, 国家, 殖民地, 区域, 建筑类型, 现有建筑, 替换?)
// 直接造出整条命令；现有建筑 = sub_ef3990(殖民地, 区域, 槽位, 建筑类型+0x1990, 国家)，槽位 < 0 时返回"无建筑"默认对象。
// 区域表 0x33410c0（项 +8 = ID）。
// 4.6.2: the building type grew by 0xd8, so "category" moved from type+0x1990 to type+0x1a68 (the only byte change in this
// pattern and in kBuildingAvailable). The displacement is wildcarded now and read from the match (kBbCategoryOff).
inline constexpr const char* kBuildingBuild =
    "48 89 5C 24 10 48 89 6C 24 18 48 89 74 24 20 57 41 56 41 57 48 83 EC 70 48 8B D9 48 8B 89 90 00 00 00 48 8B 89 A0 "
    "00 00 00 E8 ?? ?? ?? ?? 8B 80 C0 00 00 00 4C 8B 05 ?? ?? ?? ?? 4D 85 C0 74 ?? 8B C8 81 E1 FF FF FF 00 41 3B 48 20 "
    "73 ?? 8B D1 48 03 D2 49 8B 48 18 48 8B 74 D1 08 48 85 F6 74 ?? 39 46 10 74 ?? 48 8B 35 ?? ?? ?? ?? 48 8B 15 ?? ?? "
    "?? ?? 48 85 D2 74 ?? 44 8B 83 D4 00 00 00 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B "
    "7C C8 08 48 85 FF 74 ?? 44 39 47 08 74 ?? 48 8B 3D ?? ?? ?? ?? 8B 83 D0 00 00 00 48 8B 8B C8 00 00 00 44 8B 89 ?? "
    "?? 00 00 44 8B 83 D8 00 00 00 41 83 F8 FF 75 ?? 48 8B 8B 90 00 00 00 44 8B 81 A8 03 00 00 89 44 24 20 48 8B D7 48 "
    "8B CE E8 ?? ?? ?? ?? 83 BB D8 00 00 00 FF 0F 95 C1 88 4C 24 30 48 89 44 24 28 48 8B 83 C8 00 00 00 48 89 44 24 20 "
    "4C 8B CF 4C 8B C6 8B 93 D0 00 00 00 48 8D 4C 24 40 E8 ?? ?? ?? ?? 90 33 D2 48 8D 4C 24 40 E8 ?? ?? ?? ?? 84 C0 75 "
    "?? 32 DB E9 ?? ?? ?? ?? B9 30 00 00 00 E8 ?? ?? ?? ?? 48 89 84 24 90 00 00 00 48 8D 54 24 40 48 8B C8 E8 ?? ?? ?? "
    "?? 90 33 D2 48 8B C8 E8 ?? ?? ?? ??";
inline constexpr int kBbZoneTbl = 0x70;       // mov rdx,[rip+]  全局：区域表（0x33410c0）
inline constexpr int kBbCategoryOff = 0xbd;   // mov r9d,[rcx+disp32]  building type "category" offset (0x1990 -> 0x1a68 on 4.6.2)
inline constexpr int kBbExisting = 0xe7;      // call sub_ef3990
inline constexpr int kBbMakeCmd = 0x11c;      // call sub_bd5b60

// 建筑能否出现在建造列表里：区域"建造建筑"列表生成函数 sub_169f320 对每个建筑类型调
// sub_4a68d0(建筑类型, 玩家（sub_302220 返回值）, 殖民地, 区划, 现有建筑, 1, 0, 0)，为假就不列出。
// 【坑】校验 sub_bd48f0 先查花费，付不起直接拒，不再告诉你"本来就不能建"；而且未确认它是否检查 potential / allow，
// 所以下建筑单前先调这个过滤。
inline constexpr const char* kBuildingAvailable =
    "48 8B 4B 08 4E 8B 34 E1 41 8B 87 A0 03 00 00 41 39 86 ?? ?? 00 00 0F 85 ?? ?? ?? ?? 48 C7 44 24 38 00 00 00 00 C6 44 "
    "24 30 00 C6 44 24 28 01 48 89 54 24 20 4D 8B CD 4C 8B C6 48 8B 95 88 01 00 00 49 8B CE E8 ?? ?? ?? ??";
inline constexpr int kBaCanBuild = 0x45;
inline constexpr int kBaCategoryOff = 0x12;   // cmp [r14+disp32],eax  building type "category" offset (must equal kBbCategoryOff's)
// 4.6.2: cmp [r14+0x1990] became cmp [r14+0x1a68] (building type "category"); displacement wildcarded, call offset unchanged.

// 句柄解析 sub_de29c0：句柄第 4 字节 = 类型（0 → 表 0x33410d0 的项 +0x20，即星球子对象；【已验证】地球 = 3 号）。
inline constexpr const char* kHandleResolve =
    "48 83 EC 28 48 8B C1 48 C1 E8 20 48 0F BE C0 48 83 C0 01 0F 84 ?? ?? ?? ?? 48 83 F8 01 74 ?? 48 8B 05 ?? ?? ?? ?? "
    "48 85 C0 74 ?? 8B D1 81 E2 FF FF FF 00 3B 50 20 73 ?? 48 8B 40 18 48 03 D2 48 8B 44 D0 08 48 85 C0 74 ?? 39 48 18 "
    "74 ?? 48 8B 05 ?? ?? ?? ?? 33 D2 48 8D 48 40 48 85 C0 48 0F 44 CA 48 8B C1 48 83 C4 28 C3 48 8B 05 ?? ?? ?? ?? 48 "
    "85 C0 74 ?? 8B D1 81 E2 FF FF FF 00 3B 50 20 73 ?? 48 8B 40 18 48 03 D2 48 8B 44 D0 08 48 85 C0 74 ?? 39 48 18 74 "
    "?? 48 8B 05 ?? ?? ?? ??";
inline constexpr int kHrPlanetTbl = 0x6d;  // mov rax,[rip+]  全局：星球表（0x33410d0，项 +0x18 = ID，子对象 = 项 +0x20）

// 区划类型数据库（0x333e828）：区划界面 sub_13314c0 里按序号取类型的一段（两处命中，引用同一全局；运行时再核对名字）。
inline constexpr const char* kDistrictDb =
    "48 63 87 AC 03 00 00 48 8B 15 ?? ?? ?? ?? 85 C0 78 ?? 3B 42 64 7D ?? 48 8B C8 48 8B 42 58 48 8B 14 C8 EB ?? 48 8B "
    "15 ?? ?? ?? ??";
inline constexpr int kDdbGlobal = 0x0a;

// 建筑类型数据库（0x333e7c8）：没有唯一的引用点，用"数据库创建"通用模板（多处命中，每处一个数据库），
// 运行时逐个看第一项名字，选以 "building_" 开头的那个。
inline constexpr const char* kDbCreateTemplate =
    "40 53 48 83 EC 20 48 8B 1D ?? ?? ?? ?? 48 85 DB 74 ?? 48 81 C3 B0 00 00 00 48 8D 05 ?? ?? ?? ?? 48 8B 4B E8 48 89 "
    "43 E0 C7 43 F4 00 00 00 00 48 85 C9 74 ?? E8 ?? ?? ?? ?? 48 C7 43 E8 00 00 00 00 48 8D 4B E8 E8 ?? ?? ?? ?? 48 8B "
    "CB E8 ?? ?? ?? ?? 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? B9 18 01 00 00";
inline constexpr int kDctGlobal = 0x09;

// 造船（【已验证，录制】界面点"科学船"：CAddBuildableToQueueCommand，+0x28 = 0，+0x2c = 3 = Sol 的 shipyard_build_queue）。
// 真正的处理函数是造船列表项 sub_1742670（"queuing_ship" 音效）：列表项 +0xa8 嵌着一份"设计引用"对象（0x538 字节），
// sub_bab840(&可建造项, &参数, &设计引用) 造出可建造项；参数 = "建造地点"引用 {u32 ID, u8 类型, u8 标志, u64}（列表项 +0x5e8 起），
// 类型 1 = 星球（表 0x33410d0）、2 = 恒星基地（表 0x3340f98）、3 = 表 0x3340f90、4 = 表 0x3340fb8（sub_f55ac0 / sub_f55900）；命令 +0x2c = 列表项 +0x5e0 = 恒星基地 +0x884（船坞队列；
// +0x880 是模块建造队列。【已验证】starbase 0/1/2 的 +0x880/+0x884 = 2/3、6/7、10/11，与存档 build_queue / shipyard_build_queue 一致）。
// 【坑】sub_bd6020（升级恒星基地）和 sub_bd6140（另一类，可建造项 0x548，sub_9d2b10）都不是造船，拿设计去调会访问冲突。
inline constexpr const char* kShipBuild =
    "40 55 53 56 57 41 54 41 55 41 56 41 57 48 8D 6C 24 E1 48 81 EC A8 00 00 00 48 8B D9 4C 8D 81 A8 00 00 00 8B 81 E8 05 "
    "00 00 89 45 97 0F B6 81 EC 05 00 00 88 45 9B 0F B6 81 F0 05 00 00 88 45 9F 84 C0 74 ?? 48 8B 81 F8 05 00 00 48 89 45 "
    "A7 48 8D 55 97 48 8D 4D 6F E8 ?? ?? ?? ?? 90 48 8D 45 67 48 89 45 77 48 8B 45 6F 45 33 F6 4C 89 75 6F 48 89 45 67";
inline constexpr int kSbMakeBuildable = 0x58;  // call sub_bab840
// "设计引用"对象（0x538 字节，最终虚表 0x251ecd8：+0x530 设计 ID，vtbl[0x10] 按 ID 查设计表，vtbl[0x20] = 设置设计 ID）。
// 在栈上构造的标准写法来自 sub_296fc0：先写虚表 0x251ec88、+8 = 0，sub_de87a0(+0x10) 构造主体，+0x520 = *全局 0x333f210，
// +0x528 = 0，+0x478 = *全局 0x333f3d8，换成虚表 0x251ecd8，+0x530 = -1（qword）；用完 sub_1c93d0(+0x10) 析构主体。
inline constexpr const char* kDesignRefCtor =
    "40 53 48 81 EC 60 05 00 00 B9 48 05 00 00 E8 ?? ?? ?? ?? 48 8B D8 48 89 84 24 70 05 00 00 48 8D 05 ?? ?? ?? ?? 48 89 "
    "44 24 20 48 C7 44 24 28 00 00 00 00 48 8D 4C 24 30 E8 ?? ?? ?? ?? 48 8B 0D ?? ?? ?? ?? 48 89 8C 24 40 05 00 00 48 C7 "
    "84 24 48 05 00 00 00 00 00 00 48 8B 0D ?? ?? ?? ?? 48 89 8C 24 98 04 00 00 48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 48 C7 "
    "84 24 50 05 00 00 FF FF FF FF 4C 8D 44 24 20 BA FF FF FF FF 48 8B CB E8 ?? ?? ?? ?? 90 48 8D 4C 24 30 E8 ?? ?? ?? ??";
inline constexpr int kDrTmpVtbl = 0x21;    // lea rax, 临时虚表（0x251ec88）
inline constexpr int kDrCtor = 0x39;       // call sub_de87a0(+0x10)
inline constexpr int kDrGlobalA = 0x40;    // mov rcx,[rip+]  → +0x520（0x333f210）
inline constexpr int kDrGlobalB = 0x5b;    // mov rcx,[rip+]  → +0x478（0x333f3d8）
inline constexpr int kDrVtbl = 0x6a;       // lea rax, 设计引用虚表（0x251ecd8）
inline constexpr int kDrDtor = 0x98;       // call sub_1c93d0(+0x10)
// 恒星基地表 0x3340f98（项 +8 = ID）：取自恒星基地界面 sub_1633040 开头。
inline constexpr const char* kStarbaseTbl =
    "48 89 5C 24 08 48 89 74 24 10 57 48 83 EC 30 4C 8B 0D ?? ?? ?? ?? 49 8B F0 48 8B FA 4D 85 C9 74 ?? 8B 51 08 8B C2 25 "
    "FF FF FF 00 41 3B 41 20 73 ?? 8B C8 49 8B 41 18 48 03 C9 48 8B 5C C8 08 48 85 DB 74 ?? 39 53 08 74 ??";
inline constexpr int kStbGlobal = 0x12;
// 舰船设计表 0x3340880（项 +0x10 = 设计 ID，+0x50 名字键；【已验证】1830 = HUMAN1_SHIP_Tsurugi）。按 ID 取设计的小段代码 0x303620。
inline constexpr const char* kDesignTbl =
    "BA FF FF FF FF 4C 8B 05 ?? ?? ?? ?? 4C 8B 7C 24 20 48 8B 7C 24 28 48 8B 5C 24 40 4D 85 C0 74 ??";
inline constexpr int kDtGlobal = 0x08;

// ---------------------------------------------------------------------------------------------
// 市场买卖（2026-11-29，录制 + 静态分析）：市场界面处理函数 sub_1699ad0（界面 +0x13c：0 = 买、1 = 卖；+0x138 = 手数）。
// 命令 0x40 字节：+0x20 "资源引用"子对象（虚表 0x250e5f0），+0x28 资源类型（资源库 0x333e858 的项），+0x30 0 买 / 1 卖，
// +0x34 国家 ID，+0x38 手数（每手 = 资源 +0x190，定点 ×100000：矿物 / 食物 / 能量 100，合金 25）。
// 买：虚表 0x2644500，先 sub_a05790(市场, &资源引用, 手数, 0)；卖：虚表 0x25ab3a0，先 sub_a05c30(…)，再 sub_cf5c20 复制到堆。
// 市场对象 = 玩家管理器（全局 0x3340908）+0x950。货币是贸易值（trade），不是能量。
// 【已验证，录制】买 5 手矿物（= 500，界面"已买入矿物 500"，贸易值 −741）、卖 1 手食物（= 100，贸易值 +70）。
inline constexpr const char* kMarketBuy =
    "44 8B B3 38 01 00 00 48 8B 83 30 01 00 00 4C 8B A0 18 05 00 00 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 74 ?? 48 "
    "83 C0 20 EB ?? B8 08 00 00 00 8B 00 C7 45 FF FF FF FF FF 33 DB 89 5D 03 C7 45 07 00 00 FF FF 66 89 5D 0B 88 5D 0D 89 "
    "5D 0F 4C 8D 2D ?? ?? ?? ?? 4C 89 6D F7 4C 8D 3D ?? ?? ?? ?? 4C 89 7D 17 4C 89 65 1F 89 5D 27 89 45 2B 44 89 75 2F 48 "
    "8B 05 ?? ?? ?? ?? 4C 8B B0 50 09 00 00 49 8D 4E 08 48 8B 01 FF 50 08 84 C0 0F 84 ?? ?? ?? ?? 39 5D 27 0F 85 ?? ?? ?? "
    "?? 45 33 C9 44 8B 45 2F 48 8D 55 17 49 8B CE E8 ?? ?? ?? ??";
inline constexpr int kMbPlayerMgr = 0x18;
inline constexpr int kMbVtbl = 0x53;
inline constexpr int kMbRefVtbl = 0x5e;
inline constexpr int kMbCheck = 0xac;
inline constexpr const char* kMarketSell =
    "C7 45 FF FF FF FF FF 33 DB 89 5D 03 C7 45 07 00 00 FF FF 66 89 5D 0B 88 5D 0D 89 5D 0F 48 8D 0D ?? ?? ?? ?? 48 89 4D "
    "F7 4C 8D 3D ?? ?? ?? ?? 4C 89 7D 17 48 8B 58 08 48 89 5D 1F 44 8B 70 10 44 89 75 27 8B 40 14 89 45 2B 44 89 65 2F 48 "
    "8B 05 ?? ?? ?? ?? 4C 8B B8 50 09 00 00 49 8D 4F 08 48 8B 01 FF 50 08 84 C0 74 ?? 48 8B 03 48 8B CB FF 50 08 84 C0 74 "
    "?? 41 83 FE 01 75 ?? 45 33 C9 45 8B C4 48 8D 55 17 49 8B CF E8 ?? ?? ?? ?? 84 C0 74 ?? 48 8D 4D F7 E8 ?? ?? ?? ??";
inline constexpr int kMsVtbl = 0x20;
inline constexpr int kMsCheck = 0x8a;
inline constexpr int kMsClone = 0x97;

// ---------------------------------------------------------------------------------------------
// 殖民（扩张规划界面 → Colonize → 起名 OK）。命令虚表 0x251e220（0x608 字节）：+0x20 国家，+0x28 "殖民规格"（拷贝构造 sub_2181c0，
// 析构 sub_1c9f10），校验 sub_791b90(&cmd, 0)。规格（构造 sub_1c9dd0；【已验证，完整录制】）：
//   +0x08 子对象（虚表 0x2513178）：+0x10 殖民地类型（规划方向，殖民地类型库 0x333e790 的项，如 col_mining），+0x18 物种 ID
//         （【已验证】0x56000001 = founder_species_ref 人类）；
//   +0x20 设计引用（vtbl[0x20] 设设计 ID；【已验证】1832 = 殖民船 Sparta）；+0x558 船坞队列 ID（3 = Sol）；+0x560 目标星球 ID
//   （【已验证】302 = 天狼星 III）；+0x568 殖民地名字对象。执行 sub_791a70：造殖民船建造单进队列 + 登记国家扩张计划。
inline constexpr const char* kColonizeCmd =
    "C7 45 B8 FF FF FF FF 44 89 75 BC C7 45 C0 00 00 FF FF 66 44 89 75 C4 44 88 75 C6 44 89 75 C8 4C 8D 3D ?? ?? ?? ?? 4C "
    "89 7D B0 89 45 D0 48 8D 97 00 01 00 00 48 8D 4D D8 E8 ?? ?? ?? ?? 90 33 D2 48 8D 4D B0 E8 ?? ?? ?? ?? 48 8D 35 ?? ?? "
    "?? ?? 84 C0 74 ?? B9 08 06 00 00 E8 ?? ?? ?? ?? 48 8B D8 48 89 85 E0 05 00 00 48 89 30 8B 4D B8 89 48 08 44 89 70 0C "
    "0F B7 4D C0 66 89 48 10 0F B7 4D C2 66 89 48 12 0F B6 4D C4 88 48 14 0F B6 45 C5 88 43 15 0F B6 45 C6 88 43 16 8B 45 "
    "C8 89 43 18 4C 89 3B 8B 45 D0 89 43 20 48 8D 4B 28 48 8D 55 D8 E8 ?? ?? ?? ?? 90 33 D2 48 8B CB E8 ?? ?? ?? ?? 90 48 "
    "8D 4D D8 E8 ?? ?? ?? ??";
inline constexpr int kCcVtbl = 0x22;      // lea r15, 殖民命令虚表（0x251e220）
inline constexpr int kCcSpecCopy = 0x39;  // call sub_2181c0(dst, src)
inline constexpr int kCcValidate = 0x45;  // call sub_791b90(&cmd, 0)
inline constexpr int kCcSpecDtor = 0xc7;  // call sub_1c9f10(spec)
inline constexpr const char* kColonizeSpecCtor =
    "48 C7 83 D8 00 00 00 FF FF FF FF 48 89 BB E0 00 00 00 89 BB E8 00 00 00 48 C7 83 EC 00 00 00 FF FF FF FF 48 C7 83 F4 "
    "00 00 00 FF FF FF FF 48 8D 8B 00 01 00 00 E8 ?? ?? ?? ??";
inline constexpr int kCsCtor = 0x36;      // call sub_1c9dd0(spec)
// 4.6.2: the three save-token IDs (0x2af4 / 0x2cb0 / 0x396d) each went up by one (new token inserted before them); they are
// wildcarded now. Code shape and kCtdGlobal unchanged.
inline constexpr const char* kColonyTypeDb =
    "40 53 48 83 EC 20 48 8B C2 48 8B D9 41 81 F8 ?? ?? 00 00 74 ?? 41 81 F8 ?? ?? 00 00 74 ?? 41 81 F8 ?? ?? 00 00 74 ?? "
    "48 8B CA 48 83 C4 20 5B E9 ?? ?? ?? ?? 48 8D 51 20 48 8B C8 48 83 C4 20 5B E9 ?? ?? ?? ?? 48 8D 51 24 48 8B C8 48 83 "
    "C4 20 5B E9 ?? ?? ?? ?? 48 8B 15 ?? ?? ?? ??";
inline constexpr int kCtdGlobal = 0x59;   // mov rdx,[rip+]  全局：殖民地类型库（0x333e790）

// 殖民前置检查（照扩张规划界面算"为什么不能殖民"的 sub_1477f10）：殖民命令的校验 sub_791b90 很宽松——
// 【实测】对"殖民地球（已是殖民地）""用建造船设计殖民"都说可以，真正的把关在界面上。照搬其中三项：
//   sub_f219e0(星球表项, 玩家, 0) 本国能否殖民；sub_812b70(玩家) → 扩张计划对象 → vtbl[0x98](计划, 星球表项) 已在计划中；
//   (星球表项+0x20)->vtbl[0x80]() → sub_14741f0(…) 可达（界面里不可达只加 tooltip、不拦——工具只当警告，2026-12-01 更正）。科技（COLONIZABLE_MISSING_TECH）、宜居度（HABITABILTIY_TOO_LOW，
//   下限在全局 0x337e520）两项依赖界面状态，TODO(RE)。
inline constexpr const char* kColCanColonize =
    "4C 8B C7 49 8B D7 48 8B CE E8 ?? ?? ?? ?? 84 C0 75 ?? 48 85 FF 0F 84 ?? ?? ?? ?? 45 32 E4 48 8B 05 ?? ?? ?? ?? 49 39 86 "
    "98 00 00 00";
inline constexpr int kCccFn = 0x0a;
inline constexpr const char* kColPlanner = "49 8B CF E8 ?? ?? ?? ?? 48 8B 08 4C 8B 81 98 00 00 00 48 8B D6 48 8B C8 41 FF D0 84 C0";
inline constexpr int kCplFn = 0x04;
inline constexpr const char* kColReachable = "48 8D 4E 20 48 8B 01 FF 90 80 00 00 00 48 8B C8 E8 ?? ?? ?? ?? 84 C0";
inline constexpr int kCrFn = 0x11;

// Habitability of a species on a planet, the number the planet view and the colonise dialog show (2026-12-19).
// sub_b29f60(int64* out, species*, planet*, country*, planet class*, breakdown = 0, 0): fixed point, 100000 = 100%.
// planet* = planet table entry + 0x20 (the object behind the colonise check), its class pointer at kHabClassOff.
// With breakdown = 0 it only builds temporaries of its own. The match is the call inside sub_b2a330, which passes the
// planet's OWNER; for an uncolonised planet the UI (best species, sub_b2a560) passes the viewing country, as we do.
inline constexpr const char* kHabitability =
    "33 C0 4C 8B C3 48 89 44 24 30 48 8B D6 48 89 44 24 28 48 8B CF 48 8B 83 ?? ?? ?? ?? 48 89 44 24 20 E8 ?? ?? ?? ??";
inline constexpr int kHabClassOff = 0x18;  // disp32: planet object -> planet class
inline constexpr int kHabFn = 0x22;        // rel32
// The same class offset read a second time, in sub_b2a560: both must agree or the function stays unavailable.
inline constexpr const char* kHabClassCheck =
    "48 8B 00 EB ?? 33 C0 48 89 44 24 30 48 89 44 24 28 48 8B 86 ?? ?? ?? ?? 48 89 44 24 20";
inline constexpr int kHabClassCheckOff = 0x14;  // disp32

// 传统类别对本国是否适用（类别的 potential 条件，含 DLC 要求如 has_paragon_dlc）：sub_50ef20(类别, 国家)。
// 没有 potential 时直接返回 true。传统类别选择界面（0x14250c5）逐个类别跳过已采纳的、再用它过滤——sub_516900 不查这一项
// （2026-11-29 实测：蜂巢 / 机械专用树和缺 DLC 的树 sub_516900 都说能采纳）。类别 = 传统 +0x88（sub_81db10 也这么取）。
inline constexpr const char* kTraditionCategoryPotential =
    "48 89 5C 24 10 55 56 57 48 8D AC 24 10 FF FF FF 48 81 EC F0 01 00 00 48 8B F9 33 DB 89 9D 10 01 00 00 38 59 71 0F "
    "85 ?? ?? ?? ?? 39 99 0C 01 00 00 75 ?? B0 01 E9 ?? ?? ?? ?? 48 8D 72 18 48 8B 06 48 8B CE FF 50 08 84 C0 0F 84 ?? ?? "
    "?? ??";

// ---------------- 星球规划方向（designation，2026-11-30，静态分析） ----------------
// 命令虚表 0x256fc90（0x30 字节）：+0x20 殖民地 ID（星球子对象 +0xc0）、+0x24 国家 ID、+0x28 殖民地类型（殖民地类型库 0x333e790 的项；
// 空 = 用全局 0x333eec8 指向的默认项 = 界面"自动"）。界面 sub_13367b0（0x13367fa 处）：校验槽 0x40（sub_780060）后在堆上照抄一份投递。
inline constexpr const char* kSetDesignation =
    "C7 44 24 28 FF FF FF FF 33 ED 89 6C 24 2C C7 44 24 30 00 00 FF FF 66 89 6C 24 34 40 88 6C 24 36 89 6C 24 38 4C 8D 3D ?? ?? "
    "?? ?? 4C 89 7C 24 20 89 5C 24 40 89 7C 24 44 48 85 F6 48 0F 44 35 ?? ?? ?? ?? 48 89 74 24 48 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ??";
inline constexpr int kSdVtbl = 0x27;
inline constexpr int kSdDefault = 0x3f;
// 【坑】规划方向校验 sub_780060 不查殖民地类型的 potential——【实测】地球上蜂巢 / 机械 / 方舟专用类型它都说可以。
// 界面规划方向列表（sub_147cb60 0x147cf60 处、sub_131f100）逐个类型调 sub_487ea0(类型, &星球作用域) 过滤；
// 星球作用域 = 作用域对象 +8 = 2、+0x10 = 星球 ID（0x147cedc）。作用域构造 / 析构同法令（kScopeCtor / kScopeDtor）。
inline constexpr const char* kColonyTypePotential =
    "48 8B 05 ?? ?? ?? ?? 48 8B 78 58 48 63 40 64 4C 8D 3C C7 49 3B FF 74 ?? 0F 1F 84 00 00 00 00 00 48 8B 37 48 8D 54 24 50 48 8B "
    "CE E8 ?? ?? ?? ?? 84 C0";
inline constexpr int kCtpFn = 0x2c;

// ---------------- 恒星基地：模块 / 建筑 / 升级（2026-11-30，静态分析） ----------------
// 三种可建造项都进 CAddBuildableToQueueCommand（虚表 0x25a2038，和星球建造同一个命令），队列 = 恒星基地 +0x880（模块 / 建造队列）：
//   sub_bd5dc0(&cmd, 国家, 恒星基地表项, 模块类型, 槽位)  → 可建造项 {虚表 0x251dbb8, +8 类型, +0x10 恒星基地 ID, +0x14 槽位}
//   sub_bd5ef0(&cmd, 国家, 恒星基地表项, 建筑类型, 槽位)  → 同上，虚表 0x251db08
//   sub_bd6020(&cmd, 国家, 恒星基地表项, 下一级等级类型) → {虚表 0x251dc68, +8 等级, +0x10 恒星基地 ID}
// 哪个是模块、哪个是建筑：AI 的 sub_cd50a0 读模块库并调 bd5dc0，sub_cd4ae0 读建筑库并调 bd5ef0。界面"能不能建"
// （sub_173b9f0 / sub_173c4b0）就是造好命令后调 sub_bd48f0 校验。下面的特征码取 AI 里的调用点（界面两处字节完全相同，不唯一）。
inline constexpr const char* kSbModuleMake = "8B 50 20 89 6C 24 20 4D 8B CC 4D 8B C6 48 8D 4C 24 50 E8 ?? ?? ?? ??";
inline constexpr int kSbmFn = 19;
inline constexpr const char* kSbBuildingMake = "44 89 7C 24 20 4D 8B CE 4C 8B C5 8B D3 48 8D 4C 24 68 E8 ?? ?? ?? ??";
inline constexpr int kSbbFn = 19;
inline constexpr const char* kSbUpgradeMake =
    "41 8B 56 20 4C 8B 88 38 01 00 00 4C 8B C3 48 8D 4C 24 20 E8 ?? ?? ?? ??";
inline constexpr int kSbuFn = 20;
// 建筑升级（2026-11-30 录制：经大臣请求，把天狼星首府 colony shelter 升到 Planetary Administration，600 矿物 / 334 天）：
//   CAddBuildableToQueueCommand，可建造项 0x20（虚表 0x25703a8）：+8 升级后的建筑类型、+0x10 殖民地 ID、+0x14 区划（AI 填 -1，界面填所在区划）、
//   +0x18 现有建筑 ID（存档 buildings 段的键）。队列 = 星球建造队列。首府 2 级（has_upgraded_capital）才解锁城市区划第 2 个区域槽。
inline constexpr const char* kUpgradeBuildable = "8B 45 08 89 44 24 38 48 8D 05 ?? ?? ?? ?? EB";
inline constexpr int kUpgradeBuildableVtbl = 10;
// Clear a planet blocker (2026-12-30, static: planet view click sub_1341dc0 -> sub_d01060 builds the command). Again a
//   CAddBuildableToQueueCommand; buildable 0x18 bytes: +0 vtable (rva 0x2585830 on 4.6.2), +8 u32 deposit ID, +0xc u32 colony ID.
//   Queue = the planet's own queue. The command's validator ends in the buildable's can-build slot (+0x60 -> sub_4d2450), which checks
//   ownership, can_be_cleared(_potential), bombardment and "already queued"; a prerequisites check was not found (Python refuses that).
//   The UI itself refuses a planet under colonization before it builds the command (done in the Python layer).
inline constexpr const char* kClearBlockerBuildable = "48 8D 0D ?? ?? ?? ?? 8B 56 08 89 50 08 8B 56 0C 48 8B 74 24 40 89 50 0C 33 D2 48 89 08";
inline constexpr int kClearBlockerBuildableVtbl = 3;
// 区域 / 区划专精（zone，2026-11-30 录制：经大臣请求，在 Iflore II 城市区划空槽建 Civilian Industry = zone_factory）：
//   也是 CAddBuildableToQueueCommand（0x25a2038）。可建造项 0x20 字节：+0 虚表 0x2570878、+8 区域类型（区域库 0x333e840，148 项）、
//   +0x10 殖民地 ID、+0x14 区划 ID、+0x18 区域槽 ID（存档 districts.zone_slots；槽类型 slot_city_01 等）。命令 +0x2c = 星球建造队列
//   （游戏自己的组装函数 sub_bd5d00 取 星球子对象 +0xc4）。工业类区域（zone_factory / zone_foundry / zone_industrial）属 urban 组，
//   只能放进城市区划的槽；4.x 的工厂类建筑要建在这些区域里（往没有对应区域的区划下建筑单 → 游戏校验通过但之后作废，大臣实测丢过两单）。
inline constexpr const char* kZoneBuildable = "F2 0F 11 40 10 89 48 18 48 8D 0D ?? ?? ?? ?? 48 89 08 48 8D 0D ?? ?? ?? ?? 49 89 0E";
inline constexpr int kZoneBuildableVtbl = 11;
// Zone DB global: the 4.6.0 pattern ended in rel32 bytes of a lea ("B0 1B") and had 0 hits on 4.6.1. The relaxed pattern is the
// shared DB-teardown template (6 hits on 4.6.1: buildings, zones, script values, ...), so every hit is a candidate and
// planet_build.cpp picks the one whose first entry name starts with "zone_" (same approach as the building DB).
inline constexpr const char* kZoneDb = "48 8B 1D ?? ?? ?? ?? 48 85 DB 74 ?? 48 81 C3 B0 00 00 00 48 8D 05 ?? ?? ?? ??";
inline constexpr int kZoneDbGlobal = 3;
// 招募陆军（2026-11-30，录制界面招募 + 读界面陆军页处理函数 sub_1347050）：也是 CAddBuildableToQueueCommand（虚表 0x25a2038）。
// 可建造项 0x28 字节，界面自己 new 出来：+0 虚表 0x254b888、+0x08 陆军类型（陆军类型库项，界面 +0xc0）、+0x10 u32 物种 ID
// （界面 +0xc8，物种表 0x3340f68 项 +0x10；录到 0x56000001 = 创始物种）、+0x18 殖民地 ID（星球子对象 +0xc0）、+0x20 -1。
// 命令 +0x28 = 星球所有者，+0x2c 队列：星球子对象 +0x128 → +0x648 的第 18 位为 1 时用星球子对象 +0xc4，否则用殖民地表项 +0xc0
// （录到 0x87000000 = 地球殖民地自己的队列，走的是后者）。之后 sub_bd48f0 校验 → sub_bd4760 复制 → PostCommand，
// 最后删可建造项（等于全局 0x333ef38 时不删）。
// 【坑】旧写法 sub_bd5c40(…, 陆军类型, 区划类型) 是别的东西，校验时在 0x4cdc62 访问冲突。
// 特征码锚在 "mov ecx,0x28; call new; …; lea rcx,[vtbl]"，虚表 lea 的 disp32 在 +0x19。
inline constexpr const char* kArmyBuildable =
    "B9 28 00 00 00 E8 ?? ?? ?? ?? 0F 10 44 24 20 0F 11 40 08 89 78 18 48 8D 0D ?? ?? ?? ?? 48 89 08 C7 40 20 FF FF FF FF";
inline constexpr int kArmyBuildableVtbl = 0x19;
inline constexpr const char* kArmyDb = "48 8B 3D ?? ?? ?? ?? 33 F6 48 63 47 64 85 C0 7E ?? 4C 8B E8 48 8B 7F 58";
inline constexpr int kAdGlobal = 0x03;
// 防御平台（2026-11-30）：sub_bd6140(&cmd, 国家, 恒星基地表项, (不用), 设计引用【第 5 参，栈上】) → 0x548 可建造项
// （sub_9d2b10(内存, 恒星基地 ID, 设计引用)），队列 = 恒星基地 +0x880。界面恒星基地"防御"页 sub_1633040（0x16330e7 调用）。
// 设计引用和造船一样照 sub_296fc0 构造（设计 = ship_size military_station_* 的本国设计）。走船坞（build_ship）会报出离谱的花费。
inline constexpr const char* kSbPlatformMake =
    "85 C0 74 ?? 44 39 40 20 74 ?? 48 8B 05 ?? ?? ?? ?? 8B 50 20 4C 8B C3 48 8B CF 48 89 74 24 20 E8 ?? ?? ?? ??";
inline constexpr int kSbpFn = 0x20;
// Defense platform buildable (2026-12-04, static, v4.6.1): kSbPlatformMake above is the "starbase from design" factory (wrong
// for platforms). The platform buildable: vtable 0x258da28 (slot 0x60 = sub_c12df0 -> sub_8b6410: STARBASE_DEFENSE_PLATFORM_
// CAPACITY_REACHED / _NOT_ENOUGH_CAP), ctor sub_bac890(this, starbase ID, design ref) = 0x548 bytes (+8 design ref copy, +0x540
// starbase); save item buildable_defense_platform {ship_design_implementation, starbase}. Anchor: the AI (sub_cd8e80):
// "mov esi,[r12+0x880]; mov ebx,[r12+8]; mov ecx,0x548; call new; ...; mov r8,r14; mov edx,ebx; mov rcx,rax; call ctor".
// Queue = starbase +0x880. Minister 2241: platforms at Sol / Rammas were refused through build_ship.
inline constexpr const char* kPlatformBuildable =
    "41 8B B4 24 80 08 00 00 41 8B 5C 24 08 B9 48 05 00 00 E8 ?? ?? ?? ?? 48 89 85 08 05 00 00 4D 8B C6 8B D3 48 8B C8 E8 ?? ?? ?? ??";
inline constexpr int kPbCtor = 0x27;
// 数据库全局（布局同其他数据库：+0x58 指针数组、+0x64 条数、每项 +0x20 名字）。【已验证】2026-11-30 用 tools/re/peek.py
// 从外部读内存核对首项名字：模块库首项 arkship_spinal_devastator_mount（132 项），建筑库首项 arkship_energy_hub（119 项），
// 等级库首项 starbase_level_outpost（41 项），与 common/starbase_* 文件顺序一致。
inline constexpr const char* kSbModuleDb =
    "48 89 5C 24 10 4C 89 4C 24 20 44 88 44 24 18 48 89 4C 24 08 55 56 57 41 54 41 55 41 56 41 57 48 81 EC 80 00 00 00 4C 8B "
    "F2 4C 8B E9 48 8B 35 ?? ?? ?? ?? 4C 8B 25 ?? ?? ?? ?? 33 DB 48 8B CA";
inline constexpr int kSbmdGlobal = 0x2f;
inline constexpr const char* kSbBuildingDb =
    "48 89 5C 24 10 44 88 4C 24 20 4C 89 44 24 18 48 89 4C 24 08 55 56 57 41 54 41 55 41 56 41 57 48 81 EC B0 00 00 00 4D 8B "
    "E8 48 8B EA 48 8B F9 4C 8B 35 ?? ?? ?? ?? 4C 89 74 24 38 48 8B 35 ?? ?? ?? ?? 48 8B CA E8 ?? ?? ?? ?? 85 C0";
inline constexpr int kSbbdGlobal = 0x3e;
inline constexpr const char* kSbLevelDb = "48 8B 1D ?? ?? ?? ?? 66 90 49 8B 43 58 48 63 4B 64";
inline constexpr int kSbldGlobal = 0x03;

// ---------------- 国家级：飞升天赋 / 法令（2026-11-30，静态分析） ----------------
// 飞升天赋命令（虚表 0x251e168，0x30 字节）：+0x20 国家 ID、+0x28 天赋对象（飞升天赋库 0x333e488 的项）。
//   校验 = 槽 0x40（sub_792a40 → sub_516900(天赋, 国家, 1, 原因)，和传统共用"能否解锁"）；克隆 = 槽 0x60（sub_1f7c90）。
//   界面 sub_1426d20（0x1426d67 处组装）。
inline constexpr const char* kPerkCmd =
    "C7 45 98 FF FF FF FF 44 89 6D 9C C7 45 A0 00 00 FF FF 66 44 89 6D A4 44 88 6D A6 44 89 6D A8 48 8D 05 ?? ?? ?? ?? 48 89 45 "
    "90";
inline constexpr int kPcVtbl = 0x22;
inline constexpr const char* kPerkDb = "4C 8B 2D ?? ?? ?? ?? 4C 89 6D 80 48 8D 05 ?? ?? ?? ??";
inline constexpr int kPdGlobal = 0x03;
// 解散舰队 / 拆船（2026-11-30，静态）：两者都是 0x40：+0x20 CVector<u32>（同陆军上船，虚表 0x24d32d0），+0x38 国家 ID。
//   解散舰队 虚表 0x255fe70（on_fleet_disbanded；界面 sub_15ff580 堆上直接组装投递，向量里是舰队 ID）；
//   拆船 虚表 0x259a810（on_ship_disbanded；界面 sub_1189e40：校验 sub_b54810 → 克隆 sub_b65ff0 → 投递，向量里是船 ID）。
inline constexpr const char* kDisbandFleetCmd =
    "41 C7 46 08 FF FF FF FF 41 89 6E 0C 41 C7 46 10 00 00 FF FF 66 41 C7 46 14 00 00 41 C6 46 16 00 41 89 6E 18 48 8D 05 ?? ?? ?? ?? 49 89 06";
inline constexpr int kDisbandFleetVtbl = 39;
inline constexpr const char* kDisbandShipCmd =
    "48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 48 8D 2D ?? ?? ?? ?? 48 89 6C 24 40 48 89 74 24 48 48 89 74 24 50 4C 8D 87 30 03 00 00";
inline constexpr int kDisbandShipVtbl = 3;
// 存档 / 回主菜单 / 开新局（2026-11-30，静态；经大臣转达皇帝"把开游戏这套也跑通"）：
//   存档函数 sub_b7e410(存档任务管理器, PdxString* 文件名, bool 云存档, bool 允许覆盖) → int。界面存档按钮 sub_1303b80 和自动存档 sub_a3d990
//   都调它；管理器 = 游戏内 idler（全局 0x3341140，debug_dumpgamestate 也这么取）+0x1078。不允许覆盖时游戏自己查同名文件 / 存档数上限。
//   路径 = 存档目录 / 帝国文件夹 / 文件名 + .sav（游戏拼）。下面这个特征码是自动存档调用处：+3 设置全局、+0x19 管理器偏移、+0x1e call。
// 4.6.2: the in-game idler grew by 8, save manager moved from idler+0x1078 to idler+0x1080 (both patterns below). The
// displacement is wildcarded in kSaveGameCall (it is read from the match at kSaveMgrOff anyway) and in kInGameIdler.
inline constexpr const char* kSaveGameCall =
    "48 8B 05 ?? ?? ?? ?? 41 B1 01 44 0F B6 80 58 0A 00 00 48 8D 55 F7 48 8B 8F ?? ?? 00 00 E8 ?? ?? ?? ??";
inline constexpr int kSaveMgrOff = 25;
inline constexpr int kSaveFn = 30;
//   游戏内 idler 全局（debug_dumpgamestate sub_fe4900 开头）：mov rax,[rip+全局]; mov rcx,[rax+0x1078]
inline constexpr const char* kInGameIdler = "48 8B 05 ?? ?? ?? ?? 48 8B 88 ?? 10 00 00 48 85 C9 0F 84 ?? ?? ?? ??";
inline constexpr int kInGameIdlerGlobal = 3;
//   Paused flag on the in-game idler (4.6.2, console `game_paused` handler, xref of "Toggled paused state to "):
//   cmp byte ptr [r9+disp32],0; sete sil; lea r14,[rip+..]; cmp dword ptr [rdx+0x14],0; je ..   r9 = *kInGameIdler global.
//   The byte is 1 while paused (sete = the new state). disp32 was 0x594 on 4.6.2: read from the match, never hardcoded.
inline constexpr const char* kGamePausedFlag = "41 80 B9 ?? ?? ?? ?? 00 40 0F 94 C6 4C 8D 35 ?? ?? ?? ?? 83 7A 14 00 74 ??";
inline constexpr int kGpFlagOff = 3;
//   回主菜单：退出确认框（standard_dialog_quit_to_menu，sub_14ca730 建）的确认槽 sub_14ca950：mov rcx,[rcx+0xa8]; jmp sub_a3dd80(idler)。
//   sub_a3dd80 = 界面 Resign -> Exit to Menu 真正做的事（含铁人存档 sub_a3dc00、拆掉游戏内状态）。
inline constexpr const char* kExitToMenu = "48 8B 89 A8 00 00 00 E9 ?? ?? ?? ?? 48 83 E9 38 E9 ?? ?? ?? ??";
inline constexpr int kExitToMenuFn = 8;
//   开新局：前端 idler 每帧更新 sub_9cc410 里 cmp byte [this+0x218],0 非 0 时（非多人：设置 +0x50 != 0xe）调 LaunchNewGame（sub_9ce740，
//   "START_NEW_GAME" 载入画面）。+2 = 标志偏移；+0x10 = 当前 idler 全局（0x3341138；游戏内时与上面那个全局相同）。
//   TODO(RE)：谁正常设置 +0x218（界面 Play 按钮）未找到；直接置位时用的是游戏设置对象里现有的设置（上次开局记住的），未验证。
inline constexpr const char* kFrontEndLaunch =
    "80 BF 18 02 00 00 00 0F 84 ?? ?? ?? ?? 48 8B 0D ?? ?? ?? ?? 48 85 C9 74 ?? 48 8B 89 40 01 00 00 48 8B 01 FF 50 70 48 8B 0D ?? ?? ?? ?? EB ?? 48 8B C6 83 78 50 0E";
inline constexpr int kFrontEndLaunchFlag = 2;
inline constexpr int kCurIdlerGlobal = 16;
// 陆军上船（CMoveArmyToOrbitCommand，2026-11-30 静态）：命令虚表 0x25ac438（0x40）：+0x20 游戏 CVector<u32> 陆军 ID（虚表 0x24d32d0、+0x28 数据、
//   +0x30 容量、+0x34 条数），+0x38 u8（日志 "IsRetrat"，界面填 0）。界面星球陆军页 sub_1345870：sub_33bb90(&向量, &陆军ID) 追加，
//   每支先过 sub_8eddb0(陆军) 再克隆（sub_d2f050）投递；之后用 sub_21da1ac 释放栈上向量的数据。上船后陆军进轨道编成运兵舰队。
inline constexpr const char* kEmbarkCmd =
    "48 8D 0D ?? ?? ?? ?? 48 89 4C 24 20 48 8D 2D ?? ?? ?? ?? 48 89 6C 24 40 48 89 74 24 48 48 89 74 24 50 40 88 74 24 58 48 85 C0 75 07 "
    "B8 FF FF FF FF EB 03 8B 40 10 89 44 24 78 48 8D 54 24 78 48 8D 4C 24 40 E8 ?? ?? ?? ??";
inline constexpr int kEmbarkCmdVtbl = 3;
inline constexpr int kEmbarkVecVtbl = 15;
inline constexpr int kEmbarkPush = 69;
inline constexpr const char* kGameFreeCall = "48 89 6C 24 40 89 74 24 54 48 8B 4C 24 48 48 85 C9 74 05 E8 ?? ?? ?? ??";
inline constexpr int kGameFreeFn = 20;
// AI 接受度（2026-11-30，静态）：外交界面 sub_12a3cd0 在 0x12a44e3 调 sub_c98370(行动, *(u32*)(行动+0x4c), &原因 PdxString) → int 接受度，
//   原因里是 tooltip 的各项构成。它按 行动 +0x20 发起方 / +0x24 接收方 取国家（所以双方写反时算的是反方向）。只读评估。
inline constexpr const char* kAiAcceptance = "48 8B 8E 68 06 00 00 4C 8D 45 D8 8B 51 4C E8 ?? ?? ?? ??";
inline constexpr int kAiAcceptanceFn = 15;
// 星球决议（2026-11-30，静态分析）：命令虚表 0x256ff70（0x38，on_decision_enacted），界面 sub_13356f0：+0x20 决议对象（决议库 0x333e440，
//   项 +0x20 名字）、+0x28 u64 星球句柄（低 32 位 = 星球 ID，第 32–39 位 = 类型 0 → 星球表 0x33410d0；见 sub_de29c0）、+0x30 国家。
//   校验槽 0x40 = sub_77e8e0(&cmd, 原因)，复制 sub_783c60。决议库特征码含一条固定的 call 偏移（通配后不唯一）。
inline constexpr const char* kDecisionCmd =
    "C7 44 24 28 FF FF FF FF 45 33 C9 44 89 4C 24 2C C7 44 24 30 00 00 FF FF 66 44 89 4C 24 34 44 88 4C 24 36 44 89 4C 24 38 4C 8D 05 "
    "?? ?? ?? ?? 4C 89 44 24 20 48 89 4C 24";
inline constexpr int kDecisionVtbl = 43;
inline constexpr const char* kDecisionDb = "48 8B 15 ?? ?? ?? ?? 49 8B C9 E8 79 51 00 00 48 89 43 20 48 83";
inline constexpr int kDecisionDbGlobal = 3;
// 宣战（2026-11-30，静态分析开发者控制台 declare_war 命令 sub_fe0690）：行动 action_declare_war（编号 0x2d7e，通用工厂）+0x20 / +0x24 双方，
//   战争目标对象 0x20 字节（虚表 0x257cbd8、+8 战争目标类型（库 0x333e160，项 +0x20 名字）、+0x10.. 整数）由 sub_90e0d0(&临时, 类型) 造，
//   sub_90e140(行动 +0x50, &临时) 拷进行动（只拷 +8..+0x1c，纯数据，无需析构）；校验读 行动 +0x58 = 类型，没有就报 SET_WAR_GOAL_NOT_SET。
//   【公平】控制台命令在攻方没有该宣战理由（casus belli）时会调 sub_76c740 白送一个——工具不做这一步，由游戏校验决定能不能宣战。
inline constexpr const char* kWarGoalCtor = "48 8B D6 48 8D 4D B0 E8 ?? ?? ?? ?? 90 48 8B 45 B8 48 8B 98 80 00 00 00";
inline constexpr int kWgCtorFn = 8;
inline constexpr const char* kWarGoalAssign = "48 8D 4B 50 48 8D 55 B0 E8 ?? ?? ?? ?? B9 28 00 00 00";
inline constexpr int kWgAssignFn = 9;
inline constexpr const char* kWarGoalDb = "4C 8B 3D ?? ?? ?? ?? 45 8B 77 64 45 85 F6";
inline constexpr int kWgDbGlobal = 3;
// 宣称星系（2026-11-30，静态分析）：命令虚表 0x2571430（0x30，NUM_CLAIMS / VALUE），界面 sub_11a7c10：+0x20 国家 ID、+0x24 星系 ID
//   （星系表 0x3341100，项 +8 = ID；界面取窗口 +0x330）、+0x28 宣称次数 1、+0x2c 玩家管理器 +0xc0。校验槽 0x40 = sub_794130 →
//   sub_794410(&cmd, 1, 原因)；界面用 sub_794410(&cmd, 1, 0) + sub_79a120 复制。撤销宣称是 0x2571378（CANNOT_REMOVE_CLAIMS_*，没做）。
inline constexpr const char* kClaimCmd =
    "C7 44 24 28 FF FF FF FF 33 D2 89 54 24 2C C7 44 24 30 00 00 FF FF 66 89 54 24 34 88 54 24 36 89 54 24 38 48 8D 0D ?? ?? ?? ?? "
    "48 89 4C 24 20 48 85 C0 75 0A C7 44 24 40 FF FF FF FF EB 07 8B 40 20 89 44 24 40 48 85 DB 75 0A C7 44 24 44 FF FF FF FF EB 07 "
    "8B 43 08 89 44 24 44 C7 44 24 48 01 00 00 00";
inline constexpr int kClaimVtbl = 38;
// 政策（2026-11-30，录制界面改经济政策 balanced → military + 读确认回调 sub_11a42b0）：命令虚表 0x2571d88，0x38 字节，
//   +0x20 政策对象（政策库 0x333e268 的项，+0x20 名字）、+0x28 选项对象（政策 +0x320 指针数组 / +0x328 容量 / +0x32c 个数，选项 +0x20 名字）、+0x30 国家 ID。
//   界面不校验直接 new 0x38 填好投递；校验槽 0x40 = sub_78c2d0（政策 / 选项 potential、选项 allow、sub_802fe0 能否改 = 冷却），不收集原因。
//   【已验证】录到的两个指针读内存 = economic_policy / economic_policy_military；economic_policy 是政策库第 19 项。改完 10 年内不能再改。
inline constexpr const char* kPolicyCmd =
    "45 33 C9 44 89 4B 0C C7 43 10 00 00 FF FF 66 44 89 4B 14 44 88 4B 16 44 89 4B 18 4C 8D 05 ?? ?? ?? ?? 4C 89 03 48 89 43 20 "
    "48 89 4B 28 89 53 30";
inline constexpr int kPolicyCmdVtbl = 30;
// 政策库全局：命令反序列化里按名字读政策（0x78c506）
inline constexpr const char* kPolicyDb = "48 8B 15 ?? ?? ?? ?? 48 8B C8 E8 ?? ?? ?? ?? 48 89 47 20 48 83 C4 20 5F";
inline constexpr int kPolicyDbGlobal = 3;
// 法令：界面 sub_16d2310 按"国家 +0x2c78 已启用列表（32 字节一项，+0x10 法令类型）里有没有"选启用或取消。
//   启用（虚表 0x2571fb0）/ 取消（虚表 0x2571e40）：+0x20 PdxString 法令键（= 法令对象 +0x90 → +0x20 的名字）、+0x50 国家 ID。
//   校验槽 0x40（sub_78b710 / sub_78bc90，后者报 EDICT_LOCK_IN_PERIOD_REMAINING）、克隆槽 0x60（sub_79b250 / sub_79b170）。
//   取消前界面还调 sub_4e2610(法令类型, 国家)，返回 ≥0 就不取消（锁定期内）。
inline constexpr const char* kEdictActivateCmd =
    "4C 39 40 10 0F 84 ?? ?? ?? ?? 48 83 C0 20 48 3B C1 75 ?? 8B 5B 20 49 C7 C0 FF FF FF FF 44 89 45 A8 33 C0 89 45 AC C7 45 B0 "
    "00 00 FF FF 66 89 45 B4 88 45 B6 89 45 B8 48 8D 0D ?? ?? ?? ?? 48 89 4D A0";
inline constexpr int kEaVtbl = 0x3a;
inline constexpr const char* kEdictCancelCmd =
    "48 8B D3 49 8B C8 E8 ?? ?? ?? ?? 85 C0 79 ?? 8B 5B 20 49 C7 C0 FF FF FF FF 44 89 45 A8 33 C0 89 45 AC C7 45 B0 00 00 FF "
    "FF 66 89 45 B4 88 45 B6 89 45 B8 48 8D 0D ?? ?? ?? ?? 48 89 4D A0";
inline constexpr int kEcVtbl = 0x36;
// 法令"对本国显示"：启用校验 sub_78b710 只查 allow（sub_4e1900）+ 花费，不查 potential——【实测】蜂巢 / 机械 / DLC 专用法令
// 它都说能启用。界面法令列表（sub_13b8df0）和 AI（sub_cdef60）都先过 sub_4e1760(法令, &作用域) 和 sub_4e1af0(法令, &作用域)
// （后者查前置列表 法令+0x4f0 和条件块 法令+0x4e0）。作用域对象 ≥0x170 字节：构造 sub_427f70、析构 sub_2cec40，
// 构造后 +8 = 4（国家作用域，qword）、+0x10 = 国家 ID、+0x14 / +0x1c = 0（照 sub_50ef20 / 0x13b8e9a）。
inline constexpr const char* kEdictShown =
    "41 8B 44 24 08 48 C7 44 24 68 04 00 00 00 89 44 24 70 4C 89 7C 24 74 4C 89 7C 24 7C 48 8D 54 24 60 48 8B CF E8 ?? ?? ?? ?? "
    "84 C0 0F 84 ?? ?? ?? ?? 48 8D 54 24 60 48 8B CF E8 ?? ?? ?? ??";
inline constexpr int kEsShownA = 0x25;
inline constexpr int kEsShownB = 0x3a;
inline constexpr const char* kScopeCtor = "48 8D 4C 24 60 E8 ?? ?? ?? ?? 90 48 8B 05 ?? ?? ?? ?? 48 8B 58 58 48 63 40 64 4C 8D 2C C3";
inline constexpr int kScFn = 0x06;
inline constexpr const char* kScopeDtor = "48 85 F6 74 ?? 48 8B D3 E8 ?? ?? ?? ?? 90 48 8D 4D 80 E8 ?? ?? ?? ?? 40 0F B6 C7 EB ?? 32 C0";
inline constexpr int kSdFn = 0x13;
// 法令库（首项 evacuation_protocols，183 项；peek.py 核对）：启用校验 sub_78b710 里 mov rax,[rip+]
inline constexpr const char* kEdictDb = "48 8B 05 ?? ?? ?? ?? 33 FF 44 8B 78 64 45 85 FF 7E ??";
inline constexpr int kEdGlobal = 0x03;

// ---------------- 领袖招募（2026-11-30，静态分析） ----------------
// 招募确认框回调 sub_11a6fc0（"RECRUIT_LEADER_*" 对话框 sub_11a6500）：有指派目标时投"招募并指派"（虚表 0x2572808），
// 否则投"只招募"（虚表 0x25728c0，0x28 字节：+0x20 国家 ID、+0x24 领袖 ID）。投递前界面还查：领袖表项 +0x18 子对象 vtbl[8]（有效）、
// sub_7fffd0(国家对象, 领袖表项, 0)（能否招募）。领袖表 0x33410c8（项 +0x20 = ID）。领袖池 = 存档里 country=本国、
// 但不在 owned_leaders 里的领袖（recruitment_date 0.01.01）。校验槽 0x40（sub_789cd0）、克隆槽 0x60。
inline constexpr const char* kLeaderRecruit =
    "48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 8B C3 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 4C 8B 7C C8 08 4D 85 FF "
    "74 ?? 41 39 5F 20 74 ?? 4C 8B 3D ?? ?? ?? ?? 49 8D 4F 18 48 8B 01 FF 50 08 84 C0 74 ?? 45 33 C0 49 8B D7 48 8B CF E8 ?? ?? "
    "?? ?? 84 C0 74 ?? B9 28 00 00 00 E8 ?? ?? ?? ?? 48 89 45 30 C7 40 08 FF FF FF FF 44 89 60 0C C7 40 10 00 00 FF FF 66 C7 40 "
    "14 00 00 C6 40 16 00 44 89 60 18 48 8D 0D ?? ?? ?? ?? 48 89 08";
inline constexpr int kLrTable = 0x03;
inline constexpr int kLrCanRecruit = 0x50;
inline constexpr int kLrVtbl = 0x89;
// 解雇领袖（2026-11-30，静态；大臣报凝聚力被领袖维护费吃光）：命令虚表 0x2572750（0x28 字节）：+0x20 国家、+0x24 领袖 ID。
//   界面投递 sub_10fdb10（堆上 new → 填头 → PostCommand(cmd, 0)）；tooltip 处 sub_1100d10 调校验 sub_78a3c0(&cmd, 原因 PdxString*)
//   （"DISMISS_LEADER_COST" / "CAN_NOT_AFFORD_DISMISSING_LEADER"）。执行 sub_78a240：按领袖算解雇花费 → sub_8dc7f0 扣资源 →
//   领袖 +0xb80 |= 0x10 → sub_999510(领袖, 1) 移除。克隆槽 0x60 = sub_79b5c0（new 0x28）。下面特征码在界面投递处，+0x20 = 虚表 rel32。
inline constexpr const char* kLeaderDismiss =
    "C7 43 08 FF FF FF FF 33 D2 89 53 0C C7 43 10 00 00 FF FF 66 89 53 14 88 53 16 89 53 18 48 8D 05 ?? ?? ?? ?? 48 89 03 B8 FF FF FF FF "
    "89 43 20 48 85 C9 75 04 8B C8 EB 03 8B 49 20 89 4B 20 89 43 24 48 85 FF 74 03 8B 47 20 89 43 24 33 D2 48 8B CB 48 8B 5C 24 38 48 83 C4 20 5F E9";
inline constexpr int kLdVtbl = 0x20;

// 银河议会（2026-11-30，静态；docs/command_catalog.md）。命令都是"公共头 + 字段"，校验槽 0x40 带原因 PdxString，克隆槽 0x60。
//   投票（表决中的决议）：虚表 0x25a0880，0x30 字节：+0x20 决议 ID（存档 resolution 的键）、+0x24 国家、+0x28 票：0 支持 / 1 反对 /
//     2 弃权（校验 sub_b9b9e0 按 0/1/2 分别查 ALREADY_SUPPORTING / ALREADY_OPPOSING / ALREADY_ABSTAINING）、+0x2c u8 0。
//     界面 sub_1093650 / sub_1093740 / sub_1093830 三个按钮只差 +0x28 = 0 / 1 / 2；决议取自议会对象（[0x3340908]+0x550）+0x2d0。
//   提案队列表态：支持 0x25a0938、反对 0x25a09f0、弃权 0x259ffd8（校验查 ALREADY_ABSTAINING），0x30 字节：+0x20 决议 ID、
//     +0x24 国家、+0x28 u8 0。界面 sub_10a02e0 按钮类型 switch。
//   提新决议：虚表 0x25a0598，0x38 字节：+0x20 决议类型定义指针（标准数据库，全局 0x333e558，281 条）、+0x28 国家、
//     +0x2c 目标 {u32 国家 ID, u8 ?}，无目标 = {0xFFFFFFFF, 0}（AI 投递处 sub_cf3550 这么填）。界面 sub_10a19e0。
inline constexpr const char* kGcProposalCmds =
    "C7 45 D8 FF FF FF FF 33 DB 89 5D DC C7 45 E0 00 00 FF FF 66 89 5D E4 88 5D E6 89 5D E8 48 8D 05 ?? ?? ?? ?? 48 89 45 D0 8B 47 08 "
    "89 45 F0 4D 85 C0 75 ?? BF FF FF FF FF 89 7D F4 EB ?? 41 8B 40 20 89 45 F4 88 5D F8 33 D2 48 8D 4D D0 E8 ?? ?? ?? ?? 84 C0 0F 84 "
    "?? ?? ?? ?? 48 8D 4D D0 E8 ?? ?? ?? ?? E9 ?? ?? ?? ?? C7 45 D8 FF FF FF FF 33 DB 89 5D DC C7 45 E0 00 00 FF FF 66 89 5D E4 88 5D "
    "E6 89 5D E8 48 8D 05 ?? ?? ?? ?? 48 89 45 D0 8B 47 08 89 45 F0 4D 85 C0 75 ?? BF FF FF FF FF 89 7D F4 EB ?? 41 8B 40 20 89 45 F4 "
    "88 5D F8 33 D2 48 8D 4D D0 E8 ?? ?? ?? ?? 84 C0 0F 84 ?? ?? ?? ?? 48 8D 4D D0 E8 ?? ?? ?? ?? E9 ?? ?? ?? ?? C7 45 D8 FF FF FF FF "
    "33 DB 89 5D DC C7 45 E0 00 00 FF FF 66 89 5D E4 88 5D E6 89 5D E8 4C 8D 3D ?? ?? ?? ??";
inline constexpr int kGcSupportVtbl = 0x20;
inline constexpr int kGcOpposeVtbl = 0x88;
inline constexpr int kGcAbstainVtbl = 0xf0;
inline constexpr const char* kGcVote =
    "C7 44 24 28 FF FF FF FF 33 D2 89 54 24 2C C7 44 24 30 00 00 FF FF 66 89 54 24 34 88 54 24 36 89 54 24 38 48 8D 05 ?? ?? ?? ?? "
    "48 89 44 24 20 48 85 C9 75 ?? C7 44 24 40 FF FF FF FF EB ?? 8B 41 08 89 44 24 40 4D 85 C9 75 ?? C7 44 24 44 FF FF FF FF EB ?? "
    "41 8B 41 20 89 44 24 44 89 54 24 48 88 54 24 4C 33 D2 48 8D 4C 24 20";
inline constexpr int kGcVoteVtbl = 0x26;
inline constexpr const char* kGcPropose =
    "48 8B 8B 98 00 00 00 48 8B 93 90 00 00 00 C7 45 C8 FF FF FF FF 33 FF 89 7D CC C7 45 D0 00 00 FF FF 66 89 7D D4 40 88 7D D6 "
    "89 7D D8 48 8D 35 ?? ?? ?? ?? 48 89 75 C0 48 89 55 E0 48 85 C0 75 ?? C7 45 E8 FF FF FF FF EB ?? 8B 40 20 89 45 E8 48 89 4D EC";
inline constexpr int kGcProposeVtbl = 0x2f;
// 决议类型数据库全局：提案命令读档处（sub_b9a540 附近）"mov rdx,[rip+] ; call 查找 ; mov [rbx+20h],rax"。
inline constexpr const char* kResolutionDb =
    "40 5B E9 ?? ?? ?? ?? 48 8D 51 28 49 8B C9 48 83 C4 40 5B E9 ?? ?? ?? ?? 48 8B 15 ?? ?? ?? ?? 49 8B C9 E8 ?? ?? ?? ?? 48 89 43 20 "
    "48 83 C4 40 5B";
inline constexpr int kRdGlobal = 0x1b;
// Federation law database global (2026-12-28, static + live): slot 0x20 of action_vote_for_federation_law (vtable 0x25ab050, action
//   id 0x4135, sub_adc6f0) reads token 0x3dc8 and resolves the law key with "mov rdx,[rip+db]; call sub_af9720; mov [rbx+50h],rax".
//   peek.py dbscan on the live game: 76 entries, first centralization_minimal.
inline constexpr const char* kFedLawDb =
    "41 81 F8 C8 3D 00 00 74 ?? 48 83 C4 20 5B E9 ?? ?? ?? ?? 48 8B 15 ?? ?? ?? ?? 48 8B C8 E8 ?? ?? ?? ?? 48 89 43 50";
inline constexpr int kFlGlobal = 0x16;

// Subject agreement presets (2026-12-30, static; 1 hit each on 4.6.2). kPresetDefault = the first offered preset for (db, subject id,
//   overlord id); its call at +0x41 is the preset's potential check. kPresetDefaultUse = the subjugation screen reading the preset
//   database global and calling it. kAgreementTermsAssign = operator= of the agreement terms object.
inline constexpr const char* kPresetDefault =
    "48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 41 56 41 57 48 83 EC 20 33 F6 41 8B D8 8B FA 48 8B E9 39 71 64 7E ?? 44 8B F6 "
    "66 0F 1F 44 00 00 48 8B 45 58 44 8B C3 8B D7 4D 8B 3C 06 49 8B CF E8 ?? ?? ?? ?? 84 C0 74 ??";
inline constexpr int kPdPotential = 0x41;
inline constexpr const char* kPresetDefaultUse =
    "44 8B C3 8B D7 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8D 90 80 00 00 00 48 8D 4D 07 E8 ?? ?? ?? ??";
inline constexpr int kPuDb = 0x08;
inline constexpr int kPuCall = 0x0d;
inline constexpr const char* kAgreementTermsAssign =
    "48 89 5C 24 08 57 48 83 EC 20 48 8B FA 48 8B D9 48 3B CA 0F 84 ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8D 57 18 48 8D 4B 18 E8 ?? ?? ?? ?? "
    "48 8B 47 70 48 8D 8B 90 00 00 00 48 89 43 70 8B 47 78 89 43 78";

// 物种权利（2026-11-30，静态）：命令虚表 0x25712c0（"Country %u setting species command %s"），0xf8 字节：+0x20 国家、+0x24 物种 ID、
//   +0x28 权利设置对象（0xc8：构造 sub_430b80、复制 sub_431680(dst, src, 1, 0)；+0x10..+0x50 九个当前类型定义指针，+0x58..+0x98 九个
//   former_*，+0xa0 物种，+0xa4.. 八个 last_changed 日期）、+0xf0 u8（界面 0 / AI 1）。界面投递 sub_165b580：权利模块 = 国家 +0x2f30
//   （虚表 +0x88 判可用，否则全局默认 0x333fae8），当前设置 = sub_8d3b90(模块, 物种)。**校验 sub_792d30 只查国家 / 模块 / 物种存在，
//   不查各权利类型的 potential / allow**（执行 sub_792e30 也不查）——条件由界面把关，所以 Python 侧自己查。
inline constexpr const char* kSpeciesRightsUi =
    "48 8B 1D ?? ?? ?? ?? 41 F6 85 3C 05 00 00 01 0F 84 ?? ?? ?? ?? 49 8B D5 48 8B CB E8 ?? ?? ?? ?? 84 C0 0F 85 ?? ?? ?? ?? 49 8B D5 "
    "48 8B CB E8 ?? ?? ?? ?? 48 89 45 77 49 8B CD E8 ?? ?? ?? ?? 4C 3B E8 74 ?? 49 8B CD E8 ?? ?? ?? ?? 48 8B F8 48 8D 48 08 48 8B 11 "
    "FF 52 08 84 C0 74 ?? 48 8B D7 48 8B CB E8 ?? ?? ?? ?? 84 C0 74 ?? 4C 8D 45 67 48 8B D7 48 8B CB E8 ?? ?? ?? ?? 48 89 45 77 B9 F8 "
    "00 00 00 E8 ?? ?? ?? ?? 48 8B F8 48 89 45 7F C7 40 08 FF FF FF FF 33 C0 89 47 0C C7 47 10 00 00 FF FF 66 89 47 14 88 47 16 89 47 "
    "18 48 8D 05 ?? ?? ?? ?? 48 89 07 C7 47 20 FF FF FF FF 41 8B 44 24 20 89 47 20 C7 47 24 FF FF FF FF 41 8B 45 10 89 47 24 48 8D 4F "
    "28 E8 ?? ?? ?? ?? C6 87 F0 00 00 00 00 45 33 C9 41 B0 01 48 8B 55 77 48 8D 4F 28 E8 ?? ?? ?? ?? 33 D2 48 8B CF";
inline constexpr int kSrDefaultModule = 0x03;
inline constexpr int kSrGetSettings = 0x2f;  // sub_8d8ea0(module, sp): category default only (founder / secondary / other)
// 2026-12-22 (static, disassembly): the real per-species lookup is sub_8d8990(module, sp, uint8_t* explicit_out) at the same
//   match's third call: invalid -> +0x1b0; species+0x53c bit0 clear -> global default +0x1b0; bit3 + base -> recurse on base;
//   founder +0x20; secondary +0xe8; map lookup sub_8d9ad0 -> own entry; else sub_8d8ea0 with explicit=0. AI builder 0xcf23d0 uses it too.
inline constexpr int kSrGetSpecies = 0x77;
inline constexpr int kSrVtbl = 0xb0;
inline constexpr int kSrCtor = 0xd9;
inline constexpr int kSrCopy = 0xf3;
// 物种表（ID 在 +0x10）：命令校验 sub_792d30 里
// 4.6.2: the country object grew by 0x40 above ~+0x2f00: the species-rights module pointer moved from country+0x2f30 to
// country+0x2f70. Both displacements are wildcarded; kStRightsModuleOff reads the offset from the match.
inline constexpr const char* kSpeciesTbl =
    "48 8B 8B ?? ?? 00 00 48 8B 01 FF 90 88 00 00 00 84 C0 74 ?? 48 8B 8B ?? ?? 00 00 EB ?? 48 8B 0D ?? ?? ?? ?? 48 8B 01 FF 90 88 00 "
    "00 00 84 C0 74 ?? 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 47 24 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 8B 42 18 48 03 "
    "C9 48 8B 4C C8 08 48 85 C9 74 ?? 44 39 41 10 74 ??";
inline constexpr int kStTbl = 0x34;
inline constexpr int kStRightsModuleOff = 0x03;  // mov rcx,[rbx+disp32]  country -> species rights module (0x2f30 -> 0x2f70 on 4.6.2)
inline constexpr int kStRightsModuleOff2 = 0x17; // second read of the same field (must match)
// 公民身份类型数据库（标准布局，15 条）：sub_431980 开头
inline constexpr const char* kCitizenshipDb =
    "48 89 5C 24 08 48 89 74 24 10 57 48 83 EC 20 4C 8B 0D ?? ?? ?? ?? 48 8B D9 49 83 C1 50 E8 ?? ?? ?? ?? 48 8B 73 10 48 8B C8 48 8B "
    "F8 48 8B 10";
inline constexpr int kCdGlobal = 0x12;

// 发起谍报行动（2026-11-30，【已录制】界面 Espionage → Gather Information → Launch，录到 1 条命令）：虚表 0x2615340，0x78 字节。
//   构造 sub_1ed15f0(cmd, 国家, 间谍网 ID, 行动类型, &资产向量, &目标, 自动开始)：+0x20 行动类型定义指针（数据库全局 0x333e3e0，31 条）、
//   +0x28 资产向量（虚表 0x24d32d0，空 = 全 0）、+0x40 国家、+0x44 间谍网 ID（存档 spy_networks 的键）、+0x48 目标对象（虚表 0x2548908）：
//   +0x50 qword 4（= 国家类目标）、+0x58 目标国家 ID、+0x5c..+0x6b 0、+0x6c -1；+0x74 u8"准备好就开始"。校验槽 0x40 = sub_1ed18f0，
//   克隆槽 0x60 = sub_144d9a0（new 0x78）。录到：+0x40 = 0、+0x44 = 136、+0x58 = 234881036（Commonwealth of Man）、+0x74 = 0。
inline constexpr const char* kEspOpCtor =
    "C7 41 08 FF FF FF FF 33 ED 89 69 0C C7 41 10 00 00 FF FF 66 89 69 14 40 88 69 16 89 69 18 48 8D 05 ?? ?? ?? ?? 48 89 01 4C 89 49 20 "
    "48 83 C1 28 48 8D 05 ?? ?? ?? ?? 48 89 01 48 89 69 08 48 89 69 10 48 8B 44 24 58 44 8B 48 14 4C 8B 40 08 33 D2 E8 ?? ?? ?? ?? 89 5E "
    "40 89 7E 44 48 8D 05 ?? ?? ?? ?? 48 89 46 48 48 89 6E 50 89 6E 58 48 89 6E 5C 48 89 6E 64";
inline constexpr int kEoCmdVtbl = 0x21;
inline constexpr int kEoVecVtbl = 0x33;
inline constexpr int kEoTargetVtbl = 0x5f;
// 谍报行动类型数据库（标准布局）
inline constexpr const char* kEspOpDb =
    "48 8B C4 48 89 58 18 48 89 68 20 48 89 50 10 48 89 48 08 56 57 41 54 41 56 41 57 48 83 EC 50 48 8B 35 ?? ?? ?? ?? 48 8B 52 48 33 DB "
    "89 58 A8 0F 57 C0 F3 0F 7F 40 B0 48 89 58 C8";
inline constexpr int kEodGlobal = 0x22;

// 建巨构（2026-11-30，【已录制】UNS Yukon 在 Procyon IV 建 Habitat Central Complex）：命令虚表 0x259a2e8，0x50 字节：
//   +0x20 排队方式（2 = 普通下令，sub_1152bb0 按 Shift 给 0/1/2）、+0x28 舰队 ID 向量（虚表 0x24d32d0）、+0x40 国家、
//   +0x48 巨构实体（0x5d8）。实体由 sub_e117f0(实体, 巨构类型, 星球对象, 0) 构造：+0x30 类型、+0x40/+0x48 星球坐标 ×100000（int64）、
//   +0x58 星系、+0x60 星球 ID（录到 −4427865 / −19020105 / 34 / 408）。命令复制（sub_b59010）用实体虚表 +0x100 深拷贝实体，
//   析构顺带删实体。巨构类型数据库全局 0x333e2d0（173 条）。
// 4.6.2: the entity's type token written to +0x18 went from 0x37e5 to 0x37e6 (token IDs shifted by one); wildcarded.
inline constexpr const char* kMegaEntityCtor =
    "48 89 5C 24 10 48 89 74 24 18 48 89 4C 24 08 57 48 83 EC 20 41 8B F9 49 8B D8 48 8B F1 48 8B 05 ?? ?? ?? ?? 48 89 41 08 66 C7 41 "
    "10 00 01 C7 41 12 FF FF FF FF C7 41 18 ?? ?? 00 00 C7 41 1C FF FF FF FF C6 41 20 00 48 8D 05 ?? ?? ?? ?? 48 89 01 B8 FF FF 00 00 "
    "66 89 41 28 48 89 51 30 49 8D 48 20 48 8B 01 FF 50 08";
// 命令复制构造的尾部 + 析构开头（含命令虚表 lea）
inline constexpr const char* kMegaCmdVtbl =
    "FF 50 38 84 C0 74 ?? 48 8B 4F 48 48 8B 01 FF 90 00 01 00 00 EB ?? 48 8B 05 ?? ?? ?? ?? 48 89 43 48 48 8B C3 48 8B 5C 24 38 48 83 "
    "C4 20 5F C3 CC CC CC CC CC CC CC CC CC CC CC 40 53 48 83 EC 20 48 8B D9 48 8D 05 ?? ?? ?? ?? 48 89 01 48 8B 49 48 48 8B 01";
inline constexpr int kMcVtbl = 0x46;
// 巨构类型数据库：sub_792170（存档读巨构类型）里
// 4.6.2: the third save-token ID went from 0x3cf7 to 0x3cf8; wildcarded. The "75 ??" (jne) after it keeps the sibling
// parser (same shape with "74 ??") out. kMdGlobal unchanged.
inline constexpr const char* kMegaDb =
    "48 8B C2 48 8B D9 41 83 F8 41 74 ?? 41 81 F8 E1 00 00 00 74 ?? 41 81 F8 ?? ?? 00 00 75 ?? 48 8D 51 20 48 8B C8 48 83 C4 20 5B E9 "
    "?? ?? ?? ?? 48 8B 15 ?? ?? ?? ?? 48 8B C8 E8 ?? ?? ?? ?? 48 89 43 28 48 83 C4 20 5B";
inline constexpr int kMdGlobal = 0x32;

// 防守方设定战争目标（2026-12-01，静态）：宣战对话框 "Set War Goal" → 命令虚表 0x25963f0，0x48 字节：+0x20 国家、+0x24 战争 ID、
//   +0x28 战争目标对象（0x20：虚表 0x257cbd8、+8 类型、+0x10/+0x14/+0x18 默认值、+0x1c u16；= sub_90e0d0(对象, 类型)）。
//   界面 sub_1247510（战争 ID 在界面 +0x458，目标对象在 +0x480）；校验 sub_af9e90 原因文本：SET_WAR_GOAL_NOT_MAIN_DEFENDER /
//   SET_WAR_GOAL_ALREADY_SET / SET_WAR_GOAL_NOT_SET；复制 sub_afb5a0。
inline constexpr const char* kSetWarGoalUi =
    "C7 47 08 FF FF FF FF 33 D2 89 57 0C C7 47 10 00 00 FF FF 66 89 57 14 88 57 16 89 57 18 48 8D 05 ?? ?? ?? ?? 48 89 07 89 4F 20 "
    "89 5F 24 48 8D 05 ?? ?? ?? ?? 48 89 47 28 48 8B 86 88 04 00 00 48 89 47 30 8B 86 90 04 00 00 89 47 38 8B 86 94 04 00 00 89 47 3C";
inline constexpr int kSwgVtbl = 0x20;

// 局势（situation）换做法（2026-12-01，静态）：命令虚表 0x2570e70，0x58 字节：+0x20 局势 ID（存档 situations.situations 的键）、
//   +0x28 做法名 PdxString（0x30，如 "deficit_approach_invest_in_crystal_producers"）。没有国家字段（按发送方）。
//   构造 sub_797e80(cmd, 局势 ID, &做法名)；界面 sub_1700e60（局势表 0x3340f80，项 +8 = ID）；校验 sub_798000(cmd, 原因)。
inline constexpr const char* kSituationApproach =
    "48 89 5C 24 10 4C 89 44 24 18 48 89 4C 24 08 55 56 57 48 83 EC 20 49 8B F8 48 8B D9 49 C7 C0 FF FF FF FF 44 89 41 08 33 ED 89 69 "
    "0C C7 41 10 00 00 FF FF 66 89 69 14 40 88 69 16 89 69 18 48 8D 05 ?? ?? ?? ?? 48 89 01 89 51 20";
inline constexpr int kSaVtbl = 0x41;

// 指派领袖（虚表 0x25abb28，0x38 字节）：+0x20 领袖 ID、+0x24 岗位（16 字节，同领袖对象 +0x110 的"当前位置"结构）、+0x34 = 1。
//   岗位结构【已验证，peek.py 读内存对照存档 location】：+0 u8 类型（0 无 / 1 planet / 2 ship / 3 army / 4 empire /
//   7 spy_network / 8 first_contact_system）、+4 u32 任务（10 = none；1 harm_relations、5 first_contact、8 spy_network）、
//   +8 u32 目标 ID（ship = 船 ID：舰队指挥官挂在旗舰上，科学家挂在科学船上；planet = 存档里是殖民地 ID）、+0xc u32 位置（0）。
//   界面 sub_14404e0（0x1440532 处）在堆上组装后直接 PostCommand；校验槽 0x40 = sub_1ec2e20（领袖有效、岗位有效、不是原岗位…）。
inline constexpr const char* kLeaderAssign =
    "B9 38 00 00 00 E8 ?? ?? ?? ?? 48 8B C8 48 89 44 24 30 33 D2 C7 40 08 FF FF FF FF 89 50 0C 66 89 50 10 C7 40 12 FF FF 00 00 "
    "88 50 16 89 50 18 48 8D 05 ?? ?? ?? ?? 48 89 01 8B 43 20 89 41 20";
inline constexpr int kLaVtbl = 0x32;

// ---------------- 外交：答复对方提案（2026-11-30，静态分析；没有样本，实投未测） ----------------
// 答复命令虚表 0x2596280（0x30 字节）：+0x20 u64 提案键、+0x28 u8 1 接受 / 0 拒绝。界面 sub_12b1f00（接受）/ sub_12b1f80（拒绝）；
// 关掉通知时 sub_3c1d10 自动投"拒绝"。待答复对象：sub_7cc750(国家对象, 键) 在国家对象的两张表里找 +0x30 == 键 的对象——
//   表 A：国家 +0x1e00 数组（48 字节一项，+8 对象指针），条数 +0x1e0c；表 B：国家 +0x1dd0（16 字节一项，+8 对象指针），条数 +0x1ddc。
//   对象 +0x28 = 状态（sub_3c1d10 只在 ==1 时投答复）、+0x30 = 键（低 32 位是对方国家 ID）。偏移在运行时从 sub_7cc750 的指令里读。
inline constexpr const char* kDiploAnswer = "B9 30 00 00 00 E8 ?? ?? ?? ?? 48 8B 93 F0 04 00 00 48 8D 0D ?? ?? ?? ??";
inline constexpr int kDaVtbl = 0x14;  // 两处（接受 / 拒绝）字节相同，取第一处，虚表相同
inline constexpr const char* kDiploPending = "39 51 20 74 ?? 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B F8 48 85 C0";
inline constexpr int kDpFn = 0x0d;    // call sub_7cc750

// 发外交提案（2026-11-30，静态分析：控制台 peace 命令 sub_fe0b70，"Posted Peace Offer Command"）：
//   行动对象 = sub_acb620(行动编号)（所有外交行动的工厂，按编号 switch）；行动 vtbl[0xa8](行动, 对方国家表项) 设接收方、
//   vtbl[0xb0](行动, 我方国家对象) 设发起方，行动 +0x64 = 0；然后命令（虚表 0x2596110，0x28 字节）+0x20 = 行动 → PostCommand。
//   行动编号是代码里写死的常量，注册处形如 "lea r8,[\"action_offer_peace\"]; mov edx, 0x2d7f"（sub_185940）——运行时按名字找。
inline constexpr const char* kDiploPropose =
    "BD 01 00 00 00 89 6C 24 20 B9 ?? ?? ?? ?? E8 ?? ?? ?? ?? 4C 8B F0 48 8B 05 ?? ?? ?? ?? 49 8B 0E 4C 8B 89 A8 00 00 00 48 8B "
    "15 ?? ?? ?? ?? 48 85 D2 74 ?? 48 8B 80 50 03 00 00 44 8B 40 04 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B "
    "42 18 48 8B 54 C8 08 48 85 D2 74 ?? 44 39 42 20 74 ?? 48 8B 15 ?? ?? ?? ?? 49 8B CE 41 FF D1 49 8B 06 48 8B 98 B0 00 00 00 "
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B D0 49 8B CE FF D3 41 89 76 64";
inline constexpr int kDprFactory = 0x0f;
inline constexpr int kDprCountryTbl = 0x2a;
inline constexpr const char* kDiploCmd =
    "41 89 76 64 B9 28 00 00 00 E8 ?? ?? ?? ?? 48 89 44 24 60 C7 44 24 20 03 00 00 00 C7 40 08 FF FF FF FF 89 70 0C C7 40 10 00 "
    "00 FF FF 66 C7 40 14 00 00 C6 40 16 00 89 70 18 48 8D 0D ?? ?? ?? ?? 48 89 08 48 89 74 24 60";
inline constexpr int kDcVtbl = 0x3c;

// 是否在战争中（2026-11-30）：触发器 is_at_war 的求值函数 sub_1b03010：国家 = sub_425db0(作用域)，
// "cmp dword [国家 + 0x303c], 0" → 不为 0 就是在打仗（+0x303c 是战争列表条数，列表数据推测在 +0x3030）。偏移在运行时读指令。
inline constexpr const char* kAtWarEval =
    "48 83 EC 28 4C 8B C1 48 8B CA E8 ?? ?? ?? ?? 83 B8 ?? ?? ?? ?? 00 0F 95 C0 41 3A 80 20 02 00 00 0F 94 C0";
inline constexpr int kAwCount = 0x11;
// 求和（2026-11-30，战争中）：通用工厂造的求和行动缺战争 ID（+0x60），校验报 "We are not at war"。界面战争页 sub_11195f0 用
// sub_1119470(视图, &命令, 对方国家)：读 视图+0x3d8 = 战争 ID（在战争表 0x3341018 查），sub_ad1000 按战争算条款，造好求和行动
// （虚表 0x25946d8）装进命令 0x2596110（+0x20 行动）。界面接着：行动 vtbl[0x58](行动, 0, 原因) 校验 → 新命令 +0x20 = 行动 vtbl[0x78]()
// （克隆）→ PostCommand → 删原件 vtbl[0](行动, 1)。工具伪造一个只有 +0x3d8 的"视图"；+0x3d8 在运行时从 sub_1119470 的指令里读。
inline constexpr const char* kPeaceBuilder = "48 83 EC 50 48 8B F1 44 8B 81 F0 02 00 00 48 8D 54 24 20 E8 ?? ?? ?? ??";
inline constexpr int kPbFn = 0x14;
// 海军容量上限（2026-11-30）：sub_80e540(国家对象, &int64 结果, 0)，顶栏 tooltip（sub_161cb50 "NAVAL_CAPACITY_VAL"）就用它。
// 存档里只有已用量（used_naval_capacity）；上限是按修正实时算的，不存字段（在国家对象里搜不到 50）。
inline constexpr const char* kNavalCapMax = "45 33 C0 48 8D 95 90 00 00 00 49 8B CE E8 ?? ?? ?? ?? 4C 8B C8 48 8D 15 ?? ?? ?? ??";
inline constexpr int kNcmFn = 0x0e;

// ---------------- 舰队：移动 / 合并（2026-11-29，静态分析 + 录制样本） ----------------
// 移动命令（虚表 0x259aa38，0x48 字节；录到过）。星球右键菜单 sub_10553c0 的"移动到"分支（0x1056eb6）在栈上组装：
//   +0x20 舰队 ID（舰队表 0x333e920，项 +0x30 = ID）；+0x28 目标 ID、+0x2c 目标类型（1 = 星球；AI 移动也全用 1）、
//   +0x30 有无坐标（0）、+0x38 坐标；+0x40 追加到指令队列（=0 时执行函数 sub_b4d660 先清空旧指令）；+0x41 另一输入状态（填 0）。
//   校验 sub_b4d990(&cmd, 0)（只查舰队状态，不查目标）；克隆 = 虚表槽 0x60（sub_b66970）；然后 PostCommand。
inline constexpr const char* kFleetMoveCmd =
    "89 4D 10 89 55 18 C6 45 1C 01 44 88 4D 20 88 45 30 88 5D 31 48 8D 05 ?? ?? ?? ?? 48 89 45 F0 33 D2 48 8D 4D F0 E8 ?? ?? "
    "?? ??";
inline constexpr int kFmVtbl = 0x17;      // lea rax,[rip+]  移动命令虚表
inline constexpr int kFmValidate = 0x26;  // call sub_b4d990
// 舰队表：移动命令校验开头 mov rdx,[rip+]（5 处相同函数开头，取第一处，全局都是 0x333e920）
inline constexpr const char* kFleetTbl =
    "40 53 48 83 EC 20 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 41 20 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 8B 42 18 "
    "48 03 C9 48 8B 5C C8 08 48 85 DB 74 ?? 44 39 43 30 74 ??";
inline constexpr int kFtGlobal = 0x09;
// 合并命令（虚表 0x259a8c8，0x48 字节）。界面 sub_1154d40 在堆上组装：+0x20 国家 ID；+0x28 舰队 ID 列表
// （CVector<u32>：+0x28 虚表 0x24d32d0、+0x30 数据、+0x38 容量、+0x3c 条数，用 sub_21c390(&列表, 0, 数据, 条数) 赋值）；
// +0x40 / +0x41 两个标志（界面填 0）。校验 = 虚表槽 0x40（sub_b56060：FLEET_MERGE_INVALID_COUNTRY / _FLEET / 正在解散 / 正在升级），
// 不过就用虚表槽 0（析构，flags=1）删掉；过了就 PostCommand。执行 sub_b55f00 把列表里的舰队按 fleet+0x1280 分两组合并。
// 两处完全相同的界面代码（0x1154d6e / 0x115549e），取第一处。
inline constexpr const char* kFleetMergeCmd =
    "C7 43 08 FF FF FF FF 45 33 C0 44 89 43 0C C7 43 10 00 00 FF FF 66 44 89 43 14 44 88 43 16 44 89 43 18 48 8D 05 ?? ?? ?? ?? "
    "48 89 03 B8 FF FF FF FF 89 43 20 48 85 D2 74 ?? 8B 42 20 89 43 20 48 8D 4B 28 48 8D 05 ?? ?? ?? ?? 48 89 01 4C 89 41 08 4C "
    "89 41 10 44 8B 4F 1C 4C 8B 47 10 33 D2 E8 ?? ?? ?? ??";
inline constexpr int kFgVtbl = 0x25;
inline constexpr int kFgVecVtbl = 0x46;
inline constexpr int kFgVecAssign = 0x60;

// Fleet Stop button (2026-12-29, static; minister 2247.10: a constructor stuck on automate_fleet_order with no way out).
// Loc STOP / STOP_DESC "Stop and remove all actions for selected fleets", GFX_fleet_order_button_stop. The fleet-order
// button class (vtable 0x25f3548; tooltip slot sub_115dd40, icon sub_115e0b0) executes in slot 0x90 = sub_115e1d0: news a
// 0x40 command (vtable 0x25752d8): header, +0x20 player country, +0x28 fleet-id vector (same vector class and assign as
// the merge command, copied from the selection), validates at slot 0x40 (sub_b53850: true if ANY listed fleet exists, is
// owned by +0x20 and passes two checks on fleet+0x2c8 - no reason text), then PostCommand(cmd, 0); a refused one is
// deleted (slot 0, flags 1). Execute (slot 0x48, sub_b535c0) per fleet: sub_d88ab0(fleet, 7) + sub_d88df0 (clear the
// orders), sub_f5c5e0(fleet+0x510) (the order queue), clears fleet+0x1300..0x1310 ("Arrival effect cleared").
// Unique match at 0x115e1dd (v4.6.2). The same body as kFleetMergeCmd follows the alloc; the 0x40 alloc tells them apart.
inline constexpr const char* kFleetStopCmd =
    "B9 40 00 00 00 E8 ?? ?? ?? ?? 48 8B D8 48 89 44 24 38 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B D0 C7 43 08 FF FF FF FF 45 33 "
    "C0 44 89 43 0C C7 43 10 00 00 FF FF 66 44 89 43 14 44 88 43 16 44 89 43 18 48 8D 05 ?? ?? ?? ?? 48 89 03 B8 FF FF FF FF 89 43 "
    "20 48 85 D2 74 ?? 8B 42 20 89 43 20 48 8D 4B 28 48 8D 05 ?? ?? ?? ?? 48 89 01 4C 89 41 08 4C 89 41 10 44 8B 4F 1C 4C 8B 47 10 "
    "33 D2 E8 ?? ?? ?? ?? 90";
inline constexpr int kFstVtbl = 0x46;
inline constexpr int kFstVecVtbl = 0x67;
inline constexpr int kFstVecAssign = 0x81;

// Emergency FTL (2026-12-03, static; minister: fleet combat-locked at a starhold): command vtable 0x255ffe0, 0x28 bytes:
// header + +0x20 fleet ID. Fleet panel button sub_13ebbf0 builds it on the heap and posts it. Validator (slot 0x40) sub_b53f50:
// fleet valid -> sub_f53c60(fleet + 0x510, reason) = EMERGENCY_FTL_NOT_MOBILE / _DAYS_LEFT / _NO_ESCAPE checks; clone slot 0x60
// = sub_60d440. Unique match at 0x13ebc60 (v4.6.0).
inline constexpr const char* kEmergencyFtlCmd =
    "B9 28 00 00 00 E8 ?? ?? ?? ?? 8B 4B 30 48 8D 15 ?? ?? ?? ?? 45 33 C0 48 89 44 24 30 48 89 10 33 D2 89 48 20 48 8B C8 C7 40 08 "
    "FF FF FF FF 44 89 40 0C C7 40 10 00 00 FF FF 66 44 89 40 14 44 88 40 16 44 89 40 18 48 83 C4 20 5B";
inline constexpr int kEfVtbl = 0x10;

// Research a special project with a science ship (2026-12-03, recorded: Situation Log / right-click debris "Research Project"
// with UNS Cortez at Annawan, v4.6.1): command vtable 0x25a4558, 0x30 bytes: header + +0x20 fleet ID, +0x24 -1, +0x28 special
// project ID (country events.special_project id), +0x2c mode: 2 replaces the orders (as recorded), 1 queues behind them (execute
// 0xb5d5d0 in v4.6.2, static reading), 0 a special insert that is not used. Validate slot 0x40 sub_b59270 (calls the reach check
// sub_dff9f0: SPECIAL_PROJECT_OUT_OF_REACH / _ALREADY_HAS_SHIPS / _REQUIRES_NO_SHIP), execute slot 0x48 sub_b58950, clone slot
// 0x60 sub_b677c0. The clone template below matches 5 command classes; the right one is the vtable whose validate calls
// the reach check (kSpecialProjectReach, unique), resolved at runtime.
inline constexpr const char* kCmdClone30 =
    "B9 30 00 00 00 E8 ?? ?? ?? ?? 4C 8B C0 48 89 44 24 30 48 8D 05 ?? ?? ?? ?? 49 89 00 8B 53 08 41 89 50 08 41 C7 40 0C 00 00 00 00 "
    "0F B7 53 10 66 41 89 50 10 0F B7 53 12 66 41 89 50 12 0F B6 4B 14 41 88 48 14 0F B6 4B 15 41 88 48 15 0F B6 43 16 41 88 40 16 "
    "8B 43 18 41 89 40 18 48 8D 05 ?? ?? ?? ?? 49 89 00 8B 43 20 41 89 40 20 8B 43 24 41 89 40 24 8B 43 28 41 89 40 28 8B 43 2C "
    "41 89 40 2C 49 8B C0 48 83 C4 20 5B C3";
inline constexpr int kCc30Vtbl = 0x5f;
inline constexpr const char* kSpecialProjectReach =
    "4C 89 44 24 18 55 57 41 56 48 81 EC D0 00 00 00 48 8D 6C 24 20 48 89 9D D0 00 00 00 48 89 B5 D8 00 00 00 49 8B F0 48 8B FA "
    "4C 8B F1 8B 82 48 04 00 00 4C 8B 05 ?? ?? ?? ?? 4D 85 C0 74 ?? 8B C8";

// Start a special project that needs no ship: the Situation Log "Research" button (2026-12-18, static, v4.6.2; minister:
// AMOEBAS_PACIFICATION_PROJECT, cost 3000 physics, no requirements block, the fleet order above answers "We don't need a ship
// to research this project"). Command vtable 0x25886b8, 0x30 bytes: header + +0x20 country ID, +0x24 special project ID,
// +0x28 int queue mode for the fleet orders (sub_115b910: 0 / 1 / 2 from the modifier keys), +0x2c bool "also hand research
// orders to candidate fleets". Validate slot 0x40 sub_78b100 takes the command only (no reason text): country valid, project
// in the country's list, not already in research, kind (+0x1c8) not 2..5, a definition / cost check. It does NOT check that
// the project needs no ship: the Python layer does (requirements block of the definition). Execute sub_78ae10: +0x2c != 0 ->
// sub_78a860 gives 0x3030 research orders to fleets; then sub_8ffaf0 starts the project in the country. The match is the
// game's own periodic builder (sub_ceae40), which sends +0x28 = 1, +0x2c = 0: start only, no fleet is touched. We send the
// same. Unique match. Cancel command (not used): vtable 0x2588600, 0x28 bytes, +0x20 country, +0x24 project.
inline constexpr const char* kSpecialProjectStartCmd =
    "C7 43 08 FF FF FF FF 33 C0 89 43 0C C7 43 10 00 00 FF FF 66 89 43 14 88 43 16 89 43 18 48 8D 05 ?? ?? ?? ?? 48 89 03 89 4B 20 "
    "8B 46 1C 89 43 24 C7 43 28 01 00 00 00 C6 43 2C 00 48 8B D3 48 8B CF";
inline constexpr int kSpsVtbl = 0x20;

// Research an anomaly (2026-12-18, static, 4.6.2): command vtable 0x25b05a8, 0x30 bytes (clone slot 0x60 sub_b6c700 allocates
// 0x30): header + +0x20 fleet ID, +0x24 planet ID, +0x28 int queue mode: 2 = replace the orders, 1 = append (0 looks like
// "insert in front", not used). Validate slot 0x40 (command, reason): refusals such as FLEETORDER_RESEARCH_NO_ANOMALY, at most
// 100 orders. The match is one of the game's own builders (stack object, +0x28 = 1). Unique match.
inline constexpr const char* kAnomalyResearchCmd =
    "C7 44 24 28 FF FF FF FF 45 33 C0 44 89 44 24 2C C7 44 24 30 00 00 FF FF 66 44 89 44 24 34 44 88 44 24 36 44 89 44 24 38 "
    "48 8D 0D ?? ?? ?? ?? 48 89 4C 24 20 48 85 C0 75 ?? C7 44 24 40 FF FF FF FF EB ?? 8B 40 30 89 44 24 40 48 85 D2 75 ?? "
    "C7 44 24 44 FF FF FF FF EB ?? 8B 42 18 89 44 24 44 C7 44 24 48 01 00 00 00 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ?? 90 48 83 C4 58 C3";
inline constexpr int kAnomalyVtbl = 0x2b;

// Excavate an archaeological site (2026-12-18, static, 4.6.2): command vtable 0x25afdc0, 0x30 bytes: header + +0x20 fleet ID,
// +0x24 site ID (NOT the planet ID), +0x28 int queue mode as above (2 = replace, 1 = append). Validate 0x40, execute 0x48, clone
// 0x60. A refusal can come without a text (a site type's `potential` trigger is silent by design). The match is one of the game's
// own builders (stack object, +0x28 = 1). Unique match.
inline constexpr const char* kExcavateSiteCmd =
    "C7 40 D0 FF FF FF FF 33 D2 89 50 D4 C7 40 D8 00 00 FF FF 66 89 50 DC 88 50 DE 89 50 E0 48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 "
    "8B 81 68 01 00 00 89 44 24 40 8B 81 6C 01 00 00 89 44 24 44 C7 44 24 48 01 00 00 00";
inline constexpr int kExcavateVtbl = 0x20;

// Colonize with an existing colony ship (2026-12-29, static, 4.6.2; minister 2203.02): command vtable 0x25b02c8, 0x88 bytes:
// header + +0x20 fleet ID, +0x24 planet ID, +0x28 u8 append (execute sub_b564e0 clears the fleet's orders when 0), +0x29 u8
// (passed on to the order queue sub_d89120; the AI sends 0), +0x30 a 0x58-byte sub-object (vtable 0x2533fb0, +0x08 int 0,
// +0x18 empty std::string (cap +0x30 = 15), +0x40 inner vtable 0x2534028, +0x48 / +0x50 null). Validate slot 0x40 sub_b567f0
// (command, reason): fleet valid / not busy, planet passes sub_f2a6d0 for the owner (silent), then the colonize fleet order's
// own check (vtable 0x25902c0 slot 0xa0) writes the reason; it builds its own empty sub-object, so ours stays default. Execute
// 0x48 copies +0x30 into the new order. Clone 0x60 sub_b6c9b0. Slot 0 sub_1cb2a0 = destructor (flag 1 frees), destroys +0x30.
// The game's own AI builder sub_d57290 does it the same way: stack command, validate, heap copy, post, destroy the stack copy.
// The match is the command's default factory sub_b6d9a0 (heap, all three vtables). Unique match.
inline constexpr const char* kColonizeFleetCmd =
    "B9 88 00 00 00 E8 ?? ?? ?? ?? 48 8B C8 48 89 44 24 30 C7 40 08 FF FF FF FF 45 33 C0 44 89 40 0C 66 44 89 40 10 "
    "C7 40 12 FF FF 00 00 44 88 40 16 44 89 40 18 48 8D 05 ?? ?? ?? ?? 48 89 01 48 C7 41 20 FF FF FF FF 66 44 89 41 28 "
    "48 8D 41 30 48 89 44 24 30 44 89 40 08 4C 89 40 10 4C 89 40 18 48 C7 40 30 0F 00 00 00 44 88 40 18 4C 89 40 28 "
    "44 88 40 18 44 88 40 38 48 8D 15 ?? ?? ?? ?? 48 89 50 40 4C 89 40 48 4C 89 40 50 48 8D 15 ?? ?? ?? ?? 48 89 10";
inline constexpr int kColonizeVtbl = 0x37;      // command vtable
inline constexpr int kColonizeSubVtbl2 = 0x7b;  // sub-object +0x40 inner vtable
inline constexpr int kColonizeSubVtbl1 = 0x8e;  // sub-object vtable

// Fleet split / "new fleet from ships" (2026-12-02, static): command vtable 0x2560150, 0x78 bytes, built by the fleet view
// sub_13a0040 (FLEET_IN_FTL / NOT_ALLOWED_TO_LEAVE_FLEET in its validator sub_b55370): +0x20 country; +0x28 CVector<u32> of
// ship IDs (same vector type / assign helper sub_21c390 as the merge command); +0x40 DESTINATION fleet ID: -1 = a new fleet
// (validator path 0xb5548f, NOT_ALLOWED_TO_LEAVE_FLEET), an existing fleet = move the ships into it (path 0xb557e3 checks each
// ship's fleet / position against it; first version put the source fleet here and every split was refused); +0x44 / +0x50 zero;
// +0x58 std::string new fleet name (empty: SSO, size +0x68 = 0, capacity +0x70 = 15). Validate = vtable slot 0x40, then post.
// Unique match at 0x13a00e9 (v4.6.0).
inline constexpr const char* kFleetSplitCmd =
    "C7 47 08 FF FF FF FF 33 ED 89 6F 0C C7 47 10 00 00 FF FF 66 89 6F 14 40 88 6F 16 89 6F 18 48 8D 0D ?? ?? ?? ?? 48 89 0F 89 47 20 "
    "48 8D 4F 28 48 8D 05 ?? ?? ?? ?? 48 89 01 48 89 69 08 48 89 69 10 45 8B CD 4D 8B C4 33 D2 E8 ?? ?? ?? ??";
inline constexpr int kFsVtbl = 0x21;

// 舰队姿态（2026-11-30，静态 + 读内存）：命令虚表 0x259a0c0（0x30）：+0x20 舰队 ID、+0x24 姿态。界面 sub_115a070 在可选姿态里轮换（当前值 = 舰队 +0x460）。
//   【已验证，读内存对照存档】0 = passive（被动，存档里不写 fleet_stance）、1 = aggressive、2 = evasive。被动舰队不会主动打敌方恒星基地
//   （游牧事件送的巡洋舰默认被动，大臣的舰队在敌方星系停了 8 个月没开打）。另：0x259a178 切换舰队 +0x464（双态，应是太空生物成长姿态）。
inline constexpr const char* kFleetStanceCmd =
    "C7 45 08 FF FF FF FF 44 89 6D 0C C7 45 10 00 00 FF FF 66 44 89 6D 14 44 88 6D 16 44 89 6D 18 4C 8D 25 ?? ?? ?? ?? 4C 89 65 00 41 8B 58 30";
inline constexpr int kFleetStanceVtbl = 34;
// 登陆陆军（2026-11-30，静态分析）：命令虚表 0x259aaf0（0x30，FLEETORDER_LAND_ARMIES_*），界面舰队窗口 sub_118e430
//   （对每支选中舰队 new 0x30 直接投递）、星球陆军页 sub_1347dc0。+0x20 舰队 ID、+0x24 目标、+0x28 Shift 追加、+0x29 另一输入状态。
//   校验 sub_b4dc90(&cmd, 原因)：造临时指令（虚表 0x25b30e0）判断。克隆槽 0x60 = sub_b668c0。
inline constexpr const char* kLandArmiesCmd =
    "41 C7 46 08 FF FF FF FF 45 89 66 0C 41 C7 46 10 00 00 FF FF 66 41 C7 46 14 00 00 41 C6 46 16 00 45 89 66 18 48 8D 0D ?? ?? ?? ?? "
    "49 89 0E 41 89 5E 20 41 89 7E 24";
inline constexpr int kLandArmiesVtbl = 39;
// 升级舰队（2026-11-30，静态分析）：命令虚表 0x259aba8（0x30），界面 sub_118ed50（对选中的每支舰队各发一条，0x118ee8f 堆上组装）、
//   AI sub_cc8780。+0x20 国家 ID、+0x24 舰队 ID、+0x28 恒星基地 ID（去哪升级；界面取对话框 +0x180，AI 取候选恒星基地 +8）、
//   +0x2c u8 = 输入状态 vtbl[0x28]（Shift，追加）、+0x2d u8 = 输入状态 vtbl[0x38]；AI 填 1 / 0。校验 sub_b4e060(&cmd, 原因)
//   （NO_UPGRADE_AVAILABLE / FLEETORDER_UPGRADE_ALREADY_UPGRADING / NO_UPGRADE_REACHABLE / UPGRADE_NOT_OWNER）。
inline constexpr const char* kFleetUpgradeCmd =
    "C7 40 08 FF FF FF FF 33 C9 89 48 0C C7 40 10 00 00 FF FF 66 89 48 14 88 48 16 89 48 18 48 8D 0D ?? ?? ?? ?? 48 89 08 89 70 20 "
    "89 78 24 89 58 28";
inline constexpr int kFleetUpgradeVtbl = 32;
// 跟随并攻击舰队（2026-11-30，FLEETORDER_FOLLOW_AND_ATTACK）：命令虚表 0x255f670，界面右键敌舰 sub_116b710（0x116b803 组装）：
//   +0x20 我方（执行）舰队、+0x24 目标舰队、+0x28 u16 = 1、+0x2a 追加到队列（=0 时执行函数 sub_b5c4c0 先清空旧指令）、+0x2b 另一输入状态。
//   校验 sub_b5c570：sub_b5c7e0(命令) 造一个临时指令对象，调它 vtbl[0xa0](指令, 我方舰队, 0) 判断能否执行，再自己删掉（游戏自己的生命周期）。
//   克隆槽 0x60（sub_60d100）。命令本身是纯数据，dry-run 不会留下游戏对象。
inline constexpr const char* kFollowAttackCmd =
    "C7 44 24 48 FF FF FF FF 33 C9 89 4C 24 4C C7 44 24 50 00 00 FF FF 66 89 4C 24 54 88 4C 24 56 89 4C 24 58 48 8D 0D ?? ?? ?? ?? "
    "48 89 4C 24 40 89 5C 24 60 89 7C 24 64 66 C7 44 24 68 01 00 88 44 24 6A 40 88 74 24 6B";
inline constexpr int kFaVtbl = 0x26;

// 带"目标"的舰队指令（2026-11-30）：建造（前哨 / 星球空间站，虚表 0x259add0）和勘测（虚表 0x259a5e8，SURVEY_ORDER）
// 共用布局（0x40 字节）：+0x20 舰队 ID、+0x28 目标对象虚表（rdata 0x2513780）、+0x30 目标类型（3 = 星系，此时 +0x34 = -1、
// +0x38 = 星系 ID；对星球：+0x30 / +0x34 = 界面对象 +0x178 / +0x17c，+0x38 = -1）、+0x3c 建造种类字节（界面 +0x180；
// 前哨录到 0x0a）、+0x3d / +0x3e 修饰键（0）。
// CORRECTION 2026-12-18: the shared layout ends at +0x38. Build: +0x3c kind, +0x3d append, +0x3e another modifier key.
// Survey: +0x3c append (execute clears the fleet's orders when 0), +0x3d another modifier key, no kind byte. 校验槽 0x40，不过就槽 0 删除。右键星球"建空间站"= sub_11915e0。
inline constexpr const char* kSurveyCmd =
    "48 8D 05 ?? ?? ?? ?? 48 89 03 B8 FF FF FF FF 89 43 20 48 85 FF 8B C8 74 ?? 8B 4F 30 89 4B 20 48 8D 0D ?? ?? ?? ?? 48 89 4B 28 "
    "C7 43 30 03 00 00 00";
inline constexpr int kSvVtbl = 0x03;
inline constexpr int kSvTarget = 0x22;

// 殖民地飞升（Colony Ascension，2026-12-01，静态分析）。命令虚表 0x256f8f8（0x28 字节）：+0x20 殖民地 ID（殖民地表 0x33410f0，项 +0x10 = ID）。
// 界面"飞升"按钮 sub_134bc40：栈上组装命令（+0x20 = 星球子对象 +0xc0）→ 克隆（槽 0x60 = sub_783240）→ 塞进确认框
// （PLANET_ASCENSION_TIER_UPGRADE_CONFIRM_DESC），确认时投递。校验槽 0x40 = sub_783190(&cmd, 原因) → jmp sub_ef7ca0(殖民地, 原因)：
//   不控制星球 → PLANET_ASCENSION_MUST_CONTROL_PLANET；下一层 > 上限 → PLANET_ASCENSION_EXCEED_CAP(_MIN/_MAX)（带原因）；
//   最后 sub_811490(国家)->vtbl[0xc0](&花费包) 付不起 → 不写原因。执行 sub_782b70：sub_ef8550 算花费 → sub_8dc7f0 扣 → sub_ef79f0 升层。
// 殖民地 +0x110 = 当前飞升层数（界面 TIER = 它 + 1）。
inline constexpr const char* kAscensionUi =
    "48 89 5C 24 18 55 56 57 48 8D AC 24 60 FF FF FF 48 81 EC A0 01 00 00 33 F6 89 B5 C0 00 00 00 48 8B 89 A0 00 00 00 E8 ?? ?? ?? ?? "
    "4C 8B C0 8B 88 C0 00 00 00 C7 44 24 58 FF FF FF FF 89 74 24 5C C7 44 24 60 00 00 FF FF 66 89 74 24 64 40 88 74 24 66 89 74 24 68 "
    "48 8D 05 ?? ?? ?? ?? 48 89 44 24 50 89 4C 24 70 41 8B 80 C0 00 00 00 4C 8B 0D ?? ?? ?? ?? 4D 85 C9 74 ?? 8B C8 81 E1 FF FF FF 00 "
    "41 3B 49 20 73 ?? 8B D1 48 03 D2 49 8B 49 18 48 8B 4C D1 08 48 85 C9 74 ?? 39 41 10 74 ?? 48 8B 0D ?? ?? ?? ?? 8B 81 10 01 00 00 "
    "FF C0 89 85 C0 00 00 00";
inline constexpr int kAuVtbl = 0x59;       // lea rax, 命令虚表（0x256f8f8）
inline constexpr int kAuColonyTbl = 0x70;  // mov r9,[rip+] 殖民地表（0x33410f0）
inline constexpr int kAuTierOff = 0xa8;    // mov eax,[rcx+disp32] 殖民地飞升层数偏移（0x110）
// 校验 sub_ef7ca0 中段（0xef7e3d）：造花费包（布局同 kTraditionExecute）→ sub_ef8550(殖民地, &包, 0)（返回 层数+1，把凝聚力花费加进包；
// 花费 = 帝国规模 [国家+0x3400] × PLANET_ASCENSION_SPRAWL_SCALE × (1 + 全国已飞升层数之和 × SUM_SCALE) × (1 + planetary_ascension_cost_mult)）
// → 上限：sub_81df00(国家) = 已解锁飞升天赋槽数（修正 0xd6，封顶 ASCENSION_PERKS_SLOTS）；
// 上限 = max(槽数 - PLANET_ASCENSION_STARTING_POINT + 1, PLANET_ASCENSION_MIN) + (槽数 >= ASCENSION_PERKS_SLOTS ? COMPLETION_BONUS : 0)。
// 四个 define 是 .data 里的 int（0x3341818 / 0x334180c / 0x334181c / 0x3341814），从这段指令里读地址。
inline constexpr const char* kAscensionCap =
    "48 8B 05 ?? ?? ?? ?? 4C 63 40 64 4A 8D 04 C5 00 00 00 00 48 8D 48 0F 48 3B C8 77 ?? 48 B9 F0 FF FF FF FF FF FF 0F 48 83 E1 F0 "
    "48 8B C1 E8 ?? ?? ?? ?? 48 2B E1 48 8D 4C 24 30 45 85 C0 7E ?? 49 8B C4 90 4C 89 24 C1 48 FF C0 49 3B C0 7C ?? 48 8D 85 C8 00 00 00 "
    "48 89 85 C0 00 00 00 48 8D 85 E0 00 00 00 48 89 85 D8 00 00 00 48 8D 05 ?? ?? ?? ?? 48 89 85 E0 00 00 00 48 89 8D E8 00 00 00 "
    "44 89 85 F0 00 00 00 48 89 8D C8 00 00 00 44 89 85 D0 00 00 00 44 89 85 D4 00 00 00 45 33 C0 48 8D 95 C0 00 00 00 49 8B CF "
    "E8 ?? ?? ?? ?? 8B D8 49 8B 8F F8 10 00 00 E8 ?? ?? ?? ?? 48 8B 08 4C 8B 41 58 48 8D 95 60 02 00 00 48 8B C8 41 FF D0 48 8B 15 "
    "?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 00 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B 4C C8 08 48 85 C9 "
    "74 ?? 44 39 41 20 74 ?? 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 8B D0 2B 15 ?? ?? ?? ?? FF C2 3B 15 ?? ?? ?? ?? 0F 4C 15 ?? ?? ?? ?? "
    "3B 05 ?? ?? ?? ?? 7C ?? 03 15 ?? ?? ?? ?? 89 95 70 02 00 00 3B DA";
inline constexpr int kAcResourceDb = 0x03;  // mov rax,[rip+] 资源数据库（0x333e858）
inline constexpr int kAcBagVtbl = 0x6e;     // lea rax, 资源包虚表（0x25212c0）
inline constexpr int kAcCostFn = 0xaa;      // call sub_ef8550(殖民地, &包, 0)
inline constexpr int kAcCountryTbl = 0xd3;  // mov rdx,[rip+] 国家表（0x3340f38，项 +0x20 = ID）
inline constexpr int kAcSlotsFn = 0x10d;    // call sub_81df00(国家) 飞升天赋槽数
inline constexpr int kAcStart = 0x115;      // PLANET_ASCENSION_STARTING_POINT（3）
inline constexpr int kAcMin = 0x11d;        // PLANET_ASCENSION_MIN（0）
inline constexpr int kAcMaxSlots = 0x12a;   // ASCENSION_PERKS_SLOTS（8）
inline constexpr int kAcBonus = 0x132;      // PLANET_ASCENSION_COMPLETION_BONUS（4）

// TODO(RE) M3：主线程每帧调用的函数（tick），必须和控制台执行在同一线程。
// M2 日志会记下控制台执行时的 TID，再拿它和候选（DX9 Present / EndScene）比对。
inline constexpr const char* kMainThreadTick = nullptr;  // TODO(RE)


// ---------------- 星球自动化 / 自动研究（2026-12-02，录制 + 静态分析） ----------------
// 星球自动化开关（界面"Automation Settings"右上角按钮，sub_134ba40）：命令虚表 0x256fbd8（0x30 字节）：
//   +0x20 殖民地 ID（星球子对象 +0xc0）、+0x24 国家、+0x28 范围（0 本殖民地 / 1 本星区 = Shift / 2 全国 = Ctrl，界面输入状态 vtbl[0x28] / [0x38]）、
//   +0x2c u8 新状态（= 殖民地 +0x10a8 当前开关取反）。校验 sub_780500(&cmd, 0)，堆上 0x30 照抄后投递。
// 【已验证，录制 2327.07】地球点一次 = {0x86000000, 0, 0, 1}，再点 = {..., 0}。
inline constexpr const char* kPlanetAutomation =
    "48 8B 8B A0 00 00 00 E8 ?? ?? ?? ?? 8B 98 C0 00 00 00 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 8B C3 25 FF FF FF 00 3B 42 20 73 ?? "
    "8B C8 48 03 C9 48 8B 42 18 48 8B 4C C8 08 48 85 C9 74 ?? 39 59 10 74 ?? 48 8B 0D ?? ?? ?? ?? 80 B9 A8 10 00 00 00 40 0F 94 C5 "
    "45 33 F6 48 8B 05 ?? ?? ?? ?? 48 8B 88 00 01 00 00 48 8B 01 FF 50 28 84 C0 74 ?? 41 8D 76 01 EB ?? 48 8B 05 ?? ?? ?? ?? 48 8B 88 "
    "00 01 00 00 48 8B 01 FF 50 38 41 8B F6 B9 02 00 00 00 84 C0 0F 45 F1 48 85 FF 75 ?? BF FF FF FF FF EB ?? 8B 7F 20 C7 44 24 28 "
    "FF FF FF FF 44 89 74 24 2C C7 44 24 30 00 00 FF FF 66 44 89 74 24 34 44 88 74 24 36 44 89 74 24 38 4C 8D 25 ?? ?? ?? ?? 4C 89 "
    "64 24 20 89 5C 24 40 89 7C 24 44";
inline constexpr int kPaColonyTbl = 0x15;  // mov rdx,[rip+] 殖民地表（0x33410f0，项 +0x10 = ID）
inline constexpr int kPaFlagOff = 0x4b;    // cmp byte [rcx+disp32],0 殖民地自动化开关偏移（0x10a8）
inline constexpr int kPaVtbl = 0xcd;       // lea r12, 命令虚表（0x256fbd8）
// 自动研究开关（研究界面每个领域的齿轮按钮，sub_10f3ed0）：命令虚表 0x2572ea0（0x28 字节）：+0x20 国家、+0x24 u8 领域（0 物理 / 1 社会 / 2 工程）、
//   +0x25 u8 新状态（= 国家 +0x1aa8 的第"领域"位取反）。界面直接投递（不先校验）；克隆 = 槽 0x60（sub_79bd50）。
// 【已验证，录制 2327.07】物理开 = {0, 0, 1}，再关 = {0, 0, 0}。
inline constexpr const char* kAutoResearch =
    "B9 28 00 00 00 48 8B F8 E8 ?? ?? ?? ?? 44 0F B6 4B 70 4C 8B C0 48 89 44 24 38 41 8B D1 45 85 C9 74 ?? 83 EA 01 74 ?? 83 FA 01 "
    "74 ?? 32 C9 EB ?? 0F B6 8F A8 1A 00 00 C0 E9 02 EB ?? 0F B6 8F A8 1A 00 00 D0 E9 EB ?? 0F B6 8F A8 1A 00 00 80 E1 01 80 F1 01 "
    "B8 FF FF FF FF 48 85 FF 74 ?? 8B 47 20 45 33 D2 41 88 48 25 48 8D 15 ?? ?? ?? ?? 41 C7 40 08 FF FF FF FF 49 89 10 49 8B C8 33 D2 "
    "45 89 50 0C 41 C7 40 10 00 00 FF FF 66 45 89 50 14 45 88 50 16 45 89 50 18";
inline constexpr int kArFlagOff = 0x33;  // movzx ecx, byte [rdi+disp32] 国家自动研究位（0x1aa8）
inline constexpr int kArVtbl = 0x6b;     // lea rdx, 命令虚表（0x2572ea0）
// 议会席位指派 = 领袖指派命令（0x25abb28）的岗位类型 9：{9, 任务 10, 议会席位 ID（存档 council_positions 的键）}。
// 【已验证，录制 2327.07】界面"招募并指派"（0x2572808）带的岗位 = {9, 10, 587202562 = councilor_research}；dry-run：指挥官 -> 国防席位通过、
// 指挥官 -> 研究席位被拒（职业不符）、官员 -> 国务席位通过。存档：领袖 council_location = {type=council_position id=席位}，席位 leader = 领袖。

// ---------------- 议会议程（council agenda，2026-12-02，静态分析；界面点了没反应才去静态找） ----------------
// 启动议程（议会界面中间的火箭按钮，sub_14bfdf0，音效 par_ui_agenda）：命令虚表 0x2573010（0x28 字节）：+0x20 国家。界面直接投递。
inline constexpr const char* kAgendaLaunch =
    "B9 28 00 00 00 E8 ?? ?? ?? ?? 48 8B D8 48 89 45 40 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 B9 FF FF FF FF 74 ?? 8B 48 20 "
    "C7 43 08 FF FF FF FF 45 33 F6 44 89 73 0C C7 43 10 00 00 FF FF 66 44 89 73 14 44 88 73 16 44 89 73 18 48 8D 05 ?? ?? ?? ?? "
    "48 89 03 89 4B 20";
inline constexpr int kAlVtbl = 0x4f;
// 选议程（议程列表点一项，sub_14bc540）：命令虚表 0x2571ef8（0x58 字节）：+0x20 议程键 PdxString（0x30）、+0x50 国家。
// 校验 sub_78c070(&cmd, 0)，克隆 sub_79b090。【坑】界面先查：当前议程进度 >= 花费（已可启动）时点别的议程什么都不做——
// 2327.07 录制时点 Evolving Society 没有命令就是这个原因（存档 council_agenda_progress 9623）。换议程保留进度（effect 说明原文）。
inline constexpr const char* kAgendaSet =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 BB FF FF FF FF 74 ?? 8B 58 20 49 C7 C0 FF FF FF FF 44 89 45 A8 33 C9 89 4D AC "
    "C7 45 B0 00 00 FF FF 66 89 4D B4 88 4D B6 89 4D B8 48 8D 05 ?? ?? ?? ?? 48 89 45 A0 48 8B 57 60 48 83 C2 20 48 83 7A 18 10 "
    "72 ?? 48 8B 12 89 4D C0 48 89 4D C8 48 89 4D D0 48 89 4D E0 48 C7 45 E8 0F 00 00 00 C6 45 D0 00 49 FF C0 42 80 3C 02 00 75 ?? "
    "48 8D 4D C0 E8 ?? ?? ?? ?? 89 5D F0 33 D2 48 8D 4D A0 E8 ?? ?? ?? ??";
inline constexpr int kAsVtbl = 0x3d;

// ---------------- 政府改革 / 公民性（2026-12-02，静态分析 + 读内存） ----------------
// 改革窗口（government_mod_window）"确定"= sub_16e4500：sub_16e43c0 造命令 → 校验槽 0x40（sub_787a70）→ 投递。
// 命令虚表 0x2573180（0x48 字节）：+0x20 国家、+0x28 权力类型（authority）对象、+0x30 公民性向量 {虚表 0x24d3228, +8 数据,
//   +0x10 i32 容量, +0x14 i32 条数}（= 改革后的**全部**公民性），用 sub_2d3250(&向量, 0, 数组, 条数) 填。槽 0 = 析构（标志 0 只释放向量）。
// 校验 sub_787a70：先 sub_7ecac0(国家, 原因) 查花费（帝国规模 × define，凝聚力不够 → GOVERNMENT_CHANGE_CANNOT_AFFORD；
//   修正 0xd9 = 免费改革），再查权力类型、每个公民性的条件（TRIGGER_HAS_CIVIC / NOT_HAS_CIVIC）。
// 【已验证，读内存 2329.07】国家 +0x1db0 = 政府对象：+0x10 政府类型、+0x18 权力类型、+0x20 公民性向量（同上布局）。
inline constexpr const char* kReformCmd =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B E8 B9 48 00 00 00 E8 ?? ?? ?? ?? 48 8B F8 48 89 84 24 88 00 00 00 4C 8D 3D ?? ?? ?? ?? "
    "4C 89 7C 24 30 45 33 F6 4C 89 74 24 38 4C 89 74 24 40 44 8B 8B 6C 02 00 00 4C 8B 83 60 02 00 00 33 D2 48 8D 4C 24 30 E8 ?? ?? ?? ?? "
    "48 8B 8B 20 02 00 00 48 85 ED B8 FF FF FF FF 74 ?? 8B 45 20 C7 47 08 FF FF FF FF 44 89 77 0C C7 47 10 00 00 FF FF 66 44 89 77 14 "
    "44 88 77 16 44 89 77 18 48 8D 15 ?? ?? ?? ?? 48 89 17 89 47 20 48 89 4F 28";
inline constexpr int kRfVecVtbl = 0x27;   // lea r15, 向量虚表（0x24d3228）
inline constexpr int kRfVecAssign = 0x53; // call sub_2d3250(&向量, 0, 数组, 条数)
inline constexpr int kRfVtbl = 0x8d;      // lea rdx, 改革命令虚表（0x2573180）
// 公民性数据库（0x333e808，首项 civic_corvee_system）：sub_582c?? 里 mov r14,[rip+]。运行时再用首项名字核对。
inline constexpr const char* kCivicDb =
    "45 DC 48 89 45 A0 48 85 C0 0F 8E 11 01 00 00 41 8B CC 48 89 4D 58 66 90 4C 8B 35 ?? ?? ?? ?? 4C 8B 7D D0 4C 03 F9 49 8B F4 "
    "49 63 46 64 85 C0 7E ?? 4C 8B E8 49 8B 47 20";
inline constexpr int kCivicDbGlobal = 0x1b;
inline constexpr int kCountryGovOff = 0x1db0;  // 【已验证】多处 mov rcx,[国家+0x1db0]（如 0x16e4540、0x14bc564）
inline constexpr int kGovAuthorityOff = 0x18;  // 【已验证，读内存】
inline constexpr int kGovCivicsOff = 0x20;     // 【已验证，读内存】向量对象起点（数据 +8、条数 +0x14）

// ---------------- 星球自动化勾选项 / 自动化可用资源（2026-12-02，录制 + 静态分析） ----------------
// 勾选项（Automation Settings 面板每一行的勾，sub_16b0a60）：命令虚表 0x256fb20（0x38）：+0x20 殖民地 ID、+0x24 所有者、
//   +0x28 类别对象（类别库 0x333e7b0，planet_automation_* 共 13 项）、+0x30 新状态、+0x31 Shift（本星区）、+0x32 Ctrl（全国）。
//   界面不校验直接投递。【已验证，录制 2207.12】地球 Clear Blockers 关 = {0x84000000, 0, 类别, 0}，再开 = {…, 1}。
inline constexpr const char* kPlanetAutoSetting =
    "48 8B 93 90 00 00 00 48 8B AB 10 01 00 00 48 8B 8B 18 01 00 00 83 B9 18 01 00 00 01 40 0F 94 C6 48 8B 8A A0 00 00 00 E8 ?? ?? ?? ?? "
    "48 8B 08 4C 8B 41 58 8B B8 C0 00 00 00 C7 44 24 28 FF FF FF FF 33 C9 89 4C 24 2C C7 44 24 30 00 00 FF FF 66 89 4C 24 34 88 4C 24 36 "
    "89 4C 24 38 4C 8D 25 ?? ?? ?? ?? 4C 89 64 24 20 89 7C 24 40";
inline constexpr int kPasVtbl = 0x5f;
// 自动化可用资源（面板下方 Resources Usage 的勾，sub_16b1530；**全国设置**，不分星球）：允许 0x2645f40 / 禁止 0x2645dd0（0x30）：
//   +0x20 国家、+0x28 资源对象（资源库 0x333e858；资源 +0x280 != 0 才能勾）。【已验证，录制】能量 关 → 0x2645dd0，开 → 0x2645f40。
inline constexpr const char* kAutoResAllow =
    "48 8B 79 68 48 8B 81 E8 00 00 00 48 8B 0D ?? ?? ?? ?? 83 B8 18 01 00 00 01 0F 85 ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 BB FF FF FF FF "
    "74 ?? 8B 58 20 C7 45 FF FF FF FF FF 33 F6 89 75 03 C7 45 07 00 00 FF FF 66 89 75 0B 40 88 75 0D 89 75 0F 89 5D 17 48 89 7D 1F "
    "4C 8D 3D ?? ?? ?? ?? 4C 89 7D F7 48 8B 07 48 8B CF";
inline constexpr int kAraVtbl = 0x59;
inline constexpr const char* kAutoResDeny =
    "33 D2 48 8B CE E8 ?? ?? ?? ?? 90 E9 ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 BB FF FF FF FF 74 ?? 8B 58 20 C7 45 FF FF FF FF FF 33 F6 "
    "89 75 03 C7 45 07 00 00 FF FF 66 89 75 0B 40 88 75 0D 89 75 0F 89 5D 17 48 89 7D 1F 4C 8D 3D ?? ?? ?? ?? 4C 89 7D F7 48 8B 07 48 8B CF";
inline constexpr int kArdVtbl = 0x4a;

// ---------------- 每月自动市场交易（2026-12-02，录制 + 静态分析） ----------------
// 市场界面 Automatic Trades → "Add new monthly trade" 对话框（sub_12ec530 确定 / sub_12ec430 删除）。三个命令都是 0x50 字节，
// +0x20 起是 0x30 的交易记录（sub_12ec380 从对话框抄）：+0x00 虚表 0x250e5b8、+0x08 资源引用虚表 0x250e5f0、+0x10 资源对象、
// +0x18 类型（0 买 / 1 卖；默认 2 = 未选）、+0x1c 国家、+0x20 每月数量、+0x24 价格限制（对话框 +0x60c；录到 0 = 不限）、
// +0x28 交易编号（新建 -1；改 / 删 = 现有编号，存档 monthly_trades / next_monthly_trade_item_id）。
// 新建 0x25fce80（add_monthly_trade_command）/ 修改 0x25fcd10（update）/ 删除 0x25fcdc8（remove）。
// 【已录制 2207.12】卖食物 11 / 月：新建 {res, 1, 0, 11, 0, -1}；删除 {…, 编号 0}。界面加完马上删了，没留交易。
inline constexpr const char* kMonthlyTradeEdit =
    "83 B9 10 06 00 00 FF 0F 8E ?? ?? ?? ?? E8 ?? ?? ?? ?? C7 45 8F FF FF FF FF 33 FF 89 7D 93 C7 45 97 00 00 FF FF 66 89 7D 9B 40 88 "
    "7D 9D 89 7D 9F 48 8D 0D ?? ?? ?? ?? 48 89 4D 87 4C 8D 35 ?? ?? ?? ?? 4C 89 75 A7 4C 8D 3D ?? ?? ?? ?? 4C 89 7D AF";
inline constexpr int kMteEditVtbl = 0x33;
inline constexpr int kMteRecVtbl = 0x3e;
inline constexpr int kMteResRefVtbl = 0x49;
inline constexpr int kMteNewLea = 0xcf;   // 同一函数里"新建"分支的 lea rcx,[新建虚表]（0x12ec61f），运行时核对字节 48 8D 0D
inline constexpr const char* kMonthlyTradeRemove =
    "83 B9 10 06 00 00 FF 0F 8E ?? ?? ?? ?? 48 8D 54 24 20 E8 ?? ?? ?? ?? 48 8B D0 C7 44 24 58 FF FF FF FF 33 C9 89 4C 24 5C C7 44 24 60 "
    "00 00 FF FF 66 89 4C 24 64 88 4C 24 66 89 4C 24 68 48 8D 05 ?? ?? ?? ?? 48 89 44 24 50 48 8D 05 ?? ?? ?? ?? 48 89 44 24 70 48 8D 05 "
    "?? ?? ?? ?? 48 89 44 24 78";
inline constexpr int kMtrVtbl = 0x40;

// ---------------- 升级全部防御平台（2026-12-02，静态分析） ----------------
// 恒星基地 Defenses 页"Upgrade All"（sub_1631690）：命令虚表 0x25ab0c0（0x28）：+0x20 国家、+0x24 恒星基地 ID（界面 +0x160）。
// 校验 sub_1ec1970 带原因（PLATFORMS_NONE_TO_UPGRADE / NO_SHIP_TO_UPGRADE / CANT_AFFORD_UPGRADE / STARBASE_BUILD_NOT_AN_OWNER）。
inline constexpr const char* kPlatformUpgradeAll =
    "48 8B D9 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? C7 44 24 28 FF FF FF FF 33 F6 89 74 24 2C C7 44 24 30 00 00 FF FF 66 89 74 24 34 40 88 "
    "74 24 36 89 74 24 38 4C 8D 35 ?? ?? ?? ?? 4C 89 74 24 20 48 85 C0 BF FF FF FF FF 74 ?? 8B 78 20 89 7C 24 40 8B 9B 60 01 00 00 89 5C "
    "24 44 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ??";
inline constexpr int kPuaVtbl = 0x36;

// ---------------- 人口迁移（resettle，2026-12-02，静态分析） ----------------
// 星球人口页"迁移"（sub_1430670）：命令虚表 0x25aade0（0x30）：+0x20 人口组 ID（存档 pop_groups 的键）、+0x24 目标殖民地 ID、+0x28 国家。
// 校验 sub_1ebf830 带原因：CANNOT_AFFORD（花费包按资源库）、INVALID_POP（+0x20 查人口组表）、目标殖民地无效、NOT_FOR_OBSERVER。
// 界面在殖民地人口超过 define 时先弹确认框，再投同一命令。
inline constexpr const char* kResettle =
    "49 8B 96 D8 00 00 00 4C 8B 42 08 41 8B 80 78 01 00 00 39 42 10 75 ?? 41 8B 80 C0 01 00 00 C7 44 24 48 FF FF FF FF 44 89 64 24 4C "
    "C7 44 24 50 00 00 FF FF 66 44 89 64 24 54 44 88 64 24 56 44 89 64 24 58 48 8D 15 ?? ?? ?? ?? 48 89 54 24 40 41 8B 96 90 00 00 00 "
    "89 54 24 60 89 44 24 64 89 4C 24 68";
inline constexpr int kRsVtbl = 0x46;

// ---------------- 舰队模板加 / 减船（2026-12-02，静态分析） ----------------
// 【更正】0x264d898 是"减"（执行 sub_1ed09d0 循环 sub_f370f0 删一艘；校验报 "Cannot remove N ships from the fleet template"
// = FLEET_TEMPLATE_COMMAND_MIN_MULTIPLE，2210 dry-run 实测）。"加" = 0x264d7e0（sub_1714ba0）：同布局但 +0x560 国家、+0x564 u8 1、
// +0x568 加几艘（执行 sub_1ed05b0 循环；界面步长 sub_1711d10）。
// 舰队管理器"−"（sub_1714d90）：命令虚表 0x264d898（0x568）：+0x20 模板 ID（存档 fleet_template 的键；表 0x3341020，项 +8 = ID）、
//   +0x28 设计引用对象（0x538，同造船的设计引用：+0x530 设计 ID、+0x534 升级 / 阶段）、+0x560 u8 1、+0x564 加几艘（执行 sub_1ed09d0
//   按它循环加；界面 = sub_1711f10 算的步长：默认 1，Shift / Ctrl 5 / 10，封顶舰队容量）。校验槽 0x40 = sub_1ed0a70（带原因），克隆槽 0x60。
//   存档：fleet_template.<ID> = {fleet, home_base, fleet_template_design: [{ship_design_implementation: {design, upgrade, growth_stage}, count}],
//   all_queued, fleet_size}。模板加船后游戏自己在 home_base 排补员（推测，待实投核对）。
inline constexpr const char* kFleetTemplateAdd =
    "C7 44 24 28 FF FF FF FF 33 C9 89 4C 24 2C C7 44 24 30 00 00 FF FF 66 89 4C 24 34 88 4C 24 36 89 4C 24 38 48 8D 05 ?? ?? ?? ?? "
    "48 89 44 24 20 8B 86 70 04 00 00 89 44 24 40 48 8D 96 78 04 00 00 48 8D 4C 24 48 E8 ?? ?? ?? ??";
inline constexpr int kFtaVtbl = 0x26;   // 减
inline constexpr const char* kFleetTemplateAddReal =
    "E8 ?? ?? ?? ?? 8B F8 C7 44 24 28 FF FF FF FF 33 C9 89 4C 24 2C C7 44 24 30 00 00 FF FF 66 89 4C 24 34 88 4C 24 36 89 4C 24 38 "
    "48 8D 05 ?? ?? ?? ?? 48 89 44 24 20 41 8B 85 70 04 00 00 89 44 24 40 49 8D 95 78 04 00 00 48 8D 4C 24 48";
inline constexpr int kFtarVtbl = 0x2d;  // 加

// ---------------- 舰队补员（Reinforce All，2026-12-02，录制 + 静态） ----------------
// 舰队管理器"Reinforce All"（sub_125dd00）：对每个缺船的模板（sub_f6ea30(国家+0x2a00) 列出）依次投两条命令，都是 0x28：
//   +0x20 国家、+0x24 模板 ID。先 0x2599b98（校验 sub_b5df80 查指挥上限 COMMAND_LIMIT…），再 0x2599c70（校验 sub_b5e9b0）。
// 【已录制 2211.06，大臣同意】1st Fleet 模板 7 / 实有 6 → Sol 建造队列出现 Beagle-class 护卫舰（108 合金）。
inline constexpr const char* kReinforceA =
    "4C 8B F6 4C 63 65 14 4D 85 E4 0F 8E ?? ?? ?? ?? 48 8D 0D ?? ?? ?? ?? 0F 1F 40 00 66 66 66 0F 1F 84 00 00 00 00 00 48 8B 45 08 4A 8B 3C F0";
inline constexpr int kRfaVtbl = 0x13;
inline constexpr const char* kReinforceB =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? C7 45 58 FF FF FF FF 33 C9 89 4D 5C C7 45 60 00 00 FF FF 66 89 4D 64 88 4D 66 89 4D 68 48 8D 0D "
    "?? ?? ?? ?? 48 89 4D 50";
inline constexpr int kRfbVtbl = 0x2c;

// ---------------- 取消研究 / 中途换研究（2026-12-02，静态分析） ----------------
// 选研究命令（0x2573238）的校验 sub_7869c0 = sub_8f9b10(国家+0x1aa0, 科技, 原因)：最后一段遍历该领域的研究队列，有在研项目就返回 false
// ——所以领域忙时"选研究"必被拒（大臣 2215 报：Carrier Operations 406/1500 时换 Artificial Workforce 两次被拒）。
// 界面按钮"cancel_research"（sub_10f3cc0 里）投取消命令 0x2572de8（0x30）：+0x20 国家 ID、+0x28 科技对象；
// 校验 sub_786be0 只查科技 vtbl[8] 和国家 +0x18 vtbl[8]，执行 sub_786a30 按 sub_8565d0 取领域、从该领域队列里移除这项。
inline constexpr const char* kCancelResearch =
    "B9 30 00 00 00 E8 ?? ?? ?? ?? 48 89 44 24 70 48 8B 8E 20 03 00 00 48 85 FF 74 ?? 8B 5F 20 C7 40 08 FF FF FF FF 89 68 0C "
    "C7 40 10 00 00 FF FF 66 C7 40 14 00 00 C6 40 16 00 89 68 18 48 8D 15 ?? ?? ?? ?? 48 89 10 89 58 20 48 89 48 28 33 D2 48 8B C8";
inline constexpr int kCrVtbl = 0x3f;

// ---------------- 岗位上限（星球岗位 +/− / 滑块，2026-12-02，静态 + 读内存） ----------------
// 界面岗位滑块（sub_133d130，另有 0x133da00 / 0x133db40 两处 +/−）投命令 0x256f618（0x30）：+0x20 国家、+0x24 岗位 ID（岗位表 0x3340fd0，
// 项 +0x10 = ID = 存档 pop_jobs 的键）、+0x28 int64 上限（定点 ×100000，单位同存档 max_workforce：100 = 1 个岗位）。
// 校验 sub_7822b0：国家有效、岗位所在殖民地（岗位 +0x218）归该国、值夹到 [0, 岗位 +0x100 = max_workforce] 后要和当前 +0x110 不同。
// 执行 sub_7821e0：岗位 +0x110 = clamp(值, 0, max)（负数 = 0），再刷新殖民地。【已验证，读内存 2215.08】Thinis 铸造厂 1662：
// +0x100 = 50000000（存档 max_workforce 500）、+0x110 = 50000000（workforce_limit 500）、+0x218 = 63（殖民地）。
inline constexpr const char* kJobLimit =
    "C7 44 24 28 FF FF FF FF 33 ED 89 6C 24 2C C7 44 24 30 00 00 FF FF 66 89 6C 24 34 40 88 6C 24 36 89 6C 24 38 4C 8D 3D ?? ?? ?? ?? "
    "4C 89 7C 24 20 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 8B 70 20 89 74 24 40 8B 5B 10 89 5C 24 44 48 89 7C 24 48";
inline constexpr int kJlVtbl = 0x27;

// ---------------- Incoming diplomacy window (2026-12-04, static, v4.6.1; see diplo_view.h) ----------------
// sub_a2ffa0(ui, action, u8, extra): opens an incoming_diplomacy_view (factory sub_12b6d30). Whole function as anchor.
inline constexpr const char* kDiploViewOpen =
    "48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 20 49 8B D9 41 0F B6 F8 48 8B F2 48 8B E9 E8 ?? ?? ?? ?? "
    "4C 8B C3 48 8B D6 48 8B CD E8 ?? ?? ?? ?? 44 0F B6 C7 48 8B D6 48 8B C8 48 8B D8 E8 ?? ?? ?? ?? 48 8B D3 48 8B CD "
    "E8 ?? ?? ?? ?? 48 8B 6C 24 38 48 8B C3 48 8B 5C 24 30 48 8B 74 24 40 48 83 C4 20 5F C3";
// mov [rsp+8],rbx / mov [rsp+10h],rbp / mov [rsp+18h],rsi - three whole instructions, no rip-relative operands
inline constexpr uint8_t kDiploViewOpenPrologue[15] = {0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x6C, 0x24, 0x10,
                                                       0x48, 0x89, 0x74, 0x24, 0x18};

// ---------------- Agenda ready check (2026-12-04, static, v4.6.1) ----------------
// The launch command (kAgendaLaunch) validates only "country valid / government vtbl[0x38] / council valid": it does NOT
// check progress and launch is free, so posting it early would skip the early-launch unity cost (the early button posts a
// different command, vtable 0x257ceb8, validator sub_78a900). The UI's "Agenda is ready to launch" tooltip (sub_14c3200)
// calls sub_6f5f90(government) = council valid && government +0x68 (progress, int64 x100000) >= *sub_4e5be0(council
// = government +0x60, &tmp, country = government +8, 0) (agenda cost). Anchor: that tooltip code; +0x12 = disp32 of
// "mov rsi,[rax+0x1db0]" (country -> government), +0x2c = rel32 of the call to sub_6f5f90.
inline constexpr const char* kAgendaReady =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B D8 48 8B B0 ?? ?? ?? ?? 48 8B 4E 60 48 8B 11 FF 52 08 84 C0 0F 84 ?? ?? ?? ?? "
    "48 8B CE E8 ?? ?? ?? ?? 84 C0 74 ?? 48 8D 05 ?? ?? ?? ??";
inline constexpr int kArdGovOff = 0x12;
inline constexpr int kArdCall = 0x2c;
// sub_6f5f90 body up to the cost call (E8 at +0x27); +0x2f = "48 39 4B <disp8>" cmp [gov+progress], rcx.
inline constexpr uint8_t kAgendaReadyBody[] = {
    0x40, 0x53, 0x48, 0x83, 0xEC, 0x20, 0x48, 0x8B, 0xD9, 0x48, 0x8B, 0x49, 0x60, 0x48, 0x8B, 0x01, 0xFF, 0x50, 0x08, 0x84, 0xC0, 0x74};
inline constexpr int kArdCostCall = 0x27;
inline constexpr int kArdProgCmp = 0x2f;

// ---------------- Downgrade a starbase (2026-12-04, static, v4.6.1) ----------------
// Starbase view's downgrade button (sub_162e180) opens STARBASE_DOWNGRADE_DIALOG with a command embedded at dialog +0x330
// (vtable 0x25b53e0, 0x28 bytes): +0x20 starbase ID (starbase entry +8), +0x24 country ID (player manager +0x20).
// Validator slot 0x40 = sub_1ec9540(cmd, reason) -> sub_8b7680(starbase, country, reason, 1): STARBASE_DOWNGRADE_MOBILE /
// CONSTRUCTION_NOT_OWNER / STARBASE_DOWNGRADE_ALREADY_LOWEST_LEVEL / STARBASE_DOWNGRADE_IN_COMBAT / STARBASE_IN_USE.
// Execute slot 0x48 = sub_1ec94d0 -> sub_8b74c0(starbase) ("Starbase downgrade loop at level"). Clone slot 0x60 = sub_cf7230.
// Anchor: the dialog filling that embedded command (rbx = dialog). Minister 2220: starbase capacity 6/4 after over-upgrading.
inline constexpr const char* kStarbaseDowngrade =
    "C7 83 38 03 00 00 FF FF FF FF 44 89 AB 3C 03 00 00 C7 83 40 03 00 00 00 00 FF FF 66 C7 83 44 03 00 00 00 00 "
    "C6 83 46 03 00 00 00 44 89 AB 48 03 00 00 48 8D 05 ?? ?? ?? ?? 48 89 83 30 03 00 00 89 BB 50 03 00 00 41 8B 47 08 "
    "89 83 50 03 00 00 89 BB 54 03 00 00";
inline constexpr int kSbdVtbl = 0x35;

// ---------------- Disable / enable a building (2026-12-04, static, v4.6.1) ----------------
// Command vtable 0x2579858 (0x30 bytes; constructor sub_786230): +0x20 country, +0x24 colony ID, +0x28 building ID.
// Validator slot 0x40 = sub_7829d0(cmd, reason): CANNOT_DISABLE_BUILDING_NOT_VALID / _NOT_OWNER / _WRONG_TYPE / _RUINED.
// Execute slot 0x48 = sub_7828e0: TOGGLES bit 1 of building +0x1a8 (1 = disabled), then updates the colony.
// Anchor: the planet view's "can disable?" check (sub_16a47d0) fills the command on the stack and calls the validator.
// Minister 2282: wanted to stop a foundry_2's volatile-mote upkeep (replace-downgrade is refused).
inline constexpr const char* kBuildingToggle =
    "8B 40 08 C7 44 24 38 FF FF FF FF 45 33 C0 44 89 44 24 3C C7 44 24 40 00 00 FF FF 66 44 89 44 24 44 44 88 44 24 46 "
    "44 89 44 24 48 48 8D 15 ?? ?? ?? ?? 48 89 54 24 30 89 4C 24 50 89 5C 24 54 89 44 24 58 48 8B D6 48 8D 4C 24 30 E8";
inline constexpr int kBtVtbl = 0x2e;
// Validator prologue up to "mov rdx,[rip+building table]"; the rel32 follows (table: +0x18 data, +0x20 count, 16-byte cells,
// +8 pointer; building +8 = ID, +0x1a8 flags).
inline constexpr uint8_t kBtValidatorPrologue[] = {
    0x48, 0x89, 0x5C, 0x24, 0x08, 0x48, 0x89, 0x74, 0x24, 0x10, 0x48, 0x89, 0x7C, 0x24, 0x20, 0x55, 0x48, 0x8D, 0x6C, 0x24, 0xA9,
    0x48, 0x81, 0xEC, 0xA0, 0x00, 0x00, 0x00, 0x48, 0x8B, 0xFA, 0x48, 0x8B, 0xF1, 0x48, 0x8B, 0x15};

// ---------------- Downgrade a building (2026-12-23, static, v4.6.2) ----------------
// Planet view (sub_16ab5d0) opens one dialog (ctor sub_11ae790, vtable 0x25faa18) for both DOWNGRADE_BUILDING and
// DESTROY_BUILDING: it shows DOWNGRADE when the building type passes sub_4adb30 (type +0x61c = count of its upgrade-from list
// at +0x610; walks first entries to the root, true when root != the type) and !(building +0x1a8 & 1). Confirm
// (vtable index 34, sub_11aecf0) walks the type's upgrade-from chain (+0x61c/+0x610) and, when the building is not the chain
// root and !(+0x1a8 & 1), calls sub_11b19e0, which posts command vtable 0x2584c08 (0x30 bytes): +0x20 colony ID, +0x24
// building ID, +0x28 country ID. Validator slot 0x40 = sub_784fb0 (no reason text): colony + building valid and the building
// is in the colony (sub_eec030); it does NOT check ownership or that a lower tier exists - the Python layer does.
// Execute -> sub_eee270, which fires on_action "on_building_downgraded". (The other branch, vtable 0x2584b50, executes
// sub_f03ad0 "remove a Holding" = destroy.) Anchor: sub_11b19e0 from the sub_eec030 check to the command fill.
// Minister 2430.09: cut upkeep by downgrading factory_3 / physics_lab_2 / foundry_3.
inline constexpr const char* kBuildingDowngrade =
    "E8 ?? ?? ?? ?? 84 C0 0F 84 ?? ?? ?? ?? B9 30 00 00 00 E8 ?? ?? ?? ?? 48 89 45 67 C7 40 08 FF FF FF FF 44 89 60 0C "
    "C7 40 10 00 00 FF FF 66 C7 40 14 00 00 C6 40 16 00 44 89 60 18 48 8D 0D ?? ?? ?? ?? 48 89 08 89 78 20 89 58 24 89 70 28 33 D2";
inline constexpr int kBdVtbl = 0x3e;

// ---------------- 收藏岗位（favorite job，2026-12-02，静态） ----------------
// 界面点岗位"收藏"（sub_133e1d0）投命令 0x256f9b0（0x30）：+0x20 国家、+0x24 殖民地 ID、+0x28 岗位类型对象（= 岗位对象 +0x18）。
// 校验 sub_782850（查岗位类型、殖民地归属…）；执行 sub_eeabe0(殖民地, 岗位类型)：殖民地 +0x1060 的哈希表按 岗位类型 +0xb80（阶层键）存"该阶层的收藏岗位"——
// 同一岗位再点 = 取消收藏；别的岗位 = 替换。defines FAVORITE_JOB_WEIGHT_MULT = 10（同阶层里优先填）。存档键推测 favorite_jobs（exe 字符串，没设时不写）。
inline constexpr const char* kFavoriteJob =
    "4C 8B C9 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 81 18 07 00 00 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 "
    "48 8B 44 C8 08 48 85 C0 74 ?? 44 39 40 10 74 ?? 48 8B 05 ?? ?? ?? ?? 48 8B 70 18 49 8B 89 90 00 00 00 48 8B 89 A0 00 00 00 E8 ?? ?? ?? ?? "
    "8B 98 C0 00 00 00 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 8B 78 20 C7 44 24 28 FF FF FF FF 33 ED 89 6C 24 2C C7 44 24 30 00 00 FF FF 66 89 6C 24 34 "
    "40 88 6C 24 36 89 6C 24 38 4C 8D 3D ?? ?? ?? ?? 4C 89 7C 24 20 89 7C 24 40 89 5C 24 44 48 89 74 24 48 33 D2";
inline constexpr int kFjJobTbl = 0x06;  // mov rdx,[rip+] 全局：岗位表（0x3340fd0；+0x18 数据、+0x20 条数、每格 16 字节 +8 指针；项 +0x10 = ID）
inline constexpr int kFjVtbl = 0x96;

// ---------------- 地形改造（2026-12-02，录制 + 静态） ----------------
// 星球界面 Terraform 窗口点目标类型（sub_134b1b0）投命令 0x256fa68（0x30）：+0x20 星球 ID、+0x24 改造链接 ID（链接对象 +8 =
// common/terraform 全部 terraform_link 按文件名顺序的序号）、+0x28 国家。校验槽 0x40 = sub_780e30(cmd, 原因) → sub_780e40；执行 sub_780c80；克隆槽 0x60。
// 【已录制 2282.09，大臣同意】Salaam（星球 5179，高山）→ 大陆：+0x20 = 5179、+0x24 = 68（= 第 68 条：01_advanced 的 pc_alpine → pc_continental）、+0x28 = 0；
// 界面随即显示 "Terraforming to Continental World"（5000 能量、3600 天）。
inline constexpr const char* kTerraform =
    "48 8B 86 D0 00 00 00 C7 44 24 28 FF FF FF FF 33 ED 89 6C 24 2C C7 44 24 30 00 00 FF FF 66 89 6C 24 34 40 88 6C 24 36 89 6C 24 38 "
    "4C 8D 3D ?? ?? ?? ?? 4C 89 7C 24 20 89 7C 24 40 8B 70 08 89 74 24 44 89 5C 24 48";
inline constexpr int kTfVtbl = 0x2e;

// ---------------- 战争表（实时读厌战度 / 战斗数，2026-12-02，静态 + 读内存） ----------------
// sub_7d1ce6 一带：遍历国家 +0x3030（战争 ID 数组）/ +0x303c（条数），按全局战争表查（+0x18 数据、+0x20 条数、每格 16 字节 +8 指针，战争 +0x20 = ID）。
// 战争对象（存档写出 sub_9e1430）：+0x118 攻方厌战度、+0x120 守方厌战度（int64 ×100000）；+0xb8 战斗数组、+0xc4 战斗数。
// 【已验证，读内存 2412.02】战争 83886081：7386 / 10232 = 存档 0.07386 / 0.10232，战斗 5 = 存档 5 条；存档 war 段键 = 完整 ID。
// 4.6.2: the country object grew by 0x40 here: war ID array +0x3030 -> +0x3070, count +0x303c -> +0x307c. Both displacements
// are wildcarded and read from the match (kWtListOff / kWtCountOff); kWtGlobal unchanged.
inline constexpr const char* kWarTable =
    "4C 8B 99 ?? ?? 00 00 48 8B F1 48 63 81 ?? ?? 00 00 49 8D 2C 83 4C 3B DD 0F 84 ?? ?? ?? ?? 48 8B 3D ?? ?? ?? ?? 41 BE F8 00 00 00 "
    "48 8B 1D ?? ?? ?? ?? 48 85 FF 74 ?? 41 8B 13 8B C2 25 FF FF FF 00 3B 47 20 73 ?? 8B C8 48 8B 47 18 48 03 C9 4C 8B 4C C8 08 4D 85 C9 74 ?? 41 39 51 20";
inline constexpr int kWtGlobal = 0x21;
inline constexpr int kWtListOff = 0x03;   // mov r11,[rcx+disp32]     country -> war ID array
inline constexpr int kWtCountOff = 0x0d;  // movsxd rax,[rcx+disp32]  country -> war count

// ---------------- Election: support a candidate (2026-12-02, static) ----------------
// UI handler sub_13cfe60 posts command 0x2572528 (0x28 bytes): +0x20 country (player), +0x24 leader id (leader table 0x33410c8, id at +0x20).
// Validation sub_78b010(cmd, reasons) uses SELECT_LEADER / NOT_ENOUGH_UNITY / election_cost; execute sub_78ae70; clone slot 0x60 = sub_79b330.
// Not exercised in game yet (next election 2416.11.11 at the time).
inline constexpr const char* kElectionSupport =
    "48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? C7 45 E0 FF FF FF FF 45 33 E4 44 89 65 E4 C7 45 E8 00 00 FF FF 66 44 89 65 EC 44 88 65 EE "
    "44 89 65 F0 48 8D 0D ?? ?? ?? ?? 48 89 4D D8 BF FF FF FF FF 48 85 C0 75 ?? 44 8B F7 89 7D F8 EB ?? 44 8B 70 20 44 89 75 F8 48 85 DB 74 ?? 8B 7B 20";
inline constexpr int kEsVtbl = 0x31;

// ---------------- Build queue: reorder / cancel a queued item (2026-12-14, static, game 4.6.2) ----------------
// The row widget of a build queue (planet or shipyard; item id at widget+0x2f8) has an X and two arrows. Five commands,
// all 0x28 bytes with the standard header: +0x20 country (player), +0x24 queue item id (= the save's
// construction.item_mgr key). Their vtables follow CAddBuildableToQueueCommand's, 0xb8 apart (4.6.2: 0x25b78b8 bottom,
// 0x25b7970 down one, 0x25b7a28 top, 0x25b7ae0 up one, 0x25b7b98 remove). Validate = slot 0x40 (cmd, PdxString* reason):
// up / top refuse the first item with CANNOT_CHANGE_BUILDING_PRIO_TOP, all refuse a queue of another country
// (CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS). Execute = slot 0x48: up / down swap two ids in the queue's id array
// (queue+0x20, count +0x2c), remove calls the item's vtable slot 0x38 and then drops it (refund not read: measured from
// the save by the Python layer).
// kQueueCancelTip = the X button's tooltip handler sub_16c9a70 (validate only; the click handler sub_16c9990 calls it first).
inline constexpr const char* kQueueCancelTip =
    "40 53 48 83 EC 50 48 8B D9 48 8B 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 40 5C 41 "
    "8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B 54 C8 08 48 85 D2 74 ?? 44 39 42 20 74 ?? 48 "
    "8B 15 ?? ?? ?? ?? 8B 83 F8 02 00 00 48 85 D2 B9 FF FF FF FF 74 ?? 8B 4A 20 C7 44 24 28 FF FF FF FF 45 33 C0 44 89 "
    "44 24 2C C7 44 24 30 00 00 FF FF 66 44 89 44 24 34 44 88 44 24 36 44 89 44 24 38 89 4C 24 40 89 44 24 44 48 8D 05 "
    "?? ?? ?? ?? 48 89 44 24 20 33 D2 48 8D 4C 24 20 E8 ?? ?? ?? ?? 90 48 83 C4 50 5B C3";
inline constexpr int kQctVtbl = 0x98;  // lea rax, remove-from-queue command vtable

// kQueueMoveTip = the arrows' tooltip handler sub_16c9b30 (dl ? down one : up one, validate only).
inline constexpr const char* kQueueMoveTip =
    "48 89 5C 24 08 48 89 74 24 10 48 89 7C 24 18 55 48 8B EC 48 83 EC 50 49 8B F0 0F B6 DA 48 8B F9 48 8B 0D ?? ?? ?? "
    "?? E8 ?? ?? ?? ?? 4C 8B 0D ?? ?? ?? ?? 4D 85 C9 74 ?? 8B 50 5C 8B C2 25 FF FF FF 00 41 3B 41 20 73 ?? 8B C8 48 03 "
    "C9 49 8B 41 18 4C 8B 4C C8 08 4D 85 C9 74 ?? 41 39 51 20 74 ?? 4C 8B 0D ?? ?? ?? ?? 8B 87 F8 02 00 00 B9 FF FF FF "
    "FF 84 DB 74 ?? 4D 85 C9 74 ?? 41 8B 49 20 C7 45 D8 FF FF FF FF 33 D2 89 55 DC C7 45 E0 00 00 FF FF 66 89 55 E4 88 "
    "55 E6 89 55 E8 89 4D F0 89 45 F4 48 8D 05 ?? ?? ?? ?? 48 89 45 D0 48 8B D6 48 8D 4D D0 E8 ?? ?? ?? ?? 90 EB ?? 4D "
    "85 C9 74 ?? 41 8B 49 20 C7 45 D8 FF FF FF FF 33 D2 89 55 DC C7 45 E0 00 00 FF FF 66 89 55 E4 88 55 E6 89 55 E8 89 "
    "4D F0 89 45 F4 48 8D 05 ?? ?? ?? ?? 48 89 45 D0 48 8B D6 48 8D 4D D0 E8 ?? ?? ?? ?? 90 48 8B 5C 24 60 48 8B 74 24 "
    "68 48 8B 7C 24 70 48 83 C4 50";
inline constexpr int kQmtDownVtbl = 0xa6;  // lea rax, move-down-one command vtable
inline constexpr int kQmtUpVtbl = 0xec;    // lea rax, move-up-one command vtable

// kQueueMoveClick = the arrows' click handlers sub_16c9c50 (up) and sub_16c9dd0 (down). They are byte-identical apart
// from rip displacements, so this pattern has exactly TWO hits. Each handler asks an input object (vtable slot 0x28;
// a held modifier key) and posts "all the way" (first lea) or "one step" (second lea). The one-step vtable tells the
// two hits apart: it must equal kQueueMoveTip's vtable for that direction.
inline constexpr const char* kQueueMoveClick =
    "48 89 5C 24 08 48 89 74 24 18 48 89 7C 24 20 55 41 56 41 57 48 8B EC 48 83 EC 50 48 8B F9 48 8B 0D ?? ?? ?? ?? E8 "
    "?? ?? ?? ?? 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 44 8B 40 5C 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 "
    "48 8B 42 18 48 8B 5C C8 08 48 85 DB 74 ?? 44 39 43 20 74 ?? 48 8B 1D ?? ?? ?? ?? 48 8B 05 ?? ?? ?? ?? 48 8B 88 00 "
    "01 00 00 48 8B 01 FF 50 28 8B BF F8 02 00 00 84 C0 74 ?? 48 85 DB 75 ?? BB FF FF FF FF EB ?? 8B 5B 20 C7 45 D8 FF "
    "FF FF FF 33 F6 89 75 DC C7 45 E0 00 00 FF FF 66 89 75 E4 40 88 75 E6 89 75 E8 89 5D F0 89 7D F4 4C 8D 3D ?? ?? ?? "
    "?? 4C 89 7D D0 33 D2 48 8D 4D D0 E8 ?? ?? ?? ?? EB ?? 48 85 DB 75 ?? BB FF FF FF FF EB ?? 8B 5B 20 C7 45 D8 FF FF "
    "FF FF 33 F6 89 75 DC C7 45 E0 00 00 FF FF 66 89 75 E4 40 88 75 E6 89 75 E8 89 5D F0 89 7D F4 4C 8D 3D ?? ?? ?? ?? "
    "4C 89 7D D0 33 D2 48 8D 4D D0 E8 ?? ?? ?? ?? 84 C0 74 ?? B9 28 00 00 00 E8 ?? ?? ?? ?? 48 89 45 28 C7 40 08 FF FF "
    "FF FF 89 70 0C C7 40 10 00 00 FF FF 66 C7 40 14 00 00 C6 40 16 00 89 70 18 89 58 20 89 78 24 4C 89 38 33 D2 48 8B "
    "C8 E8 ?? ?? ?? ?? 90 4C 8D 5C 24 50 49 8B 5B 20 49 8B 73 30 49 8B 7B 38 49 8B E3 41 5F 41 5E 5D C3";
inline constexpr int kQmcFarVtbl = 0xbb;    // lea r15, move-to-top / move-to-bottom command vtable
inline constexpr int kQmcStepVtbl = 0x106;  // lea r15, move-up-one / move-down-one command vtable


// ---- Galaxy-map camera (2026-12-14, 4.6.2, static + live reads; docs/re_notes.md "Galaxy camera") ----
// Console "goto x y" handler (sub_fe55a0), whole function. +0x6c = rel32 of "mov rcx,[rip+holder]" (the map view holder;
// the camera object is holder+0x218). The literals in the tail are the fields the op uses, so a layout change makes the
// signature miss instead of writing somewhere else: "80 B9 84 04 00 00 00" = busy byte holder+0x484 (must be 0),
// "F3 0F 11 81 48 04 00 00" / 4C 04 / 50 04 = target x / 0 / y (camera units = 2 x save coordinates).
inline constexpr const char* kCameraGoto =
    "48 89 5C 24 08 48 89 74 24 10 57 48 83 EC 20 48 8B FA 48 8B D9 33 C0 89 41 08 48 89 41 10 48 89 41 18 48 89 41 28 "
    "48 C7 41 30 0F 00 00 00 88 41 18 88 01 83 7A 14 02 75 ?? 48 8B 4A 08 48 83 C1 10 48 83 79 18 10 72 ?? 48 8B 09 "
    "E8 ?? ?? ?? ?? 8B F0 48 8B 4F 08 48 83 C1 40 48 83 79 18 10 72 ?? 48 8B 09 E8 ?? ?? ?? ?? 48 8B 0D ?? ?? ?? ?? "
    "48 85 C9 74 ?? 66 0F 6E C6 0F 5B C0 66 0F 6E D0 0F 5B D2 0F 57 C9 80 B9 84 04 00 00 00 75 ?? F3 0F 11 81 48 04 00 "
    "00 F3 0F 11 89 4C 04 00 00 F3 0F 11 91 50 04 00 00 C6 03 01 48 8B C3 48 8B 5C 24 30 48 8B 74 24 38 48 83 C4 20 5F "
    "C3";
inline constexpr int kCgHolder = 0x6c;
// Camera height -> zoom step index (sub_1069ce0), whole function. "83 B9 74 02 00 00 FF" = camera+0x274 current system id
// (-1 = galaxy map); +0x1c = rel32 of "lea r8,[rip+galaxy steps]" (float* to the step heights), +0x23 = rel32 of
// "lea rax,[rip+count]" (int). Live on 4.6.2: 7 steps = 100 200 400 600 900 1500 3000.
inline constexpr const char* kCameraHeightToStep =
    "83 B9 74 02 00 00 FF 74 ?? 4C 8D 81 D0 02 00 00 48 8D 81 DC 02 00 00 EB ?? 4C 8D 05 ?? ?? ?? ?? 48 8D 05 ?? ?? ?? ?? "
    "8B 10 33 C9 85 D2 7E ?? 4D 8B 08 48 63 C1 F3 41 0F 10 04 81 0F 2F C1 73 ?? FF C1 3B CA 7C ?? 8D 42 FF C3 8B C1 C3";
inline constexpr int kChSteps = 0x1c;
inline constexpr int kChCount = 0x23;
// Galaxy-step reset (sub_1067fa0), prologue: "48 C7 81 74 02 00 00 FF FF FF FF" clears camera+0x274/+0x278 and
// "89 81 4C 02 00 00" stores count-1 into camera+0x24c = the zoom step index. Only matched to pin those two offsets.
inline constexpr const char* kCameraStepReset =
    "48 89 5C 24 08 57 48 83 EC 20 48 C7 81 74 02 00 00 FF FF FF FF 48 8D B9 18 02 00 00 8B 05 ?? ?? ?? ?? 48 8B D9 FF "
    "C8 89 81 4C 02 00 00";

}  // namespace bridge::sig

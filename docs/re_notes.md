<!-- Full project history and reverse-engineering notes (was CLAUDE.md until 2026-12-14). Append new findings at the end, dated. Grep, do not read whole. -->
# Stellaris MCP Bridge（聊天治国）

## 目标
通过逆向 Stellaris（群星）Windows 版，注入一个 DLL，把游戏的控制台/效果脚本执行能力暴露给外部，
再包一层 MCP（Model Context Protocol）服务器，让 Claude 能通过对话查询帝国状态、下达治国指令。

## 硬约束
- 只用于**单机自定义局**：非铁人模式（Ironman），不联机。不需要考虑校验和、成就、OOS（Out of Sync，联机不同步）。
- 不公开分发注入用的二进制（EULA 风险）。
- 平台：Windows x64，Steam 版。开发期在 Steam → 属性 → 测试版（Betas）锁定游戏版本，防止自动更新导致地址失效。

## 核心思路
**不逆向游戏逻辑本身，只逆向"控制台命令执行"这一个入口。**
控制台 / `run` 命令最终都会调用引擎内部"解析并执行一段效果脚本"的函数。钩住它，
就等于拿到整套效果脚本语言作为写接口（set_policy、declare_war、舰队 queue_actions、建造、外交……），
不需要逐个逆向游戏函数。

## 架构
```
Claude ⇄ MCP Server (Python, FastMCP) ⇄ named pipe / localhost TCP (JSON lines) ⇄ 注入 DLL ⇄ 游戏主线程
```

### 1. 注入层（C++，`native/`）
- **加载方式**：代理 DLL（proxy DLL），伪装成游戏实际导入的系统库（候选 `version.dll` / `winmm.dll` / `dinput8.dll`）。
  具体选哪个要先用 `dumpbin /imports stellaris.exe` 或 Process Monitor 确认，**不要假设**。
  代理 DLL 需要把原函数转发到 System32 下的真实 DLL。
- **Hook 库**：MinHook 或 safetyhook。
- **地址定位**：一律用 AOB（Array of Bytes）特征码扫描，**禁止写死偏移**。特征码集中放在 `native/src/signatures.h`，未知的先留占位并标 `TODO(RE)`。
- **需要钩/调用的目标**（全部待逆向）：
  1. `ConsoleExecuteLine`：控制台执行一整行输入的顶层函数。起步阶段直接调它，等价于替玩家敲命令。
  2. `ExecuteEffectScript`：`run` 命令内部"解析 + 在某 scope 执行效果"的函数。拿到后可以绕过文件直接喂字符串。
  3. 主线程每帧调用的函数（tick），用于在安全线程上执行队列里的指令。
- **线程模型（最关键，崩溃高发区）**：
  - IPC 线程**只负责入队**，绝不直接调用任何游戏函数。
  - 在 tick 钩子里由主线程出队执行，结果回写给 IPC 线程。
  - 选哪个函数做 tick：先用 x64dbg 在控制台执行函数上下断点，手敲一条命令，记录命中时的 TID（线程 ID）；
    tick 钩子必须跑在同一个线程上。常见候选是渲染的 Present，但**必须先验证线程一致**。
- **IPC**：命名管道（named pipe），协议为 JSON lines：
  - 请求 `{"id": 1, "op": "exec_console", "line": "cash 1000"}`
  - 响应 `{"id": 1, "ok": true, "output": "..."}`
- **日志**：写到游戏目录下的 `mcp_bridge.log`，DLL 加载、特征码命中与否、每条指令的执行结果都要记录。

### 2. MCP 层（Python，`mcp_server/`）
- 用 FastMCP。连接注入 DLL 的命名管道。
- **底层工具**：`exec_console(line)`、`exec_effect(script, country_id)`、`pause()`、`unpause()`、`save(name)`。
- **高层工具**（由服务端翻译成效果脚本）：`get_empire_summary`、`list_planets`、`list_fleets`、`set_policy`、
  `declare_war`、`move_fleet`、`set_research` 等。所有国家相关工具带可选 `country_id` 参数，
  以后可以让多个帝国各接一个 LLM（配合控制台 `play <id>` / 观察者模式）。
- **读状态**：先不逆向内存。执行 `save` 生成新存档 → 解析存档（`.sav` 是 zip，里面的 `gamestate` 是 Clausewitz 明文格式）。
  后期存档有几十 MB，**绝不能整份喂给模型**：工具必须做成按需查询 + 摘要。

### 3. 玩法形态
单机局里用户扮演"皇帝"，游戏每月 / 每年暂停一次开"朝会"，在 Claude 里议事、下旨，执行后继续。
不追求实时微操。

**理想 UX（用户原话）**：能在游戏和聊天之间切来切去，"大臣"就是一个画中画（picture-in-picture）的聊天框。
- 短期：游戏用无边框窗口，Claude 桌面版用 PowerToys Always On Top（Win+Ctrl+T）钉在最上层。
- 长期：DLL 注入后，借游戏自带的 ImGui（exe 里有 `imgui show` 相关字符串）把聊天框直接画进游戏。
- 对 M0 的约束：按键桥接执行时会短暂抢焦点，执行完必须把焦点还给原窗口；**SendInput 只会发给前台窗口**，所以每个键之前都要确认前台仍是游戏（见 M0 踩坑）。

## M0（不注入）—— 已跑通 2026-11-29
```
Claude ⇄ MCP Server (Python, mcp 2.x MCPServer, stdio)
          ├─ 写：写 Documents/.../mcp_cmd.txt → SendInput 敲 ` + "run mcp_cmd.txt" + Enter + ` → 焦点还原
          ├─ 回执：命令文件末尾追加 effect log = "mcp_ack_<nonce>"，在 logs/game.log 里等这行（还能拿到游戏日期）
          ├─ 报错：执行前后 logs/error.log 的增量
          └─ 读：debug_dumpgamestate mcp → save games/dump_mcp.sav.txt → 按顶层段懒解析
```
- 代码：`mcp_server/stellaris_mcp/`（`keyboard.py` 按键、`console.py` 执行器、`clausewitz.py` 解析器、
  `gamestate.py` 查询、`localisation.py` 名字渲染、`server.py` MCP 工具）。
- 工具：`exec_console` / `exec_effect` / `eval_text` / `pause` / `unpause` / `refresh_state` /
  `get_empire_summary` / `list_countries` / `list_planets` / `list_fleets` / `query_gamestate`。
- 注册：项目根目录 `.mcp.json`（Claude Code 在本目录开会话时加载）。venv 在 `.venv/`。
- 测试：`.venv\Scripts\python tests\e2e_stdio.py`（真实 stdio 客户端驱动运行中的游戏，5 项检查）。
  前提：游戏开着非铁人局、**控制台关着**、玩家是 country 0。会给这局加 123 能量。
- 实测性能：每次控制台执行约 1.5–1.7 秒；导出 + 解析快照约 2.6–3.3 秒（开局规模）；连续 10 次 effect 10/10 成功。
- mcp 2.x 注意：`FastMCP` 已改名为 `from mcp.server.mcpserver import MCPServer`；`CallToolResult.is_error`（不是 `isError`）。

### M0 踩坑与已验证结论
- **控制台开关状态未知**：` 是开/关切换。控制台本来开着时，第一下会把它关掉，后面的字被当成游戏快捷键（空格 = 暂停/继续，
  实测把游戏取消了暂停）。回执超时就报错、不自动重试。注入版没有这个问题。
- **焦点会被抢走**：有一次按键敲进了 Claude 聊天框并被回车发送。现在每个键之前都检查前台窗口，不是游戏就立刻中止（`FocusLost`）。
- **error.log 和 game.log 都会对完全相同的行去重**：同样的错误 / 同样的 log 文本第二次不再写入。
  对策：`exec_effect` 改走 `effect_file <一次性文件名>`（报错带文件名，每次唯一，还支持多行、行号准确）；
  `eval_text` 给每条 log 加一次性前缀。
- **`effect log = "..."` 支持本地化命令**：`[Root.GetName]` / `[This.GetName]` 能求值，输出到 game.log，
  是不用 dump 的轻量读通道。`[This.GetID]`、`[This.GetResourceStockpile.energy]` 输出为空。
- **`play` / `observe` 延迟生效**：同一批（同一个 run 文件）里 `play 2` 后面的 effect 仍作用于旧国家，紧跟的 `play 0` 也被吞掉，
  最后停在了 `play 2`。单独一批执行就正常。执行器现在禁止把它们和其他命令混在同一批。
- **`play <n>` 的 n = country ID 的低 24 位**：`play 2` → country `16777218`（`0x01000002`，Kazam Mosaic）；`play 1` → country `1`。
  → `country_id` 支持可以做成三次独立调用：`play <id & 0xFFFFFF>` → effect → `play <原国家>`（约 5 秒，未实现）。
- **存档里的星球 ID 异常**：`country.capital` / `owned_planets` / 星系 `colonies` 都是 `2264924160`（`0x87000000`），
  而 planets 表里这个键对应的是恒星 Sol，地球的键是 `3`（`owner=0`）。原因不明，查询一律以星球自身的 `owner` 字段为准。TODO：后期存档再核对。
- **dump 文件没有结束标记**（最后一行是普通键值），所以靠"大小连续两次不变"判断写完。dump 是否同步写盘仍未验证。
- `run` 文件末尾的空行会被当成一条空命令，回显 `Unknown command`；现在写文件时末尾不加换行。

### 手动触发模式（2026-11-29 加，用户批准）
- 开关：环境变量 `STELLARIS_TRIGGER=manual`（默认 `keyboard`）；超时 `STELLARIS_ACK_TIMEOUT`（manual 默认 120 秒）。
- manual 模式下程序只写 `mcp_cmd.txt` + 提示音，等 game.log 回执；由皇帝在游戏里触发 `run mcp_cmd.txt`。
- 写操作（exec_effect / exec_console / pause）在同一批末尾追加 `debug_dumpgamestate mcp`，一次触发同时执行 + 刷新快照；
  读工具在 manual 模式下默认直接用现有快照（dump 文件 mtime 变了就自动重载），不会为了读去要求按键。
- **防重放**：每批结束（成功 / 超时 / 出错）都把 `mcp_cmd.txt` 重置成 `effect log = "mcp_idle"`，迟按、多按不会重复执行上一批。
- 导出不再先删旧文件：记下旧 mtime/size，等它变化且大小稳定；失败时旧快照保留。
- 触发器：`tools/trigger_hotkey.py`（Python，F9，无需安装，只在 Stellaris 前台时生效）；`tools/stellaris_trigger.ahk`（AHK v2，未验证，本机没装 AHK）。

### 按键注入的可靠性问题（未解决）
- **SendInput 发给群星（SDL 窗口，类名 `SDL_app`）的键会丢**，尤其是一段时间没输入后的第一个 `：控制台没打开，
  后面的 `run mcp_cmd.txt` 被当成快捷键 → 实测打开过星系搜索框、切到银河地图、把游戏窗口最小化。
  F9 触发器实测：3 次里第 1 次丢键、第 2 次成功、第 3 次失焦中止。之前键盘模式连续 10/10 成功只是运气。
- **游戏内修饰键卡住**：游戏漏收 Shift/Ctrl/Alt 的松开事件后，以为一直按着，` 不再开关控制台（补按一下 Shift/Ctrl 就好）。
  已加：每次序列前补发修饰键松开事件；`focus()` 不再把绕焦点用的 Alt 敲给游戏；按键按住 80ms。改后仍丢过一次键。
- **游戏里有输入框拿着焦点时**（星系搜索、改名等），` 会被当成字符输进去，控制台打不开。
- ↑ 能调出控制台历史，但历史可能是一条输错的命令（实测调出 `run mcp_cmd.txte`），所以触发器每次完整敲命令。
- 结论：**人亲手按键是可靠的**（电脑操控发的键也一直可靠，按住时间更长）；程序合成按键不可靠。根治靠注入（M1–M3）。
- Claude 桌面窗口被钉成置顶（topmost）时，键盘模式的抢焦点更容易出问题。
- 试玩会话的 cwd 必须是 `stellaris-mcp`，否则项目 `.mcp.json` 不会被加载。

## M1（代理 DLL）—— 已完成 2026-11-29
- 代码：`native/`。`src/dllmain.cpp`（加载 System32 真 version.dll + 日志）、`src/proxy_stubs.asm`（每个导出一条
  `jmp [g_real+i*8]`，与签名无关，未公开的 `GetFileVersionInfoByHandle` 也能透传）、`src/version.def`（17 个导出，
  名字和序号照抄本机系统 DLL；`VerLanguageNameA/W` 照系统做法转发到 KERNEL32）、`src/log.cpp`、`src/signatures.h`（M2 占位）。
- 构建：`native\build.cmd`（VS 2022 Build Tools 自带的 CMake + Ninja，Release x64，静态 CRT，产物只依赖 KERNEL32）。
- 测试：`native\build\proxy_test.exe <version.dll> <文件...>`，通过代理和系统 DLL 读版本信息逐字节对比。
- 部署：`powershell -ExecutionPolicy Bypass -File native\deploy.ps1 install|uninstall|status`（游戏运行时拒绝操作；
  只覆盖 / 删除带 `mcp_bridge M1` 标记的 DLL，不会误删别的 mod 加载器）。注意 PS 5.1 脚本要带 UTF-8 BOM。
- 实测：游戏进程同时加载了 `Stellaris\VERSION.dll`（代理）和 `system32\version.dll`（真），正常进主菜单，
  `CloseMainWindow` 正常退出，`mcp_bridge.log` 记录 attached → 15/15 exports resolved → detached (process exit)。
- 已知：DllMain 里 LoadLibrary 真 DLL（非微软推荐但实践通用），如出现加载死锁再改懒加载。
- 现象：直接运行 exe 启动时游戏窗口会最小化，需要手动还原（与 DLL 无关，M1 前就这样）。

## M2（控制台执行入口）—— 已完成 2026-11-29（v4.6.0）
**怎么找到的**（`tools/re/pe_tools.py` + Capstone，纯静态）：`"Unknown command"` 只被一处代码引用 → 所在函数
`sub_1cf6920` 里还有 `"Console not available in multiplayer or ironman mode."`、`"Command available only for developers."`、
`"Console Error - command has missing action."` → 它就是命令分发器；它的调用方之一是 `run` 的处理函数（引用 `"Couldn't find file."`），
另一个调用方 `sub_1cd59d0` 是"把 C 字符串当控制台命令执行"的完整模板（下称 ConsoleExecuteString）。

**调用链（v4.6.0 RVA，仅供对照；代码里一律用特征码解析）**：
| RVA | 作用 | 签名（x64 fastcall） |
|---|---|---|
| `0x173dd0` | PdxString 赋值 | `void(PdxString* self, const char* s, size_t len)` |
| `0x172dc0` | 按分隔符切分 | `void(PdxString* src, TokenList* out, char sep)` |
| `0x1837c0` | 取控制台管理器单例（全局 `.data 0x3382028`，为空时 new 0xb0） | `void*()` |
| `0x1cf6920` | **执行一条已切分的命令（ConsoleExecuteLine 核心）** | `void*(void* mgr, ExecResult* out, TokenList* tokens)` |
| `0x173220` | TokenList 析构 | `void(TokenList*)` |
| `0x1d1c5d0` | 释放字符串堆内存 | `void(void*)` |
| `0x21da1ac` | 释放 TokenList 数据数组（jmp 到 0x1d1c5d0） | `void(void*)` |
| `0x24d3270` | TokenList 虚表（.rdata） | — |

**数据布局（已运行时验证：能正确读出玩家敲的命令和结果文本）**：
- `PdxString`（0x30）：`+0 int kind`（释放时 `kind==1` 表示不拥有内存）、`+0x10` MSVC `std::string`（SSO 16 字节 / 堆指针，`+0x20` size，`+0x28` cap，cap≥16 在堆上）。初始化：全 0，cap=15。
- `TokenList`（0x18）：`{vtbl, PdxString* data, int cap, int count}`。
- `ExecResult`（约 0x38）：`+0 uint8 ok`、`+8 PdxString 结果文本`（就是控制台显示的那行，含颜色控制符如 `H`）。

**实现**：`native/src/game.cpp`。一个锚点特征码（`signatures.h::kConsoleExecAnchor`，194 字节，v4.6.0 唯一匹配）解出全部 8 个地址；
`Execute` 开头 15 字节（三条 `mov [rsp+x],reg`）逐字节比对后，手写 14 字节绝对跳转钩子 + 跳板（未用 MinHook）。
`exec_line()` 照抄 ConsoleExecuteString 流程，全程 SEH 保护。

**运行时验证**（`mcp_bridge.log`）：
```
sig ConsoleExecAnchor: 1 hit(s) / anchor at rva 0x1cd5a4a / resolved: ... crosscheck=ok / Execute hook installed.
console exec [tid 20836]: "help effect" -> ok=1 "effect [{effect script}] - execute effect"
M2 selftest exec_line("cash 1000"): call_ok=1 ok=1 text="United Nations of Earth gets 1000 HEnergy Credits!"
```
游戏内能量 200 → 1.2K。**控制台执行线程 = 20836 = DllMain 被加载时的线程 = 游戏主线程。**

**对 M3 的意义**：
- 结果文本能直接拿到 → IPC 响应里的 `output` 不用再读 error.log / game.log。
- tick 候选：既然控制台跑在主线程，最省事的方案可能是子类化游戏窗口过程（`SetWindowLongPtr(GWLP_WNDPROC)`），
  IPC 线程 `PostMessage(WM_APP+n)`，由窗口过程在主线程上出队执行——前提是**窗口由主线程创建、消息由主线程泵**，需先验证
  （窗口过程里记 TID，与 20836 比对）。不行再找 DX9 Present。

## M3（命名管道 + 主线程队列）—— 已完成 2026-11-29
- **主线程执行方式：子类化游戏窗口过程**，不找 tick 函数。IPC 线程入队后 `PostMessage(RegisterWindowMessage("stellaris_mcp_bridge_exec"))`，
  窗口过程（主线程泵消息时调用）出队执行。【已验证】游戏窗口（类名 `SDL_app`）由主线程创建：owner tid == 加载 DLL 的线程 == 控制台执行线程；
  挂之前会校验，不一致就拒绝挂。代码：`native/src/mainthread.cpp`。
- **超时语义**：IPC 等待默认 15 秒；主线程还没取走的请求超时后标记作废，之后不会再执行；已经开始执行的则等它做完再返回
  （不会出现"执行了却报超时"）。
- **管道**：`\\.\pipe\stellaris_mcp_bridge`，JSON lines，单客户端，`PIPE_REJECT_REMOTE_CLIENTS` + 默认 ACL
  （本机以同一用户运行的任何程序都能经它执行控制台命令——单机自定义局可接受）。代码：`native/src/ipc.cpp`、`json_lite.cpp`（自写极简 JSON，无第三方依赖）。
  - `{"id":1,"op":"exec_console","line":"cash 1000","timeout_ms":15000}` → `{"id":1,"ok":true,"game_ok":true,"tid":28108,"ms":12.0,"output":"..."}`
  - `{"id":2,"op":"ping"}` → `{"id":2,"ok":true,"bridge":"M3","main_tid":28108,"dispatcher_ready":true}`
  - `ok` = 主线程确实执行了；`game_ok` = 游戏自己的状态字节（未知命令 / 不在游戏中为 false）；`output` = 控制台结果文本
    （**只有最后一行**：`trigger` 只返回 `Trigger returned: TRUE`，tooltip 那行是另外打印的，拿不到）。颜色控制符是 `\x11`+字母。
- Python 客户端：`mcp_server/stellaris_mcp/pipe.py`；MCP 服务器默认 `STELLARIS_TRIGGER=pipe`（键盘 / 手动模式保留为备用）。
- 验收（`tests/m3_pipe_test.py`）：主菜单里 `cash 1000` → `game_ok=false "No valid Player"`、未知命令 → `Unknown command`；
  进局后 `cash 1000` → `game_ok=true "United Nations of Earth gets 1000 Energy Credits!"`；
  **游戏运行（非暂停）时连发 100 条 effect：0 失败，全部在主线程，游戏保持响应。**
- 延迟：暂停时每条 4–12 ms；**运行中 p50 315 ms**（推测窗口在后台时主线程泵消息变慢，未深究）。
- MCP 端到端（`tests/e2e_stdio.py`，pipe 模式）5/5 通过：写操作约 0.7 s（主要是等 game.log 回执拿日期），刷新快照约 1.7 s，全程不碰键盘。
- 注意：语法错误的效果脚本控制台照样返回 `Executing effect script.`，错误只在 error.log 里 → 仍要收集 error.log 增量。

## M5（部分）：四个新查询 + 战争迷雾 —— 2026-11-29
- 新工具：`get_planet(planet_id)`（规划、总督、稳定度、犯罪、住房、区划、建筑、岗位、人口组、建造队列）、`get_research`（三方向三选一、
  研究点、自动研究）、`get_events`（player_event + message，标题已本地化）、`get_diplomacy`（有关系记录的国家：信任 / 威胁 / 接壤 / 相对军力；
  涉及我方的战争 / 联邦 / 停战原文透传）。代码：`mcp_server/stellaris_mcp/gamestate.py`。
- **战争迷雾**（`STELLARIS_FOG`，默认 on）：只认已接触国家（玩家 `relations_manager.relation` 里 `contact=yes`）；他国只给外交界面级信息，
  实力只给相对档位（远强 / 略强 / 相当 / 略弱 / 远弱）；他国星球 / 舰队 / 内政、`query_gamestate` 下钻非我方对象一律抛 `FogError`。
  迷雾只管信息，控制台作弊命令不归它管。`intel_level`（590 项数组）索引方式未弄清，**没有用来判断**。
- 已核对的存档事实：
  - **ID 谜团解开**：`country.capital` / `owned_planets` / 星系 `colonies` 存的是**殖民地 ID**（colony 表的键），星球自身的 `colony` 字段指向它；
    planets 表里同名键 `2264924160` 是恒星 Sol 纯属不同表编号碰巧相同。
  - 殖民地 → `districts`（type / level）、`buildings_cache` → `buildings`（type）、`pop_jobs`（type / workforce / max_workforce，-1 = 无）、
    `pop_groups`（key.species / key.category=阶层 / size / happiness）。人口类数值是内部数值（地球开局 5200），与界面换算未核实，字段名统一加 `_internal`。
  - 建造队列：星球 `build_queue` = 队列 ID；`construction.item_mgr.items[*].queue` 指向它。
  - 解析器重复键没问题（`relation={..} relation={..}` → Repeated）。开局只有 1 条 relation（country 22 = 海盗 Privateers）。
  - `economy_power` 所有国家都是 1.0（本版本不用），已从输出去掉。
- **未验证（等游戏里出现再核对）**：在研科技的字段名（开局没选研究时存档里没有）；player_event 是否等于"待抉择弹窗"；战争 / 联邦 / 停战 / 条约的结构。
- **管道单客户端问题**：M3 版 DLL 只允许 1 个客户端，而 Python 客户端原先是长连接 → 大臣会话的 MCP 服务器一直占着管道，别的会话 / 测试脚本连不上。
  已修：客户端改为每次请求连接、用完即断；DLL 改为 `PIPE_UNLIMITED_INSTANCES` + 每客户端一个线程（命令仍进同一个主线程队列）。新 DLL 需重启游戏才生效。
- 注意：已在运行的 MCP 服务器进程用的是它启动时的旧代码；改了 Python 代码后要在那个会话里 `/mcp` → Reconnect（或开新会话）才生效。
- 已验证（新 DLL）：1 个长连接客户端 + 4 个并发短连接客户端同时请求，全部成功；`tests/e2e_stdio.py` 10/10 通过（含迷雾拒绝）。
- **mcp 2.x 会把工具里普通异常的文字藏起来**（模型只看到 "Error executing tool X"）。`server.py` 的 `_guard` 统一处理：
  迷雾拒绝 → 正常返回 `{"denied": true, "reason": ...}`；管道 / 控制台 / 参数 / 找不到对象 → `ToolError`（原文透传）；其他异常保持原样（真 bug）。
- 测试坑：bash heredoc 里写 `r'\\.\pipe\...'` 会被吃掉一个反斜杠，测试脚本请用 `stellaris_mcp.pipe.PIPE_NAME` 常量。

## 命令层（玩家指令录制 + 回放）—— 2026-11-29
**为什么**：选研究、自动探索、修前哨、建造、外交提案等 UI 操作在脚本里没有对应效果（effects.log 里只有 finish_research /
create_starbase / set_surveyed 这类不扣资源的作弊效果）。群星为联机同步，所有玩家操作都封装成命令对象，统一入队。

**入口（v4.6.0，特征码在 `native/src/signatures.h`）**：
- `PostCommand`（0x68d690，600 处调用 / 515 个函数）：`void(Command*, bool force)`。取当前玩家国家；force=false 时调 cmd->vtbl[0xb0] 和
  国家权限检查；通过后入队，未接收则销毁。命令对象所有权交给队列。
- `EnqueueCommand`（0x1c0bd90）：真正入队，写 cmd+8 = 发送方玩家编号、cmd+0x12 = 时间戳。PostCommand 只是它 13 个调用方之一。
- 命令对象公共头 0x20 字节：+0 vtbl，+8 -1，+0xc 0，+0x10 0xffff0000，+0x14 u16 0，+0x16 u8 0，+0x18 0；各命令字段从 +0x20 起。
- 线索来源：exe 字符串 `"Posted Peace Offer Command"`（控制台 peace 命令投递命令的代码）、`commands_*.cpp` 断言路径。
  `"No more commands allowed!"` 那条是 hotjoin 的日志，不是入口（走过弯路）。

**录制器**（`native/src/commands.cpp`）：钩 EnqueueCommand，默认关闭；IPC `record_commands {on,max}` 打开，`recent_commands {max}` 取回
（虚表 RVA、6 层调用栈 RVA、对象前 0x80 字节）。录到 0x80 字节里后半段常是堆残留，字段含义要回到构造代码（调用栈 frames[1]）里看。
首轮录制样本存在 `tools/re/recorded_commands_2026-11-29.txt`。

**已录到的命令类（vtbl RVA → 含义 → 构造代码）**：
| vtbl | 含义 | 构造处 |
|---|---|---|
| 0x259aa38 | 舰队移动 | 0x1056f35 |
| 0x2573238 | **选研究** | 0x10f5510（锚点 0x10f554e） |
| 0x259add0 | **修前哨（建恒星基地）** | 0x1160580（锚点 0x1160594） |
| 0x259a230 | 舰队自动化 | 0x139c440（锚点 0x139c4a1） |
| 0x258bc70 | 选择事件选项（首次接触问候等） | 0x9f38ff 附近 |
| 0x2589d00 | 未知，弹窗时自动产生 | 0x3c41ef |

**已实现的回放（DLL `native/src/actions.cpp`，IPC op，主线程执行，SEH 保护，游戏自己的合法性检查不通过就拒绝）**：
- `research {tech}`：0x30 字节命令，+0x20 国家 ID（sub_302220(玩家管理器)+0x20），+0x28 科技对象指针。
  科技指针：线性扫描科技数据库（全局 0x333e580：+0x70 条目数组、64 字节一格、格数 [+0x7c]+1+byte[+0x80]、+4 状态 0xff=空、
  +0x18 std::string 键、+0x38 科技指针、科技 byte[+0x71]!=0 无效）。投递前调 sub_8f9b10(国家+0x1aa0, 科技, 0) 检查能否研究。
  【已验证】未知科技 → 拒绝；不在当前三选一 → 游戏拒绝；合法 → 存档出现 `tech_status.<area>_queue`。
- `build_outpost {fleet_id, system_id}`：0x40 字节命令，+0x20 舰队 ID，+0x28 建造类型常量（rdata 0x2513780），+0x30 3，+0x34 -1，
  +0x38 星系 ID，+0x3c 0x0a（录制所得，UI 对象 +0x70，含义未明），+0x3d/+0x3e 0。投递前调 cmd->vtbl[0x40] 检查。
  【已验证】在自家星系修 / 用科学船修 → 游戏拒绝；建造船 → 舰队出现 `build_orbital_station_order`，合金 200→110（正常扣费）。
- `automate_fleet {fleet_id, options, mode, flags}`：【已验证】科学船开启后面板显示 "Fleet Automation Idle"，跑几天后
  `current_order = automate_fleet_order → survey_planet_order`，自己开往邻近星系勘测。做法（照 0x139c440）：
  1. 伪造自动化面板模型：+0x30 u16 flags（录制为 3），+0x38 起 CVector（data +0x40，count +0x4c）= 勾选项 PdxString 数组；
     其余两个 CVector（+0x00 / +0x18）为空（录制时也为空）。
  2. `sub_139c140(未用, 舰队ID, &模型)` 让游戏自己造设置对象（0x78 字节，vtbl 0x25b37f0；+0x58 为勾选项 TokenList，+0x70 u16）。
  3. 栈上组装命令：+0x20 指令模式 2，**+0x24 国家 ID**（validate 0xb58bc0 要求等于舰队所有者 fleet+0x448），+0x28 舰队 ID，
     **+0x30 设置对象**（validate 会调它的 vtbl[0x38] / vtbl[0xa0]，全局默认值过不了）。
  4. `sub_b58bc0(&cmd,0)` validate → `sub_b65bd0(&cmd)` 复制到堆 → PostCommand。
  - 勾选项内部名（录制 + exe 字符串）：`AUTOMATION_EXPLORE`（勘探）、`AUTOMATION_SURVEY`（勘测星系）、`AUTOMATION_ANOMALIES`（调查异常）、
    `AUTOMATION_COMPLETE_SPECIAL_PROJECTS`（完成特殊项目）、`AUTOMATION_DIGSITES`（考古发掘）；另有 `AUTOMATION_MINING_STATIONS` 等（建造船用，未测）。
  - 【坑】游戏的 validate 不拦军舰：给军舰开会挂上 automate_fleet_order 但原地不动。MCP 工具层限定只能对科学船开。
  - 【坑】录制器转储的对象在命令执行后很快被释放复用，事后用 ReadProcessMemory 读不到——要在录制当下解码。
  - 走过的弯路：一开始把 +0x24 当成"自动化类型 ID"、把 +0x30 当成全局默认设置，validate 一直拒绝；读 validate 的反汇编才纠正。
- MCP 工具：`set_research`、`list_outpost_targets`（从我方恒星基地所在星系沿超空间航道 BFS）、`build_outpost`、
  `automate_science_ship`。`list_fleets` 新增 `order / sub_order / heading_to`（舰队当前指令）。
- 顺带确认：存档里在研科技字段 = `tech_status.physics_queue / society_queue / engineering_queue`。
- 脚本文档检索：`search_script_docs` / `get_script_doc`（`mcp_server/stellaris_mcp/docs.py`，解析 logs/script_documentation，
  1142 效果 / 1170 触发器 / 102 作用域，游戏每次启动自动重新生成）。
- DLL 控制台输出缓冲从 2048 提到 64 KB（`help` 全量列表原先会被截断）。控制台命令目录工具还没做。

## 事件与前哨改进（2026-11-29，大臣试玩反馈）
- `events_db.py`：扫 `<游戏>/events/*.txt` 建 "事件 id → 位置" 索引（10725 个，0.16 s），按需切出事件块解析：类型、标题、选项文本。
  分类：hide_window → hidden；≥2 个无条件选项 → decision；1 个 → notification；全带条件且多数是同一按钮的帝国类型变体
  （如 progress.2.a / .a.mech）→ likely_notification；其余 → maybe_decision。本地化会展开 `$key$` 并去掉 `§X` / `£icon£`。
- `get_events` 改为 `open_popups`（kind / options / fired_on / expires）+ `messages`。【已验证】EVENT_MESSAGE_TYPE 消息的 `event`
  字段 = player_event 的 `id`，消息 `date` = 真实触发日期，消息 `text` 已渲染（带  颜色码）；player_event.date 比触发日期晚 27 个月
  （3 个样本）。【已验证】player_event 处理掉后从存档消失（progress.2 关掉后只剩新的 story.1）。
- `run_action events_since {cursor}`：无状态游标 "<日期>|<已见键>"，只返回新弹窗 / 新消息（已验证第二次调用返回 0 条）。
- `list_outpost_targets` 增加 `surveyed_planets / planets / fully_surveyed`（按星球 surveyed_by；母星系记录不全）。
- `run_action check_outpost {fleet_id, system_id}`：blockers（非建造船 / 非我方 / 已有基地 / 未勘测完）+ warnings（资源、正忙）。
  【已验证】"未勘测完不能修"：大臣两次对未勘测星系下 build_outpost 都被游戏拒绝。
- 主动推送：已做，见下方"事件弹窗推送"。

## 事件弹窗推送（2026-11-29）
**钩点**：按玩家事件开弹窗的工厂函数 `sub_a3fcd0`（v4.6.0；特征码 `signatures.h::kEventWindowFactory`，代码 `native/src/events.cpp`）。
- 怎么找到的：exe 里没有 `CEventWindow` 本身的 RTTI，但有它构造函数里 lambda 的 RTTI 名（`<lambda_2>@?1???0CEventWindow@@QEAA@AEAVCInGameIdler@@
  PEBVCEventHandle@@...`）→ 该 lambda 的 `target_type` 小函数（无 .pdata 的叶子函数）→ 它所在的 `std::function` 虚表 → 唯一引用虚表的
  函数 = `CEventWindow` 构造函数 `sub_11ad480` → 调用方 `sub_a3fcd0`（还引用字符串 "EventWindow"，按 event_window_type 选窗口类）。
- 签名：`void*(UI 管理器, 玩家事件记录*, bool, void*)`，无栈参数（函数只访问到 r9 的 home 槽）。
- 【已验证】记录 +0x180 u32 = 存档 `player_event.id`；记录 +0x08 → 指针 → 事件定义对象，定义对象 +0x20 = 事件 ID 的 MSVC std::string。
  读档时游戏为待处理弹窗重新开窗，钩子读到 `player_event 2 key="story.1"`，与导出存档里的 `player_event={ id=2 event="story.1" }` 一致。
  （+0x20 这个偏移最初来自 `show_sound for event %s…` / `attempting to fire %s scope event %s…` 两处报错日志的参数。）
- 调用方有两个：`sub_3c3cd0`（同一函数里还投递录制器见过的 0x2589d00 命令）和 `sub_3beda0`。日志 / 返回里带 `caller_rva` 区分。
  【已验证】游戏运行中新触发的事件走 `sub_3c3cd0`（caller `0x3c4146`；2200 年勘测事件 action.94 / precursor.2000）。
- 只记录、原样调用原函数，不改游戏行为。同一编号重复开窗（读档、从事件列表点开）标 `repeat: true`。
- 管道 op `wait_events {after_seq, timeout_ms≤60000}` 长轮询 → `{boot, last_seq, stopping, events:[{seq, player_event_id, key, repeat,
  readable, caller_rva, tick_ms}]}`。`boot` 每次加载核心都变（seq 从 1 重数）；热更换时正在等的请求立刻返回 `stopping: true`。
- 给大臣用：`tools/watch_events.py`（常驻；游标存 %TEMP%，监听重启后从上次读到处接着报，重启间隙不漏；每个新弹窗打一行 JSON，补上标题 / 类型 / 选项；配 Claude Code 的 Monitor 工具，每行唤醒一次会话）；
  `--once` 等到下一批就退出（配后台命令）。【已验证】跨热更换不误报、不重复。
- 只推送事件弹窗；左侧通知消息（勘测完成等）仍靠 `run_action events_since` 读存档。
- **【坑】首次接触事件（first_contact.1 "Encounter in …"）不经过 `sub_a3fcd0`**（2026-11-30 实测漏报两条：118 / 119，
  之后 121 也是），但会出现在玩家事件记录表里（`list_popups` 看得到）。`watch_events.py` 现在每 5 秒还查一次 `list_popups`，
  把钩子没报过的补报出来（行内 `"source":"poll"`）。TODO(RE)：找首次接触弹窗的创建函数一起钩。

## 替皇帝选事件选项（2026-11-29，大臣转达皇帝需求）
- **游戏自己的"点选项"函数** `sub_9f3820(玩家事件记录*, int 选项序号)`（特征码 `kEventChooseOption`）：界面点按钮（`sub_11b0e10`）调的就是它。
  内部构造选项命令（虚表 0x258bc70：+0x20 事件定义 +8、+0x24 选项序号、+0x28 玩家事件编号、+0x2c 玩家编号、+0x30 作用域副本）→
  `sub_aa6f40` 校验 → `sub_9fb1b0` 复制到堆 → PostCommand。函数本身不返回结果，所以用录制器的入队钩子判断：调用前后入队计数变了、
  且最后入队的虚表是选项命令 → 视为成功（`commands::enqueue_count / last_enqueued_vtbl`，不论录制开关都计数）。
- **找记录**（照 `sub_11b0e10`）：玩家管理器（全局 0x3340908）+0x180 = 记录指针数组、+0x18c = 条数，比对记录 +0x180 编号。
  【已验证】读出 2 / 3 / 4 号弹窗 = story.1 / action.94 / precursor.2000，与存档和推送一致。
- **选项序号 = 事件定义里全部选项的绝对序号**：`sub_11b23e0` 循环事件定义 +0x620（+8 数据、+0x14 条数、每格 16 字节、+0 选项指针）的全部选项，
  每个都 `inc` 序号，只有通过条件判断 `sub_b27a30` 的才调 `sub_11aedf0` 建按钮，按钮记的就是这个绝对序号。
  【已验证】选项对象 +0x130 = `"<事件ID>.option.<选项名>"` std::string；story.1 的 11 个选项顺序与事件文件（events_db）逐一对应。
- **界面实际显示哪些选项**：钩 `sub_11aedf0`（建按钮），在工厂函数执行期间把序号记到当前弹窗名下；推送和 `list_popups` 里给 `shown_options`。
  **未验证**：建按钮是否发生在工厂函数调用之内（Setup 若推迟执行，日志会出现 "built outside the popup factory"，`shown_options` 为 null）。
  当前开着的弹窗如果是本核心加载前打开的，也是 null。
- 管道 op：`list_popups`（只读：编号、事件 ID、选项数、选项内部名、`shown_options`、`def_addr`）；
  `answer_event {player_event_id, option_index, force}`。默认只允许选界面显示的选项；不知道显示哪些时拒绝，须 `force`（游戏自己的校验照样生效）。
- MCP：`run_action list_popups`（带标题、选项文本）/ `run_action answer_event {player_event_id, option: 序号或名字片段, force}`。
  answer_event **会改动游戏**，大臣须在本会话得到皇帝批准。
- 【已验证】大臣经皇帝批准，对 story.1（2 号弹窗，界面显示 xenophile / egalitarian 两项）执行
  `answer_event {player_event_id: 2, option: 8, force: true}` → ok；随后 list_popups 里 2 号消失；
  研究候选出现 tech_hyper_drive_2，与 egalitarian 选项的 `add_tech_option_or_research_effect` 一致。
- 健康检查加了两项（不存在的弹窗被拒、list_popups 结构），共 20 项。
- `core_build` 改为核心 DLL 的链接时间（UTC，PE 头 TimeDateStamp）：原来用 `__DATE__/__TIME__`，只有那个源文件重编译才变。

## 采纳传统（2026-11-29，大臣转达皇帝需求）
- **怎么找到的**：RTTI 里有 `<lambda_1>@?7??OnClickTraditionAdopt@CTraditionsView@@…` → 它的 `_Do_call` 跳到 `sub_12f5740`
  （确认框"TRADITION_ADOPT_CONFIRM"的回调）= 真正的采纳：`sub_516900(传统, 国家, 1, 0)` 能否采纳 → 0x30 字节命令（虚表 0x251e0b0；
  +0x20 国家 ID，+0x28 传统对象）→ PostCommand。
- **+0x28 是传统类型（单项），不是类别**：执行函数（虚表槽 0x48 = `sub_7928a0`）`sub_515330` 算花费 → `sub_8dc7f0` 扣资源 →
  `sub_81db10(国家, 国家+0x3488, 传统)`，后者把 传统+0x88（所属类别）加进已采纳类别、传统本身加进已采纳传统。
  所以"采纳整棵树" = 采纳 `tr_xxx_adopt`；树里单项走同一个命令。AI（`sub_cd0fd0`）也只用这一个命令。
- 控制台 `activate_tradition` 直接调 `sub_81db10`，不扣凝聚力 = 作弊，不用。它的按名查找给出了传统数据库：全局 0x333e490，
  +0x58 指针数组、+0x64 条数，每项 +0x20 名字、+0x71 非 0 无效（特征码 `kTraditionDb`，两处命中取第一处）。
- 【已验证，dry-run】`tr_discovery_adopt` / `tr_expansion_adopt` 可采纳；树没采纳时 `tr_discovery_to_boldly_go` 被拒；
  `tr_discovery_finish` 被拒；不存在的名字被拒；飞升路线类别（基因、合成等）被拒。界面"采纳"按钮（`sub_12f9780`，"tradition_adopt_button"）
  是否可点也是 `sub_516900` 决定，推测它含"付不付得起"，**未验证**（凝聚力不够的情况还没遇到）。
- 成功判定：投递后入队计数变了、且最后入队的是这个虚表。
- 【已验证，实采】大臣经皇帝批准采纳 `tr_discovery_adopt`：凝聚力 956.27 → 656.27（扣 300），get_traditions 里出现 tradition_discovery；
  树里第一排 to_boldly_go / science_division 变为可采纳，其余（要前置）不可。
- **【坑】`sub_516900` 不查类别的 potential（含 DLC 要求）**：第一版把蜂巢 / 机械专用树和缺 DLC 的树都报成可采纳（大臣发现）。
  界面的类别选择列表（`0x14250c5`）是另用 `sub_50ef20(类别, 国家)` 过滤的（特征码 `kTraditionCategoryPotential`）；现在采纳前先调它，
  类别 = 传统 +0x88。【已验证】34 个类别的结果与各自 potential 一致：缺 Paragon / Grand Archive / Nemesis / Federations /
  Apocalypse+Overlord 的树、gestalt 专用树都判为不适用；飞升树 potential 满足但 `sub_516900` 拒绝（要先拿飞升天赋）。
- 管道 op：`adopt_tradition {tradition, dry_run}`、`can_adopt_traditions {keys: "a,b,c"}`（只读批量）。
  MCP：`run_action get_traditions`（凝聚力、已采纳的树 / 单项、现在能采纳的）/ `run_action adopt_tradition {tradition, dry_run}`（**会改动游戏**）。
- **花费**：照执行函数 `sub_7928a0` 在栈上造资源包（布局见 `signatures.h::kTraditionExecute` 注释），调 `sub_515330(&包, 国家, 0)`。
  它不带传统参数——同一时刻所有传统花费相同。数组按资源数据库（全局 0x333e858，+0x58 / +0x64，每项 +0x20 名字）顺序，每格 int64 定点数。
  【已验证】定点比例 ×100000：国家库存 `[[国家+0x2f00]+0x30]` 里凝聚力 = 31404530，存档 unity=314.05；按此换算花费 447.04 > 314.05，
  与 science_division 被拒一致；此前实采两次扣 300、342.22。管道 op `tradition_cost` → `{unity: {cost, have}}`（have = 内存实时库存）。
- 被拒原因：游戏判断函数只回真 / 假；工具额外比对花费和库存，付不起时报 `not enough unity: have X, need Y`（不再单独检查前置）。
- 【坑】补丁脚本里 `open(p,'w').write(open(p).read())` 会先清空文件——actions.cpp 被清空过一次，从 git 恢复。改文件用 Edit 或先读后写。
- 存档里没采纳时 `traditions` 字段整段省略。

## 星球建造 / 造船（2026-11-29，大臣转达"经济停滞"需求；录制 + 静态分析）
**统一命令**：4.x 建造系统里建筑、区划、舰船都是 `CAddBuildableToQueueCommand`（虚表 0x25a2038，0x30 字节）：
+0x20 可建造项对象，+0x28 国家 ID，+0x2c 建造队列 ID。校验 `sub_bd48f0(&cmd, 0)`（内部 `sub_bd4d20(&cmd, &资源包, 0)`，
顺带把这一单的花费写进资源包——工具借它报花费和差额）；复制到堆 `sub_bd4760`；执行 `sub_bd4af0`（日志 "CAddBuildableToQueueCommand id %u adding %s"）。
另一个虚表 0x251e220 是扩张规划界面用的变种，不用。代码 `native/src/planet_build.cpp`，特征码在 `signatures.h`。
- 【已验证，录制】经皇帝同意，用电脑操控在地球排了城市区划、研究实验室，在 Sol 排了建造船、科学船：四条命令 +0x28 = 0；
  星球的 +0x2c = 0x87000001（= 存档地球 `build_queue`），船的 +0x2c = 3（= Sol `shipyard_build_queue`）。
- **对象表**（都是"+0x18 数据、+0x20 条数、每格 16 字节 +8 指针"的 ID 表）：星球 0x33410d0（项 +0x18 = ID，子对象 = 项 +0x20：
  +0xc0 殖民地 ID、+0xc4 建造队列、vtbl[0x58] 所有者）；殖民地 0x33410f0（+0x10 = ID）；**区域（zone）** 0x33410c0（+8 = ID；
  【2026-11-30 更正】这是区域表，不是区划表——建筑命令的第 4 参是区域 ID）；恒星基地 0x3340f98（+8 = ID，
  +0x880 模块建造队列、+0x884 船坞队列）；舰船设计 0x3340880（+0x10 = ID，+0x50 名字键）。区划类型库 0x333e828、
  建筑类型库 0x333e7c8（没有唯一引用点，扫"数据库创建"模板、看第一项名字以 building_ 开头选出）、资源库 0x333e858。
- **区划**（界面 `sub_13337d0`）：可建造项 0x18 字节 {虚表 0x2570718, +8 区划类型, +0x10 殖民地 ID}。
- **建筑**（界面 `sub_16a36a0`）：`sub_bd5b60(&cmd, 国家, 殖民地, 区划, 建筑类型, 现有建筑, 替换?)`；现有建筑 = `sub_ef3990(…, 槽位 -1, …)` → "无建筑"默认对象。
  下单前先调界面建造列表的过滤 `sub_4a68d0(建筑类型, 玩家, 殖民地, 区划, 现有建筑, 1, 0, 0)`（列表生成 `sub_169f320`），不在列表里的不让建。
  **换建（2026-11-30）**：现有建筑 = `sub_ef3990(殖民地, 区域, 槽位, 类别, 国家)`，槽位 = 存档 `buildings.<id>.position`（建筑在 `zones.<区域>.buildings` 里，
  区域经 `zone_slots.<槽>.zone` 挂在区划下）。**第 7 参是"升级"不是"替换"**：传 1 报 "Building cannot be upgraded in this way"；传 0 + 现有建筑 = 换建，
  【已验证 dry-run，2284】地球 Holo-Theatres / Administrative Offices → building_robot_assembly_plant 通过（600 矿物）。【已验证，实投（大臣，2284.07）】建造队列出现 `buildable_planet_replace_building {building, planet, zone 171,
  replace_building 2}`，扣 600 矿物，其他建筑不动（完工时才换掉）。**【坑】`build` 的入队核对原来只认 `buildable_planet_building`，换建被误报"没进队列"**，已修。
  【坑】游戏校验连 System Capital-Complex 也让换——Python 按建筑定义 `can_demolish = no` / `capital = yes` 拦。花费检查 `sub_…(cmd, 花费包, 原因)` 第 3 参
  是原因 PdxString，现在传进去，拒绝时给游戏原文。MCP `list_planet_buildings`（只读，带 replaceable）/ `build {kind: building, planet_id, type, replace_building_id}`。
- **造船**（界面造船列表项 `sub_1742670`，"queuing_ship"）：`sub_bab840(&可建造项, &建造地点, &设计引用)`。
  设计引用 = 0x538 字节对象（虚表 0x251ecd8，+0x530 设计 ID），照 `sub_296fc0` 在栈上构造（`sub_de87a0` / `sub_1c93d0`），
  再用它自己的 vtbl[0x20]（`sub_de8b20`）设设计 ID。建造地点 = {u32 ID, u8 类型}：1 星球 / 2 恒星基地 / 3、4 其他（`sub_f55ac0`）。
- 【坑】`sub_bd6020`（升级恒星基地，第 4 参是下一级 starbase_level）和 `sub_bd6140`（另一类 0x548 可建造项）长得像，但都不是造船；
  建造地点传 -1 会在算花费时取到空指针。这几次都是访问冲突、被 SEH 兜住（共约 15 次，游戏未崩，健康检查正常）。
  定位方法：SEH 过滤函数里记异常 RVA + `RtlCaptureStackBackTrace`（过滤函数在栈展开前运行，能拿到完整调用链）。
- 【坑】校验先查花费：付不起就直接拒，不再说明"本来就不能建"。所以建筑另加界面过滤；区划只允许星球已有的区划行（Python 层拦，TODO(RE)）。
- 【已验证】花费与界面一致：城市区划 500 矿物、采矿 / 发电 / 农业区划 300、研究实验室 400、建造船 / 科学船 100 合金、
  殖民船 150 食物 + 150 消费品 + 150 合金、Tsurugi 护卫舰 110 合金。【已验证，实投】工具造科学船：合金 369.89 → 269.89，Sol 队列出现第二艘科学船。
- 管道 op：`build_district {planet_id, type}`、`build_building {planet_id, zone_id(=区划 ID), type}`、`build_ship {starbase_id, design_id}`（都可 `dry_run`）、
  `build_dry_batch {kind, keys, planet_id/zone_id/starbase_id}`（只读批量校验）。
  MCP：`run_action list_build_options` / `list_ship_options`（只读）、`run_action build {kind, …}`（**会改动游戏**）。
- 【坑】热更换核心会把录制器重置为关闭——录制期间不要热更换（造建造船那一下就是因此没录到）。
- `core_build` 显示与核心状态多了 `planet_build`。健康检查 25 项。

## 市场买卖（2026-11-29，大臣需求第 3 项；录制 + 静态分析）
- 市场界面处理函数 `sub_1699ad0`（界面 +0x13c：0 买 / 1 卖，+0x138 手数）。命令 0x40 字节：+0x20 "资源引用"子对象（虚表 0x250e5f0）、
  +0x28 资源类型（资源库 0x333e858 的项，【已验证】与录到的指针一致）、+0x30 0 买 / 1 卖、+0x34 国家、+0x38 **手数**
  （每手 = 资源 +0x190 定点 ×100000：矿物 / 食物 / 能量 100，合金 25——录到"+500 矿物"时 +0x38 = 5）。
- 买：虚表 0x2644500，先 `sub_a05790(市场, &资源引用, 手数, 0)`，界面手动分配 0x40 复制；卖：虚表 0x25ab3a0，先 `sub_a05c30`，
  再 `sub_cf5c20` 复制。市场对象 = 玩家管理器（全局 0x3340908）+0x950。**货币是贸易值（trade），不是能量**。代码 `native/src/market.cpp`。
- 【已验证，录制】买 5 手矿物（贸易值 −741）、卖 1 手食物（+70）。【已验证，实投】工具买 1 手矿物：矿物 585.9 → 685.9，贸易值 1161.94 → 1018.94。
- 管道 op `market_trade {resource, lots, sell, dry_run}`；MCP `run_action market {resource, lots, side, dry_run}`（**会改动游戏**）。
- **报价**：`sub_a04f20(市场, &总价, 数量（手数 × 每手，定点）, &资源引用, 计手续费?)`——买入检查 `sub_a05790` 里就用它（+0xa4 处 call，
  核对字节后取地址）。最后一个参数传 1 = 含 30% 手续费。【已验证】买：报价 145.60 = 实扣 145.60；卖：报价 69.58 / 69.16，实得都是 69.00
  （卖出所得似乎向下取整到整数）；传 0 得到不含手续费的毛价（99.40 / 98.80），不用。dry_run 和实盘都在返回里带总价和单价。
- **拒绝原因**（2026-11-30）：检查函数第 4 个参数是原因收集对象（PdxString），现在传进去，返回里带游戏原文（如卖出 "Lacking 10"、
  买太多 "Lacking 67212"）。
- **战略资源买不了**（2026-11-30，大臣第 4 局 2228 报）：手数没错（奇异气体每手 10 = `market_amount`）。可交易判断 `sub_a04a00`：
  资源可交易 + 前置条件（不过写 "RESOURCE_TRADEABLE"）；然后**不在银河市场时**看国家 +0x23d0 表里该资源 > 0，否则类别（资源 +0x460）
  为 1/2 时看 +0x23f0 表——这两步失败**不写原因**。推测 +0x23d0 = 月收入：内部市场上战略资源要自己有产出才能买（未逐字段验证）。
  当时：有 tech_exotic_gases（精炼）、无 tech_mine_exotic_gases（开采）、无产出、银河市场未成立 → 买奇异气体 / 稀有晶体 / 易爆微粒都无原因拒绝。
  解锁办法：建 `building_refinery`（tech_exotic_gases 解锁，500 矿物，维护 3 能量，工业岗位 +0.1 奇异气体）或开采气体矿床，或等银河市场成立。
- 未做：自动月度交易（"Add new monthly trade"）。

## 殖民（2026-11-29）
- 界面：左侧"Expansion Planner"→ 星球行最右 Status 格（提示 "Colonize"）→ 殖民对话框（物种 / 规划方向 / 花费）→ Colonize → 起名 → OK。
  【坑】点了 Colonize 之后还要在"Name our Colony"里点 OK 才真正下单。
- 命令：扩张规划变种 CAddBuildable…（虚表 **0x251e220**，0x608 字节），投递处 `sub_147eb40`：+0x20 国家，+0x28 起"殖民规格"
  （构造 `sub_1c9dd0`、拷贝 `sub_2181c0`、析构 `sub_1c9f10`），校验 `sub_791b90(&cmd, 0)`。
- 规格字段（【已验证】录制器把整条命令 0x620 字节写进日志——`commands.cpp` 对这个虚表做了整块转储）：
  +0x08 子对象（虚表 0x2513178）：+0x10 殖民地类型（规划方向；殖民地类型库 0x333e790 的项，录到 col_mining），
  +0x18 物种 ID（0x56000001 = founder_species_ref 人类）；+0x20 设计引用（1832 = 殖民船 Sparta，vtbl[0x20] 设 ID）；
  +0x558 船坞队列（3 = Sol 恒星基地 +0x884）；+0x560 目标星球（302 = 天狼星 III）；+0x568 殖民地名字对象（工具留空）。
- 执行 `sub_791a70`：`sub_bd6250` 造殖民船建造单直接进队列 + 登记国家扩张计划（国家 +0x2f28 → vtbl[0xa0]）。
- **【坑】`sub_791b90` 很宽松**：实测对"殖民地球（已是殖民地）""用建造船设计殖民"都说可以。界面的把关在 `sub_1477f10`
  （算 COLONIZABLE_MISSING_TECH / HABITABILTIY_TOO_LOW / EXPANSION_PLANNER_ALREADY_HAD_EXPANSION_ENTRY / …_UNREACHABLE_CURRENTLY）。
  工具照搬其中：已是殖民地 → 拒；`sub_f219e0(星球表项, 玩家, 0)` 不能殖民 → 拒；`sub_812b70(玩家)`→vtbl[0x98] 已在计划 → 拒；
  (星球表项+0x20)->vtbl[0x80]→`sub_14741f0` 不可达 → **只警告**（【更正 2026-12-01】界面里它只往 tooltip 加一行 EXPANSION_PLANNER_TARGET_UNREACHABLE_CURRENTLY，返回值不受影响；原来当成拒绝，第 5 局 2287 Sol 栖息地 6084 和 Canopus III / Masqal II / Unur IIIa / Lem IVa 全被误拦，`list_colony_targets` 一直是 0 个——界面上它们都有 Colonize 按钮）。Python 层再拦"设计不是 colonizer"。科技、宜居度下限（全局 0x337e520）两项 TODO(RE)。
  **【坑】管道 `build_dry_batch` 一次最多 2000 个键，超出的静默丢掉**——`list_colony_targets` 候选（全银河无主星球，5972 个）现在分块发。
  栖息地 = 普通殖民（pc_habitat，spawn_habitat_effect 生成的无主星球），用殖民船；宜居度不看物种偏好（界面 55%）。
- 【已验证，dry-run】地球（已殖民）、火星（不能殖民）、他国殖民地、已在计划中的天狼星 III 都被拒。**实投未测**（目前没有新的可殖民目标）。
- 管道 op `colonize {planet_id, species_id, design_id, starbase_id, designation, dry_run}`；`build_dry_batch kind=colonize`（批量，1.2 秒）。
  MCP：`run_action list_colony_targets`（只读）、`run_action colonize {planet_id, designation?}`（**会改动游戏**）。
- 2203.10.13：录制时两次真的下了天狼星 III 的殖民单（不同存档；陛下说这局随便造）。

## 全托管试玩 + 公平模式（2026-11-30，皇帝定的规矩）
- 皇帝原话："你和大臣自己跑 完整把一局游戏跑下来 大臣只许call mcp 你只许做工具 目标是能按规则打赢一把普通难度"。
  当前局 difficulty=ensign（普通），`cheated_on_save=no`。
- **公平模式**（`console.py::check_fair`，默认开；`STELLARIS_FAIR_PLAY=0` 关，只给会改游戏的测试用）：
  控制台只放行 `game_paused` / `speed N` / `help` / `debug_dumpgamestate` / 纯 `effect log = "..."`；
  `exec_effect`、加资源、`play`、`trigger`（能读到迷雾外信息）一律拒绝。改动游戏只走命令层（和界面操作等价，扣资源、受规则约束）。
- 大臣报的工具缺口（优先级）：①舰队移动 / 攻击 + 合并（已做）②恒星基地升级 / 模块 / 建筑 ③飞升天赋 ④领袖招募
  ⑤外交提案 / 接受 / 和谈 ⑥宣战 ⑦陆军 / 入侵 ⑧星球规划方向 ⑨物种权利；只读：可殖民列表（已补跳数 + 宜居度粗估）、周边舰队情报（已做）。

## 全部玩家命令目录（2026-11-29）
- `tools/re/command_catalog.py` → `docs/command_catalog.md`：按"虚表槽 1 = sub_1d5f6d0、槽 2 = sub_1c2eb70"找出全部 376 个命令类，
  列校验（槽 0x40）、执行（槽 0x48）、投递处、源码文件、字符串线索，按关键词粗分类。社区（wiki / 模组文档）只有控制台命令和脚本，
  没有玩家命令表。**槽 0x60 = 克隆到堆**（法令、研究、移动、合并等都对得上）——简单命令可以"栈上组装 → 槽 0x40 校验 → 槽 0x60 克隆 → PostCommand"。
  命令虚表没有 RTTI（vtbl-8 不是 COL），只能按构造处特征码定位。

## 舰队移动 / 合并（2026-11-30，静态分析 + 录制样本；布局见 `signatures.h`，代码 `native/src/fleet.cpp`）
- 移动（虚表 0x259aa38，0x48 字节）：+0x20 舰队 ID，+0x28 目标 ID / +0x2c 目标类型（1 = 星球；AI 移动也全用星球）/ +0x30 有无坐标，
  +0x40 追加到队列（0 = 先清空旧指令）。校验 `sub_b4d990` 只查舰队状态，**不查目标**——工具自己查星球存在；去星系 = 去该星系轨道 0 的天体。
  录制样本（2026-11-29）：fleet 3 → planet 5、类型 1，与此一致。
- 合并（虚表 0x259a8c8，0x48 字节，堆上组装）：+0x20 国家，+0x28 舰队 ID 列表（CVector<u32>，用游戏的 `sub_21c390` 赋值，
  游戏分配内存），校验槽 0x40，不过就调槽 0（析构）。执行按 fleet+0x1280 分组合并。
- 工具额外检查：舰队存在（舰队表 0x333e920，项 +0x30 = ID）且所有者（+0x448）是玩家。
- 【已验证，dry-run】四支舰队移动、1st Fleet(3)+Hijacked Fleet(386) 合并游戏校验通过；不存在的舰队 / 星球被拒。**实投未测**（交给大臣第一次用）。
- 管道 op `fleet_move {fleet_id, target_id, target_type, append, dry_run}`、`fleet_merge {fleet_ids: "a,b", dry_run}`；
  MCP：`run_action move_fleet` / `merge_fleets`（会改动游戏）、`nearby_fleets`（只读，近似视野：我方星系 + N 跳 + 我方舰队所在）。
- 健康检查 28 项（加了两项舰队拒绝检查）；并发检查失败时会列出不一致的输出原文（大臣报过一次"20 ok 0 errors"却 FAIL，未复现）。

## 恒星基地：模块 / 建筑 / 升级（2026-11-30，静态分析；特征码见 `signatures.h`，代码 `planet_build.cpp::starbase_raw`）
- 三种都是 CAddBuildableToQueueCommand（虚表 0x25a2038），可建造项由游戏函数造：模块 `sub_bd5dc0`、建筑 `sub_bd5ef0`
  （参数：&cmd, 国家, 恒星基地表项, 类型, 槽位）、升级 `sub_bd6020`（&cmd, 国家, 恒星基地表项, 下一级等级类型）；队列 = 恒星基地 +0x880。
  模块 / 建筑的区分靠 AI：`sub_cd50a0` 读模块库并调 bd5dc0，`sub_cd4ae0` 读建筑库并调 bd5ef0。
- 数据库（`tools/re/peek.py dbscan` 外部读内存核对首项名字）：模块 0x333e1a8、建筑 0x333e1b0、等级 0x333e2d8、
  政策 0x333e268、飞升天赋 0x333e488、法令 0x333e3f8（后三个还没用上）。`peek.py` 只读（ReadProcessMemory），给逆向用。
- 槽位编号 0 起，个数 = 等级定义 `module_slots` / `building_slots` 的项数（港口 2 模块 1 建筑，要塞 4 / 2）。
- **【坑】游戏校验允许往已占用的槽下单（= 替换）**，实测 Sol 槽 1（太阳能板）上下锚地也通过。工具默认只用空槽，替换须 `replace=true`。
- **【坑】升级校验先查花费**：跳级（港口 → 城堡）也只报"合金不够"。工具只允许升到 `next_level`。
- 【已验证，dry-run】花费：模块 40 合金（这局）、升级到港口 200、到要塞 900；不存在的类型 / 恒星基地被拒。**实投未测**。
- 管道 op `starbase_build {kind: module|building|upgrade, starbase_id, type, slot, dry_run}`；`build_dry_batch kind=sb_module|sb_building|sb_upgrade`
  （槽位走 zone_id 参数）。MCP：`run_action list_starbase_options`（只读）/ `starbase_build`（会改动游戏）。健康检查 29 项。

## 飞升天赋 / 法令（2026-11-30，静态分析；代码 `native/src/empire.cpp`，布局见 `signatures.h`）
- 通用写法：栈上组装 → 虚表槽 0x40 校验 → 槽 0x60 克隆 → PostCommand；入队计数 + 最后虚表判断是否真的入队。
- 飞升天赋（虚表 0x251e168，0x30 字节）：+0x20 国家、+0x28 天赋对象（天赋库 0x333e488）。校验 `sub_792a40` → `sub_516900`（和传统共用）。
  【dry-run】这局 2210 年还没有空天赋槽，50 个全被拒（符合预期）；**实选未测**。
- 法令启用 / 取消（虚表 0x2571fb0 / 0x2571e40）：+0x20 PdxString 法令键（`game::pdx_string_make`，用完 `pdx_string_free`）、+0x50 国家。
  **【坑】启用校验 `sub_78b710` 只查 allow（`sub_4e1900`）和花费，不查 potential**：第一版 173 条里 120 多条"可启用"（蜂巢 / 机械 / DLC 专用）。
  界面法令列表（`sub_13b8df0`）和 AI（`sub_cdef60`）都先过 `sub_4e1760(法令, &作用域)` 和 `sub_4e1af0(法令, &作用域)`；工具照搬。
  作用域对象：构造 `sub_427f70`、析构 `sub_2cec40`，+8 = 4（国家）、+0x10 = 国家 ID（同 `sub_50ef20`）。
  【已验证，dry-run】过滤后只剩 4 条：fortify_the_border / research_subsidies / encourage_free_thought / map_the_stars（平等主义人类帝国，合理）。
  **实投未测**；存档里已启用法令的字段名（按惯例 `edicts`）没核对过。
- 管道 op `pick_perk {perk, dry_run}`、`edict {edict, activate, dry_run}`；`build_dry_batch kind=perk|edict_on|edict_off`。
  MCP：`run_action list_edicts` / `set_edict`、`list_ascension_perks` / `pick_ascension_perk`。健康检查 31 项。
- 政策（policy）：存档 `active_policies` 能读；改政策的命令**还没找到**（TODO(RE)：政策界面 0x1453640 "POLICY_SELECT_OPTION" / 0x11a3e00 "POLICY_DIALOG" 的确认回调）。

## 领袖：招募 / 指派（2026-11-30，静态分析 + peek.py 读内存；代码 `empire.cpp`）
- 招募（虚表 0x25728c0，0x28 字节）：+0x20 国家、+0x24 领袖 ID；投递前照界面查 `sub_7fffd0(国家对象, 领袖表项, 0)`。领袖表 0x33410c8（项 +0x20 = ID）。
  领袖池 = 存档 `leaders` 里 country=本国但不在 `owned_leaders` 里的（recruitment_date 0.01.01）。
  **【坑】游戏校验对已是我方的领袖也说能招**——Python 层只放行池里的人。另有"招募并指派"命令（虚表 0x2572808，没做）。
- 指派（虚表 0x25abb28，0x38 字节）：+0x20 领袖 ID、+0x24 岗位结构（同领袖对象 +0x110 当前位置）：u8 类型（0 无 / 1 planet /
  2 ship / 3 army / 4 empire / 7 spy_network / 8 first_contact_system）、+4 任务（10 = none）、+8 目标 ID、+0xc 0；+0x34 = 1。
  【已验证，读内存】科学家在科学船 = {2, 10, 船 ID}；指挥官 = 旗舰船 ID；官员在首都 = {1, 10, 殖民地 ID}。
  **【坑】游戏校验允许指派未招募的池中领袖、允许给已有指挥官的舰队再派一个**——Python 层拦。星球岗位（type 1）dry-run 被拒，原因未查，暂不开放。
- 【已验证，dry-run】错职业（使节上船）、原地重复、不存在的领袖都被拒。**实投未测**。
- 管道 op `recruit_leader {leader_id}`、`assign_leader {leader_id, type, target, task}`；`build_dry_batch kind=recruit`。
  MCP：`run_action list_leaders`（我方领袖 + 领袖池，带能否招募）/ `recruit_leader` / `assign_leader {leader_id, fleet_id}`。健康检查 33 项。

## 星球规划方向（2026-11-30，静态分析；`planet_build.cpp::designation_raw`）
- 命令虚表 0x256fc90（0x30 字节）：+0x20 殖民地 ID、+0x24 国家、+0x28 殖民地类型（类型库 0x333e790；"自动" = 全局 0x333eec8 指向的默认项）。
- **【坑】校验 `sub_780060` 不查 potential**：地球上 100 多种（蜂巢 / 机械 / 方舟 / 原始文明）全说可以。界面列表用
  `sub_487ea0(类型, &星球作用域)` 过滤（作用域 +8 = 2 星球、+0x10 = 星球 ID）。【已验证，dry-run】过滤后地球只剩 col_capital，
  Concord / Sirius Prime 各 10 种标准方向（城市、采矿、农业、发电、工业、熔炉、工厂、统合中心、要塞、科研）。**实投未测**。
- 管道 op `set_designation {planet_id, designation(空 = 自动), dry_run}`；`build_dry_batch kind=designation`。
  MCP：`run_action list_designations {planet_id}` / `set_designation`。健康检查 34 项。
- 外交（第 5 项）调查到一半：发提案 = 命令 0x2596110（+0x20 外交行动对象，按行动类型各有工厂，如 `sub_1119470`），
  答复提案 = 命令 0x2596280（0x30：+0x20 待答复行动指针、+0x28 1 接受 / 0 拒绝；界面 `sub_12b1f00` / `sub_12b1f80`）。
  待答复的行动对象要从外交答复窗口拿（类似事件弹窗那样钩窗口创建），TODO(RE)。

## 采矿站 / 研究站、手动勘测、区划放开（2026-11-30，大臣报的扩张阻塞）
- 建造命令就是前哨命令（虚表 0x259add0），勘测 = 虚表 0x259a5e8（SURVEY_ORDER）；共用 0x40 字节布局（见 `signatures.h::kSurveyCmd` 注释）：
  +0x20 舰队、+0x28 目标对象虚表 0x2513780、+0x30/+0x34/+0x38 目标、+0x3c 建造种类。右键星球"建空间站" = `sub_11915e0`。
- 【已验证，dry-run 试出】星球空间站目标 = {0, 星球 ID, -1}；种类 **5 = 采矿站**（能量 / 矿物资源点）、**6 = 研究站**（物理 / 社会资源点）；
  其他种类、其他目标类型都被拒。星系目标 = {3, -1, 星系 ID}（前哨 / 勘测）。勘测：科学船通过、建造船被拒。**实投未测**。
- 管道 op `fleet_target_order {order: build|survey, fleet_id, target_type, target_id, system_id, kind, dry_run}`。
  MCP：`run_action list_station_targets`（只读）/ `build_station {fleet_id, planet_id}` / `survey_system {fleet_id, system_id}`。
- **区划不再限于星球已有的行**：【已验证】钱够时游戏校验会拒掉这颗星球不能有的区划（147 种拒 123 种，新殖民地放行城市 / 农业 / 发电 / 采矿）；
  只有付不起的分不清，这类只在星球已有该行或属于标准区划时列出。
- 法令存档字段【已验证】：`edicts = { {edict=… date=-5070.07.21 perpetual=yes start_date=…} }`，perpetual 的 date 是哨兵值。
- 合并失败的一例（3 + 837）：837 是按舰队模板（fleet_template）新造的、带 auto_movement 正在开往地球，原因未确认（TODO(RE)：
  让校验写出原因文本——校验第 2 参是原因收集对象）。健康检查 35 项。

## 领袖 / 造船 / 站点补充（2026-11-30，大臣实投反馈）
- 招募拒绝原因（`sub_7fffd0` 静态分析）：只有两条——领袖对象 +0xb80 的 u16 第 11 位 = 培训中（CANNOT_HIRE_LEADER_IN_TRAINING），
  否则付不起（CANNOT_AFFORD_TO_HIRE）。**超出领袖上限不拦**（界面"RECRUIT_LEADER_HIRE_ANYWAY"：加维护费照样能招）。招募花费还没读出（TODO）。
- 指派【已验证 dry-run】：解除指派 = 岗位 {0, 10, -1}；官员当星球总督 = {1, 10, **星球 ID**}（填殖民地 ID 被拒）。
  **Corrected 2026-12-20:** the target is the **colony id**; the planet id is accepted but governs nothing (see "Governor posts" at the end).
  MCP `assign_leader` 支持 fleet_id / planet_id / unassign 三选一，`replace=true` 允许覆盖已有指挥官。
- 舰船设计 ID 会变：科技升级后游戏换掉自动设计、旧 ID 报 "no such ship design"。`build {kind:"ship", ship_size}` 取该尺寸最新设计；
  旧 ID 会提示现有设计。
- 建造命令 +0x3d = 界面输入状态 vtbl[0x28]（同移动命令的"追加"= Shift）→ `build_station` 支持 `append`。
  **Corrected 2026-12-18:** the survey command has append at **+0x3c**, not +0x3d (see "survey append" at the end of this file).
- 【已验证，实投（大臣）】资源区划、build_station（采矿 / 研究）、survey_system、move_fleet、merge_fleets、recruit_leader、
  assign_leader（科学船）、set_edict 都成功；科学船没有科学家时不会自动勘测（大臣发现）。

## 外交：答复对方提案（2026-11-30，静态分析；**没有样本，实投未测**）
- 答复命令虚表 0x2596280（0x30 字节）：+0x20 u64 提案键、+0x28 1 接受 / 0 拒绝（界面 `sub_12b1f00` / `sub_12b1f80`；关通知时 `sub_3c1d10` 自动拒绝）。
- 待答复对象在国家对象的两张表里（`sub_7cc750` 按键查找）：表 A +0x1e00（48 字节一项）/ 条数 +0x1e0c，表 B +0x1dd0（16 字节一项）/ +0x1ddc，
  每项 +8 对象指针；对象 +0x28 状态（==1 才答复）、+0x30 键（低 32 位 = 对方国家）。偏移运行时从 `sub_7cc750` 指令字节读出。
- 【已验证】2217 年全部国家两张表都空（AI 之间的提案当场处理，只有等玩家答复的才挂着）；随便编的键被游戏校验拒绝（校验查提案是否存在）。
- 管道 op `diplo_pending`、`diplo_answer {key, accept, dry_run}`；MCP `run_action list_diplomatic_proposals` / `answer_proposal`。健康检查 37 项。
- 主动发提案（已写好、**已停用**）：控制台 `peace`（`sub_fe0b70`）的写法——`sub_acb620(行动编号)` 通用工厂造行动对象、
  vtbl[0xa8](行动, 对方国家表项) / vtbl[0xb0](行动, 我方国家对象)、+0x64 = 0，装进命令 0x2596110 投递。行动编号在注册处
  "lea r8,[名字]; mov edx, 编号"（`sub_185940`）运行时按名字找（action_offer_peace = 0x2d7f、action_embassy = 0x33b9 …）。
  dry-run 时校验能返回原话（"We are not at war…"、"Requires an Embassy OR an Envoy Improving Relations"）。
- **【事故】2026-11-30 00:55**：对 4 个国家做了二十几次提案 dry-run（造行动对象 → 校验 → 用命令虚表槽 0 析构），约 10 秒后
  大臣导出存档时游戏访问冲突崩溃（crashes/stellaris_20261130_005536，崩在存档序列化里写一个命令对象：`sub_1d5f6d0` →
  `sub_3e6a30`）。推断行动对象在设双方时把自己登记到了别处，析构留下悬空指针。当时在 DLL 和 Python 两层停用了 `diplo_propose`；
  用 00:54 的自动存档 2221.07.01 恢复（Load Game → Load Latest Save）。TODO(RE)：查 vtbl[0xa8]/[0xb0] 做了什么、
  命令析构是否释放行动；在弄清之前**不要再造游戏对象做 dry-run 后析构**（之前的命令都只是栈上 POD 或游戏自己的复制函数）。
- **【根因，已修，2026-11-30 01:31】**不是析构 / 登记的问题：设双方的 vtbl[0xa8]/[0xb0] 只写 +0x20 / +0x24，基类构造 `sub_a48c70` /
  析构不碰全局；界面 `sub_11195f0` 也是"造 → vtbl[0x58] 校验 → 删原件"。真正的问题是我照抄控制台 `peace` 写了行动 +0x64 = 0：
  求和行动 0x90 字节没事，**使馆等行动只有 0x50 / 0x68 字节 → 堆越界写**，之后存档序列化时崩。现在只对 action_offer_peace 写 +0x64。
  验证：同样 28 次 dry-run + 立即 `debug_dumpgamestate`，游戏正常；dry-run 前后待答复表不变（不会凭空造出挂起提案）。已重新启用；**实投未测**。
- `run_action list_wars`（只读）：我方参与的战争、双方、战争目标、厌战度、最近战斗。

## 游戏给的拒绝原因（2026-11-30，重要通用技巧）
- **命令校验（虚表槽 0x40）和各种"能否…"判断函数的第 2 / 3 参是"原因收集对象"= 游戏字符串对象 PdxString（0x30）**：
  `sub_2d5450(原因, 1)` 换行、`sub_1ce2220(原因, 文本, 长度)` 追加。传一个空 PdxString 进去，校验失败后读出来就是界面 tooltip 的拒绝原因。
  `game::pdx_string_plain` 去掉颜色控制符（\x11 / § + 字母）、图标（控制符 + 图标名 + 两个非 ASCII 字节，或 £名£），只留 ASCII。
- 已接入：前哨（actions.cpp；op 加了 `dry_run`——【坑】之前 build_outpost 没有 dry-run，测试时别直接调）、合并 / 移动 / 建造 / 勘测（fleet.cpp `validate_with_reason`）、天赋 / 法令 / 招募（`sub_7fffd0` 第 3 参）/ 指派 / 外交答复（empire.cpp `g_why`）。
  【实测】合并 3+837："Merging these fleets would create a fleet that is over our Command Limit of 50."（不是位置问题）；
  建造船勘测："Requires a Scientist"；重复建站："A Mining Station is already orbiting this planet."；
  天赋："Requires an empty Ascension Perk Slot. Finish a Tradition group …"。
- 花费（Python 按游戏文件算）：法令 = resources.cost / upkeep 的 @变量基础值 × (1 + 1% × 超出行政上限的扩张度)；
  招募 = 50×(等级-1)² + 25×(等级-1) + 100 凝聚力（script_values leader_cost）。`list_edicts` / `list_leaders` 已带上。

## 海军容量上限（2026-11-30）
- 存档只有已用量 `used_naval_capacity`；上限是按修正实时算的，国家对象里不存（搜不到）。顶栏 tooltip（`sub_161cb50`
  "NAVAL_CAPACITY_VAL"）调 `sub_80e540(国家对象, &int64, 0)`，结果定点 ×100000。【已验证】返回 60.0，与顶栏 "95 / 60" 一致
  （修锚地前顶栏是 50）。管道 op `empire_stats`；MCP `run_action empire_stats`（已用 / 上限 / 超出百分比）。
- 【坑】国家对象 +0x3878 / +0x3880 是恒星基地容量（已用 3 / 上限 4，定点），不是海军容量（找 max_naval_capacity 触发器时走错过一次虚表）。
- `list_starbase_options` 默认只列现在能建的（带花费），付不起的（多是要稀有资源的方舟 / 考古 / 灵能类）只给计数；`include_unaffordable=true` 看全部。

## 防守战工具（2026-11-30，大臣："局势变紧"）
- **战争数实时读**：触发器 is_at_war 的求值 `sub_1b03010` 读 国家 +0x303c（战争列表条数，数据推测 +0x3030，读到的是战争 ID）。
  偏移运行时从指令读（`kAtWarEval`）。`empire_stats` 带 `wars`；`watch_events.py` 每轮读一次，变化时打
  `{"type":"war_status","wars":n,"previous":m}`。【已验证】两个 AI 国家各 1 场（同一场 war 1），我方 0。
- **跟随并攻击**（虚表 0x255f670）：+0x20 我方舰队、+0x24 目标、+0x28 u16 1、+0x2a 追加。校验里临时造指令对象再自删（游戏自己的生命周期），
  命令本身纯数据。**【未实测】**对 3 跳外的天马鲸守卫 dry-run 被拒且无原因（指令的 vtbl[0xa0] 检查不收集原因）。MCP `attack_fleet`。
- **防御平台**：`sub_bd6140(cmd, 国家, 恒星基地, -, 设计引用[第 5 参])` → 0x548 可建造项（`sub_9d2b10` 拷贝设计引用）进 +0x880 队列；
  界面 `sub_1633040`。**dry-run 被拒且无原因，未解决**（TODO(RE)：看 0x548 可建造项虚表 0x251da58 的"能否建造"）。走船坞报
  478 合金（不对的路）。MCP `build_defense_platform` 标了未完成。
- 海军容量上限现在 85（2227）。
- `fleet_orders` 带 `leader_id`，科学船没科学家时给 warning（元首换人会把科学家调走，船就停了——大臣发现）。

## 开战后（2231.04.29 Autocracy Chiril 宣战，wg_subjugation）
- **求和**：通用工厂造的求和行动没有战争 ID（+0x60），校验报 "We are not at war"。改走界面战争页的 `sub_1119470(视图, &命令, 对方)`：
  伪造只有 +0x3d8（战争 ID）的"视图"，它用 `sub_ad1000` 按战争算条款，造求和行动（0x68 字节，虚表 0x25946d8）；
  条款 = 行动 +0x64（构造默认 4 = 未选，校验报 "We must choose a Peace Offer!"；0 = 维持现状，1 = 投降类——AI 代码
  `cmp ecx,1` 后显示 DEMANDING_SURRENDER；2 / 3 校验也过，含义未知）。之后照界面：vtbl[0x58] 校验 → 投克隆（vtbl[0x78]）→ 删原件。
  战争 ID 从我方国家战争列表（+0x3030 指针，+0x303c 条数）读，是完整 ID（16777217，不是存档 war 段里看到的小编号）。
  **【坑】校验不查对方是否参战**：对无关的 1 号国家也"通过"——Python 层只允许对主战国。MCP `offer_peace {country_id}` 只开放维持现状。
  (Corrected 2026-12-22, see "Peace terms" below: 1 = surrender, 2 = demand surrender; the DEMANDING_SURRENDER read was the AI's viewpoint.)
  【已验证】dry-run 后导出存档，游戏正常。**实投未测**。
- **地面防御（只读）** `list_ground_forces`：存档 army 段，`colony` = 所在殖民地、`ship` = 所在运兵船。2233：只有地球有 5 支防御陆军。
- **招募陆军（2026-11-30 做通，录制 + 静态分析）**：旧写法 `sub_bd5c40(…, 陆军类型, 区划类型)` 是错的（校验时 0x4cdc62 访问冲突，SEH 兜住）。
  经皇帝同意用电脑操控在地球真招了 1 支突击陆军并录制（录制器对虚表 0x25a2038 额外转储 +0x20 指向的可建造项 0x60 字节），
  再读界面陆军页处理函数 `sub_1347050`：可建造项 0x28 字节自己 new——+0 虚表 0x254b888、+8 陆军类型、+0x10 物种 ID（录到 0x56000001 = 创始物种）、
  +0x18 殖民地 ID、+0x20 -1；命令 +0x28 = 星球所有者、+0x2c 队列（星球子对象 +0x128 → +0x648 第 18 位为 1 用星球 +0xc4，否则殖民地表项 +0xc0；
  地球录到 0x87000000 = 后者）。校验 → 复制 → 投递 → 删可建造项。特征码 `kArmyBuildable`。
  【已验证，dry-run】地球 / 302 号星球 assault_army 通过（100 矿物）；defense_army、物种 -1 被拒（无原因文本）。界面也只给突击陆军。**工具实投未测**（交给大臣）。
  管道 op `build_army {planet_id, type, species_id, dry_run}`；`build_dry_batch kind=army`（species_id 参数）。
  MCP：`run_action list_army_options {planet_id}`（只读，逐类 dry-run）/ `recruit_army {planet_id, army_type, count, species_id?, dry_run}`（会改动游戏）。

## DLL 热更换（桥接版本 M4）+ 确定性健康检查 —— 已完成 2026-11-29
**结构**：`version.dll` 降级为**加载器**（`native/src/loader.cpp`，尽量不再改）：转发 version.dll 导出 + 把 `bridge_core.dll`
复制成 `bridge_core.live<tick>.dll` 再加载（原文件不被锁，随时可覆盖），调 `bridge_core_init(LoaderApi*)`。
全部游戏逻辑（特征码、钩子、主线程分发、管道、命令回放）都在**核心** `bridge_core.dll`（`core_entry.cpp` 导出 init / shutdown）。
接口：`native/src/loader_api.h`（`kLoaderAbi = 1`；改了结构要同时升版本号，核心会拒绝不匹配的加载器）。
**只有改加载器（loader.cpp / proxy_stubs.asm / version.def / loader_api.h）才需要重启游戏。**

**换核心流程**（管道 op `reload_core` → 加载器线程）：
1. 核心 shutdown：`mainthread::begin_stop`（不再接新任务）→ `ipc::stop(3000)`（`CancelSynchronousIo` 打断各管道线程的阻塞读写，等它们退出）
   → 主线程上执行最后一个任务：`hook::uninstall_all`（按登记表还原原始字节）+ 撤销窗口子类化 → `fail_pending`（队列里没取走的请求作废）。
2. 加载器 `Sleep(300)` 让主线程彻底离开旧核心代码 → shutdown 报告安全才 `FreeLibrary` + 删旧副本（不安全就泄漏旧核心、照样加载新的）。
3. 复制 + 加载新核心 → init 重新解特征码、装钩子、开管道。
- 【已验证】主菜单 2 次 + 游戏中（暂停）6 次热更换，每次约 0.7 秒上线、健康检查全过；其中 1 次是真改了代码（新增 `game_info`）。
- 【已验证】4 个客户端连续请求时热更换 3 次：2112 成功、3 个失败（每次热更换 1 个：恰好卡在换核心瞬间的请求，客户端收到连接断开 `OSError`）。
  客户端**不自动重试**（写操作的回执丢了再重试可能执行两次），由调用方决定。
- 已知残余风险：其他线程恰好执行到被钩函数开头 15 字节时卸钩会出问题；两个钩子（控制台 Execute、EnqueueCommand）都只在主线程上被调用，
  卸钩又在主线程上做，实际不会发生。

**工具**：
- `native\build.cmd` → `.venv\Scripts\python tools\reload_core.py`（复制核心 → 请求热更换 → 等 ping 的 `core_build` 上线 → 跑健康检查；`--no-copy` 只重载）。
- `deploy.ps1 install`（加载器 + 核心，游戏必须退出）/ `core`（只换核心文件，游戏运行中也行）/ `uninstall`（连运行副本一起删）/ `status`。
- 管道新 op：`status`（核心各部件是否就绪 + 构建时间）、`reload_core`、`game_info`（只读：玩家国家能否在国家表里查到 → 是否在一局游戏里；
  主菜单里玩家管理器也存在，研究 op 区分不了）；`ping` 增加 `bridge:"M4"`、`core_build`、`reloadable`。

**健康检查** `tools/health_check.py`（`--json` 机器可读；退出码 0 = 全过）：26 项（加了事件钩子、弹窗选项、传统、建造、市场后），每项固定期望值，只判 PASS / FAIL / SKIP，
全部只读或必然被游戏拒绝（不存在的科技、不存在的舰队 ID 4294967290）。主菜单里 4 项游戏内检查 SKIP。
- 【坑】主菜单里执行 `effect` 会在游戏内部访问冲突（被 SEH 兜住）——"是否在游戏中"必须先用 `game_info` 判断，不能拿 effect 试。
- 【坑】`cash 0` 在两边都返回 `No valid Resource`（先校验数额），不能当探针。
- 存档：控制台没有 save 命令；游戏存档对话框默认勾"保存到云端"，云存档本地 `save games/` 里**没有文件**。重启前要存本地档（取消勾选）。
- 从后台读档 / 启动时游戏窗口会被最小化，用 `tools/launch_game.py --place-only` 还原。

## MCP 服务器运维：热加载 + 工具列表刷新（2026-11-29）
- **问题**：每个 Claude 会话启动时拉起自己的 MCP 服务器进程，之后一直用当时加载的代码；改了代码要重连。桌面应用的 /mcp 详情页
  只有开关，没有 Reconnect 按钮；项目 .mcp.json 的服务器按规定只能由用户本人重连，别的会话不能代劳。
- **观察**：结束服务器进程后，桌面应用会在下次调用时自动重启它（新代码生效），但客户端**仍缓存旧的工具清单**（11 个）。
- **解决**（`server.py::_guard`）：
  - 每个服务器进程第一次被调用时发 `notifications/tools/list_changed`（`ctx.session.send_tool_list_changed()`；
    注意 `Context.notify_tools_changed()` 走的是 mcp 2.x 的订阅总线，不是经典通知）。
  - 每次调用前检查本包模块修改时间，变了就按依赖顺序 `importlib.reload` 并重绑 server.py 里的名字 → 改逻辑无需重连。
    `server.py` 本身（工具注册）不能热加载：新增 / 删改工具后要结束服务器进程，让应用自动重启 + 发通知刷新清单。
  - 工具函数经 `_guard` 变成 async 包装（注入 `mcp_ctx: Context`，SDK 不允许以下划线开头的参数名），同步函数放线程里跑。
  - 验证：`tests/notify_reload_test.py`（收到 ToolListChangedNotification 且只发一次；改模块 mtime 后调用正常）。
- 【实测】桌面应用**不理会** tools/list_changed：已开着的会话工具清单不会刷新，只能由用户在 /mcp 列表里把 stellaris 的 ✓ 关掉再打开
  （详情页没有 Reconnect 按钮）。所以新能力一律加到 `actions_registry.py`，经固定工具 `list_actions` / `run_action` 暴露，
  该模块随热加载生效，工具清单不再变化。【已验证】服务器运行中往注册表追加操作，下一次 run_action 直接可用。
- **测试安全**：`tests/e2e_stdio.py`、`tests/m3_pipe_test.py` 会改动游戏（加资源），必须设 `STELLARIS_TEST_GAME=1` 才运行。
  （教训：曾在用户的干净试玩局上跑了 e2e，加了 123 能量，已用 -123 扣回。）
- 重启游戏用 `tools/launch_game.py`（从后台启动时游戏会最小化、位置不定；窗口模式和分辨率本身存在 pdx_settings.txt）。

## 里程碑
- [x] **M0**：不注入，键盘触发 `run` + game.log 回执 + gamestate dump 解析 + MCP 工具，端到端跑通。
- [x] **M1**：代理 DLL 被游戏加载，写一行日志。游戏正常运行、正常退出。（2026-11-29 完成，见下）
- [x] **M2**：特征码找到 `ConsoleExecuteLine`，DLL 里硬编码调用 `cash 1000`，游戏内资源真的增加。（2026-11-29 完成，纯静态分析 + 运行时日志验证，未用 x64dbg）
- [x] **M3**：命名管道 + 主线程队列。外部 Python 脚本发 `cash 1000` 能生效，连续发 100 条不崩。（2026-11-29 完成，见下）
- [x] **M4**：MCP 服务器包好底层工具，Claude Desktop / Claude Code 能调用。（M0 起就有；桥接版本号 M4 另指 DLL 热更换，2026-11-29 完成，见上）
- [ ] **M5**：存档解析 + 高层查询工具（帝国概况、星球、舰队、外交关系）。
- [ ] **M6**：高层指令工具 + "朝会"工作流。
- [ ] （可选）找到 `ExecuteEffectScript`，替换 M2 的整行执行方式。

## 逆向笔记（由用户补充）
> 2026-11-29 静态检查（只读，未改游戏文件）。安装目录：`D:\SteamLibrary\steamapps\common\Stellaris`。
> 标【静态】= 只在 exe 字符串/PE 结构里看到，行为未在游戏内验证；标【已验证】= 游戏内实测过。

- 游戏版本：**v4.6.0（Corona Borealis，3d1a）**，Steam buildid `26639410`（来源：`launcher-settings.json`、`appmanifest_281990.acf`）。
  - ⚠️ 尚未在 Steam 测试版（Betas）锁定版本。TODO：看有没有 4.6 分支可选。
- exe 是否被 SteamStub 加壳：**否**。无 `.bind` 段，入口点 RVA `0x21DA0E4` 位于 `.text`。ImageBase `0x140000000`，无延迟导入（delay import）。
- 渲染 API：**DX9【已验证】**（2026-11-29 用 4.6.0 启动，`logs/system.log` 全部为 `gfx_dx9.cpp`；`settings.txt` 中 `graphics.renderer=1`）。
  - exe 同时导入 d3d9 / d3d11（`D3D11CreateDevice`）/ dxgi / OPENGL32，渲染后端是运行时选的；换设置后需重新确认。
  - 直接运行 `stellaris.exe -gdpr-compliant`（工作目录设为游戏根目录）可以绕过启动器启动，已验证可用。
- 代理 DLL 选用：**`version.dll`**（首选）。
  - exe 只导入 3 个函数：`GetFileVersionInfoSizeA` / `GetFileVersionInfoA` / `VerQueryValueA`；不在 KnownDLLs 中，可被 exe 目录劫持。
  - 备选 `winmm.dll`（导入 21 个函数，wave*/time*）。
  - 排除：`dinput8.dll`（exe 未导入）、`dbghelp.dll`（游戏目录自带一份）。
- `ConsoleExecuteLine` 特征码 / 调用约定 / 参数：TODO(RE)
  - 线索【静态】：exe 中有 `consolecmdmanager`、`consolecmdimpl`、`CConsoleCmd::SResult` 符号片段，命令处理函数可能返回带输出文本的 `SResult`（待确认）。
  - 控制台 UI 控件名：`console_wnd` / `console_edit` / `console_text` / `console_list` / `console_history`。
- 控制台线程 TID 与候选 tick 函数：TODO(RE)（若确认 DX9，候选为 `IDirect3DDevice9::Present` / `EndScene`，仍需验证线程一致）
- `run` 命令在群星中是否存在、行为：**存在【已验证】**，从 `Documents/Paradox Interactive/Stellaris/` 根目录读取文件，逐行当控制台命令执行（详见下方实测结果）。

### 控制台命令清单【静态】（exe 命令表附近字符串，文件偏移约 `0x25C0000`–`0x25CB000`）
| 命令 | 帮助文本 / 参数 | 用途 |
|---|---|---|
| `effect` | "execute effect"，`{effect script}` | 写接口主力，内联效果脚本 → 可选里程碑 `ExecuteEffectScript` 可能不需要 |
| `effect_file` | "execute effects from a file" | M0 文件中转 |
| `trigger` / `trigger_file` | "test trigger script"，`{trigger script}` | 读状态（不经存档） |
| `evaluate_scripted_value` | "Evaluates the given scripted value" | 读数值 |
| `run` | 执行文件里的命令列表 | M0 文件中转 |
| `play` | `<COUNTRY INDEX>`，"Set player" | 切换操控国家 |
| `observe` | "Switch to observer mode" | 观察者模式 |
| `game_paused` | `<true/false>`，"Toggles/Sets the game paused state" | `pause()` / `unpause()` |
| `speed` | `<speed>`，"Sets the game speed" | |
| `debug_dumpgamestate` | `<filename suffix>`，"Dump Gamestate data save as text file" | 读状态，可能替代 `save` |
| `event` | `[from] [<scope type>] ID`，"Executes an event" | |

- **未找到控制台 `save` 命令**（唯一的 `"save"` 命中是主菜单 UI 字符串）。MCP 层的 `save(name)` 要改用 `debug_dumpgamestate` 或其他方式。
- 效果执行的控制台输出【静态】：`Executing effect script.` / `The effect is empty. Check error log.`；trigger 为 `Executing trigger script`。
  → 脚本错误写到 `Documents/Paradox Interactive/Stellaris/logs/error.log`，M3 可先读 `error.log` 取报错，不一定要钩打印函数。

### 游戏内实测结果【已验证】（2026-11-29，v4.6.0，新开非铁人局，联合国 UNE，2200.01.01，暂停状态）
`` ` `` 键可以打开控制台。以下控制台输出均为原文。

| 命令 | 结果 |
|---|---|
| `help effect` | `effect [{effect script}]` / `- execute effect` |
| `help debug_dumpgamestate` | `debug_dumpgamestate [<filename suffix>]` / `- Dump Gamestate data save as text file` |
| `help game_paused` | `game_paused [<true/false>]` / `- Toggles/Sets the game paused state` |
| `effect add_resource = { energy = 100 }` | ✅ 能量 200→300。输出 `Effect description:` / `Resources: 100.00` / `Executing effect script.`。作用于当前操控的国家 |
| `effect add_resource = { foo }`（故意写错） | 控制台**不报错**，只输出空的 `Effect description:` + `Executing effect script.`；错误写在 `logs/error.log`：`[effect.cpp:483]: Error: "Unexpected token: foo, near line: 1" in file: "" near line: 1` |
| `trigger has_country_flag = nonexistent_flag_xyz` | 输出 `Trigger tooltip:` + 条件描述 + `Trigger returned: FALSE` + `Executing trigger script` |
| `trigger resource_stockpile_compare = { resource = energy value > 250 }` | `Energy Credits stockpile (300.00) must be greater than 250.00` + `Trigger returned: TRUE`。**tooltip 里带实际数值**，可以当轻量读接口 |
| `debug_dumpgamestate mcptest` | 控制台显示 `Dump written: ./dump_mcptest.sav.txt`，但文件实际在 `Documents/Paradox Interactive/Stellaris/save games/dump_mcptest.sav.txt`。**明文 Clausewitz 格式、未压缩、纯 ASCII**；开局 14 MB、约 98.8 万行，约 2 秒内写完。顶层键包含 `date` / `player` / `species_db` / `planets` / `country` / `fleet`，头部有 `cheated_on_save=yes` |
| `run mcp_run_test.txt`（文件内容 `effect add_resource = { minerals = 7 }`） | ✅ 矿物 200→207。从 **`Documents/Paradox Interactive/Stellaris/`** 根目录读取。回显 `effect ... -> Executing effect script.`，随后多出一行 `-> Unknown command`（疑似文件末尾空行被当成空命令，待确认） |
| `effect_file mcp_effect_test.txt`（文件内容 `add_resource = { food = 11 }`） | ✅ 食物 200→211。同样从 Documents 根目录读取；文件内容是**裸效果脚本**，不带 `effect` 前缀 |
| `game_paused false` / `game_paused true` | ✅ `Toggled paused state to false` / `... to true`，底部 Paused 标识随之变化 |
| `play 1` → `play 0` | ✅ `You are now playing Obbhan Galactic Confederacy` → `You are now playing United Nations of Earth`，能切回去 |

**结论与对设计的影响：**
- 写接口：`effect` 一行内联脚本就够用，可选里程碑「找 `ExecuteEffectScript`」可以删掉。
- 读接口有两档：轻量查询用 `trigger`（解析 `Trigger returned:` 和 tooltip 里的数值）；全量快照用 `debug_dumpgamestate`（明文，不用解 zip）。MCP 层的 `save(name)` 改成 `dump_gamestate(suffix)`。
- 错误回传：脚本错误只进 `error.log`，执行前记下文件偏移，执行后读新增的行即可。
- **M0 可行**：外部程序写 `Documents/.../xxx.txt`，再触发控制台 `run xxx.txt` 或 `effect_file xxx.txt`，不需要注入。
- 还没验证：`debug_dumpgamestate` 是否同步（命令返回时文件是否已写完）；游戏运行中（非暂停）连续执行命令是否稳定；不用 `play`、直接指定国家 id 执行 effect 的写法。
- 测试残留：`Documents/.../mcp_run_test.txt`、`mcp_effect_test.txt`、`save games/dump_mcptest.sav.txt`（可留作 M5 解析器的样本）。

逆向切入点：在 Ghidra 里搜控制台命令名字符串（如 `"cash"`、`"run"`），P 社的命令通常以"名字字符串 + 处理函数"的形式注册成表，
顺交叉引用找到注册表，再从 `run` 的处理函数往下跟。

## 工具链
- 静态分析：Ghidra / IDA Free；动态调试：x64dbg；辅助：Cheat Engine、ReClass.NET
- 构建：CMake + MSVC（x64），C++20；依赖：MinHook（或 safetyhook）、nlohmann/json
- Python 3.12（`.venv/`），`mcp` 2.3.0（`MCPServer`，即原 FastMCP）

## 给 Claude 的工作约定
- 和用户全程用中文沟通。专有名词后面括号注明英文，缩写写出全称。
- **不要编造函数地址、偏移、特征码、调用约定。** 不知道的一律留占位并标 `TODO(RE)`，然后告诉用户需要在 x64dbg / Ghidra 里做什么来确认。
- 需要用户手动做的逆向步骤，给出具体、可执行的操作清单（在哪下断点、搜什么字符串、看哪个寄存器）。
- 每个里程碑先跑通最小可用版本，再加功能。
- 用户偏好直接的反馈：方案有问题直接说，不用客气。

## 使节 / 外交门槛 / 舰船设计（2026-11-30）
- **使节 = class=envoy 的领袖**，走领袖指派命令（0x25abb28）。【已验证，读内存】AI 使节岗位：改善关系 {4 empire, 任务 0, 国家 ID}、破坏关系 {4, 1, 国家}、
  间谍网 {7, 8, 间谍网 ID}、首次接触 {8, 5, **首次接触编号**}、闲置 {0, 10, -1}。**【坑】游戏校验对不存在的国家也放行**，Python 只允许已接触他国。
  MCP `list_envoys` / `assign_envoy {leader_id, country_id, mission: improve|harm|first_contact | recall}`。dry-run 通过，实投未测。
- **解雇领袖（2026-11-30，静态）**：命令虚表 0x2572750（0x28）：+0x20 国家、+0x24 领袖；界面投递 sub_10fdb10，校验 sub_78a3c0(&cmd, 原因)，
  执行 sub_78a240（扣解雇花费 → 领袖 +0xb80 |= 0x10 → sub_999510(领袖, 1)）。特征码 `kLeaderDismiss`（界面投递处，唯一）。
  【已验证 dry-run】闲置科学家 / 使节通过；统治者报 "Can't Dismiss Ruler"。【已验证，实投（大臣，2248）】两个使节 + 科学家 Manon Pelletier 都 "leader dismissed"；解雇花费待大臣报。
  统治者（元首）指派到舰队被游戏拒绝（2248，Renata Perez → fleet 2200），符合预期。管道 op `dismiss_leader {leader_id, dry_run}`；
  MCP `dismiss_leader`（Python 另拦统治者 / 非我方）。**维护费**（inline_scripts/paragon/leader_base_upkeep）= 凝聚力 2 × 等级 × 修正，
  **使节不付维护费**（can_be_envoy）；`list_leaders` 带 `unity_upkeep_base` / `idle` / `is_ruler`。2248 年核对：基础值 20 / 28 / 14 ≈ 预算 16 / 23.8 / 14。
- **首次接触（2026-11-30，存档核对）**：存档顶层 `first_contacts.contacts.<编号> = {owner, country, location(星系), leader, status
  in_progress|finished|aborted, stage, clues, difficulty, days_left}`，双方各一条（owner = 推进方）。**【更正】使节岗位目标是这个编号，不是星系**：
  AI 使节 location `{type=first_contact_system assignment=first_contact id=N}` 的 N 与它负责的记录编号逐条相等。
  完成前 relation `communications` 为 false，宣称报 "Cannot claim systems we haven't visited or don't have intel on."。
  **【坑】游戏校验对任何编号都放行**（99999、对方那条都过）——Python 只允许 owner = 我方、status = in_progress 的。
  MCP `list_first_contacts`（只读）/ `assign_envoy {mission: first_contact, country_id | first_contact_id}`。dry-run 通过，实投未测。
- **银河议会（2026-11-30，存档核对 + 静态）**：存档顶层 `galactic_community = {members, proposed（提案队列，决议 ID）, voting（正在表决的 ID，
  没有就不写）, days（表决剩余天数）, cooldown（休会剩余天数）, focus, emissaries, community_formed …}`；顶层 `resolution.<ID> = {type, country（提案国）,
  supporters, opponents}`——表决中时 supporters / opponents 就是已投的票。**注意**：社区成立前这个块也在，只有 election / emergency_fund，看 members 判断。
  外交权重不在存档里，TODO(RE)。命令（docs/command_catalog.md，各自特征码见 signatures.h 的 kGc*）：
  投票 0x25a0880（0x30：+0x20 决议、+0x24 国家、+0x28 0 支持 / 1 反对 / 2 弃权）；提案表态 支持 0x25a0938 / 反对 0x25a09f0 / 弃权 0x259ffd8
  （0x30：+0x20 决议、+0x24 国家）；提新决议 0x25a0598（0x38：+0x20 决议类型指针、+0x28 国家、+0x2c 目标，无目标 {-1, 0}）；
  决议类型数据库全局 0x333e558（标准数据库布局，281 条，`kResolutionDb`）。
  **【坑】投票校验对不在表决的决议也放行**（dry-run 给 0 号投票说接受）——Python 只允许 `voting` 那个。**【坑】提新决议的校验不查决议自己的 allow**
  （废除一条没生效的法律也说接受），返回里带警告。有目标的决议（制裁 / 谴责）目标字段格式未逆向，Python 拦着。
  【已验证 dry-run，2254】支持 / 反对 / 弃权 / 投票都拿到游戏原文原因（"already abstaining"、"has already been proposed by …"、"has not been proposed yet"）。
  【已验证，实投（大臣，约 2255.01）】vote_support 决议 2（Form the Galactic Market）"posted vote"；提案表态 support 0/1/4/5/7、oppose 6 都 posted。
  max_age_s=0 重读：决议 2 our_vote=support，六个 our_stance 全对上。提新决议（propose）还没实投。
  **DLC 门槛**（2026-11-30）：本机只装 Utopia + Horizon Signal。决议 `potential` 里的 DLC 触发器（has_federations_dlc、has_nemesis* …）
  对照 `dlc/` 文件夹名，没装 → `dlc_ok=false`：`available` 默认不列、propose 直接拦（游戏校验不查 potential，不拦就等于绕过 DLC）。
  271 种里 97 种可用。**谴责（denounce）两种都要 Federations / Nemesis**，制裁不是按国家定目标的——本局没有合法的"针对某国"决议，
  所以没做目标字段（+0x2c {u32 国家, u8 ?} 格式仍是 TODO(RE)）。
  MCP `galactic_community`（只读，`available=true` 列全部决议类型 + 效果修正）/ `galactic_community_act {what, resolution_id, type, dry_run}`。
- **边境地图 `border_map {country_id?, top}`（2026-11-30，只读）**：只用星图看得见的——我方探索过的星系（`galactic_object.<id>.discovery` 含我方）
  的主人（按恒星基地，`_system_owners`）和航道；没探索的邻居只报"有航道"，不给主人、BFS 不穿过。给 country_id 时多源 BFS（不管边境开关）
  到对方最近的已知星系，给路径和我方出口星系（修防御的咽喉）。`find_route` 不同：它避开关闭边境，所以对宿敌常常"不可达"。
  2255 核对：我方 Ydria(322) 与 Commonwealth of Man 的 Tiyun Ort(17) 直接相邻。
- **间谍网 / 情报（2026-11-30，存档核对；无 DLC 门槛：action_build_spy_network 只要双方 default 国家）**：存档顶层 `spy_networks.<ID> = {owner, target,
  leader?, power?, formed?}`——**每对国家都预先有一条**，派使节 = 领袖岗位 {7, 任务 8, 间谍网 ID}。MCP `assign_envoy {mission: "spy_network", country_id}`
  （Python 找 owner=我方、target=对方 的那条）。【已验证 dry-run，2258】【已验证，实投（大臣，2260）】使节 687865865 → Commonwealth of Man，"leader 687865865 assigned"，间谍网 136。情报值 = `country.intel_manager.intel` 里 {_tag 国家, _value.intel}；
  `common/intel_levels` 值 → 等级 → 各类别档位（军事：30+ 档 1，60+ 档 2，90+ 档 3，99+ 档 4），`intel_categories/04_intel_military.txt`：
  档 1 相对舰队实力 / 恒星基地，档 2 舰队详情（看得见的舰队的构成），档 3 全部舰队，档 4 指令 / 隐形。MCP `intel_report {country_id}` 只给已解锁的档。
  舰船设计 = `ships.<id>.ship_design_implementation.design`（不是 ship_design）。
  **情报卡 50**（2026-11-30，大臣 2269–2272 报）：defines `SPY_NETWORK_LEVELS = 50` 是间谍网等级基础上限（spy_network_levels_add、解密 vs 加密可加，
  绝对上限 100）；存档 `power`（6376.9）不是 0–100 的等级。突破办法 = 谍报行动 Gather Information（operation_gather_information，基础游戏，
  20 影响力 + 4 能量/月，成功：情报 +10/15，网络得 gather_information_infiltration_5→20 = spy_network_levels_add +5..+20 叠加，网络 −5 级）。
  **发起行动**【已录制，2272.06】界面 联系人(F10) → Commonwealth of Man → Espionage → Gather Information → Launch：命令虚表 0x2615340（0x78），
  布局见 signatures.h `kEspOpCtor`（+0x20 行动类型、+0x40 国家、+0x44 间谍网 ID、+0x48 目标 {4, 国家 ID}）。存档出现
  espionage_operations {spy_network 136, type operation_gather_information, days_left 30}，影响力 166 → 146。
  MCP `start_operation {country_id, operation, dry_run, list}`：【已验证 dry-run】对已有行动的网 → "only one active operation at a time"；
  情报不够 → "Requires Infiltration Level to be 10.00 or higher."；需要 Nemesis 的行动（steal_technology 等）Python 拦。31 种里 15 种可用。
  行动进度：存档 `espionage_operations.<ID> = {spy_network, type, log: [{roll, skill, info, difficulty, date}], days_left（到下次掷骰的天数）,
  info}`——每 30 天掷一次 d10，失败慢慢累积 info，成功分 ESPIONAGE_OPERATION_SUCCESS_SCORE = 14（精确公式未核实）。
  2272.06–12 六次 roll（skill 0，1 级使节）都没成，info 0→3。【已验证，实投（大臣，2275.09）】第二次 Gather Information 成功，对 CoM 情报 49→55（突破 50 上限）。技能来自使节 / 诡道传统 espionage_operation_skill_add。
- **物种权利 / 公民身份（2026-11-30，静态 + dry-run）**：存档 `country.modules.standard_species_rights_module = {default, primary, built_species,
  species_rights: [{species_index, citizenship, living_standard, military_service, …, last_changed_*}]}`，没单独条目的物种用 default。
  命令虚表 0x25712c0（0xf8）：+0x20 国家、+0x24 物种、+0x28 权利设置对象（0xc8；+0x10..+0x50 九个当前类型定义指针，**公民身份在 +0x10**
  【已验证 dry-run，按键前缀找格】）、+0xf0 0。做法同界面：sub_8d3b90(权利模块, 物种) 取当前设置 → 构造 + 复制 → 换一格 → 校验 / 投递。
  特征码 kSpeciesRightsUi / kSpeciesTbl（物种表，ID 在 +0x10）/ kCitizenshipDb。**【坑】命令校验和执行都不查权利类型的 potential / allow**
  （建国物种降为居民也说接受），Python `set_citizenship` 按 citizenship_types 文件自己查 full / limited 的条件。limited 界面说明 "can not produce Leaders"。
  `pop_groups.<id>.planet` 是**殖民地 ID**，不是星球 ID。MCP `list_species_rights`（只读）/ `set_citizenship {species_id, citizenship: full|limited}`。
  【已验证，实投（大臣，2261）】Kroll 2281701379 → limited，"posted …"，两个月后存档里 citizenship_limited，人类 / Giroid 不变；
  **现任统治者（Kroll 的 Mori J'Dumak）没被撤**——降为居民不影响在任领袖 / 统治者。
- **舰队"卡住"排查（2026-11-30）**：`fleet.movement_manager.path.date` = 预计到达日期；`ships.<id>.speed` = 当前亚光速（我方 ~6.6，AI 军舰 9–15）。
  2267 大臣报 397 / 16778132 在半人马座 α（367）卡多年：实测 10.04 → 11.03 坐标 (−82,−76) → (−10,−267)，在往跳跃点 (20,−346) 走，ETA 2268.02——是慢不是卡。
  397 是事件 country.200 "Hijacked Fleet"（激进邪教），脚本 `queue_actions = { repeat = { wait = { duration = 100 } } }` 无限循环，被收回后保留；
  是否干扰移动未证实（16778132 没有这个动作也一样慢）。破产修正 country_defaulted 只减武器伤害 / 影响力 / 凝聚力，不减速度。
  【已确认，大臣 2267.12.04】两支都到了 Cyteen。真正原因：航速慢 + 大星系，再加上中途反复改令（两次召回 Sol 让行程重来）。
- **轨道栖息地（2026-11-30，静态，未完成）**：habitat_central_complex 无 DLC 门槛（potential = tech_habitat_1），200 影响力 + 1500 合金，1800 天。
  建巨构命令 = 虚表 0x259a2e8（catalog 线索 "on_army_recruited" 是误导），0x50 字节，界面 sub_1168600（"build_megastructure" 统计标签处）：
  +0x20 排队方式（sub_1152bb0，按 Shift 0/1/2）、+0x28 舰队 ID 向量（虚表 0x24d32d0，sub_21c390 填）、+0x40 国家、
  +0x48 新建巨构实体（G.alloc 0x5d8 → sub_e117f0(实体, 巨构类型) → 实体 +0x5b8 坐标 xy / +0x5c4 / +0x5c8 / +0x5cc 抄界面 +0x598 / +0x5a4..0x5ac
  → sub_de8df0(实体+0x98)）；堆复制 sub_b59010(0x50)。
  【已录制，2274.02，大臣同意】UNS Yukon（舰队 16777269）在 Procyon IV（气态巨星 408，星系 34）建栖息地：命令 +0x20 = 2、向量 = [16777269]、
  +0x40 = 0；实体 = sub_e117f0(实体, 类型, 星球对象, 0) 构造：+0x30 类型（habitat_central_complex）、+0x40/+0x48 星球坐标 ×100000、
  +0x58 星系、+0x60 星球。界面额外抄的 +0x5b8.. 字段不需要（只用构造函数，dry-run 能走到花费检查）。命令复制时用实体虚表 +0x100 深拷贝实体。
  做法同合并舰队：命令堆上建，不通过 / dry_run 用命令析构（vt[0](c,1)）连实体一起删。特征码 kMegaEntityCtor / kMegaCmdVtbl / kMegaDb。
  【已验证 dry-run】Procyon IV → "Another Ship is performing or has finished performing this order"（实投那座）；其他星球 → "Cost: |1 200 |1 1500"
  （当时影响力 1）。**能通过的完整路径（付得起时）还没跑过**。MCP `habitat_targets`（只读）/ `build_habitat {fleet_id, planet_id, dry_run}`。
- **星系勘测情报 / 前哨排序（2026-11-30，只读）**：`system_survey {system_id}` 只给我方已勘测的星球（`surveyed_by` 含我方）：类型 / 大小 / 资源点
  （`deposit.<id>.type` → common/deposits 的产出、`station`、障碍类别）/ 建国物种宜居度粗估 / 异常；汇总前哨 + 建站后月产出、航道、邻居归属、价值分
  （产出加权：能量 / 矿物 / 食物 / 贸易 1、科研 2、合金 3、其他 4；理想星球 +5、同气候 +2）。`rank_outpost_targets {max_jumps, top}` 按价值分排前哨候选。
  2281 核对：Chibblar 19（矿 9、贸易 6、物理 2，邻 CoM）> Kazoo 13 > Hizzel 8。rank 结果带 `game_check` / `reachable`（用一艘建造船让游戏 dry-run）。
- **【坑，2281 大臣踩到】MCP 工具 `build_outpost` 原来没有 dry_run 参数，FastMCP 把多余参数静默丢掉 → "dry run" 真下了令**（Iflillon 535 修成，
  扣 52 影响力 + 90 合金）。已给 server.py 的 build_outpost 加 dry_run（**要重连 MCP 才生效**）；可热加载的 `run_action outpost {fleet_id, system_id, dry_run}`
  （run_action 对未知参数直接 TypeError）。`check_outpost` 现在附 `game_check`（游戏 dry-run：能查出 "There is no route…" 等存档推断不出的情况）。
- **【坑，2285 陆军工具全挂】actions_registry.py 是一个大文件，往末尾追加的辅助函数重名会悄悄覆盖前面的同名函数**（system_survey 加的
  `_founder_species(s)` 覆盖了陆军用的 `_founder_species(ctx)`，敌国宣战时招不了兵）。已改名（`_founder_species_obj` / `_system_intel`），
  加了 `tests/test_registry_unique_names.py`（直接运行）检查顶层函数 / 常量重名。**往这个文件加代码后跑一次。**
- "Requires Positive Relations OR 20 Trust" = `requires_20_trust_or_good`（common/diplomatic_actions/00_actions.txt）：opinion_level >= good（OPINION_GOOD = 300）
  OR 对方对我方 trust >= 20；防御条约 / 商业 / 研究 / 移民 / 中转站 / 联邦准成员都用。另需使馆或外交网络传统。存档里 relation_current 两个方向读出来相同。
  `list_diplomatic_options` 默认只列可发的 + 7 项常用的不可发；`include_all` 看全部；带 `trust_or_good_gate`。
- 存档建造项的 `planet` 字段是**殖民地 ID**；`get_planet` 已换成星球 ID。
- 舰船设计全是 auto_gen_design=yes：新科技出来游戏自己出新设计（`build ship_size` 取最新）；已有船换装要"升级舰队"命令（TODO，未做）。
- 政策命令：静态没找到（`set_policy` 效果和命令执行函数没有共同的被调函数）。计划录制一次界面改政策（有冷却，等大臣指定改哪条）。
- **政策（2026-11-30 做通）**：录制界面把经济政策 balanced → military（皇帝的大臣指定；实改，10 年冷却）。命令虚表 0x2571d88（0x38）：
  +0x20 政策对象（政策库 0x333e268）、+0x28 选项对象（政策 +0x320 指针数组、**+0x32c 个数**（+0x328 是容量，读错过一次 → 越界读被 SEH 兜住））、
  +0x30 国家。校验槽 0x40 = sub_78c2d0（不收原因）。界面直接 new 0x38 投递，工具照做。管道 op `set_policy` / `policy_names` /
  `build_dry_batch kind=policy`（键 "政策:选项"）。MCP `list_policies`（现行 + 现在可改成的，0.9 秒）/ `set_policy`。研究重点、武器偏好、舰队学说都是同一个命令。
- **升级舰队（2026-11-30，静态分析）**：命令虚表 0x259aba8（0x30）：+0x20 国家、+0x24 舰队、**+0x28 船坞建造队列 ID**（不是恒星基地 ID！
  校验在建造队列表 0x3340e90 里查它：项 +8 = 队列 ID、+0x40/+0x44 = 所在对象；Sol 船坞队列 = 3 = 存档 starbase.shipyard_build_queue）、
  +0x2c Shift 追加、+0x2d 另一输入状态。校验 sub_b4e060 前几项（舰队状态、fleet+0x1278 位、队列不存在）不给原因——一开始传恒星基地 ID 就是无原因被拒。
  【已验证 dry-run】三支军事舰队在 Sol 都能升级。实投未测。管道 op `fleet_upgrade {fleet_id, starbase_id(=队列 ID), append, dry_run}`；
  MCP `list_fleet_upgrades {starbase_id}` / `upgrade_fleet {fleet_id, starbase_id}`（Python 把恒星基地换成船坞队列）。
- **登陆陆军 / 入侵（2026-11-30，静态分析）**：命令虚表 0x259aaf0（0x30）：+0x20 运兵舰队、**+0x24 目标殖民地 ID**（不是星球 ID：传地球星球 ID 3
  被当成另一国的殖民地 3，报 "We have to declare war…"）、+0x28 Shift 追加、+0x29 另一输入状态。校验 sub_b4dc90 带原因：
  【已验证 dry-run】Chiril 殖民地 → "Hostile Starbase in Chiril prevents planetary invasion."；地球殖民地 → 通过。
  管道 op `fleet_land {fleet_id, target_id(=殖民地), append, dry_run}`；MCP `land_armies {fleet_id, planet_id}`（Python 换成殖民地 ID，限运兵舰队）。
  界面"Deploy In Orbit"勾着时招的陆军直接进轨道成运兵舰队，所以上船命令（CMoveArmyToOrbitCommand 0x25ac438）暂时没做。
- **宣称星系（2026-11-30，静态分析）**：命令虚表 0x2571430（0x30）：+0x20 国家、+0x24 星系 ID、+0x28 1、+0x2c 玩家管理器 +0xc0；校验槽 0x40 = sub_794410(&cmd,1,原因)
  带原因（"Cannot claim systems we haven't visited or don't have intel on." / "Can only claim systems inside the borders of known empires." /
  "Cannot claim your own systems."）。【已验证 dry-run】Chiril 母星系可宣称。实投未测；花费没读出。管道 op `claim`、`build_dry_batch kind=claim`；
  MCP `list_claim_targets {max_jumps}` / `claim_system`。
- `list_colony_targets {species: id|all}`：按物种逐个 dry-run（我方有人口的物种从 pop_groups 取）。2248 年两种物种都 0 个目标（游戏全拒：不宜居 / 不在领土内）。
- 海军容量 143 → 107：经济政策两个选项只改岗位的消费品 / 合金产出（00_policies.txt），不碰海军容量；economic_policy_military 旗标只被银河议会决议引用。真正原因未查。
- **宣战（2026-11-30，静态分析控制台 declare_war = sub_fe0690）**：action_declare_war（0x2d7e，通用工厂）+ 战争目标：0x20 字节战争目标对象
  `sub_90e0d0(&临时, 类型)` 造、`sub_90e140(行动+0x50, &临时)` 拷入（纯数据）；类型库 0x333e160（90 种，wg_conquest 等）。
  **双方要照控制台直接写 +0x20 攻方 / +0x24 目标**——通用 setter vtbl[0xa8]/[0xb0] 的方向对宣战是反的（实测报"对联合国没有宣称理由"）。
  **公平**：控制台在没有宣战理由时调 sub_76c740 白送一个，工具不做。【已验证 dry-run】对 Qwe'Pulci 用 wg_conquest 通过（我方宣称了它的星系）；
  Chiril / Zithorian 报停战期到 2255.02.29 / 2254.05.01；缺理由时报游戏原话。实投未测。管道 op `declare_war {target_country, war_goal, dry_run}`；
  MCP `list_war_options {country_id}` / `declare_war` / `list_truces`（存档 truce 段 + 10 年）。
- **防守方设战争目标（2026-12-01，静态 + dry-run；Commonwealth of Man 2285.02 对我方宣战）**：宣战对话框（外交窗口，不是 player_event）的
  "Set War Goal" = 命令虚表 0x25963f0（0x48）：+0x20 国家、+0x24 战争 ID、+0x28 战争目标对象（= `sub_90e0d0(cmd+0x28, 类型)` 就地构造）。
  校验 sub_af9e90 带原因。【已验证 dry-run，战争 50331650】可设 wg_humiliation（Humiliate）/ wg_proxy_war；wg_conquest 报"没有宣称理由"；
  不是战争 → "We are not at war. Only the main defender can set the War Goal."。实投未测。对话框"Ok"只是关窗（2285.07 用电脑操控点掉了），
  不影响之后用工具设目标。MCP `list_defender_war_goals {war_id}`（全部类型逐个 dry-run，0.7 秒）/ `set_war_goal {war_id, war_goal, dry_run}`。
- **局势换做法（2026-12-01，静态 + dry-run）**：命令虚表 0x2570e70（0x58）：+0x20 局势 ID、+0x28 做法名 PdxString；构造 sub_797e80，校验 sub_798000。
  存档 `situations.situations.<ID> = {country, type, progress, last_month_progress, approach, stage}`；做法定义在 common/situations 各局势里的 `approach = { name … }`。
  **【坑】校验不查归属**（对别国局势也说接受）——Python 只允许我方。资源亏空局势每月进度：收入 >= 0 时 −5，有库存但收入为负时只 −1（2288 晶体收入 −2.1 → 每月 −1）。
  【已验证 dry-run】晶体亏空 33554448：do_nothing / recycling / invest_in_crystal_producers 都可选。实投未测。MCP `list_situations` / `set_situation_approach`。
- **盯办清单 watchlist（2026-12-01，皇帝提议）**：`mcp_server/stellaris_mcp/watchlist.py`，存 `.claude/skills/stellaris-minister/watchlist.json`。
  条目 {id, note, check?, until?}；check 按 `check` 字段：runway / stockpile / fleet / pact（`pact` = relation 布尔字段名）/ situation / war（厌战度）/ queued
  （`build_kind`）；没 check = 每轮列出的纯提醒。只读存档快照（不导出），结果带快照日期。MCP `watchlist_add / watchlist_rm / watchlist_check`；
  CLI `tools/watchlist.py list|add|rm|check [--hook EVENT]`（hook 模式按快照 + 清单修改时间缓存：首次 ~2.9 秒、命中 0.3 秒；PostToolUse 只在命令含
  wait_month 时出声；清单空时不输出）。hook 配置样例 `tools/watchlist_hooks.example.json`；**2026-12-01 皇帝批准，已装进项目 `.claude/settings.json`**（UserPromptSubmit 每轮注入；PostToolUse 只在 Bash / PowerShell 命令含 wait_month 后注入）。本目录下所有会话都会收到。
  和谈接受度检查没做：offer_peace dry-run 不返回 AI 接受度数值。
- **写操作统一核对（2026-12-01，第 4 局复盘第 1 项）**：`action` 装饰器把说明里带"会改动游戏"的操作（41 个，生命周期操作除外）包一层：
  实投（非 dry_run / list）前后各 `snapshot(0)` 一次，对比 `_facts`（库存、建造队列、舰队指令 + 姿态、领袖岗位、法令、政策、传统 / 天赋、
  研究队列、谍报行动、局势做法、公民身份、协定、战争目标、宣称、巨构），返回 `changes` + `confirmed`；ok 但没变化 / 报失败但有变化时给 `warning`。
  【已验证】**游戏暂停时命令也会执行**（舰队姿态改了、日期没动）。每次写操作多约 3–4 秒（两次导出）。
  舰队事实含排队指令数（`fleet.order` 里 Shift 追加的单）和 `order_id`（每下一单 +1）——原来追加建站被误判 confirmed=false。
- **开局介绍窗口**（"<Origin> … BEGIN!"，interface/start_screen.gui 的 start_screen_window，BEGIN = shortCut "RETURN"）以前每局都没关。
  【已验证 2026-12-01】往游戏窗口 PostMessage 一次 RETURN（`keyboard.post_key`，不抢焦点）就关；`new_game` 最后一步自动做。
  通用"列出 / 关闭打开的界面窗口"没做：窗口在 GUI 树里，存档里没有，要另外逆向；盲按 RETURN 很危险（很多窗口 RETURN = 接受）。
- **拒绝原因不再截断**：planet_build / empire 的原因缓冲区 300/400 → 1500、消息 256/320/600 → 1600/2000；"资源不够"时也附游戏其余原因
  （如升级首府 "Lacking … Colonial Centralization" = 缺科技）。
- **盯办清单加 `peace` 检查**（求和 AI 接受度，走 diplo_propose dry-run）。**`growth_report`**（只读体检：各星球增长按原因拆、空区域槽 / 建筑空位、
  住房 / 宜居、平民；全国科研、囤积资源、法令数、传统树 vs 天赋）。
- **星球决议（2026-11-30，静态分析）**：命令虚表 0x256ff70（0x38）：+0x20 决议（库 0x333e440，127 项）、+0x28 u64 星球句柄（= 星球 ID，高位类型 0 = 星球；
  解析见 sub_de29c0）、+0x30 国家。校验 sub_77e8e0 带原因（"Lacking |1 375" = 缺资源，图标被剥成 |1；条件不符时多数无原因）。
  【已验证 dry-run】四颗星球都能 decision_discourage_growth，Concord / 天狼星能 decision_planet_luxuries_boost。实投未测。
  管道 op `decision {planet_id, decision}`、`build_dry_batch kind=decision`；MCP `list_decisions {planet_id?}`（全部星球 1.6 秒）/ `enact_decision`。
- **待答复提案表的真相（2026-11-30）**：表里对象就是外交行动本身（虚表 = 行动虚表）。行动虚表 → 名字（静态模拟工厂 sub_acb620 的比较树）：
  0x25920c0 互不侵犯、0x2591d70 商业协定、0x2592760 研究协议、0x2591a20 移民条约、0x25902d0 使馆、0x25946d8 求和。
  **key 低 32 位不是发起方**（我方真实发出的求和也是 0），原来的 from_country 字段名是错的，已改为 key_low，另读行动 +0x20 / +0x24 双方。
  大臣 2251 / 2253 看到的 5 份"我方发出"的条约提案不是大臣发的；已验证 dry-run 提案不会留下挂单。最可能是 Qwe'Pulci（使节在改善关系）发来的，未证实。
- **区域 / 专精（zone，2026-11-30 录制 + 静态）**：经大臣请求，用电脑操控在 Iflore II 城市区划槽 207 建了 Civilian Industry（zone_factory，1000 矿物，360 天）并录下。
  可建造项 0x20（虚表 0x2570878）：+8 区域类型（区域库 0x333e840）、+0x10 殖民地、+0x14 区划、+0x18 区域槽；队列 = 星球建造队列。
  存档：colony.districts → districts{type, level, zone_slots} → zone_slots{zone_slot 槽类型, zone} → zones{type, buildings}。
  **大臣两单工厂 / 铸造厂作废的根因**：下在发电区划 16777296（只有空的 slot_energy），游戏校验通过但区划里没有能放它们的区域。
  工具 `build kind=building` 现在拦"区划里没有任何区域"的单。MCP `list_zone_slots {planet_id}`（4.9 秒）/ `build_zone`；管道 op `build_zone`。
- **【重要修正】外交提案双方写反了（2026-11-30）**：行动 vtbl[0xa8] 写 +0x20（发起方）、vtbl[0xb0] 写 +0x24（接收方）。第一版 `propose_raw`
  照控制台 peace 写成 a8(对方)、b0(我方) = **以对方名义向我方提案**：大臣之前所有 propose_diplomacy（使馆、防御、研究…）都是"对方→我方"，
  挂在我方待答复表里（大臣看到的"神秘提案"就是这些）没人答复就过期了；互不侵犯报"需要使馆或改善关系的使节"是在查对方有没有使节在我国。已改正。
  宣战原先的"直接写 +0x20/+0x24"补丁随之删除。
- **对方 AI 接受度**：外交界面 tooltip 用 `sub_c98370(行动, 行动+0x4c, &原因)`（特征码 `kAiAcceptance`）→ 整数 + 各项构成原文。
  提案 dry-run 输出附 " | AI acceptance N: 构成"；Python `propose_diplomacy` / `list_diplomatic_options` 拆成 `ai_acceptance {value, breakdown}`。
  【已验证】对 Qwe'Pulci：互不侵犯 +120（Base -50、Friendly +100、Opinion +33、Mutual Rivals +100…）、使馆 +264、防御 -7。
- **航线 / 关闭边境（2026-11-30）**：游戏移动校验不查路线；没路时命令被接下、寻路失败后悄悄取消（大臣 4 支舰队去 Iflore 全停在 Sol）。
  `find_route`：按 galactic_object.hyperlane BFS，禁行 = 对我方 closed_borders=yes（存档：对方国家 relation 里 country=我方 那条）且不在交战的国家的星系；
  星系主人 = 恒星基地 station 船所属舰队的国家。不算虫洞 / 星门。`move_fleet` 下令前先查，没路直接报失败（`force` 跳过）。
  【已验证】Sol → Iflore 被 Zithorian 关闭的边境挡死；Sol → Chiril 13 跳（交战国可通行）。
- **建筑升级 / 城市第 2 区域槽（2026-11-30 录制）**：slot_city_02 解锁 = has_upgraded_capital（首府 capital_tier ≥ 2，即 building_capital
  "Planetary Administration"；要 ≥1000 人口 + tech_planetary_government）。经大臣请求在界面把天狼星 colony shelter 升级（600 矿物，334 天）并录下：
  可建造项 0x20（虚表 0x25703a8）+8 新类型、+0x10 殖民地、+0x14 区划（-1 可）、+0x18 现有建筑 ID。MCP `list_building_upgrades` / `upgrade_building`。
  【发现】2 级建筑升级几乎都要战略资源（exotic_gases / rare_crystals / volatile_motes），本国库存全是 0。
- **区域替换**：`build_zone` 对已有区域的槽下另一种区域，游戏校验通过（1000 矿物）= 替换；同种报 "already exists"。工具要求 `replace=true`；
  原区域里的建筑会怎样未核实。界面上是区划详情里"专精"旁的橙色切换图标。
- **陆军上船（2026-11-30，静态）**：CMoveArmyToOrbitCommand 虚表 0x25ac438（0x40）：+0x20 游戏 CVector<u32>（虚表 0x24d32d0、+0x28 数据、+0x34 条数，
  用 sub_33bb90 追加），+0x38 u8 0；校验槽 0x40、克隆槽 0x60；栈上向量数据用 sub_21da1ac 释放。【已验证 dry-run】地球 11 支突击陆军通过，防御陆军被拒。
  MCP `embark_armies {planet_id, count?}`。招兵走殖民地自己的 army_build_queue（不和建筑抢队列），但同一队列一次只造一个。
- **解散舰队 / 拆船（2026-11-30，静态）**：虚表 0x255fe70 / 0x259a810，0x40：+0x20 CVector<u32>（舰队 ID / 船 ID）、+0x38 国家；校验槽 0x40 带原因
  （"We can only disband fleets that we own."）。MCP `disband_fleet {fleet_ids}` / `disband_ship {ship_ids}`（不可逆；不解散恒星基地 / 平台）。dry-run 通过，实投未测。
- **【更正】建筑命令要区域 ID，不是区划 ID（2026-11-30）**：表 0x33410c0 是区域（zone）表。存档 districts / zones 两套编号各自从小数开始，数字会撞
  （地球区划 171 = city，区域 171 = 政府区 zone_default）。`list_build_options` 之前按区划 ID 遍历、当区域 ID 传 → 建筑列在错的"区划"下，
  甚至落到别的星球的区域（地球的"174"是别处的 zone_default）。第一局 Iflore II 两单作废多半也是这个原因。现在按本星球槽里真实的区域遍历，
  `build kind=building` 参数改为 `zone_id`，并只接受本星球的区域。
- **舰队姿态（2026-11-30）**：命令 0x259a0c0：+0x20 舰队、+0x24 姿态（0 passive / 1 aggressive / 2 evasive；当前值在舰队 +0x460）。
  存档 fleet_stance 只写非默认值，缺省 = passive。游牧事件给的巡洋舰默认被动 → 在敌方星系停 8 个月不开打。MCP `set_fleet_stance {fleet_ids, stance}`。
- **入侵目标（2026-11-30）**：`list_invasion_targets {country_id?}`：交战国殖民地，只列我方已探索（galactic_object.discovery 含我方）或当前视野内
  （我方星系 +1 跳、我方舰队所在星系及相邻）的；守军只在视野内给；每个目标用我方一支运兵舰队对殖民地 dry-run 登陆，返回游戏原话（是否被恒星基地挡）。
  一个都没有时给出交战国可见边境星系（scout_these_enemy_systems，按离我方舰队的跳数）。存档里恒星基地"瘫痪"看不出来（船体会回满），以登陆校验为准。
- **【更正】关闭边境 / 交战判断（2026-11-30，第二局 2277 存档核对）**：对我方的宿敌关系也等于关闭边境——游戏原话 "Borders are always closed towards rivals."；
  对方 relation（country=我方）里 `is_rival=yes` 时存档**没有** closed_borders 字段（Union Snotalitvish 的 Istora 挡住舰队两次就是这样）。
  `hostile=yes` 不等于交战（停战期也是 yes），交战只认 relation 的 `wars`。`find_route` / `list_invasion_targets` 已改；终点本身在关闭边境内也算没路。
- **对方盟友（只读）**：relation 的 `defensive_pact=yes` / `alliance=yes` / `subject=yes`，国家的 `overlord` / `subjects` / `federation`
  （federation 段 `members` / `associates`）。`list_country_allies {country_id}`，并入 `list_war_options.likely_joiners`（含这些国家的附庸）。
  【已核对】第二局对 Endurga 宣战被 Alvothari（防御协定）+ Allied Nagyari（Alvothari 的附庸）拉进来，与工具列出的一致。实际参战规则未核对。
- **占领**：`list_wars.occupation`：星系控制方 = 星系第一个天体（恒星）的 `controller`。没有殖民地的星系，舰队把恒星基地打瘫即占领，之后基地不再开火、船体回满。
- **第三局**：2026-11-30 第二局 2277 年对 Endurga 战败后重开（同设置：UNE / ensign / 非铁人 / 中型 / victory_year 300）。

## 殖民地飞升（Colony Ascension，2026-12-01，静态分析；特征码 `kAscensionUi` / `kAscensionCap`，代码 `empire.cpp`）
- 命令虚表 0x256f8f8（0x28 字节）：+0x20 **殖民地 ID**（存档 planet.colony）。界面"飞升"按钮 `sub_134bc40` 栈上组装 → 克隆（槽 0x60）→ 确认框确认时投递。
  校验槽 0x40 = `sub_783190(&cmd, 原因)` → `sub_ef7ca0(殖民地, 原因)`：不控制星球 / 下一层超上限给原因；**付不起不写原因**。
  执行 `sub_782b70`：`sub_ef8550` 算花费 → `sub_8dc7f0` 扣 → `sub_ef79f0` 升层 → on_colony_ascension_tier_increased。
- 殖民地 +0x110 = 当前层数（存档 colony.ascension_tier）。`sub_ef8550(殖民地, &花费包, 0)` 返回层数 +1，把花费写进包（布局同传统花费包）——只读，工具用它报花费。
- **上限**：`sub_81df00(国家)` = 已解锁飞升天赋槽数（修正 0xd6，封顶 8）；上限 = max(槽数 - STARTING_POINT(3) + 1, MIN(0)) + (槽数 ≥ 8 ? 4 : 0)
  （defines 注释写"Unlocked Ascension Perks Slots - 2"）。**2 个天赋槽 → 上限 0，不能飞升**（大臣原以为上限 = 天赋数）。
  **花费** = 帝国规模 [国家+0x3400] × 10 × (1 + 全国已飞升层数之和 × 0.6) × (1 + planetary_ascension_cost_mult)，凝聚力。
- 【已验证 dry-run，2259.08 第五局】6 颗星球都报 "You must have 3 Ascension Perk(s) to unlock Ascension: Tier 1"；花费 2030 = 规模 203 × 10，库存 600。**实投未测**（条件不够）。
- 管道 op `ascension_info {colony_ids: "a,b"}`（只读：perk_slots / cap / defines / 每个殖民地 tier、next_tier、cost{资源:{cost,have}}、can、why）、
  `ascend_colony {colony_id, dry_run}`。MCP `run_action list_colony_ascension {planet_id?}` / `ascend_colony {planet_id, dry_run}`（会改动游戏；写后核对新增 `_facts.ascension`）。
- 【坑】`server.py` 热加载的 mtime 基准原来取在第一次调用时：进程启动后、第一次调用前改的模块不会重载（新操作报"没有"）。已改为导入时取基准（要重连才生效；临时办法：再 touch 一次文件）。

## 游戏生命周期：存档 / 读档 / 回主菜单 / 开新局（2026-11-30，静态 + 实测；皇帝："把开游戏这套也跑通"）
- **存档**：`sub_b7e410(存档任务管理器, PdxString* 名字, bool 云存档, bool 允许覆盖) → int`（界面存档按钮 sub_1303b80、自动存档 sub_a3d990 都调它）。
  管理器 = 游戏内 idler（全局 0x3341140，debug_dumpgamestate 也这样取）+0x1078。返回 0 = 已开始存，1 = 同名已存在且没允许覆盖。
  文件 = save games/<帝国文件夹>/<名字>.sav（游戏后台线程写，约 1 秒）。【已验证】run3_backup_2204 等。云存档永远传 false。
- **回主菜单**：退出确认框（standard_dialog_quit_to_menu，sub_14ca730）的确认槽 sub_14ca950 = `jmp sub_a3dd80(idler)`。直接调它，【已验证】立刻回到主菜单。
- **状态**：当前 idler 全局 0x3341138（游戏内 = 0x3341140 那个对象，虚表 0x2588648；主菜单 = 前端 idler，虚表 0x2582c88、0x3341140 为空）。
  前端判断：虚表里有一项指向前端每帧更新 sub_9cc410。管道 op `lifecycle_status` → `{state: in_game|front_end|unknown}`。健康检查 38 项。
- **读档**：启动参数 **`-quick=<存档目录下的相对路径>`**（命令行解析 sub_166920："quick=" → 待读存档全局 0x2a29bc0 + 标志 0x333708a），前端更新读到就直接读档。
  【已验证】约 40 秒进局，日期对得上，cheated_on_save=no。**`-continuelastsave` 不行**：它读 continue_game.json，而游戏每次 debug_dumpgamestate
  都把那个文件改成 dump_mcp.sav.txt；改写 continue_game.json 指向真存档后也没读（原因未查）。
- **开新局**：前端更新里 `[前端+0x218] != 0` → LaunchNewGame（sub_9ce740，"START_NEW_GAME"）。直接置位能开局，但**没有玩家帝国**（观察者局，实测）：
  玩家帝国是在选帝国界面点 Select 时写进游戏设置的（CSelectEmpireDesignView 的 "next" 按钮），这一步没逆向出来（TODO(RE)）。
  所以 `new_game` 用鼠标点三下（`mcp_server/stellaris_mcp/game_ui.py`：主菜单 New Game → Select → Play，客户区比例坐标，本机 3440x1440 量的），
  再用管道核对进局 + 有玩家国家 + 读出难度 / 铁人 / 胜利年份。难度等沿用游戏记住的上次设置。【已验证】两次都 6–8 秒进局，UNE、ensign、非铁人、victory_year 300。
  管道 op `launch_new_game`（置位，留作以后接上选帝国后用）。
- MCP：`list_saves`（只读）/ `save_game {name, overwrite}` / `exit_to_menu {confirm}` / `new_game` / `load_game {save, confirm}`（关游戏 → `-quick=` 重启）。
  公平：load_game 只用于崩溃 / 换局恢复，不用来悔棋。

## 星球自动化 / 自动研究 / 议会 / 区划上限（2026-12-02，大臣转达皇帝"游戏自带的自动化也要用上"；录制 + 静态分析）
- **星球自动化**（星球界面 Automation Settings 右上角按钮）：命令虚表 0x256fbd8（0x30）：+0x20 殖民地 ID、+0x24 国家、+0x28 范围
  （0 本殖民地 / 1 本星区 = Shift / 2 全国 = Ctrl）、+0x2c 新状态；当前状态 = 殖民地 +0x10a8。【已验证，实投】地球 开 → 读回 1 → 关 → 读回 0。
  管道 op `planet_automation {colony_id, on, scope, dry_run}`、`automation_state {colony_ids}`（顺带返回自动研究位）。
  MCP `list_planet_automation`（只读，实时）/ `set_planet_automation {planet_id | all:true | sector:true, on}`。
  每颗星球的勾选项（防赤字、按规划方向建造、升级建筑…）在存档 colony.automation.settings，改勾选项暂无工具。
- **自动研究**（研究界面每个领域的齿轮）：命令虚表 0x2572ea0（0x28）：+0x20 国家、+0x24 领域（0 物理 / 1 社会 / 2 工程）、+0x25 新状态；
  当前状态 = 国家 +0x1aa8 的 bit0/1/2（存档 tech_status.auto_researching_<领域>）。【已验证，实投】物理 开 → 位 1 → 关 → 位 0。
  管道 op `auto_research {area, on, dry_run}`；MCP `set_auto_research {area: physics|society|engineering|all, on}`。
- **议会（F2）**：席位 = 存档 government.council_positions → 顶层 council_positions.<ID> {type, leader?}；领袖 council_location =
  {type=council_position id=席位}（和 location 是两个字段）。元首 = country.ruler，不在席位表里。指派 = 领袖指派命令（0x25abb28）岗位
  {**9**, 10, 席位 ID}（录制界面"招募并指派"命令 0x2572808 得到；该命令 +0x28 带同一岗位结构）。【已验证 dry-run】指挥官 → 国防通过、
  指挥官 → 研究被拒、官员（地球总督）→ 国务通过（兼任是否有副作用未核实）。MCP `list_council` / `assign_council {leader_id, position}`。
  本局（第 5 局 2327.07）录制时经皇帝同意在界面招了科学家 Darya Petrenko（175 凝聚力）任 Head of Research。议程启动暂无工具。
- **区划总数上限**：校验原因 "This Colony can only support N Districts"（MAX_DISTRICTS_REACHED）——界面每行的 3/8 只是单行上限，
  殖民地另有总数上限（地球 16、Dis 12）。【坑】付得起时 district_raw 以前丢掉原因只报 "no free district slot"，现在透传 g_why；
  `_classify_build` 新状态 `district_cap`，"Uses district set habitat"（栖息地区划在地球上）归 not_allowed。
  原因里夹的科技名（High-Energy Capacitors 等）本国已有，不是缺科技。
- growth_report 建筑空位：区域文件没写 max_buildings 的用 defines DEFAULT_MAX_PLANET_BUILDINGS_PER_ZONE = 3（以前当 0）。
- **议会议程（2026-12-02，静态分析；`empire.cpp::agenda_raw`）**：选议程 = 命令 0x2571ef8（0x58：+0x20 议程键 PdxString、+0x50 国家），
  界面 sub_14bc540；启动 = 命令 0x2573010（0x28：+0x20 国家），界面 sub_14bfdf0。管道 op `council_agenda {agenda | launch:true, dry_run}`。
  **【坑】选议程的游戏校验只查存在 / 冷却，不查 potential / allow**（psionic、和平主义议程都说能选）——Python `_CountryTriggers`
  小求值器按存档算（理念、权力类型、公民性、起源、飞升天赋、传统、科技、旗标、修正、DLC），看不懂的标 uncertain。
  【已验证】过滤后 = 界面"可选议程"三项（Evolving Society / Give and Take / Open Arms）。MCP `list_agendas` / `set_agenda`（实投后读回 council_agenda）。
  **【坑】当前议程进度已满时界面点别的议程什么都不做**（录制时点了没命令就是这个）。2328.07 观察到满进度的 Infinite Opportunities
  自己进了"已启动"（我们的日志里没有启动命令），之后"No Agenda Set"。启动命令的校验 sub_788bd0 只查国家和政府 vtbl[0x38]，
  不清楚查不查提前启动花费（界面写 9700 凝聚力付不起）——**没开放启动工具**，免得绕过花费。
- **政府改革 / 公民性（2026-12-02，静态分析 + 读内存；`empire.cpp::reform_raw`）**：改革命令 0x2573180（0x48）：+0x20 国家、
  +0x28 权力类型对象、+0x30 公民性向量（= 改革后的**全部**公民性）。校验查花费（凝聚力，GOVERNMENT_CHANGE_CANNOT_AFFORD）和每个
  公民性的 possible；**不查 potential**——Python `_GovCond` 按存档算（理念 / 权力类型 / 公民性 / 起源），算不清的 add_civic 直接拒。
  过滤：`modification = no` 的 97 个开局后不能加 / 去；`playable` 里的 DLC / 物种包也算 DLC 门槛。过滤后 = 改革界面可选列表。
  管道 op `reform_civics {civics: "a,b,c", dry_run}`（不给 civics = 读当前）。MCP `list_civics` / `add_civic {civic, replace?}`。
  2329.07 改革界面：剩 1 个公民性名额，改革花 4760 凝聚力（库存 1549）。
  【已验证，dry-run 2331.01】读当前 = 两个公民性；+Efficient Bureaucracy 通过；+Fanatic Purifiers 被拒（原因 Has … Civic）；未知键被拒。
  **【坑】改革校验不查公民性点数**（一次加两个也通过）——`_civic_points` 按 README：2 + max(0, country_government_civic_points_add)
  （科技 tech_galactic_administration、少数公民性 / 起源、first contact 静态修正），add_civic 超点数就拒。本局 3 点 = 界面一致。实投未测。
- **【坑】热更换核心时游戏崩溃（2026-12-02 00:48）**：EXCEPTION_ACCESS_VIOLATION 调用地址 0，栈顶是旧核心 bridge_core.live*.dll。
  当时游戏没暂停（大臣在推进），连续热更换了 4 次（其中 2 次编译失败、重载的是旧 DLL）。疑似换核心瞬间钩子 / 回调还指着旧核心。
  以后热更换前先暂停游戏、别连着换；崩了用 launch_game.py 重开，由大臣读最新自动存档。TODO：查 reload 时钩子摘除顺序。
- **外交态势（2026-12-02，存档核对；大臣缺口 A）**：国家 X 的 `relations_manager.relation {owner=X, country=Y}` = X 对 Y：modifier 列表（看法修正）、
  trust、threat、各协定。`relation_current` 两个方向存的是同一个数，不是单方看法。宣战理由 = 国家 X 的
  `modules.standard_diplomacy_module.casus_belli = [{type, owner（省略 = 0）, country}]`，X 持有、对 country 的。
  【已核对 2331.01】两个堕落帝国对我方都没有 CB（Iribot Continuity 只有 opinion_refused_fallen_empire_request −23，2305 起衰减）；
  1 / 9 / 16777218 / 16777219 / 16777221 / 16777223 / 1174405132 对我方有 cb_subjugation。MCP `list_diplomatic_standing {country_id?}`（只看接触过的）。
- **巨构只读（2026-12-02，大臣缺口 B）**：`list_megastructures`：我方巨构 + 下一阶段（upgrade_from 反查，带花费 / 工期 / 缺的科技）、
  新建类型的前置科技。**DLC 门槛挂在前置科技的 potential 上**（tech_matter_decompressor → has_megacorp_dlc），不在巨构文件里；
  科技文件有的 tab 有的 4 空格缩进。本机基础游戏可建：戴森球、环世界、哨站阵列、科学枢纽（+ 星门，没列出）。
  第 5 局有 4 段 ring_world_ruined（Cemesta 星系 6）：修复 = 升级到 ring_world_restored，10000 合金、3600 天，要 tech_mega_engineering
  + 星系全部已勘测。升级 / 新建的下单命令没做（等有科技再录）。
- **【更正】防御平台 = 普通造船（2026-12-02，第 6 局 2204.07）**：原来走的 `sub_bd6140`（0x548 可建造项，虚表 0x251da58）是"按设计造恒星基地"：
  可建造项 vtbl[0x60]（sub_9d8780）按设计的舰船尺寸去恒星基地等级库找 +0x130 匹配的等级，再 sub_8b5870(恒星基地, 等级, 原因)；
  平台设计找不到等级 → 默认项 → 无原因失败。【已验证 dry-run】同一调用对 starbase_outpost / starbase_starport 设计通过（100 / 250 合金）。
  平台走 `build_ship`（恒星基地 + 平台设计）：Brooklyn-class（military_station_small）450 合金 "Lacking 177" = 界面完全一致
  （Defenses 页签 0/6、设计提示 Components 210 + Sections 240）。`build_defense_platform` 已改走 build_ship。实投未测（合金不够）。
  界面点付不起的平台设计不投递命令（录制器没收到）。
- **物种权利其余各项（2026-12-02，大臣缺口 D；`empire.cpp::rights_raw` 通用化）**：同一个命令（0x25712c0），按键前缀
  （citizenship_ / living_standard_ / military_service_ / slavery_ / purge_ / population_control_ / migration_control_ / colonization_control_）
  找权利设置里那一格；各类别类型库是相邻全局（【已验证，peek dbscan】0x333e728 purge … 0x333e750 citizenship … 0x333e760 living_standard），
  在公民身份库 ±8 个指针里按首项名字前缀认，不写死。【已验证 dry-run 2206】人类：生活标准 +0x18、兵役 +0x20、人口控制 +0x38、移民控制 +0x48。
  **游戏校验对所有类型都放行**（唯物主义才有的 academic_privilege 也接受）——Python `_SpeciesTriggers`（物种作用域 + from = 本国，
  复用 `_CountryTriggers`；收集 custom_tooltip 的 fail_text 当原因）。第 6 局人类：生活标准可选 utopian / good / normal，
  academic_privilege（empire_not_materialist）、人口控制（empire_xenophile, same_species_disallowed）被拦。
  管道 op 仍叫 `set_citizenship`（键可以是任意类别）。MCP `list_species_right_options {species_id?, category?}` / `set_species_right`。实投未测。
- **自动化全家（2026-12-02，皇帝："整个帝国都有自动化的工具 都可加以利用 但不要放松监管"；录制 + 静态）**：
  - 舰队自动化：勾选项（exe AUTOMATION_*）科学船 explore / survey / anomalies / special_projects / digsites（astral_rifts 要 Astral Planes）；
    建造船 mining_stations / research_stations / observation_posts（gravity_snares 要 Grand Archive）；convert_planets / arkships 要 FoW / 游牧。
    **【坑】游戏校验不按船种限制勾选项**（军舰勾采矿站也接受）——Python 按船种放行。管道 `automate_fleet` 加了 `dry_run`
    （dry 时游戏 new 的 0x78 设置对象不释放，泄漏可接受）。MCP `list_fleet_automation_options` / `automate_fleet {fleet_id, options}`。
  - 星球自动化勾选项：命令 0x256fb20（0x38）：+0x20 殖民地、+0x24 所有者、+0x28 类别对象（类别库 0x333e7b0，13 项 planet_automation_*；
    运行时在资源库 0x333e858 ±32 个指针里按首项名字认）、+0x30 新状态、+0x31 Shift 星区、+0x32 Ctrl 全国。界面不校验直接投。
    【已录制 2207.12】地球 Clear Blockers 关 / 开。MCP `set_planet_automation_setting {setting, on, planet_id | sector | all}`。
  - 自动化可用资源（**全国**）：允许 0x2645f40 / 禁止 0x2645dd0（0x30：+0x20 国家、+0x28 资源；资源 +0x280 != 0 才能勾，unity / influence 不能）。
    存档里没找到当前状态。MCP `set_automation_resource {resource, allow}`。
  - 【坑】录制器默认 max 64，会被每帧的 0x2588268 命令灌满——录制用 max=2000 并过滤这个虚表。
  - 未做（按价值）：每月市场单、星区自动扩张、舰队模板补员、谍报自动重开、领袖自动选特质。一览 `list_automation_switches`。
- **每月自动市场交易（2026-12-02，录制 + 静态；`empire.cpp::monthly_trade_raw`）**：新建 0x25fce80 / 修改 0x25fcd10 / 删除 0x25fcdc8，都是 0x50：
  +0x20 起 0x30 交易记录（虚表 0x250e5b8、资源引用虚表 0x250e5f0、资源、类型 0 买 / 1 卖、国家、每月数量、价格限制（0 = 不限）、编号（新建 -1））。
  【已录制 2207.12】界面加"卖食物 11 / 月"马上删掉，没留交易；存档 market.next_monthly_trade_item_id 因此是 1。
  **游戏校验只查数量**（0 → "Invalid Amount"、> 20000 → "Max amount of 20000 per trade exceeded."），不查资源能否交易、不查编号存在——
  Python 只放行市场界面的 5 种基础资源，战略资源先用市场 dry-run 问（内部市场要自己有产出才解锁），编号 >= next 的拒。
  【已核对 2208，大臣实投 4 条】存档 market.monthly_trades = [{trade_data: {trade_type: market_sell|market_buy, resource, country}, amount, price, id}]
  （全部国家一张表）。list_monthly_trades 扁平成 {id, side, resource, amount, price}；_facts 加了 monthly_trades（写操作核对）。MCP `list_monthly_trades` / `set_monthly_trade`。
- **前超光速文明（2026-12-02，大臣缺口 F 基础）**：观察站 = fleet_target_order build、目标 {0, 星球, -1}、**种类 9**（【已验证 dry-run】Jibru 母星
  Ijax II 919：9 接受；5 / 6 报"不能建在有人居住的星球上"）。MCP `list_primitives`（接触过的、母星、是否在我方边境、有无观察站——观察站检测按
  舰队 class 含 observation，未核对）/ `build_observation_post`。观察站任务（no / passive_observation / specimen_collection）设置命令待录（先要有一座站）。
  本局政策旗标 interference_not_allowed / enlightenment_not_allowed。
- **升级全部防御平台 / 谍报自动开始（2026-12-02，静态）**：命令 0x25ab0c0（0x28：+0x20 国家、+0x24 恒星基地 ID），校验带原因
  （【已验证 dry-run 2209】Sol："This Starbase has no Defense Platforms"）。MCP `upgrade_defense_platforms {starbase_id}`。
  谍报行动命令 +0x74（界面 autolaunch 勾）现在由 `start_operation {auto_start}` 传；第 6 局还没有间谍网，没测。
- **人口迁移（2026-12-02，静态；大臣缺口 K）**：命令 0x25aade0（0x30：+0x20 人口组 ID、+0x24 目标殖民地 ID、+0x28 国家），界面 sub_1430670；
  校验 sub_1ebf830 带原因（CANNOT_AFFORD、"Pop is invalid We can only move Pops belonging to our empire."）。【已验证 dry-run 2209】
  地球平民组 1（978）→ Thinis（殖民地 63）接受。一次迁多少由游戏定（local_pop_amount），实投未测。
  MCP `list_resettle_options`（各星球人口组 / 空住房 / 平民）/ `resettle_pops {pop_group_id, target_planet_id}`（要政策旗标 resettlement_allowed）。
  【已验证，实投（大臣，2210.4）】一次迁 100（地球组 1 978→878，Thinis 1→101），每次 65 能量 + 6.5 凝聚力，confirmed=true。
  `_facts` 加了 pops（我方各人口组规模），写操作核对能看到迁移。
- **growth_report 区域槽误报（2026-12-02，大臣报）**：资源区划的槽（slot_energy / minerals / food）要科技解锁（common/zone_slots 的 unlock：
  tech_power_hub_1 / tech_mineral_purification_1 / tech_food_processing_1），没科技时界面 can_build 为空。现在按 `_zone_slot_techs` 单列
  `zone_slots_locked_by_tech`，不算待办。大臣脚本（.claude/skills/stellaris-minister/scripts/*.py）开头加了 stdout UTF-8（cp1252 遇中文崩）。
- **舰队模板（2026-12-02，静态分析；大臣优先级第一）**：减船 0x264d898（0x568：+0x20 模板、+0x28 设计引用 0x538、+0x560 u8 1、+0x564 几艘；
  执行循环删，校验 "Cannot remove N ships from the fleet template"），加船 0x264d7e0（同布局，+0x560 国家、+0x564 u8 1、+0x568 几艘）。
  **【坑】第一版把"减"当成"加"**（dry-run 加 50 报"Cannot remove 50 ships"才发现）。**加船校验不查舰队容量**（加 50 也接受），Python 一次限 10。
  设计引用就地构造在命令 +0x28（同 ship_raw），克隆用槽 0x60，投完析构栈上那份。存档 fleet_template.<ID> = {fleet, home_base, fleet_template_design, all_queued, fleet_size}。
  MCP `list_fleet_templates` / `add_to_fleet_template {fleet_id | template_id, ship_size | design_id, count, remove?}`。实投未测（加了以后游戏是否自动在母港排补员待核对）。
- **影响力规划 / 修正来源查找（2026-12-02，大臣：影响力 +4.5/月，前哨 67）**：`find_modifier_sources {pattern, category?}` 扫 common/ 全部定义
  （顶层键 → 修正行，@变量不展开；政策选项是嵌套的，不在顶层索引里）。`influence_plan`：存档 country.budget.current_month.income/expenses
  的 influence 构成 + 能加影响力 / 降前哨花费的来源。**4.x 没有政客岗位**，影响力来自国家级修正：基础 3、实力投射（empire_base +2 ×
  (1 − 海军覆盖缺口)，缺口 = 1 − 海军规模 / 帝国规模）、元首 / 议员特质（trait_ruler_deep_connections 议员 +0.5～1）、理念（威权 / 蜂巢）、
  科技 tech_autonomous_agents +1；降前哨花费：tr_expansion_reach_for_the_stars −10%、ap_interstellar_dominion −20%、离首都近更便宜。
  第 6 局 2211：收入 = 基础 3 + 实力投射 1.46，已有 Reach for the Stars。`set_monthly_trade` update 只给 item_id + amount 时照抄现有资源 / 方向。
- **舰队补员（2026-12-02，录制 + 静态；大臣报：模板加船后游戏不会自己补）**：舰队管理器"Reinforce All"（sub_125dd00）对每个缺船的模板依次投
  0x2599b98（0x28：+0x20 国家、+0x24 模板 ID；校验查指挥上限等）和 0x2599c70（同布局）。【已录制 2211.06】1st Fleet 模板 7 / 实有 6 →
  Sol 队列出现 Beagle-class 护卫舰。【已验证 dry-run】排了补员之后再补 → "Fleet is already at full strength"。工具实投未测。
  管道 op `reinforce_template {template_id, dry_run}`；MCP `reinforce_fleets {fleet_id | template_id | 都不给 = 全部}`。`_facts` 加了 fleet_templates（设计x艘数）。
  【已验证，实投（大臣，2213.12）】模板 10 护卫舰时补员 ok、confirmed，Sol 队列出现 buildable_ship_reinforcement，扣 110 合金。模板 11 时被拒 "Cannot reinforce a template which is larger than the current Command Limit"。
- **指挥上限（估算）**：COMMAND_LIMIT_BASE 50 + 已有科技 / 传统 / 天赋 / 公民性 / 指挥官特质的 command_limit_add，×(1 + command_limit_mult)；模板规模 = Σ 艘数 × ship_sizes 的 size_multiplier（护卫舰 5、驱逐舰 10、巡洋舰 20、战列舰 40）。2214 核对：估 50、模板 10 护卫舰 = 50，与实测一致。`add_to_fleet_template` 加完超上限时拒（`force` 绕过）；MCP `fleet_command_limits`（只读）。银河设置的指挥上限倍率按 1 算。
- **观察站（2026-12-02，存档核对 2211）**：观察站 = 我方 fleet，`ship_class=shipclass_observation_station`，母星在 `movement_manager.orbit.orbitable.planet`，
  任务在 `mission.mission`（默认 passive_observation，预算 station_observer_missions 社会研究 +4）。【坑】list_primitives 原来按 fleets_of 的 `class` 认、
  又读不存在的 orbit_planet 字段 → 一直报"没有观察站"（Ijax II 已有 fleet 792）。已改为扫 owned_fleets。任务设置工具暂不做：
  specimen_collection 要政策 interference_active / aggressive（本局 interference_not_allowed），现在只有被动观察可选。
- **闲置巡检 `idle_report`（2026-12-02，只读，约 3 秒）**：没指令的民用船、没科学家的科学船、某领域没研究也没开自动、付维护费却闲着的领袖、闲置使节、
  空议会席位、建造队列空的殖民地（construction.item_mgr.items[*].queue 对星球 build_queue）、能采的传统 / 能选的天赋、待处理弹窗。
  2212.05 首跑：建造船 UNS Jordan 闲着、两个使节闲着。
  另报 automation_stalled：自动化开着、sub_order 空、movement state = move_idle、上次到达（movement_manager.path.date）≥ 6 个月前的民用船（大臣 2218 报：建造船 Ganges 2215.03 开采矿 / 研究站自动化后 3 年半没修一个站，25 个站点空着；推测自动化嫌资源不够就不修）。
- **胜利分 `victory_status`（2026-12-02，存档 + defines 核对）**：国家 `victory_score` / `victory_rank` 存档里有；分数 = 经济实力 ×1 + 科技实力 ×0.25
  + 人口（num_sapient_pops）×0.02 + 殖民地（owned_planets 个数）×50 + 星系 ×10（defines SCORE_*，军力 0；附庸 0.5、联邦 0.1、危机击杀 10 没算）。
  【已验证 2212】12 个普通帝国自算与存档差 < 0.2。原始文明 / 海盗 / 太空生物等 rank = 50 占位、分数 5000 起（SCORE_NO_ECONOMY），不参与排名。
  **两个堕落帝国排第 1、2（6 万多分）**，到期胜利算不算它们没核实；工具另给 rank_among_regular_empires（2212：第 4 / 12）。victory_year 300 → 2500 年。
  堕落帝国分数（2212 核对，同一公式）：科技实力 175787（×0.25 = 4.4 万）+ 经济实力 1.7–1.9 万 → 6.1–6.3 万。本地化 FE_VICTORY_TOOLTIP：
  到期时"分数最高的帝国获胜"，没有排除堕落帝国的说法 → **按分数赢要么分数超过它们，要么先把它们打掉**（未在结算画面实证）。
- **前哨追加（2026-12-02，大臣建议）**：`run_action outpost {…, append: true}` 走 fleet_target_order（目标 {3, -1, 星系}、种类 0x0a、+0x3d 追加），
  【已验证 dry-run】与 build_outpost 对同一目标的游戏原因逐字相同。【已验证，实投（大臣，2213.06）】Amazon 采矿站 → 追加研究站 → 追加前哨 Zimtauri：confirmed=true，排队数 1→2。【已核对 2214.06】下单时不扣影响力，轮到执行、前哨修成时才扣（180→142，扣掉月收入正好 −67）；轮到时影响力不够会怎样未测。
- idle_report：殖民中的星球（colony 带 `colonizing_species`，界面 "Planet is under colonization"）不算建造队列空。
- 法令速查：recycling_campaign = 人口消费品维护 −10%（planet_pops_consumer_goods_upkeep_mult），education_campaign = 领袖经验 +10%；
  两者都是 campaigns 类、@campaignDuration = -1（不限时）、15 能量 / 月 × edict_size_effect。
- **研究建议 `research_advice`（2026-12-02，只读 ~1.3 秒）**：2214 核对——三个领域自动研究全开，40 项科技里大量武器 / 装甲 / 护盾 / 舰队学说，
  tech_mining_1、tech_alloys_1、tech_basic_science_lab_2 等一级经济科技都还没抽到（tech_mineral_purification_1 要 tech_mining_1）。
  工具把三选一按"经济 / 军事 / 其他"排序（启发式：修正名 + 被 buildings / zones / districts / pop_jobs vs component_templates / ship_sizes / 恒星基地引用次数），
  列 leads_to_economy（它是哪些经济科技的前置），正在研究的是军事类而选项里有经济类时给 warning；`economy_techs_not_drawn_yet` = 前置已满足、
  potential 按 _CountryTriggers 不判 False、还没进三选一的一 / 二级经济科技（只能等重抽）。胜利分军力 0 分，和平期应偏经济。
- **中途换研究（2026-12-02，静态；大臣报 set_research 在领域忙时必拒）**：选研究命令的校验 = sub_8f9b10(国家+0x1aa0, 科技, 原因)，
  最后遍历该领域研究队列，有在研项目就 false——领域忙时选研究必被拒。界面"cancel_research"按钮投取消命令 0x2572de8（0x30：+0x20 国家、
  +0x28 科技对象；校验 sub_786be0 只查科技 / 国家有效；执行 sub_786a30 从该领域队列移除）。`research_switch {tech, cancel, dry_run}`：
  校验取消 → 投取消 → 投选研究（跳过预检，按投递顺序执行）。【已验证 dry-run 2215.08】工程 Carrier Operations → Artificial Workforce 通过；
  未知科技被拒。【已验证，实投（大臣，2215.08）】Carrier Operations（747.8）→ tech_robotic_workers：confirmed，读回在研 robotic_workers；原项目进度保留在 tech_status.stored_techpoints_for_tech {科技: 点数}，它仍在三选一里。get_research / research_advice 的选项带 stored_progress。MCP `switch_research {tech}`（自动找领域和当前项目，写后读回）。
- **岗位上限（2026-12-02，静态 + 读内存；大臣：暂时少开铸造厂岗位）**：命令 0x256f618（0x30：+0x20 国家、+0x24 岗位 ID = 存档 pop_jobs 键、
  +0x28 int64 上限 = 存档单位 ×100000，100 = 1 个岗位）。校验 sub_7822b0：我方殖民地、夹到 [0, max] 后要和当前不同；执行写岗位 +0x110。
  【已验证，读内存】岗位 +0x100 = max_workforce ×100000、+0x110 = workforce_limit、+0x218 = 殖民地。【已验证 dry-run 2216.01】Thinis 铸造厂 5→4 / 0 通过，
  不变（5）被拒，不存在的岗位被拒。【已验证，实投（大臣，2216.01）】Thinis 铸造厂 5→3：confirmed，job_limits 1662 500→300，当场拆出 200 人；两个月后铸造厂 3/3，但让出来的人先填了殖民者（0.25→2.0），采矿只 0.02→0.29——岗位按阶层内优先级填，所以另做了收藏岗位。管道 op `job_limit {job_id, limit(存档单位), dry_run}`；MCP `list_job_limits {planet_id}` / `set_job_limit {planet_id, job, jobs}`；
  `_facts.job_limits` 记我方各岗位 "上限/总数"。
- **收藏岗位（2026-12-02，静态）**：命令 0x256f9b0（0x30：+0x20 国家、+0x24 殖民地、+0x28 岗位类型对象 = 岗位 +0x18），执行 sub_eeabe0 = **切换**：
  殖民地 +0x1060 哈希表按岗位类型 +0xb80（阶层键）存该阶层的收藏，同一岗位再投 = 取消，别的岗位 = 替换。FAVORITE_JOB_WEIGHT_MULT = 10。
  岗位表全局 0x3340fd0（同 kFavoriteJob 特征码里取）。【已验证 dry-run 2216.09】Thinis miner / colonist / foundry 通过；岗位不在该殖民地、不存在被拒。
  【已验证，实投（大臣，2216.09）】Thinis 收藏 miner：存档 colony.favorite_jobs = {worker: "miner"}（下一次导出才出现，立刻导出读到 null）。`set_favorite_job {planet_id, job, on}` 先按它判断当前状态再切换，读回最多重试 3 次。
- **经济实力公式（2026-12-02，静态 + 读内存核对）**：存档写出处 sub_7ada50 显示 economy_power = 国家 +0x33d8（1/32768 定点），由 sub_80ba90 调 sub_7f62e0 算：
  Σ 资源 国家+0x2750[资源索引] × market_price / market_amount（下限 1），资源经 sub_9b26f0 过滤。【已验证 2217.03 读内存】能量 176.08 + 矿物 123.12
  + 食物 121.35 + 消费品 78.99×2 + 合金 41.25×4 = 743.51 = +0x33d8；科研 / 凝聚力 / 影响力 / 贸易值不算（过滤掉）。+0x2750 = 月**毛**收入
  = 存档 budget.current_month.income 各项之和（贸易政策转成的能量算在内，市场每月单不在内）。战略资源权重 ×10 推测（market 10 / 100），未实测。
  含义：合金 1 = 4 分、消费品 1 = 2 分，消耗不扣——把矿物炼成合金是净加分，砍铸造厂会掉分（2216 铸造厂 5→3 后经济实力 776→738）。
  `victory_status.us.economy_breakdown` 按存档算（2217.09：自算 743.4 / 存档 743.5）。
- **人口增长（2026-12-02，存档拟合 + defines；没逆向代码）**：月增长 ≈ 0.0025 × P × (1 − P / K)，K = 殖民地 total_housing（defines LOGISTIC_POP_GROWTH_R
  = 0.0025、MIN_POPS 10、FLOOR 0.1）。2225.05 核对：地球 5900 / 7800 预测 3.59（实际 4）、Thinis 1112 / 3100 1.78（2）、~110 人的新殖民地 0.24–0.34（零头累积，隔几个月 +1）。
  殖民中每月固定 +3（COLONY_MONTHLY_GROWTH），到 100（COLONY_POPS_REQUIRED）殖民完成后掉到 ~0.3。修正：logistic_growth_mult（医疗岗每个 +5%、
  healthcare_campaign 法令 +10%）、bonus_pop_growth（每月固定加，多是 DLC / 克隆）。习性是否进公式没核实（Salaam 0.3、Spring 0.35）。
  `growth_levers`（只读）：各星预测 vs 实际、+500 住房的增益、"迁 100 人"各组合的全国增长变化、增长修正来源。
- **run_action 参数检查（2026-12-02）**：`action` 装饰器统一包一层 `_with_arg_check`：未知参数 / 缺必填参数 → ValueError（服务端原文透传）。
  之前 TypeError 被 mcp 藏成 "Error executing tool run_action"（大臣报 growth_levers {planet_id} 无原因失败）。138 个操作都没有 **kwargs。
  growth_levers 加了 planet_id 过滤；住房过半的星用城市区划 dry-run 探区划上限（原因 "This Colony can only support N Districts"），满了给 housing_hint
  （换建 building_luxury_residence：住房 + 宜居、无岗位——大臣 2225 地球 19 区划满后采用）。
- **民用船寻路避开敌对舰队（2026-12-02，大臣 2226.12 报）**：建造船 Amazon 在 Ampal Dir（511，唯一航道连 Ijax 34），对 4 个前哨目标都报
  "There is no route for the selected fleet to reach this system."；Ijax 有事件陨石（observation.2 "Incoming Asteroid"，asteroid_faction，fleet 1536，
  2226.04 生成、在星系内慢慢飞向前 FTL 母星 Ijax II，预计 2228.05.03 撞上后自毁），对 Ijax 下前哨报 "Hostile fleets are present in the system."。
  移动命令 dry-run 不查路线、find_route 只看边境，所以都说能走。2224.12 追加的前哨单"悄悄消失"多半同因。`find_route` 现在列 hostile_fleets_on_path
  （路上非帝国国家的军用舰队，含预计离开日期）并给 warning。
- **地形改造（2026-12-02，只读部分）**：common/terraform 的 terraform_link（259 条，103 条特殊：星球旗标 / 天赋 / 起源 / 荒野 / 核爆等，工具排除）。
  tech_terrestrial_sculpting 只在可居住类型之间改：同气候 2000 能量 / 1800 天，跨气候 5000 / 3600 天（01_advanced）；荒芜（pc_barren / barren_cold）
  要星球带 terraforming_candidate 修正 + tech_climate_restoration（社会 4 级，8000 研究点）：→ 沙漠 / 干旱等 5000 / 3600 天，→ 大陆 10000 / 5400 天。
  2230.02 我方星系里的候选：wenkwort 2（24）、Trappist VI（18）、Trappist IV（14）、Mars（13）——都要 climate_restoration（没有，前置齐了，还没抽到）。
  `list_terraform_targets`（只读）。下令命令没逆向：建造 / 勘测命令的种类 0..23 dry-run 都不是改造（只有 5 采矿站 / 6 研究站 / 9 观察站有原因）；
  取消改造命令 0x251ddd0（TERRAFORM_CANNOT_BE_CANCELLED）。待录制一次界面"Terraform"。
  【2230.07 录制未成】大臣同意改 Port Karakosov → 大陆，界面 Terraform 按钮灰着："We need Ecological Adaptation to terraform inhabited planets."——有人住的星球另要 tech_ecological_adaptation（社会 3 级，前置 terrestrial_sculpting，feature_flags terraform_inhabited），没投任何命令。工具已把它加进殖民地选项的科技要求。现在我方没有任何能改的星球（殖民地缺这项、荒芜候选缺 climate_restoration）。
- **舰队模板减船选错设计（大臣 2245.07 报）**：add_to_fleet_template 按 ship_size 取"本国最新设计"，而模板里是自动升级后的另一个设计 ID——
  减的是不在模板里的那个设计，补员照旧按原数造，海军容量超到 140 / 120（靠 disband_ship 解决）。现在按 ship_size 时先用模板里现有的同尺寸设计
  （`design_picked_from: template`），模板里没有该尺寸时减船直接报错；加船时按 empire_stats（存档已用 + 游戏实时上限）算补员后海军容量，超了给 warning。
  `_facts.fleet_templates` 带 upgrade（设计>升级 ID x 艘数）。
- **外交行动虚表补全（2026-12-02，大臣 2253.01 报 Quvarian 发来未知提案 vtbl 0x25a7260）**：每个行动类虚表槽 0x70 是"lea rax, ACTION_XXX; ret"的名字函数——
  扫 .rdata 里指向这些函数的指针（虚表 = 指针地址 − 0x70）得到全 exe 68 个行动虚表。原表（工厂 sub_acb620 扫出）57 个全部一致，
  新增 11 个附庸 / 宗主类（当时记为"工厂里没有"；2026-12-30 更正：工厂 0xad1a40 支持附庸协议类，见文末），其中 0x25a7260 = action_demand_subjugation（构造 sub_c23a40，编号 0x2eb1（2026-12-30 查附庸协议提案类时读到的编号是 0x2eb2，见文末）= 注册表
  "action_demand_subjugation"）：对方要求我方臣服。
- **地形改造命令（2026-12-02，录制 + 静态）**：命令 0x256fa68（0x30：+0x20 星球 ID、+0x24 改造链接 ID、+0x28 国家），界面 sub_134b1b0；校验槽 0x40
  sub_780e30(cmd, 原因)；执行 sub_780c80。链接 ID = common/terraform 全部 terraform_link 按文件名顺序的序号（`_terraform_links()` 的下标）。
  【已录制 2282.09，大臣同意】Salaam（5179）高山 → 大陆：+0x24 = 68 = 第 68 条（01_advanced pc_alpine → pc_continental），5000 能量 / 3600 天。
  【已验证 dry-run】Spring → 大陆（链接 38）、Port Karakosov → 大陆（4）、地球 → 热带（0）通过；Salaam 再下报 "This Planet is already being terraformed!"。
  生物质只有荒野帝国付（inline_scripts/terraform/triggered_costs）。MCP `terraform {planet_id, to}`（同 from/to 多条时逐条 dry-run 取第一条通过的）。
  【已验证，实投（大臣，2282.09）】录制那单扣能量 35000→30000；工具又下 4 单全 confirmed：Port Karakosov（2000）、Spring、Salaam-Tragula、La Isabela（各 5000）→ 大陆；核爆星球 New Jerusalem 被游戏拒（要 Climate Restoration）。
- **研究空转提醒（2026-12-02，读内存；大臣 2284 报：三个领域全空、自动研究全关，一年一 tick 可能空好几个月）**：科技状态 = 国家 +0x1aa0
  （"能否研究" sub_8f9b10 的第 1 参），领域 a 的在研队列在 +(a+3)*0x18：+8 数据、+0x14 条数，每项 0x28、+0x18 科技对象，科技 +0x20 = 键 std::string。
  【已验证，读内存 2284.05】a = 0 物理 / 1 社会 / 2 工程，与存档一致。管道 op `research_queues`（只读，~6 ms）→ {areas: {physics: {count, tech}…}, auto_research_bits}。
  `watch_events.py` 每轮读一次，某领域由忙变空且该领域没开自动研究时打 {"type":"research_idle","area","last_tech"}（第一轮只记录不报）。【已验证，实报（大臣，2285.01）】工程 tech_missiles_2 完成后报 research_idle engineering，当时确实没有在研项目。
- **外交行动名再补 2 个（2026-12-02，大臣 2285 报 vtbl 0x2594db0 未知）**：有的行动类名字函数是动态的（槽 0x70 不是 lea+ret），名字扫描漏掉。
  改按基类构造 sub_a48c70 前的 "mov edx, 行动编号" 反查注册表 sub_185940（10308 个名字）：145 处调用里 40 个能配对，与表一致，新增
  0x2594db0 = action_invite_to_federation（构造 sub_ad1c20，编号 0x2ebd）、0x2593ce8 = action_offer_trade_deal。表共 70 个。
- **战时工具一批（2026-12-02，大臣 2410–2411 对 SHS 战争报的 7 项缺口）**：
  1. `war_watch.py` / `war_loop.py` / `wait_month.py "Nd"`（大臣写的第一版，现由工具方维护）：war_watch 名字用 render（原来印 %ADJ% / NAME_Deneb）；
     **不再印敌舰去向**（界面看不到，原来读 movement_manager.target）；"距我方最强舰队 15% 以内"只在跨过阈值时报；新增"敌舰进入 / 来到我方舰队所在或相邻星系"报警；
     标出交战中的舰队。war_loop 每步先调 enforce_pursuit_leashes，ALERT 全部停（不再过滤 15%）。视野仍是近似（我方 / 占领星系 + 相邻）。
  2. 追击拴绳：`set_pursuit_leash {fleet_id, system_id?, remove?}`（本地文件 .claude/skills/stellaris-minister/leashes.json）+
     `enforce_pursuit_leashes`（拴住的舰队往外走或已离开 → move_fleet 回去，替换跟随攻击）。
  3. `fleet_positions {system_id?}`（只读，近似视野）：星系内坐标、战力、交战、同星系我方 ↔ 他方距离 + 粗估到达天数（距离 / 最慢船 ships.speed，单位未实测）、
     每条航道的跳点（从各舰队航线节点推出：节点 i 在 A、i+1 在 B → A 里通往 B 的跳点）或银河方位角、是否交战国星系。
  4. `park_fleet {fleet_id, planet_id}`（移到星球轨道 + 被动姿态）；`move_fleet` 对运兵舰警告：路线经过交战国星系 / 有敌对舰队、目的地不是我方星系且没有我方军舰。
  5. **交战状态**：存档 fleet.combat.in_combat_with = [{fleet}] 只在正在交战时存在（combat.start_date 是上次交战，不能用）。fleets_of / list_fleets 带 in_combat_with；
     move_fleet 对交战中的舰队警告"打完才执行"。
  6. **load_game 后游戏 1–2 分钟消失（根因）**：mcp Python SDK（mcp/os/win32/utilities.py）把 stdio 服务器放进 KILL_ON_JOB_CLOSE、不许脱离的作业对象，
     服务器 Popen 的游戏也在里面；大臣用 mcpcall.py 每次起一个服务器，调用结束 → 作业关闭 → 游戏被 TerminateProcess（桥接日志没有 detached、没有崩溃转储，
     两次都在 load_game 返回后）。CREATE_BREAKAWAY_FROM_JOB 在嵌套作业里"成功"但孙进程照样被杀（实测）；现在写 .bat 交给 explorer.exe 启动（实测作业关闭后存活）。
  7. exec_console 文档写明参数是 {"lines": [...]}（server.py，要重连 MCP 才显示）。
- **war_loop.py 改成不停顿（2026-12-02，皇帝嫌每步有 30–40 秒"死区"）**：原来每步 wait_month → 暂停 → 每个检查各起一个 mcpcall.py（每次一个 MCP 服务器）+ 两次导出。
  现在一个常驻进程、进程内直接用库（server._ActionCtx + actions_registry，走管道），开局取消暂停后一直跑：每步只导出一次（游戏运行中导），拴绳 / war_watch.report() /
  弹窗 / 战斗都复用这份快照；只有停下（决策弹窗、新战斗、ALERT、日期冻结 20 秒无弹窗、跑完）才暂停。通知类弹窗自动答、被弹窗暂停时自动恢复。
  实测（暂停状态下跑组件）：导出 + 解析 1.5 秒，其余检查 4.6 秒、无额外导出。war_watch.py 拆出 report(snapshot) 供复用。
- **舰队实时读取（2026-12-02，皇帝："查几个数应该是毫秒级"）**：舰队对象偏移【读内存核对，2412.05】：+0x308 军力 int64（1/32768 定点）、+0x320 舰船 ID 数组 / +0x32c 艘数、
  +0x590 / +0x598 星系内 x / y（int64 ×100000）、+0x5a8 所在星系（4294967295 = 在航道上）、+0x8e0 交战对手 ID 数组 / +0x8ec 条数（与存档 in_combat_with 8 支逐一相同）。
  管道 op `fleets_live {systems:"a,b"}`（只读，~5 ms）→ 这些星系的全部舰队 + 我方全部舰队。Python `fleets_live(ctx, base)`：按近似视野过滤（我方星系 +1 跳、
  我方舰队现在所在及相邻），类别 / 名字取自上一份快照，视野按快照缓存（首次 2.3 秒，之后每次 ~15 ms）。2412.02 全部舰队与存档对比 0 处不一致。
  MCP `list_fleets_live`；`war_watch.report_live(ctx, base)`（同样的 ALERT 规则）；war_loop 每 2 个游戏日实时查一次（不导出），每步末才导出一次（战斗、拴绳、刷新视野）。
  战争厌战度 / 战斗列表仍来自导出（没做实时读）。
- **war_loop 战斗过滤（2026-12-02，大臣首跑反馈：围攻时每次 0/0、0/1 的小冲突都停）**：存档 war.battles 每条有 attackers / defenders（国家）、
  attacker_losses / defender_losses、attacker_war_exhaustion / defender_war_exhaustion（本战增加的厌战度）、attacker_victory、type（ships / armies）、system / colony。
  现在只在：我方有损失、我方输了、我方厌战度 +0.5% 以上、或实时读到该星系有敌方军舰（不只是恒星基地 / 前哨）时停；其余打一行"minor, continuing"继续跑。
  大臣首跑（2412.05）：一个进程、游戏一直跑、STOP 时已暂停、无报错。
- **战争实时读取 + 拴绳实时执行（2026-12-02）**：战争表全局 0x3341018（特征码 kWarTable，sub_7d1ce6 一带：国家 +0x3030 战争 ID 数组 / +0x303c 条数 → 表查找，
  战争 +0x20 = ID）；战争对象（存档写出 sub_9e1430）+0x118 / +0x120 攻 / 守方厌战度（int64 ×100000）、+0xb8 战斗数组 / +0xc4 战斗数。
  【已验证，读内存】2412.02 与 2410.01 两份存档：厌战度、战斗数逐一相同；存档 war 段键 = 完整 ID。管道 op `wars_live`（只读，~1.5 ms）。
  war_loop 每 2 个游戏日：wars_live 战斗数变多 → 立刻导出一次分类这场战斗（只有打了仗才导出）；我方厌战度两次之间 +2% → 停；
  拴绳用实时位置执行（`enforce_leashes_live`：拴住的舰队不在拴绳星系、含在航道上 → 直接走管道下令回去，不导出）。
- **热更换崩溃防护（2026-12-02）**：每次启动游戏会先后子类化两个 SDL_app 窗口（日志两行 "subclassed"，如 0x8308F0 → 0x7805E4，前一个随后销毁），
  原来 mainthread 只记最后一个，卸载时只还原它。若前一个窗口还活着（或别人在我们之上再子类化），旧核心卸载后它的消息会调进已释放的代码——
  00:48 运行中热更换崩溃（调用地址 0、栈顶旧核心）的一个**可能**原因（未实证；这次核对时前一个窗口已销毁）。现在记下全部子类化过的窗口和各自原窗口过程，
  subclass_proc 按窗口转发；卸载时逐个还原，任一活窗口的过程不再是我们的 → 报"不安全"，加载器保留旧核心（泄漏一份 DLL，不崩）。
  【已验证】暂停状态连续两次热更换：都 "unsubclassed … safe to unload"，健康检查 38/38。
- **load_game 读错存档（根因，2026-12-02，大臣 2412 报：不管 -quick 给哪个存档，进局都是 2412.02.24）**：前端每帧更新 sub_9cc410 在 0x9cccf8：
  全局开关 0x2a296d8 为真 → sub_a7f700 读 continue_game.json（解析出 title / desc / date 就置"有继续"）→ 0x9cce74 **用 title 覆盖 -quick 的待读存档路径**（0x2a29bc0）。
  我们每次 debug_dumpgamestate 游戏都把 continue_game.json 改成 save games/dump_mcp.sav.txt，所以 -quick 实际读的是最近一次导出（当时是 2412.02.24）。
  早先"-quick 读档成功"多半是导出恰好和目标同一日期（11-30 那次的核对也可能是巧合）。开关 0x2a296d8 运行中是 1，游戏命令行里没有 -continuelastsave，含义未查清
  （注册处旁边的字符串是 "Threading.EnableTaskThreads"，不确定是不是它）。修法：load_game 启动前把 continue_game.json 指向目标存档，两条路都读它。**【更正，2026-12-02 大臣查实】上面的根因不对或不完整：游戏读的是帝国存档文件夹里修改时间最新的 .sav**，不管 -quick / continue_game.json（keep_2412 最新 → 2412.02.24；自动存档 2411.01 最新 → 2411.01.01，continue_game.json 设只读指向 war2410 也一样；touch war2410.sav 之后 → 2410.01.01）。23:22 那次"成功"是大臣先 touch 过目标存档，我误记成 continue_game.json 修复生效。load_game 现在启动前把目标存档 mtime 设为现在（内容不动），仍写 continue_game.json、读完核对日期。touch 版 load_game 实投待验证。
  另：explorer 启动用的 .bat 原来每行多一个 CR（文本模式写 \r\n），无害，已改 newline=''。
- **batch / escorts (2026-12-02, minister: 14 army recruit orders took ~3 min because every write dumps the save before and after)**:
  `run_action batch {calls: [{name, params}], verify=true, stop_on_error=false}` runs many actions with one before/after comparison
  (Action.raw = arg check only, no per-call confirmation); per-call ok / error; verify=false skips the dumps entirely. Test: 3 dry-run calls in 1.5 s.
  `set_escort {fleet_id, escort_fleet_id | remove}` (local file escorts.json) + `enforce_escorts_live` in war_loop's 2-day live check:
  a follower not in its escort's system (escort not in transit) is moved there and set passive; reads memory only. Real move path untested.
- **build_megastructure / support_candidate (2026-12-02)**: `build_megastructure {fleet_id, planet_id, type}` uses the same command as build_habitat,
  guarded by list_megastructures (missing tech / missing DLC -> refused by the tool; verified dry-run: dyson_sphere_0 missing tech, cosmogenesis_world_0 needs
  Machine Age). Non-habitat game path untested (no megastructure tech yet). Election support: command 0x2572528 (0x28: +0x20 country, +0x24 leader),
  UI sub_13cfe60, validation sub_78b010 (SELECT_LEADER / NOT_ENOUGH_UNITY / election_cost); pipe op `support_candidate`, MCP `support_candidate {leader_id}`.
  Built; not yet hot-reloaded / tested (minister's war_loop was running). Next election 2416.11.11.
- **merge then move (2026-12-02, minister 2410: merge 3+16779356 then move_fleet in the same pause -> merged fleet sat at Sirius 5 months)**:
  the merge executes on the next frame and wipes move orders given to those fleets before it lands. `merge_fleets {…, then_move_to_system | then_move_to_planet}`
  polls fleets_live (memory) every 0.25 s up to ~7 s until only one of the merged IDs is left, then issues move_fleet to that survivor (reports merged_into).
  Real merge path untested.
- **Ground combat + stance ordering (2026-12-02, minister 2410.06-11)**: save army.colony = where an army stands (army.ship when embarked), health / max_health.
  `ground_combat` (read-only) / `ground_combat_status(s)`: our armies on a colony we do not own = invasion in progress, both sides' army count and total hp.
  war_loop: a transport fleet that vanished between live polls (armies landed) -> one dump -> stop when ground combat starts; every later step prints both
  sides' hp and stops if ours < 60% of theirs (minister: the Theia invasion ran unnoticed until 5 armies were lost). Not yet seen in a real invasion.
  Minister also saw a move order cancelled by a stance change issued after it in the same pause: park_fleet / escorts now set stance first, then move;
  set_fleet_stance description warns about it.
- **Fleet "never moves" = stale pursuit leash (2026-12-02, minister 2411.03)**: leashes.json had fleet 3 -> Sirius, so war_loop's live leash enforcement
  ordered it back within 2 game days after every move_fleet. Now an explicit move_fleet to another system removes that fleet's leash (with a warning),
  and load_game clears leashes.json / escorts.json (they refer to fleets of the timeline being left).

## Static checks / CI (2026-12-02, user: "every pitfall we hit becomes a static check, not a memory note")
- Run before every commit: `.venv\Scripts\ruff check mcp_server tools tests .claude/skills/stellaris-minister/scripts` and
  `.venv\Scripts\python -m pytest -q tests/unit`. CI (`.github/workflows/ci.yml`) runs the same plus a native build (VS 2022 generator).
- `tests/unit/test_static_pitfalls.py` encodes the pitfalls hit so far (each test's docstring says which incident it comes from):
  duplicate top-level names in actions_registry.py, pipe ops called from Python but missing in ipc.cpp, signatures outside `bridge::sig` or duplicated,
  `_RELOAD_ORDER` missing a package module, minister scripts without UTF-8 stdout, `fog=False` outside the whitelisted files,
  action params vs function signature, write actions not marked "会改动游戏", recursion (Python and C++), game-memory reads without SEH,
  uninitialized raw pointers, `delete` / `free` of game objects.
- **Banned anti-patterns**: recursion (use an explicit stack; game data nesting is unbounded), uninitialized pointers (always `= nullptr`),
  dereferencing game memory outside `__try` (use `safe_read_ptr` / `safe_read_u32` / `safe_copy`), freeing objects the game owns.
  An exception goes into the test's explicit whitelist with a reason, never silently.
- New bug class found -> add a check here first, then fix. Code comments / docstrings in English (chat stays Chinese).

## actions_registry split (2026-12-02, user: readability + encapsulation)
- `actions_registry.py` (was 7600 lines) is now a facade; actions live in `actions_core.py` (Action / REGISTRY / @action, arg check,
  `_facts` before/after comparison, a dozen shared helpers) and `actions_<domain>.py`: general, events, government, planets, market,
  expansion, fleets, leaders, diplomacy, war, lifecycle, species, reports, automation.
- A domain module uses another domain's helper as `actions_<other>.<name>` (module imported whole, so import cycles are harmless);
  only names from actions_core are imported directly. The facade imports / reloads all parts in `PARTS` order and re-exports every
  name, so `actions_registry.<name>` keeps working for server.py, watchlist.py, war_loop / war_watch, tests.
- Hot reload: server.py watches `actions_*.py` mtimes; any change reloads the facade, which reloads core first (REGISTRY rebuilt),
  then every domain. MCP server processes started before this change only watch actions_registry.py: reconnect once.
  Workaround without reconnecting: after editing a domain module, `touch actions_registry.py` - old servers see its mtime change
  and the facade reloads every part ([verified 2026-12-02] the minister's long-running server got wars_live / enforce_merge_moves this way).
- Split was generated mechanically (AST, cross-domain names rewritten); verified: 151 registrations identical (name / description /
  params), every old top-level name still exported, ruff clean (no undefined names), live read-only smoke test 73 OK / 0 failed.
- New action: put it in the matching domain module; `tests/unit` checks duplicate names across all parts, duplicate action names,
  and that every part is listed in `PARTS`.

- **merge then move while paused (2026-12-02, minister)**: the merge only landed after unpausing (likely the command marks the fleets and the
  merge happens on the next game day - inferred), so the 7 s poll saw nothing and no move was issued; `batch` also dropped every result key
  except `output`, hiding the warning. Now the move is registered in merge_moves.json and issued by `enforce_merge_moves_live` (war_loop's
  2-day live check, or `run_action enforce_merge_moves`) once only one of the fleets is left; batch rows keep all keys the action returned.
- **Battle sides (2026-12-02, minister)**: war.battles stats (attacker_/defender_ losses, war exhaustion, attacker_victory) follow the
  WAR's sides; the battle's own attackers / defenders lists only name who initiated. Verified by ship count (31 -> 31, 3rd Fleet 7 -> 6)
  for 2410.03.14 at system 199, which war_loop had reported as "our losses 21, LOST". `actions_war.battle_from_our_side`; list_wars
  last_battles now reads our_losses / their_losses / we_won.
- **Smoke test leashed fleet 3 (2026-12-02, my bug)**: set_pursuit_leash only writes leashes.json, had no write marker, so
  tests/smoke_readonly_actions.py called it with the sample fleet 3 -> leash to its current system Sol; war_loop then kept ordering
  fleet 3 home. Local-state writers now carry "只记在本地文件"; the smoke test skips them; a static check requires the marker.
- **Alert bar (2026-12-02, emperor: "这些都得有提醒")**: `common/alerts.txt` only lists 75 keys / icons; conditions are engine code.
  Alert window ctor sub_aab5a0 ("alerticon_window") registers key -> id via sub_aad500(this, id, name); vtable 0x258d620 slot 4
  sub_aad890 (~16 KB) presumably evaluates them. TODO(RE): read the active list from that window. Until then `game_alerts`
  (actions_alerts.py) re-derives them; war_loop prints new ones each step and stops on important ones (alerts_seen.json).
  Dead leaders are removed from the save and death messages expire -> leader_roster.json diff; the 2410.01.08 death was the
  ruler Fran Harrington (official 5, trait_ruler_deep_connections). Hostile fleets: at war, or country type with
  faction.hostile = yes (placid Tiyanki are not). idle_report: a council seat counts as a job.
- **Combat assessment (2026-12-02, emperor: no hard rules, look at weapons / armor / counters / fortifications)**: 4.x weapon numbers
  are in common/component_templates/weapon_components.csv (not the .txt templates): damage range, hull / shield / armor
  multipliers, shield / armor penetration, windup, cooldown (combat ticks, 10 per day assumed), range, accuracy, tracking;
  damage type from template tags (weapon_type_*). Ship hull / armor / shields in the save already include modifiers
  (armor_hitpoints absent = 0). Evasion = ship size ship_evasion_add (@vars) + utilities. `combat_assessment` simulates the
  exchange layer by layer; fog: enemy in our vision, composition needs military intel tier >= 2 (non-empires visible in sight).
  Tech / commander damage bonuses, shield regen and PD interception are not modelled (listed in the output).
- **Split fleet (2026-12-02, static)**: command 0x2560150 (0x78), fleet view sub_13a0040: +0x20 country, +0x28 CVector<u32> ship IDs
  (same vector / assign as merge), +0x40 source fleet, +0x58 std::string name (empty). Pipe op `fleet_split`; MCP `split_fleet`
  (ship_ids | count [+ ship_size]) returns the new fleet ID from the next dump. +0x40 is the DESTINATION fleet (-1 = new fleet;
  an existing fleet = transfer, `into_fleet_id`, same system). [verified dry-run 2414.10, core reloaded] new-fleet splits accepted.
- Hard rules in tools (emperor 2026-12-02: "the skill must not hold rigid rules; real hard rules go to tools"): answer_event re-pauses
  a game that was paused before the call (paused state read by toggling `game_paused` twice); move_fleet / land_armies warn when a
  transport's path / target system has a visible enemy warfleet (at-war empires + country types with faction.hostile) and no
  warship of ours; escorts follow a moving escort to its destination (movement_manager.target_coordinate.origin).
- **Landing needs orbit (2026-12-02, minister 2413.10)**: armies land only on the world the transport orbits
  (FLEETORDER_LAND_ARMIES_NOT_IN_ORBIT); the land command validates without it and the order then waits forever. Orbit =
  fleet movement_manager.orbit.orbitable.planet; move_fleet {system_id} parks a fleet at the system's first body (the star).
  land_armies now moves the transport into the target planet's orbit first and queues the landing (Shift-append). Untested in game.
- **Emergency FTL (2026-12-03, static)**: command 0x255ffe0 (0x28: header + fleet ID), fleet panel button sub_13ebbf0; validator
  sub_b53f50 -> sub_f53c60(fleet + 0x510, reason) (EMERGENCY_FTL_NOT_MOBILE / _DAYS_LEFT / _NO_ESCAPE). MCP `emergency_retreat`.
  [verified dry-run 2416.07 after core reload] accepted for 1st / 3rd Fleet (out of combat too). Real jump untested.
- **Stalled fleets (emperor 2417, hard rule)**: actions_alerts.track_positions keeps each military / transport fleet's system and
  the first snapshot date it was seen there (fleet_positions.json; transit restarts the clock; load_game clears it). A fleet with a
  destination elsewhere (target_coordinate.origin, 4294967295 = none), an escort elsewhere, or a pending merge-move that has not
  changed system for >= 60 game days -> `fleet_stalled` (important: game_alerts, war_loop STOP) and a line in the per-turn
  watchlist hook; watchlist `fleet` checks report "stalled since". The save has no arrival date, so tracking starts when first seen.
- **Invasion targets / bombardment (2026-12-03)**: actions_alerts.invasion_targets: enemy colonies in vision that a warfleet of ours
  orbits (= bombards) or that our transports head to: defenders now, change, trend (HP / year from defenders.json history), projected
  HP at the transports' latest ETA vs our armies aboard; shown in the wartime hook. Bombardment stance = fleet.ground_support_stance
  (selective default; army_damage 1.0 / indiscriminate 1.5 / armageddon 2.0 per common/bombardment_stances). **In 4.x the stance is
  the empire policy `orbital_bombardment`** (common/policies/00_policies.txt), set with set_policy - not a fleet button (two UI
  recording attempts searched the fleet panel for it; a grep of common/ for "bombard" would have found the policy first).
  `bombardment_status` reads the policy and the stances.
- **Status quo peace is not "unclaimed systems come back" (2350.06.25, observed)**: war 16777221 (Cardorth vs Cradon, we were a defensive
  ally) ended status quo. Earth / Sol, Sirius and the other occupied colony systems came back, but the habitat systems Fouahiri 54, Ibleen 60,
  Vurul 72, Hraztan 118 went to Cardorth, although at 2350.04 their galactic_object.claims listed only owner 0 (us) - so either Cardorth's
  claims live elsewhere or the rule is not claim-based. Afterwards each lost system has a claim {owner 0, date 2350.06.25, claims 10}
  (automatic claim on lost territory). Do not predict status-quo outcomes from galactic_object.claims alone. TODO: find the real rule.
- **Incoming diplomacy windows (2026-12-04, static, v4.6.1)**: notifications with only Ok (minister 2328: Ymorz League "Pledge Secret
  Fealty") freeze the game and are not player_events. sub_a2ffa0(ui, action, u8, extra) opens every incoming_diplomacy_view
  (sub_a308f0 hides other panels -> factory sub_12b6d30 -> setup sub_12b2120 -> sub_3d0860 adds the window). Hooked (diplo_view.cpp,
  signature kDiploViewOpen) to record (view, vtable, action). Close = view->vtbl[0x38] (the view's accept / decline handlers end with
  "jmp [vtbl+0x38]"; sub_a308f0 closes panels with vtbl[0x70] (shown?) then vtbl[0x38]). Pipe ops diplo_windows / close_diplo_window;
  MCP list_diplo_windows / close_diplo_window (refuses a window whose action status is 1 = waiting for our answer unless force).
  Only windows opened after the core loaded are known. [verified after core reload 2331.04] hook installed, health 41/41.
  [verified in play, minister 2347.12.21] war_loop named window #1 action_pledge_secret_fealty on a frozen date; close_diplo_window
  closed it and the game ran on. The close skips the save comparison and confirms by reading the window list back.
- **Defense platforms, second correction (2026-12-04, static, v4.6.1)**: neither sub_bd6140 ("starbase from design" buildable) nor
  build_ship (shipyard queue; refused at Sol / Rammas, minister 2241) is right. Save item buildable_defense_platform {design, starbase}:
  vtable 0x258da28 (slot 0x60 -> sub_8b6410 STARBASE_DEFENSE_PLATFORM_CAPACITY_*), ctor sub_bac890(this, starbase ID, design ref),
  0x548 bytes, queued at starbase +0x880 - exactly what the AI does (sub_cd8e80; signature kPlatformBuildable). Platform capacity
  per level (ship_sizes/00_starbases.txt): outpost 3, starport 6, starhold 9, fortress 12, citadel 15. [verified dry-run after core
  reload 2241.12, paused] small platform 553 alloys accepted at Sol (0), Rammas (93, no shipyard) and an outpost; medium 1059
  "Lacking 151". Real order: minister.
- **Launch a finished council agenda (2026-12-04, static, v4.6.1)**: launching is manual (game hint core.116); the agenda stops
  progressing once full. The launch command (kAgendaLaunch, vtable 0x257c9b0) checks neither progress nor cost (validator: country /
  government vtbl[0x38] / council valid), so posting it early would skip the early-launch unity cost (that is another button and
  command, 0x257ceb8). The DLL calls the UI's ready check sub_6f5f90(government = country +0x1db0): progress (government +0x68,
  int64 x100000) >= *sub_4e5be0(council, &tmp, country, 0); refuses otherwise. Pipe op `agenda_state` {progress, cost, ready};
  MCP `launch_agenda`, list_agendas `live`. [verified after core reload 2227.10, paused] progress 7174.835 = save, cost 7168 =
  @base_agenda_cost 7000 x (1 + 0.001 x (empire size 124 - 100)), ready 1, dry-run accepted. Real launch: minister.
- **Downgrade a starbase (2026-12-04, static, v4.6.1)**: command vtable 0x25b53e0 (0x28): +0x20 starbase ID, +0x24 country; found via the
  starbase view's STARBASE_DOWNGRADE_DIALOG (the dialog embeds the command at +0x330). Validator slot 0x40 -> sub_8b7680(starbase, country,
  reason, 1) gives the game's reason; execute -> sub_8b74c0 ("Starbase downgrade loop"). Signature kStarbaseDowngrade. Pipe op
  `starbase_downgrade`; MCP `downgrade_starbase`. starbase_build upgrade from an outpost warns when save starbase_capacity_used + queued
  outpost upgrades + 1 > starbase_capacity (minister 2220: 6/4). [verified dry-run after core reload 2221.11, paused] six starports accepted,
  an outpost -> "This station cannot be downgraded any further!". Real downgrade untested (minister may keep them for anchorages).
- **Disable / enable a building (2026-12-04, static, v4.6.1)**: command vtable 0x2579858 (0x30): +0x20 country, +0x24 colony,
  +0x28 building; validator sub_7829d0 gives the reason (CANNOT_DISABLE_BUILDING_*); execute TOGGLES building +0x1a8 bit 1.
  Signature kBuildingToggle (planet view's "can disable?" check); the building table comes from the validator prologue to read
  the live flag. Pipe ops `building_toggle` / `building_state`; MCP `set_building_enabled {planet_id, building_id, on}` reads the
  state first and only toggles when it differs. [verified after core reload 2283.01, paused] state of Earth's foundry_2 (389) = 0,
  dry-run accepted, bogus building -> "Invalid Building", on=true -> "already enabled, nothing sent". Real toggle: minister.

## Game patch 4.6.1 -> 4.6.2 (2026-12-14, Steam build 27144646)
Nine signatures stopped matching; all were caused by three objects growing and by save-token IDs shifting, not by code
changes. The fix wildcards the moved constants and reads struct displacements from the game's own code at start-up
(`scan::disp32`), so the next patch of this kind needs no relocation. [each sig: 1 hit after hot reload 02:48; health check
at the main menu 15 pass / 0 fail / 23 skip; in-game checks NOT yet run on 4.6.2]
- **Country object grew by 0x40 above ~+0x2f00** (below that unchanged: tech state +0x1aa0 still valid).
  War ID array +0x3030 -> +0x3070, count +0x303c -> +0x307c (`kWarTable`, `kWtListOff` / `kWtCountOff`; sanity: count = list + 0xc).
  Species rights module +0x2f30 -> +0x2f70 (`kSpeciesTbl`, read at two sites that must agree).
  Resource (stockpile) holder +0x2f00 -> +0x2f40: NOT a lost signature, three readers were silently wrong (tradition_cost,
  player_stockpile, ascension cost). `kTraditionExecute` was extended to the two holder reads; `actions::stock_holder_offset()`.
- **Building type grew by 0xd8**: "category" +0x1990 -> +0x1a68 (`kBuildingBuild` / `kBuildingAvailable`, both sites must agree).
- **In-game idler grew by 8**: save manager +0x1078 -> +0x1080 (`kSaveGameCall`, `kInGameIdler`).
- **Save-token IDs +1** (a token was inserted before them): `kColonyTypeDb` (0x2af4 / 0x2cb0 / 0x396d), `kMegaEntityCtor` type
  token 0x37e5 -> 0x37e6, `kMegaDb` 0x3cf7 -> 0x3cf8. All wildcarded; the trailing `75 ??` in kMegaDb keeps the sibling parser out.
- When paired sites disagree the feature disables itself and logs `REJECTED` in mcp_bridge.log: grep for it after every patch,
  together with `sig <Name>: 0 hit(s)`.
- Not audited: other hardcoded offsets inside the three grown objects beyond the ones above. The first in-game health check on
  4.6.2 is the test (buildings, colony designation, save_game, species rights, wars, megastructures, stockpile / tradition cost).
- Console: `help run` answers "Unknown command" on 4.6.2; the health probe uses `help effect`.
- Six signatures have always had 2 hits and take the first (TraditionDb, DistrictDb, FleetTbl, FleetMergeCmd, GameFreeCall,
  DiploAnswer): unchanged by this patch.

## Window layout: game on the left, Claude app on the right (2026-12-14, `tools/window_layout.py`, `launch_game.py --layout`)
`--layout side[:<chat width>]` writes a windowed size into `settings.txt` / `pdx_settings.txt` (read at game start, rewritten
on exit, so a first switch from full screen needs the game closed), strips the caption from the `SDL_app` window and tiles `claude.exe` into the rest of the
work area; `--layout full` restores borderless full screen; `--place-only` re-tiles without touching settings.
Verified on 4.6.2 (2026-12-14, 3440x1440 screen, work area 3440x1392):
- The game honours `display_mode=windowed` + `windowed_resolution` from the settings files.
- Stripping the caption from another process works (style 0x16000000), but SDL answers `WM_WINDOWPOSCHANGING` with the size
  it computed for a captioned window: a plain `SetWindowPos` leaves 2016x1431. `SWP_NOSENDCHANGING` makes 2000x1392 stick
  (`place_game`, `set_game_rect`; unit test `test_game_resize_skips_sdl_size_veto`).
- Find the game window with `keyboard.find_game_window()`, never `FindWindowW('SDL_app')`: another process on this machine
  owns an `SDL_app` window too (a WM_CLOSE went to the wrong window once).
- `tools/window_dock.py` (started by `--layout side`, `--no-dock` opts out, `window_dock.py --stop` ends it): an outside
  watcher (50 ms poll) that makes the game a tool window (no taskbar / Alt-Tab entry), glues it to the Claude window's left
  edge, hides it while the Claude window is minimised and raises the two together. Verified live: follow on move, hide on
  minimise, show on restore, bridge health check passes while the game window is hidden (main menu).
  Not verified: whether the simulation keeps running at speed while the window is hidden.
- Not done on purpose: `SetParent` (true embedding) or an owner link (`GWLP_HWNDPARENT`). Both attach the input queues of the
  two processes, so a stalled game main thread (save load, autosave) would freeze typing in the chat; Chromium also would
  not reserve space for a foreign child window. Static reasoning, not tried.

### Drag and resize of the docked game (2026-12-14, verified live on 4.6.2 at the main menu)
**SUPERSEDED the same day by "Focus-free input, and why the running game is never resized" below: the resize claims
in this section are wrong (the picture is only stretched). Kept for the mechanism (grip prop, subclass proc).**
Corrects the first version of this section: the windowed game CAN be resized while it runs.
- An outside `SetWindowPos` with a new size makes the game re-lay out its UI, and mouse hit-testing stays right (hover
  highlight checked at 2166x1372). `launch_game.py --layout side[:w]` on a running windowed game now just resizes it.
- The core's subclass proc (`mainthread.cpp`) acts only on windows that carry the window property `stellaris_mcp_grips`
  (set by `window_layout.enable_grips`): it answers `WM_GETMINMAXINFO` / `WM_WINDOWPOSCHANGING` with `DefWindowProc`
  instead of SDL (min track size 1280x720), so even a plain `SetWindowPos` sticks, and `WM_NCHITTEST` returns
  `HTCAPTION` / `HTLEFT`... while Alt is held (16 px edge band). Edge hit codes size the window without `WS_THICKFRAME`.
  Hit test read back: 2 / 10 / 11 / 12 / 17 with Alt, 1 without.
- `window_dock.py` keeps the pair glued in both directions (`window_layout.dock_plan`): Alt-drag in the game moves both,
  an Alt-edge resize of the game moves the chat's left edge, moving the chat moves the game, and dragging the chat's
  left edge (the splitter) resizes the game once the mouse button is released. The game refuses widths under 1280:
  the dock then pushes it left instead. A window that refused its target is not re-glued in a loop (`settled` pair).
- Not verified: resize in the middle of a campaign (many open windows), whether the game writes the new size to its
  settings on exit, simulation speed while hidden.

### Focus-free input, and why the running game is never resized (2026-12-14, verified live on 4.6.2, main menu)
User: "whenever game is made active it interrupts my typing", then "maybe actuation (mouse + keyboard) could be focus
free too?". Causes: `new_game` called `keyboard.focus` (Alt tap + `SetForegroundWindow`) to click New Game, `load_game`
restored the window with `ShowWindow(SW_RESTORE)` (activates), `launch_game.py` set the game foreground.
- Keyboard: `PostMessage(WM_KEYDOWN / WM_KEYUP)` reaches the game without focus (`keyboard.post_key`). Main menu:
  RETURN = Select in the empire dialog and Play in the game details, ESC = back. New Game has no shortcut.
- Mouse: the engine does not take the position from the message; it polls the real cursor (`GetCursorPos`) every
  frame. Posted `WM_MOUSEMOVE / WM_LBUTTONDOWN / WM_LBUTTONUP` do work on an unfocused window when the real cursor is
  parked on the target first: `game_ui.click` = save cursor, `SetCursorPos`, post move / down / up (0.15 / 0.10 / 0.20 s
  apart), restore cursor; 0.45 s in all. Foreground window unchanged, checked for New Game and for an empire row.
  A click with no cursor jump at all would need an in-process hook of `GetCursorPos` (IAT): not built.
- The back buffer keeps the launch size (`system.log`: last `Resolution=WxH`, `game_ui.render_size`). An outside
  resize does NOT re-lay out the UI: the picture is stretched into the window and hit-testing stays in back-buffer
  pixels, so clicks at window coordinates miss (the "hover highlight at 2166x1372" check above was luck: a wide
  button). Hence: `dock_plan` never resizes the game and gives a wrong-sized window its render size back
  (`window_dock.fixed_game_size`); the core's grips are move-only (Alt-drag = `HTCAPTION`, no edge codes, no
  `WM_GETMINMAXINFO`); `launch_game.py --layout` refuses another size while the game runs; `new_game_from_menu`
  refuses when client size != render size. A new size = close the game, `launch_game.py --layout side:<chat width>`.
- Click targets in render pixels (UI scale 1.0): New Game = (140, H/2 - 266) (the menu is vertically centred);
  the empire list is top-left anchored, first prescripted row (United Nations of Earth) = (150, 262), rows 70 px.
  The list remembers the last selected row (a test click on Voor Technocracy was still selected when the dialog was
  reopened), so `new_game_from_menu` clicks the first row every time and `new_game` warns when the started empire
  is not the UNE (custom empires would be listed above it: not checked, the user has none).
- Screen checks: `game_ui.middle_difference` (mean abs difference of the middle of two PrintWindow grabs). Idle menu
  drift <= 2.3 over 6 s, dialog drift <= 1.3; menu -> empire dialog 37.8, dialog -> game details 33.6, row change
  15.4. Threshold `SCREEN_CHANGED` = 8.
- Static check: `test_nothing_takes_the_focus_from_the_user` (only `keyboard.focus` / `run_console_line`, the M0
  SendInput fallback, and the full-screen launch may activate a window).
- Verified end to end (2026-12-14 03:41, minister's `run_action new_game`, first run on fd81488): ok, steps
  `clicked New Game` / `clicked the first empire of the list` / `Select (RETURN)` / `Play (RETURN)` /
  `in game after 9s` / `closed the origin intro window (posted RETURN)`; UNE, 2200.01.01, no `warning`.
  The two failures before it (03:16:58, steps `clicked Select` / `clicked Play`, client 1625x1155) were the old
  fraction clicks on the stretched window.
- In-game health check on 4.6.2 right after: 41 pass / 0 fail / 0 skip (write actions: rejection paths only).
- Not verified: the side-layout launch without `SetForegroundWindow` (the game was not restarted).

### Hook roles for a session in the wrong checkout (2026-12-14)
`start_session` from a worktree session lands in the worktree even with `use_worktree: false`, and the hooks took the role
from the cwd. `tools/compact_hooks.py setrole minister --session <Claude Code session id> --home <main checkout>` registers
a session in `%LOCALAPPDATA%\stellaris_mcp\roles.json`; `role_of`, `handoff_dir_of` and the watchlist gate honour it.

## 2026-12-14: survey orders in the save (4.6.2, verified against a live dump)
- Manual survey: `fleet.N.current_order = { survey_planet_order = { deposit_holder = { type=0 id=<planet> }
  progress=<float> ... } }`. Automated: the same node under `current_order.automate_fleet_order.sub_order`.
- Queue: `fleet.N.order = { survey_planet_order = {..} survey_planet_order = {..} }`; the parser folds the repeated
  key into ONE dict whose value is a list (a single entry stays a dict). Iterating `order` as a list counts 0.
- `progress` runs toward `BASE_SURVEY_TIME = 30` (defines), `SCIENCE_SHIP_SURVEY_SPEED_MULT = 0.5`; the scale
  beyond "bigger is further along" was not derived.
- `system_survey` / `rank_outpost_targets` now return `survey_in_progress` (ship, planet, progress,
  `queued_survey_orders`, automated). `econsum.py` flags a science ship as stuck only when it is automated with no
  sub-order; a manual survey order is work in progress.

## 2026-12-14: half-surveyed systems showed every body as unsurveyed (fixed)
- `_game_survey_status` is per SYSTEM: True = "Already surveyed!", False = the game would accept a survey order (at
  least one body left). `_system_intel` used False as the per-planet answer, so a system stayed 0/N surveyed until the
  last body was done (campaign 9: Barnard's Star 7/7 unsurveyed with planets 169 and 166 finished, `surveyed_by=0`).
- Now only True overrides; otherwise per planet from the save (`planet_surveyed_hint`). Static check
  `test_system_not_fully_surveyed_does_not_blank_its_planets`. Outpost readiness / `game_check` were never affected.

## 2026-12-14 Leader capacity (used / max per class) [verified live on 4.6.2, campaign 9]
- The per-class cap is **not in the save**. cap = `leader_capacity` of the class (`common/leader_classes/00_base_classes.txt`,
  `@base_leader_cap = 3` for official / commander / scientist; envoy has none) + `country_<class>_cap_add`
  + `country_leader_cap_add` (the README there: the latter raises every class).
- Loc commands cannot read it: `[Root.modifier:...]` / `[Root.trigger:...]` = "Unknown property". The console
  `trigger check_modifier_value = { modifier = X value > N }` can, but over the pipe only the last output line comes
  back (`Trigger returned: TRUE|FALSE`), so a value costs one probe per threshold (0.3 s each while the game runs).
  An unknown modifier name returns TRUE for `> -1` and logs "Invalid modifier for check_modifier_value".
- `actions_leaders._leader_caps`: one combined probe "all four modifiers are 0" (the usual case), a threshold scan
  only when it is not; cached per game month. The lines are wrapped in `AND = { is_scope_type = country is_ai = no ... }`
  because the console scope is the selected object. `console._FAIR_OK` lets exactly these `trigger` lines through
  (`tests/unit/test_fair_console.py`); every other `trigger` stays refused (fog).
- Who counts: game rule `should_count_towards_leader_cap` (`common/game_rules/00_rules.txt`), replicated in
  `_counts_towards_cap` from the save fields class / tier / traits / flags / level (envoys, legendary tier, eager
  below skill 4, mercenary admirals ... do not count).
- Over the cap: XP x `LEADER_CAPACITY_XP_SCALE` (0.85) ^ leaders over, plus more upkeep for that class (loc
  `LEADER_CAPACITY_PENALTY`; the upkeep amount was not found in script or defines: TODO(RE) if it matters). The game
  does not refuse the hire, so `recruit_leader` adds `over_cap_warning` itself.
- Live at 2202: all four modifiers 0 -> 3 per class.

## 2026-12-14 Research entries in the country stockpile are a buffer, not a stockpile
- Observed (minister, campaign 9, game paused, same game date before and after): `set_edict`, `build_outpost` and
  `adopt_tradition` returned `changes` with `stockpile physics_research / society_research / engineering_research`
  down by whole multiples of the monthly research income (1x, 3x, about 4x = months since the previous payment).
  A building order seconds after an outpost showed none; `launch_agenda` / `set_agenda` (free) showed none.
- Verified: tech progress was not affected (tech_physics_1 +97.8 over 6 monthly ticks at 15.67 a month), and a dump
  taken after a write has no `*_research` keys in `standard_economy_module.resources` at all.
- Static-only reading: the monthly tick adds the research income to the resources block like any other resource and
  the game drops it the next time the country pays for something. Mechanism not traced in the binary.
- Fix: `actions_core._facts` leaves `*_research` out of the stockpile comparison (`_is_research_buffer`).
- Still open: the same `set_edict map_the_stars` showed unity -5.1 against a script cost of 10 (`@Edict1Cost`).
  `list_edicts` shows the script base value; which modifier halves it here is not known. TODO(RE).

## 2026-12-14 Leader `location.id` for a governor is the colony id
- Verified on campaign 9 (2202.12): official 126 governs Earth (planet 3) and the save has
  `location = { type = planet id = 2264924160 }` = Earth's colony id (same colony-vs-planet trap as `country.capital`).
  Ship assignments carry real ship ids.
- `list_leaders` now translates through `Snapshot._colony_to_planet()`: `assigned_to = {type, id = planet id, name,
  colony_id}` (`actions_leaders._assignment`).
  (2026-12-20: governors placed by our own `assign_leader` carried the planet id instead; see "Governor posts" at the end.)


## 2026-12-14 Queued fleet orders in the save (verified on a campaign 9 dump, 2205.07.01)
- A fleet's `current_order` is the order being executed; orders appended behind it (Shift-click) are in the fleet's
  `order` block: one key per order kind, repeats of a kind as a list. The interleaving of kinds is not kept by the
  key order, so the sequence is rebuilt from each order's `order_id` (the fleet-level `order_id` is the next id).
- Target of an order: `deposit_holder {type=0 id=<planet id>}` (survey, build_orbital_station: the star's planet id
  for a starbase, e.g. 403 = Procyon A), `orbitable.planet`, `planet` (colonize, research_anomaly), or
  `coordinate.origin` = system id (move_to_system_point). A current order may carry it only on a nested `sub_order`.
- `Snapshot.fleets_of` rows (server `list_fleets` and the `list_fleets` action row) now carry `order_target`,
  `queued_orders_n` and `queued_orders` (first 8, each `{order, class?, planet_id, planet, system}`). The before/after
  facts already counted the queue (`queued=N`, 2026-12-01).
- Not seen yet in a dump (static-only): queued orders of other kinds than survey / build_orbital_station.

## 2026-12-14 - Queued construction orders are paid at start; unpayable ones vanish (campaign 9, 2205)
Verified from saves (minister's lost outpost, 2205) and live on 2206.05.09 (a70aa40):
- A constructor's queued build order in the save has no `resources` block; the order that has started has one.
  The cost is taken when the order starts. If the stock is short at that moment the game removes the order with
  no message and no notification (the UI shows nothing either).
- Outpost influence cost: `common/defines/00_defines.txt` `EXPANSION_COST_BASE = 75`, `EXPANSION_COST_DISTANCE = 75`
  per jump, `EXPANSION_COST_MAX = 1000`. The tools read the base from the file and use it only as a labelled floor
  (`outpost_cost_floor`); the real price comes from a started order when one exists (`_price` in
  `civilian_orders.json`). The distance formula: see "outposts are priced by distance" (2026-12-18).
- Why the gap existed: `queued_build_costs` / `dropped_civilian_orders` were only run by `war_loop.py`
  (`new_alerts`); the peacetime tick (`idle_report`) and the per-turn hook never called them, a queue with no
  started outpost was "unpriced", and the dropped report was one-shot to the first caller.
- Now: `outpost append` returns `payment` + `queue_payment_warning` (stock < floor x (queued + 1));
  `idle_report` todo `construction_order_dropped` / `queued_builds_exceed_stock`; hook block
  "[Construction orders]" (`actions_alerts.construction_text`). A drop is kept for `DROP_SHOWN_DAYS = 30` and is
  idempotent per snapshot date. A drop cannot be told apart from the minister cancelling / replacing the order
  itself: the text says so.
- Static-only: the positive path (a real dropped order) is covered by
  `test_queued_outpost_that_cannot_be_paid_is_reported`, not yet seen live.

## Build queue: reorder / cancel a queued item (2026-12-14, game 4.6.2)
- Minister request (campaign 9, 2207): `queue_move {planet_id, item_id, to | position}`, `queue_cancel {planet_id, item_id}`.
- Static (not from a UI recording): the queue row widget (item id at widget +0x2f8) has an X and two arrows. Handlers:
  sub_16c9990 X click, sub_16c9a70 X tooltip, sub_16c9b30 arrow tooltip (dl ? down : up), sub_16c9c50 up click,
  sub_16c9dd0 down click (the two click handlers are byte-identical apart from rip displacements; each asks an input
  object, vtable slot 0x28 = a held modifier, and posts "all the way" or "one step").
- Five commands, 0x28 bytes, standard header, +0x20 country, +0x24 queue item id (= save `construction.item_mgr` key).
  Vtables 0xb8 apart on 4.6.2 (notes only, resolved from signatures): 0x25b78b8 to bottom, 0x25b7970 down one,
  0x25b7a28 to top, 0x25b7ae0 up one, 0x25b7b98 remove. Validate = slot 0x40 `(cmd, PdxString* reason)`:
  `CANNOT_CHANGE_BUILDING_PRIO_TOP` for the first item, `CANNOT_CHANGE_BUILDING_PRIO_NOT_OURS` for a foreign queue.
  Execute of up / down = swap two ids in the queue's id array (queue +0x20, count +0x2c), a no-op at the end or for a
  missing item. Execute of remove = item vtable slot 0x38, then the item is dropped. The refund amount was not read.
- Signatures: `kQueueCancelTip` (1 hit), `kQueueMoveTip` (1 hit), `kQueueMoveClick` (**2 hits by design**; the log line
  says "2 expected"). The one-step vtable of each click hit is matched against the tooltip handler's up / down vtable
  to tell the handlers apart; all five vtables must be distinct or the feature stays off
  ("build queue reorder / cancel: resolved" in the bridge log).
- Native: `planet_build::queue_item(item_id, op, count, player, dry, out)`, pipe op
  `queue_item {item_id, move: remove|top|up|down|bottom, count, dry_run}`. Python: `queue_move`, `queue_cancel` in
  `actions_planets.py` (planet must be ours, item must be in that planet's queue), fact group `queue_order` (the
  `queue` counter cannot see a reorder). The refund of a cancel = the stockpile lines of `changes` (paused game).
- Planet queues only; a shipyard queue uses the same commands (same row widget) but has no Python action yet.

## 2026-12-14: monthly market orders - not in budget.balance; an order the game skips (campaign 9, 2207-2208)

Verified in the autosaves (`autosave_2207.07.01`, `2208.01.01`, `2208.07.01`):
- `country.budget.current_month.balance` (what `get_empire_summary.monthly_balance` printed) leaves the monthly market
  orders out. They are in `budget.<month>.trade_balance.monthly_trades = {resource: signed amount, trade: net}` (also
  `trade_income` / `trade_expenses`), executed on the 1st. The minister's stock deltas match balance + that row exactly.
  `empire_summary` now returns `monthly_trades` and `monthly_net`; econsum / tick and the watchlist `runway` check use the net.
- A skipped order: 2207.01-12 six orders stood (energy sell 64, minerals buy 30, food sell 50, alloys buy 5 + 5, consumer
  goods buy 5 = id 6, the newest) and the CG buy never ran; every other order ran. From 2208.01 (minerals order removed,
  five left) it ran every month. All orders had `price=0`.
- Cause NOT established (static-only reasoning, TODO(RE)). Two readings fit all three months:
  (a) buys are paid from the trade value as it stands before the month's income and before the sells are credited; an
      order that does not fit is skipped. Start-of-tick trade value (stock after - budget trade balance - trades' net):
      2207.07 ~104.9 vs 100 (other buys) + ~13 (CG); 2207.12 ~84 vs 76 + 13; 2208.01 ~86 vs 65 including CG -> ran.
      The stock AFTER the tick (132 in 2207.07) would have covered it, which is why "trade value covers it" looked true.
      Campaign 6's motes buy that ran every other month fits (a skipped month refills the trade value).
  (b) at most five monthly orders run.
  A month with six orders and a large trade stock would tell them apart; not provoked on the minister's game.
- The game's `alert_cannot_afford_monthly_trade` is about the price limit ("Monthly Trade Price too high/low"), not about
  trade value; our derived alert of that name compares cost with trade value (kept, different meaning).
- Tooling: `list_monthly_trades.unfilled` (rows with the start-of-tick estimate, executed buy cost, order count; orders
  younger than 45 days left out), printed by econsum as `NOT FILLED:`; alert `monthly_trade_not_filled` text updated.
  The alert only reaches the minister through `game_alerts` / war_loop, which is why the peacetime tick said nothing.
- 2208.12.02 follow-up (minister, live, verified by stock moves): six orders stood (ids 0, 3, 4, 5, 7, 8), trade stock
  ~155 before the 1st, and all six ran. Reading (b) is ruled out. Reading (a) is the only one left and fits every case,
  but it is still inferred from saves, not read from the game code (TODO(RE) stays). Tool texts now state (a) only.
- 2208.09.02 (minister, live): `queue_cancel` on an unstarted item (Earth, item 134217738) = `confirmed: true`, queue
  order updated, minerals +400 = 100% refund. `queue_move` has not been used on a real game yet.

## 2026-12-14: the game closed at 05:41 with the Claude app's self-update; load_game left it undocked
Verified (Windows event logs, bridge log):
- `Microsoft-Windows-AppXDeploymentServer/Operational` 05:41:20.295: `RegisterByPackageFamilyName` on
  `Claude_pzs8sxrjxfjjc` with `ForceApplicationShutdownOption`, updating 18.35363.2.0 -> 19.9903.1.0; 05:41:56 the
  package's services are terminated and restarted.
- Application log 05:41:53.77: WER `AppHangB1` (consent key `AppHangXProcB1`, hang type 2097152) for stellaris.exe
  pid 30096, "stopped interacting with Windows and was closed". Report:
  `C:\ProgramData\Microsoft\Windows\WER\ReportArchive\AppHang_stellaris.exe_3588...`. No Paradox crash folder.
- Bridge log: last line of pid 30096 is 05:30:53.761, a complete line at the end of a `can_adopt_tradition` burst, no
  detach line. So the log stopping at 05:30 = the minister's calls stopped (usage limit), not the moment of death.
- That game process started 02:50:50 local. `tools/launch_game.py` started the game with a plain `Popen` (child of the
  calling Claude session); `load_game` goes through explorer (`_launch_detached`).
- `tasklist /apps`: only `claude.exe` / `RuntimeBroker.exe` carry the Claude package identity; python children of a
  session do not.
Not verified: that pid 30096 was a descendant of the Claude app (likely: started with launch_game.py after the 4.6.2
relocation) and how the forced shutdown reached it (job object / window close: a guess). Natural experiment: the game
started by `load_game` at 14:09 (parent = explorer's cmd) should survive the next app update.
Changes: `launch_game.py` now starts the game through `_launch_detached` too (import checked; the launch itself was
not run, the campaign was live). `load_game` ends with `_restore_layout()` = `tools/launch_game.py --place-only`
through explorer under pythonw (caption stripped, chat tiled, dock started): after the 14:09 load the game had its
caption back (window 2016x1431, bottom off screen), the chat window was not tiled and no dock ran, because only
launch_game.py did those. Verified live: dock stopped, `_restore_layout()` called, dock back within 12 s with a dead
parent (outside the Claude tree), layout game (0,0,2000,1392) / chat (2000,0,3440,1392). The `load_game` end-to-end
path with the new step has not run yet.
Focus (the user, same day: "focus is stolen a lot"). Measured with a WinEvent watcher (EVENT_SYSTEM_FOREGROUND + new
top-level windows + cursor jumps):
- Normal play by the minister (bridge calls every few seconds, hooks, scripts): no foreground change, no new window,
  no cursor jump in about eight minutes.
- The out-of-job launch (`_launch_detached`: a .bat opened by explorer) put a Windows Terminal window in the foreground
  for 0.3 s (14:18:09.923 -> 14:18:10.216). It ran on every `load_game`, and since this morning on every layout restore.
- Fix: `_launch_detached` writes a shortcut (`_write_shortcut`, IShellLink through pywin32, show command 7 =
  SW_SHOWMINNOACTIVE) and has explorer open that. Verified: the program starts about 1 s later with explorer as its
  parent, arguments with spaces arrive intact, and the watcher logs no foreground change and no new window.
  Static check `test_detached_launch_does_not_open_a_console`.
Not verified: whether the game itself takes the foreground when it starts or finishes loading (no relaunch was run on
the live campaign). With show command 7 a window that honours the startup show command opens minimised and not
activated, and `load_game` already un-minimises with `show_no_activate`. Watch the next `load_game`.
The watcher cannot see keyboard focus moving between panes inside the Claude window (one top-level window).

## 2026-12-14: `effect` / `trigger` console commands cost ~0.33 s of main-thread time each (not a frame-rate problem)
Minister report: paused `exec_console game_paused true` = elapsed 0.37 s, tick 25 s, read as "3 frames a second".
Verified from the bridge log (`ipc exec ... <ms>` = time on the game's main thread, 30k calls since 12-03):
- `effect ...` avg 323 ms (min 258), `trigger ...` avg 312 ms, an unknown command 311 ms; `game_paused` 0.4 - 14 ms,
  `debug_dumpgamestate` 12 ms, `help` 65 ms. At the main menu the same `effect log` takes 1 - 7 ms. Paused or running
  makes no difference. Other main-thread ops (`game_info`, `list_popups`) take 1 - 5 ms, so the frame rate is fine.
- Why the game's console needs 0.3 s for these in a loaded game: TODO(RE), not looked at.
- So the 0.37 s was the acknowledgement line (`effect log = "mcp_ack_<nonce>"`) every batch ends with, and
  `wait_month.py` sent two effects a second (probe + ack): the main thread was held ~40 % of a wait.
Changed (Python only): a date-probe line (`effect log = "mcp_*probe"` / `war_loop_probe`) is no longer sent in pipe
mode, the acknowledgement carries the date (1 effect instead of 2); `wait_month.py` probes every 1 - 5 s depending on
the distance to the target (`nap`); leader capacity re-checks the values read last time with one `NOR` probe
(`%LOCALAPPDATA%\stellaris_mcp\leader_cap_hint.json`) instead of 10 probes per modifier every game month (167
triggers in 15 minutes of play before). Unit tests: `tests/unit/test_console_cost.py`.
Not done: a native date read (would remove the remaining effect per probe and per batch); needs the date's location
in the game state, TODO(RE).

## 2026-12-14: Camera home without the focus (tools/camera_home.py)
User wish: show the empire's territory in the docked game window when nobody is at the game.
Verified live (4.6.2, campaign 9, posted messages only, the game never became the foreground window):
- BACKSPACE (VK 0x08) = `home_button` in `interface/main_bottom.gui` (shortcuts HOME and BACKSPACE, tooltip GOTO_HOME):
  system view of the capital. HOME needs the extended bit (lParam bit 24); without it scan 0x47 is numpad 7 = nothing.
- M toggles galaxy map <-> system view. Leaving a system centres the galaxy map on it at `NCamera
  LEAVE_SYSTEM_ZOOM_STEP = 1` (`ZOOM_STEPS_GALAXY = { 100 200 400 600 900 1500 3000 }` -> 200, the capital and
  its neighbours). The zoom the map had before is not restored.
- No focus-free zoom or pan found: posted WM_MOUSEWHEEL (cursor parked on the map or not), a real SendInput wheel
  with the cursor parked, held Page Down (extended), numpad minus, OEM minus, held D: no change. Tap keys arrive,
  camera motion does not, so the camera update probably checks the focus (not proven).
- `crisis_conversation_event_window.gui` binds "m": keys are only posted when `list_popups` is empty and
  `game_info` says "in game".
`camera_home.py` = BACKSPACE, 0.8 s, M. `--watch` (started by launch_game, `--no-camera` to skip) fires once per
absence: game not foreground and cursor not over it, or no input at all, for `--idle` 60 s; again only after the
user was back at the game or the game window changed.
Open, needs a user yes: a wide frame of the whole territory. Either a one-line defines mod
(`LEAVE_SYSTEM_ZOOM_STEP = 4` or 5; needs a restart, applies to every "leave system") or a native camera
read / write (TODO(RE): no camera object located yet).

## 2026-12-14: Galaxy camera (pipe op `camera_frame`, native/src/camera.cpp) - supersedes the "open" line above
User correction: not the home system, the whole territory must fill the screen. Verified live on 4.6.2, campaign 9
(window 2000x1392), the game never the foreground window:
- Camera units = 2 x the save's `galactic_object.coordinate` (`move_camera_to` Sol -> camera (-198.74, 530.55), save
  (-99.38, 265.29)). The console `goto x y` writes the same target fields, in camera units.
- Layout, all from literals of three signatures (`CameraGoto`, `CameraHeightToStep`, `CameraStepReset`, 1 hit each):
  a global holder (rel32 in CameraGoto); target x / y at holder + 0x448 / 0x450 (0x44c between them is written 0),
  busy byte holder + 0x484; the camera object is holder + 0x218: current x / y / height at +0x218 / +0x220 / +0x224,
  target height +0x23c, zoom step index +0x24c, viewed system id +0x274 (-1 = galaxy map). Step table
  100 200 400 600 900 1500 3000 (`ZOOM_STEPS_GALAXY`), read through CameraHeightToStep.
- Writing target x, y, height and the matching step index is enough: the game's per-frame smoothing glides there in
  about 1.5 s, focus or not. Heights between steps hold (328, 343 stayed). The op refuses outside the galaxy map or
  while the busy byte is set, and clamps the height to the step range.
- Do NOT call the game's own zoom routine (it takes the cursor position as the zoom anchor and drags the target)
  and do not flip the camera's focus byte. Neither was needed.
- Screen scale, measured at heights 400 and 328: pixels per save unit = 3.28 (x) / 2.70 (y) * window height / camera
  height; screen x runs against save x, screen y with save y; the target sits at the window centre; the near
  (bottom) half is drawn larger. Border reach past the outermost stars: 5 to 15 save units.
  Assumed, not measured: the scale follows the window height at other window sizes.
- `tools/camera_home.py` now: owned systems from the newest dump -> padded box -> `camera_for` (fits the box into the
  part of the window the HUD leaves free, FREE = left .02, top .045, right .865, bottom .96) -> `camera_frame`.
  In a system view it posts one M first (only without popups). BACKSPACE is no longer posted. Tested from a far view
  (0, 0, 900) and from inside the Sol system view: both ended at (-255, 561) height 343, border inside the free area.
- Not handled: a dump from another campaign right after `new_game` (stale territory until the first read tool runs);
  territory wider than the 3000 step (clamped, the edges fall outside).

## 2026-12-14: `list_factions` (actions_factions.py, read-only)
Save: top-level `pop_factions = { <id> = { country type name support_percent support_power faction_approval members
last_month_pops pops_change } }`; only the player's rows are returned. Demands are script, not save:
`common/pop_faction_types/*.txt` (files `99_*` skipped) plus `inline_script = { script = pop_faction_types/demands/.. }`
with textual `$VAR$` substitution. Not available: whether a demand is met (the game evaluates the trigger: `met` is
null), faction leader, unity yield, suppressed / promoted flags. Some `title_text` keep raw `$ref$` placeholders.
Faction commands (suppress / promote / embrace) are not built.

## 2026-12-14: direction of a pending proposal; answer_proposal refuses what is not addressed to us
Minister report, campaign 9, 2211.03.01: two rows in `list_diplomatic_proposals` (list "b", keys 5<<32 and 8<<32, key_low 0,
state 1, party_a 1 = League Tendor, party_b 0 = us, embassy + non-aggression pact) 16 days after it had sent the same two
offers to Tendor; it read them as its own outgoing offers, and `answer_proposal ... dry_run` said "game accepts accept".

Static only (4.6.2 disassembly, no live sample was pending when I looked):
- Action object: +0x20 = sender, +0x24 = recipient (vtbl[0xa8] writes +0x20, vtbl[0xb0] writes +0x24). `propose_raw` does
  a8(me), b0(target), so our offers carry sender = us.
- Propose command execute `sub_affae0` -> `sub_7cecc0(country(+0x20), action)`; its telemetry names country(+0x20)
  "local_player_is_sender". Normal path `sub_7d0aa0(recipient = country(+0x24), action)`: clones the action, key =
  (++counter at gamestate+0x168) << 32 | recipient id, status 1, then either the immediate path (action vtbl[0xe0] true, or
  recipient is AI and the global at rva 0x335b144 is set) or an append to the RECIPIENT's table B (+0x1dc8: array +0x1dd0,
  count +0x1ddc, 16-byte entries); if the recipient is the local player it also calls `sub_3c49d0(ui, entry)`.
- Other path (action vtbl[0xc0] true and an object behind sender+0x20b8 says yes; my inference: a federation vote):
  `sub_7d10f0(sender, action, member list)` files it in the SENDER's table A (+0x1df8: array +0x1e00, count +0x1e0c,
  48-byte entries), key low half = sender id. TODO(RE): what table A rows are in practice; never seen one live.
- The answer command finds the country from the key's low half and scans that country's table B. Nothing checks who posts
  the answer: with a key from another country's table the game would answer in that country's name.
- "They are currently considering another offer from us" (`sub_a508b0`) scans the table B of the new action's recipient.

Reading: a row in OUR table B with party_b = key_low = us was sent TO us by party_a. So the minister's two rows were, by the
game's own code, Tendor's offers to us; our offers sat in Tendor's table, which the tool does not read. Live facts that fit
and do not prove it: the bridge log shows no `diplo_answer` on 2026-12-14, yet by 2211.05 both the embassy and the pact
exist (`list_diplomatic_options` offers action_recall_embassy / action_break_non_aggression_pact), i.e. the AI accepted ours;
`list_diplo_windows` stayed empty, so an AI offer to the player is a notification first, not an open window (`kDiploViewOpen`
only sees the window when it opens). Not verified: an incoming offer seen in the game UI next to its row.

Tool: `_proposal_direction` adds proposer / answerer / direction (to_us, from_us, unknown) / awaiting_us to every row;
`answer_proposal` re-reads the table and refuses, dry run included, any key that is missing or not awaiting_us (static check
`test_answer_proposal_only_answers_what_is_addressed_to_us`). econsum / warsum / war_loop print only the rows to answer.

## 2026-12-14: "list_fleet_upgrades reports upgrades the game then refuses" - the auto-generated design flipped
Minister report (campaign 9): 2212.01.01 list + dry run accepted fleets 3 and 727, fleet 727 ordered (alloys -25.6);
2212.04.01 the real order for fleet 3 was refused with "No upgrades available.".
Verified from the autosaves (own ships, `ships.<id>.ship_design_implementation = {design, upgrade}` + ship sections):
- 2211.07.01: all 12 corvettes on design 33556250 (CORVETTE_MID_S2PD1: PD + 2 red lasers), upgrade = none.
- 2212.01.01: same design, upgrade = 67110540 = CORVETTE_MID_S3 (three red lasers, no PD). A sidegrade proposed by the
  game's auto-designer (`auto_gen_design=yes`), not new tech.
- 2212.05.23 dump / 2212.07.01: all 12 on design 67110787, which has exactly the parts of 33556250; the ships' own
  sections and weapons never changed. Fleet 3 got no order in between (order counter unchanged, no bridge op).
  2212.07.01: upgrade = 67110626 (blue lasers, afterburner): a real upgrade.
- So the list was right when it was taken (list and order call the same game validator); the game re-issued the
  auto-generated design under a new id with the old parts and re-pointed the ships to it, which removed the upgrade.
Not explained: what the game did with fleet 727's accepted upgrade order (25.6 alloys paid, ships still S2PD1 in July;
refund not checked). Static-only guess: the refit applies the `upgrade` design current at refit time.
Tool change: `list_fleet_upgrades` rows carry `changes` (per current -> upgrade design: ships, parts removed / added,
from the snapshot) and the note says to dry-run right before ordering. Design ids = slot + generation in the high
bits (33556250 = 0x2000000 + 1818, 67110787 = 0x4000000 + 1923): not ordered by time.
Open: `query_gamestate ships.<id>` is refused by the fog filter for our own ships. (Fixed 2026-12-22, gap 2373.08.)

## 2026-12-14: proposal direction rule verified live; a decline is confirmed by the row leaving the table
Verified live (minister, campaign 9, 2212.08.25): two rows appeared in our list "b" with state 1, party_a 1 (League
Tendor) / party_b 0 (us), for actions we had never sent (action_form_defensive_pact vtbl_rva 0x25a8010, key
68719476736; action_form_migration_pact vtbl_rva 0x25a8a00, key 73014444032). So a proposal is filed with the
recipient and `direction: to_us` / `awaiting_us` is right. Accept (migration pact) -> pacts gained migration_access;
decline (defensive pact) -> nothing in the save comparison, the row is gone from the next `diplo_pending`.
Tool change: `answer_proposal` polls `diplo_pending` (up to ~1 s) after posting and returns `answered`; when the row
left, the write wrapper reports `confirmed: true` with that as the note instead of the "game may have refused" warning
(`read_back_confirmed` marker in `_with_confirmation`, usable by other actions that read their own effect back).
Also seen: `wait_month.py` stops with "STALLED: date frozen 15 s" when an event popup auto-pauses the game - as designed.

## 2026-12-14: starbase slots with a queued construction (list_starbase_options / starbase_build)
Verified on campaign 9 (2213.01): the minister's second Ysum anchorage (ordered 2212.04) was in the save as
`construction.item_mgr.items.<id>.buildable_starbase_module = {starbase_module, slot, starbase}` with `progress 90 /
progress_needed 180`, `resources = {alloys 50}`; buildings use `buildable_starbase_building {starbase_building, slot,
starbase}`, upgrades `buildable_starbase_upgrade {starbase_upgrade, starbase}`. The starbase entry's `modules` only lists
finished ones, so the tool showed slot 1 as free, with no options: the game's dry run answers every module with
"... Slot has already a queued construction." The same refusal text carries the cost shortfall and "Failed potential
check" / "Failed fit check", so "starts with 'not enough resources'" is not "affordable later": 58 modules were counted
as unaffordable. Now `under_construction` per starbase (kind, type, slot, progress, days_left), queued slots are not
free, `*_unaffordable_count` counts resource-only refusals, and `starbase_build` refuses a queued slot in Python with
the progress. Unit test `tests/unit/test_starbase_queue.py`.

## 2026-12-14: an outpost is paid in alloys too; a queued one is dropped for either resource
Minister, campaign 9. 2213.12.01 `outpost append` (Eliathion) answered ok with a payment note about influence only (90
against 75). The same tick 275 alloys went into `starbase_build` (300 -> 25). When the constructor finished Guram the
Eliathion order vanished: fleet idle on 2214.03.01, influence untouched. Re-ordered non-append: `stockpile alloys -89.9`,
`stockpile influence -75.0` (verified in the action's `changes`).
- Cost source: `common/ship_sizes/00_starbases.txt` `starbase_outpost` `resources.cost.alloys = @outpost_cost`
  (`scripted_variables/03_scripted_variables_ships.txt`: 100), category `starbases`; 89.9 charged = a cost modifier of
  ours. Influence = defines `EXPANSION_COST_BASE` plus distance. Bio-ship / machine variants exist in the file; not handled.
- `actions_alerts.outpost_price(s)`: a just-paid outpost order in the snapshot, else civilian_orders.json `_price`
  (last paid one: here influence 75, alloys 90), else the two file values. `queued_build_costs` uses the same fallback.
- `outpost append` `payment`: `this_outpost_cost`, `queue_total_cost` (whole constructor queue + this order), `stock`,
  `net_per_month`; `queue_payment_warning` names every short resource.
- Every write action checked against the save (`_with_confirmation`, paused game only): when it lowered a stockpile that
  the queued construction orders now cannot pay, the result carries `queued_orders_warning`. It comes after the spend
  (the generic wrapper does not know costs beforehand): the minister can still buy the resource or cancel before unpausing.
- Built and unit-tested (tests/unit/test_outpost_alloys.py).

## 2026-12-14: load_game "crash" that was not one; queued station prices; stale queued build orders
Verified (Windows event log, bridge log, process list):
- load_game #1 at 19:03:51 (pid 34848) ended with "game process exited" and `crash_dump: stellaris_20261203_011636`.
  That folder was eleven days old: the code took the newest folder under `crashes/` whatever its age. No crash folder
  was written for this launch, the bridge log has no "detached (process exit)" line, the only record is a Windows
  `AppHangTransient` at 19:06:25 (window not responding in the loading screen). So the process was closed or killed from
  outside while loading; who did it is not known. Fix: `_crash_folder_since(t0)` names a folder only when it is newer
  than this launch, and the error text says which of the two cases it is.
- A Windows "Application Error" record (stellaris.exe, ntdll.dll, 0xc0000005, offset 0x1a12d) is written a few seconds
  after launch on most launches, healthy ones included (pid 35020: record 19:07:16, still running long after; pid 34848
  logged for 26 s after its record). About 20 such records in 12 days. It is not fatal and is not evidence of a crash.
  Origin unknown (TODO: not investigated; the 14:09 launch that day had none).
- `load_game` clears `civilian_orders.json`, which held the last paid price per station class (`_price`). After the
  reload only a mining station had started, so two queued research stations were unpriced and the queued-cost warning
  went from minerals 800 to 600. Fix: mining / research stations fall back to `@civilian_station_cost`
  (`common/scripted_variables/03_scripted_variables_ships.txt`, 100; used by ship sizes mining_station and
  research_station in the branch `country_uses_bio_ships = no`; bio ships pay food x `@mineral_to_food_cost_ratio`),
  marked estimated; the text now says how many orders have no price. Checked on the 2215.03.03 dump: 5 orders,
  minerals 500, 0 unpriced, research priced from the file.
Unit-tested only (no stale order was in the queue any more when I looked):
- `queued_build_costs` leaves out and lists (`stale`) queued orders the game cannot build: target planet already has
  `shipclass_orbital_station` (planet 4349 Kehines IIa = station 867 while fleet 409 still had it queued, minister
  report), or the same planet is being built / queued earlier by any constructor. Surfaced by `stale_build_orders` in
  game_alerts (`queued_build_cannot_be_built`), idle_report and the per-turn construction block. Whether the game
  charges or silently drops such an order when its turn comes was not observed.
Not built: cancelling one queued fleet order (the UI has no such command either: the queue is replaced by a new
non-append order), and the refusal "This Ship is already performing this order" for an identical re-post is the game's
own validator text.

## 2026-12-14: launch_agenda / set_agenda came back confirmed=false although they worked
Minister, 2215.03.03: both orders took effect (live agenda went progress 7381 / cost 7343 / ready 1 -> 0 / 0 / 0 after the
launch; `council_agenda_now` showed the chosen key after the set) but the before/after save comparison reported no
change, because the council agenda is not among the compared facts. Fix: both actions set `read_back_confirmed` from the
read they already do. launch = pipe op `agenda_state` polled up to 1.5 s, claimed only when `ready` went 1 -> 0 (result
carries `before` / `after`); set = the fresh dump's `government.council_agenda` equals the requested key (text says so when
the dump taken before the order already showed it). No claim when the read does not show it.
Unit-tested only (`tests/unit/test_agenda_confirm.py`); the next live launch / set is the first real check.

## 2026-12-14: station targets already in a constructor queue were offered as unbuilt
Minister, 2215.06.03: tick.py's STATIONS line listed planet 4856 although fleet 409 had it queued. The game's build dry
run (`fleet_target_order` build) accepts a planet that is already in a queue, so `list_station_targets` kept it.
Fix: `actions_alerts.station_orders_by_planet(s)` (save: constructor `current_order` = building, `order` = queued,
classes mining / research station); `list_station_targets` rows carry `ordered` {fleet_id, fleet, state, order_id} plus
`free_targets` / `already_ordered`; `build_station` returns `duplicate_warning` (a warning, not a refusal: what the game
does with a duplicate is still unknown); tick.py leaves ordered targets out of the unbuilt line and counts them.
Same report, verified by the minister live: outpost `payment` + `queue_payment_warning` matched its own count (7 queued
stations x 100 minerals = 700; orders in progress not counted). Influence showed 75 where the game had asked 76 on
2215.03.03: one point of difference, unexplained.
Live check after the merge (2215.07.01, read-only dry runs): `list_station_targets` returned 0 targets, and
`build_station {fleet 2, planet 4856, append, dry_run}` was refused by the game with "Another Ship is performing or has
finished performing this order." while the save showed 4856 queued on fleet 409 (`duplicate_warning` named it). So the
game does refuse a duplicate at least sometimes; why the minister's tick on 2215.06.03 still listed 4856 is not
explained (TODO(RE): when the game registers a queued order as claimed). The `ordered` mark covers the cases it lets through.
The `ordered` row itself has not been seen live yet (nothing was listed); the duplicate warning has.

## 2026-12-14: popups carry the description and option tooltips; ordered stations counted from the orders
Minister gaps, game date 2215.08-09 (situation.5 "The Mysterious Labyrinth", player_event_id 81).
- `events_db.get()` now returns `desc` (or `desc_variants` = [{text, conditional}] when the event has several `desc = {
  text = ... trigger = {...} }` blocks; the window shows the one whose trigger holds) and per option `tooltip` (list) and
  `effects_shown`. `list_popups` rows and the watcher's `event_popup` line pass them on (watcher desc cut at 700 chars).
- Option tooltip sources, static only (read from the game files, the window itself not compared by me):
  1. `<option name>.tooltip` localisation key when it exists. `situation.5.A.tooltip` ("This Approach will cost 5 Energy a
     month.") is named by no script under `events/` or `common/`, so the game must look the key up by convention.
  2. every `custom_tooltip` of the option outside `hidden_effect` and outside `trigger` / `allow` (those are fail texts);
     one inside if / else / random_list is prefixed "(conditional)".
- `effects_shown` = the option's script without hidden_effect / icon / ai_chance / trigger, one line, capped at 500 chars.
  It is the script the window's effect summary is generated from, not the game's own wording. `[Root.GetName]`-style
  commands in texts are left unresolved (scope unknown outside the game).
- Bug found on the way (verified on the live files): `parse_bytes` is the save-dump parser and knows no comments, so
  `name = situation.5.A #investigate it` gave the option the bare values `#investigate`, `it`, and a commented-out effect
  counted as a real one (also for the danger check). `events_db._strip_comments` removes them (quote-aware) before the
  parse. All 10741 indexed ids: same 259 non-event ids unparsed before and after, 0 errors.
- `list_station_targets`: the game's dry run usually refuses a planet a constructor has claimed, so those never reached
  `targets` and `already_ordered` said 0 with 8 stations on order (2215.09.01). New `stations_ordered` = {building,
  queued, total, planets:[{planet_id, name, fleet_id, fleet, state, order_id}]} comes from the fleets' orders;
  `already_ordered` = its total; `free_targets` = targets without `ordered`. tick.py prints "on order: N building + M queued".

## 2026-12-14: script comments were parsed as data; list_situations shows the planet and what each approach costs
Verified (unit tests, old-vs-new parse over the 31 game folders the actions read, live read of situation 16777217 at
2217.08.13, 81 read-only actions run on the live game):
- `clausewitz.parse_bytes` does not know `#` comments. Every reader of game script files now goes through
  `clausewitz.parse_script` (= `strip_comments` + `parse_bytes`; a `#` inside quotes is kept). Before: `name = x #note`
  gave bare values `#note`, a commented-out entry (`# holding_toxic_bath = { ... }`) was listed as real, and a comment
  ahead of an entry could swallow it (`building_lifecrypt_hive_mind_1`, `holding_knight_commandery`, ... were missing).
  Static check `test_game_script_files_are_parsed_without_their_comments`. Save files and dumps have no comments and
  keep `parse_bytes`.
- `list_situations`: `target` (planet id / name / system / ours or not, from the save's situation target), stage key and
  the progress it ends at, per approach `offered` (its `potential`, decided from the situation flags in the save),
  `tooltip`, `upkeep` per month (resource blocks whose trigger holds; undecided ones in `upkeep_unknown` with their
  condition), `monthly_progress`, `modifier`. `set_situation_approach` refuses an approach the window does not list.
  Fair play: only texts and numbers the situation window shows; `on_fail` / `on_complete` give the tooltip keys the
  window shows, never the hidden effects.
- `list_popups`: several `desc = { text trigger }` variants. Each now carries `when` (its trigger as script). When
  every trigger only asks for the owner's empire kind (`is_regular_empire` / `is_hive_empire` / `is_machine_empire` /
  `is_gestalt`, read from common/scripted_triggers) and exactly one holds for our authority, `desc` is that text and
  the variants are dropped; anything else stays listed, undecided.
- Tool-maker mistake, same day: a sweep "every action without the 会改动游戏 marker and without required arguments"
  ran `close_start_screen`, which posts RETURN to the game window, on the campaign in progress (19:48, no event popup
  and no diplomacy window open then, so most likely nothing happened). The action is now marked as a write; static
  check `test_actions_that_press_keys_or_click_are_marked`. A sweep of live actions must start from an explicit list.

## 2026-12-14: event description variants are picked by evaluating their triggers for our country
Verified read-only against the live dump (campaign 9, UNE) and by unit tests; not yet seen through the live
`list_popups` with a popup open.
- An event's `desc = { trigger = { ... } text = key }` blocks are alternatives; the UI shows the one whose trigger
  holds. The old kind-only regex could not decide `situation.15` (four variants keyed on country flags and
  `species_portrait`), so the popup listed every variant.
- `events_db.trigger_holds(trig, facts, root_is_country)` is a three-valued (True / False / None = unknown),
  non-recursive evaluator (explicit frame stack, depth 24, 4000 steps). It knows AND / OR / NOT / NOR / NAND,
  `owner = { }` (switches to country scope), scripted triggers used as `name = yes|no` (expanded from
  `common/scripted_triggers/*.txt`, 1812 of them, parsed once in 0.05 s) and these leaves: `is_regular_empire`,
  `is_hive_empire`, `is_machine_empire`, `is_gestalt`, `has_country_flag`, `has_authority`, `species_portrait`.
  Country facts count only at the root of a `country_event` or inside `owner`; any other scope or leaf is unknown.
- `events_db.country_facts(country, species_db)` reads kind, authority, the country `flags` block and the founder
  species portrait from the save. A country without a `flags` block gives flags = unknown, not "no flags".
- `pick_desc` answers only when every variant is decided and exactly one is True; otherwise the caller keeps the
  old behaviour (all variants listed). Conservative on purpose: a wrong description is worse than a long one.
- Coverage for our country: 1041 events have several variants, 273 are decided. Leaves that most often leave a
  variant undecided: `has_government` 530, `has_ethic` 302, `has_valid_civic` 170, `owner_species` 96,
  `has_origin` 95. Ethics / civics / origin are in the save and could be added the same way.
- `tools/watch_events.py` uses the same picker with facts from the dump on disk (0.25 s); it falls back to the
  joined variants when the dump cannot be read.

## 2026-12-15: popup text - bracket commands, description variants by civic / ship controller, capital, speed
Verified on the 2223.09.01 dump (read-only) and by unit tests (`tests/unit/test_popup_text.py`, 21). No popup was
open afterwards, so nothing here has been seen on a live popup yet.
- Bracket commands in event text (`[This.Capital.GetName]`, `[This.GetRulerName]`, `[Root.GetResearchers]`, ...) are
  resolved in Python from the snapshot and the game's `scripted_loc` files (`events_db.TextScope`, `scripted_text`).
  A command we cannot decide stays in the text as written; nothing is guessed. Still unresolved: `GetHomeWorldName`,
  `GetAllianceName`, `GetSirMadam` (not investigated).
- `country.capital` in the save is the capital's **colony id**, not a planet id: go through `_colony_to_planet()`.
  Only our own country's capital is named.
- Description picker (`pick_desc` / `trigger_holds`): `has_civic` reads `government.civics`; `has_valid_civic` can only
  be decided when the civic is absent (False) - "valid" needs the civic's own potential, so present = unknown.
  At a `ship_event` / `fleet_event` root, `controller = { }` is our country (the popup is ours, so the ship is ours);
  at any other non-country root it stays undecided. Now decided on real data: `country.1150`, `first_contact.1`
  (variant 1 of 8), `apoc.1`, `situation.15`.
- `scripted_loc` lookup: an index name -> comment-stripped `defined_text` bytes, one block parsed on demand
  (1400 names, 7 defined twice = left undecided). Building the index takes 0.04 s; parsing every file took 2.4 s,
  which the event watcher paid on each run.
- Fixed tools (`server.py`): every `*_id` parameter is `str | int`. A JSON number for `fleet_id` was refused by the MCP
  layer itself ("Input should be a valid string") before our code ran. `server.py` is not hot-reloaded: live after the
  next MCP server restart. Static check `test_fixed_tools_accept_an_id_as_a_number`.

## 2026-12-17: shell app (game + chat in one frame); first-contact popup text; pre-communications names; outpost price
Shell app (`app/`, Electron 45.8.1, started with `app\start.cmd`; verified live from the worktree, game at the main menu):
- One frameless window titled `Stellaris Minister` = a 34 px strip + a `WebContentsView` (partition `persist:claude`,
  user data in `~/.stellaris_mcp/shell`) on `https://claude.ai/code`. The game is NOT embedded: a parent / owner link
  ties the two input queues together (a stalled game would freeze typing). The app spawns
  `tools/window_dock.py --chat-hwnd <its hwnd>`; that dock replaces a running one (`take_over`: stop event + mutex),
  lives exactly as long as the app window (`wl.dock_continues`), waits through game restarts and hands the game back
  as an ordinary window when the app closes. `window_dock.py --plan` prints work area / game size / chat rect as JSON.
- Electron 45 has no npm install script: after `npm install` the binary comes from `node node_modules/electron/install.js`.
- Cold start: the game can create its real window WITH a title bar when the launcher placed the loading window too
  early. The dock now strips it (`strip_returned_caption`: caption present and client size == render size), same
  call as the launcher's, client size unchanged. Verified once on a cold start.
- The minister session is visible in that pane only with Remote Control on for it (needs the user's yes).
- Not tested: the strip's "start game" button.

First-contact popups (`events_db.py`, save of 2224): the event scope is `{ type=first_contact id=N }`;
`first_contacts.contacts[N]` = `{ owner country name leader ... }`. Links resolved for OUR contact only: `owner`,
`contactcountry` (the country once met, otherwise the contact's own name, e.g. "Lambda Aliens"), `leader` (our envoy).
Leader pronoun commands (GetHerHis / GetSheHe / GetHimHer / ..., `...Cap` variants) are rendered for male / female in
English only; other genders and languages stay unresolved (not known, not guessed). Not verified against the game's
exact rendered ContactCountry text.

Pre-communications empires (`gamestate.py`, save of 2224.01.01): a relation of ours with `contact=yes`, no
`communications=yes` and `pre_communications_name = { key="Werewolves" }` is an empire the game still lists under that
alias. Under fog the parsed country's `name` / `adjective` are replaced by the alias in the section itself, the id is
dropped from `known_country_ids()` (no diplomacy / intel), `list_countries` shows a stub row
(`communications: false`) and `diplomacy()` gives no power bucket. Real-save run: `pre = {'16777221'}`. Primitives
carry the same fields; what the UI calls them before communications is not verified, so they are left untouched.

Outpost influence price: `EXPANSION_COST_BASE = 75` is a base, not a floor. 2224.01 the game charged 60 (dry run
"Lacking 10" at 50 influence, accepted at 62) where the alert said "at least 75": cost modifiers
(`country_starbase_influence_cost_mult`) lower it, distance raises it. The alert now says "about N [estimate]" and
points at the dry run; payment key `outpost_cost_floor` renamed `outpost_cost_base`. TODO: exact price from a
`trigger check_modifier_value` probe of that modifier (new narrow whitelist line in `console.py`, like the leader
caps); needs a loaded game to verify, float thresholds untested. Distance: solved 2026-12-18, see below.

## 2026-12-17: shell app layout is pinned (the pair drifted off-screen)
Seen (user screenshot + measured twice): app window at (1327,302,2767,1694), game at (-673,0,1327,1392) on a
3440x1392 work area. Cause, from the code (the triggering move itself was not observed): `Dock.glue()` used
`dock_plan`, whose two rules "game moved -> chat follows" and "chat moved -> game goes beside it" are meant for
two free windows; the app's strip was a drag region, so any move of either window carried the pair along and
nothing brought it back. Fix: with `--chat-hwnd` the dock uses `window_layout.pinned_plan` (game at the work
area's left / top with its own size, chat = `chat_rect_for`; nothing moves while the left button is down) and the
strip has no drag region. The two-window dock (`launch_game.py` without the app) keeps `dock_plan`.
Embedding the game as a child window (SetParent) stays untried: it would attach the game's input queue to the
app's (documented Windows behaviour for cross-process parent/owner links), so a stalled game main thread
(~0.3 s per console command, autosaves, loads) would stall typing in the chat.

## 2026-12-17: a state dump right after a save makes the game drop the save
Verified (probe on the live game, one run per case, scratch save names, deleted afterwards). The save function
(`kSaveGameCall`, returns 0 = started, a background task writes the file ~0.6-0.8 s later) and `debug_dumpgamestate`
share the save task manager:
- save alone -> file after 0.8 s; save + dump at +0.63 s -> file after 0.6 s; save + dump at +0.28 s -> no file in 25 s.
- The failed `save_game minister_c9` of 2026-12-15 00:18:28.596 had a dump from another client 0.37 s later (bridge
  log); a call on 2026-12-14 20:32:12 has the same shape. The game says nothing: no error.log line, return value 0.
Fix (Python only): `save_guard.py` = marker file `<user dir>/mcp_save_in_flight` written by `save_game` before the
request and removed when the file is on disk (stale after 20 s); `console.exec_lines` waits on it before any batch
that contains a dump (every process: MCP servers, minister scripts, event watcher). `save_game` asks again when no
file shows up within 8 s (3 requests) and returns `attempts`. Static check: the dump command is only sent from
`console.py`. Not checked: whether a save requested right after a dump breaks the dump.

## 2026-12-17: shell app - game lock with a glow, mute, hidden when the user is away, two-session sidebar
Verified live (passive checks, nothing activated, minister's game untouched) unless marked otherwise.
- **Lock** (`app/overlay.*`, `app/main.js` `placeOverlay` / `setLocked`): a frameless, non-focusable, transparent
  Electron window sits exactly on the game rect the dock reports; it draws a border glow and one pill
  ("Minister is playing" + **Take control**). While locked the overlay swallows the mouse; Take control (or the
  strip's Lock button) drops it; it locks again when the user goes back to the chat. Checked: `WindowFromPoint` at
  the game's centre and two corners belongs to `electron.exe`, the foreground window did not change.
  Known gap: Alt-Tab to the game still lets the *keyboard* through (the lock is a mouse lock).
- **Dock state file** `%LOCALAPPDATA%\stellaris_mcp\dock_state.json` `{"mode": docked|hidden|free|off, "game": [l,t,r,b]}`
  written by `tools/window_dock.py`, polled by the app every 200 ms to place the overlay.
- **Hidden when away** (`window_layout.dock_mode(away=...)`, `Dock.user_away`): once the foreground window belongs to
  neither the shell nor the game, the game window is hidden (SW_HIDE, no resize, no activation). The simulation keeps
  running while hidden (2225.04.19 -> 05.23 in 12 s hidden); pipe commands are unaffected; posted keys still reach a
  hidden window. Only mouse clicks need pixels on screen.
- **Hold** (`keyboard.hold_shown(seconds)` / `hold_left` -> `%LOCALAPPDATA%\stellaris_mcp\dock_hold.json`): a tool that
  must click (today only `game_ui.new_game_from_menu`) asks the dock to keep the game shown while the user is away,
  `wait_shown` for it, and releases with `hold_shown(0)` in `finally`. Checked: shown docked 0.1 s after the hold,
  hidden again 0.05 s after the release, focus unchanged throughout.
- **Hidden-window lookup**: `keyboard.find_game_window` used to require a visible, titled window and returned None for a
  hidden game. `pick_game_window` prefers shown+titled and, for stellaris.exe only, falls back to the hidden
  `SDL_app` window (`tests/unit/test_game_window.py`).
- **Mute** (`tools/game_audio.py status|mute|unmute|toggle`): per-program mute in the Windows mixer through Core Audio
  (ctypes, documented COM vtable order, no new package). Nothing in the game or the campaign changes. The strip's
  Mute button calls it. Round trip checked (false -> true -> false).
- **Sidebar**: the chat page's session rows are `a[href^="/code/session_"]` inside `li`; `filterSessions` hides every
  row whose title is not "Prime Minister" or "Tooling" and leaves the nav rows alone (probe: 2 hidden, nav kept).
  A session only appears there with Remote Control on; "Tooling" is off, so only the minister shows today.
- Not checked by eye: how the glow looks. Test runs use `STELLARIS_SHELL_INACTIVE=1` (window shown without activation).

## 2026-12-17: localisation loader dropped lines with a trailing comment; watchlist_add free-text check
- Verified against the 4.6.2 English files: 1261 of ~155k `key:N "text"` lines end with `# comment` after the closing
  quote (` Society_Name:0 "Society" #Like a group of people, not the research`). `localisation._LINE` wanted end of
  line right after the quote, so those keys never loaded and names built from them showed the raw key
  ('Inari Society_Name' for a pre-FTL country). Another 60 keys contain an apostrophe (`NAME_Jackson's_Planet`).
  Now: key = anything but whitespace, `#`, `"`, `:`; text runs to the last quote followed by nothing or a comment.
  After the fix 0 key lines are dropped and no loaded text contains `" #` (no comment swallowed into a text).
- `watchlist_add` with a free-text `check` crashed on `check['check']`. A string is now a plain reminder (folded into
  the note, not evaluated); a dict without a known kind is refused with the list of kinds.
- Tests: `tests/unit/test_localisation_lines.py`, `tests/unit/test_watchlist_add.py`.
- Same day: a localisation text can be a bare reference to another line
  (`NAME_Lone_Defender_country:0 "$NAME_Lone_Defender_planet$"`). `render` now follows `$KEY$` that is not one of the
  name's variables, at most `_MAX_DEPTH` passes (a cycle ends with the reference left in).

## 2026-12-17: starbase queue cancel, capacity refusal, what over-capacity really costs
Minister 2226: `starbase_build kind=upgrade` on outpost 252 went through at 5/4 capacity (the warning came after the order)
and nothing could take it back.
- `starbase_queue_cancel {starbase_id, item_id, dry_run}`: Python only. The native `queue_item` op takes any
  construction item id (save `construction.item_mgr.items` key), so the planet-queue remove command serves the starbase
  queue too (same row widget, see "Planet queues only" above). Python checks that the item is a
  `buildable_starbase_module / _building / _upgrade` of one of OUR starbases and of the named one.
  `list_starbase_options` `under_construction` rows now carry `item_id` and `cost`.
- `starbase_build` upgrade of an outpost is refused in Python BEFORE the pipe request when used + queued outpost
  upgrades + 1 > limit (dry run too); `allow_over_capacity=true` sends it and keeps the warning. An upgrade of a
  starport or higher does not change the count and is not checked. `list_starbase_options` returns
  `starbase_capacity {used, limit, queued_from_outpost, free}` at the top.
- Penalty, from the game files (4.6.2 `common/static_modifiers/00_static_modifiers.txt`):
  `over_starbase_capacity = { starbases_upkeep_mult = 0.25 }` = starbase upkeep (energy), NOT influence as our alert and
  warning texts said. How the engine scales it per starbase over the limit is not in the script files: TODO(RE),
  unverified. Text lives in `actions_fleets.OVER_CAPACITY_NOTE`.
- Verified: unit tests `tests/unit/test_starbase_queue.py` (7 new). Live: see the dry run recorded below / in git log.

## 2026-12-17: build_station on a target the same constructor already holds
- Verified by dry run (campaign 9, 2227.01.22, fleet 409 with planet 1166 queued): `fleet_target_order build` is refused
  "This Ship is already performing this order." with append false and with append true; `fleet_move` (non-append) to the
  same planet and to the planet of the ship's current build order (1156) is accepted.
- Minister, 2224.10.03 (live): a non-append order to a target the ship did not hold replaced the queue; the held targets
  then appended fine. So the identical-order check runs before the queue is replaced.
- `build_station` without append now does the UI's two commands when it meets that refusal: non-append `fleet_move` to
  the planet, then the build with append (retried up to 8 x 0.25 s while the refusal persists: a posted command runs on
  the game's next frame). A build in progress is restarted only with `replace_current: true`. Dry run checks the move
  only. Built and unit-tested; the live two-step is NOT yet verified (it changes the minister's game), and whether a
  cancelled in-progress station refunds its cost is not observed.
- Not handled: the same refusal for outposts, observation posts and survey orders.

## 2026-12-17: popup options with several names; `exists = event_target:` in a description trigger
- An event option's `name` has the same two shapes as `desc`: a key, or several `name = { trigger = {..} text = key }`
  blocks (first_contact.15: xenophile / xenophobe / neither). `events_db.get()` read only the single shape, so such an
  option came back with key and text None and nothing else (minister, 2227). Now: `name_variants` (key, text,
  conditional, when); `pick_option_name` decides with the rule of `pick_desc` (every trigger decided, exactly one
  holds); the picked name's own `<key>.tooltip` text, when the files have one, leads the option's tooltip list.
- `exists = event_target:<name>` in a variant's trigger asks the popup, not the current scope. Decided from the
  popup's saved targets (`TextScope.targets`, the `saved_event_target` entries along the player_event `from` chain):
  saved there -> True; neither there nor in the save's top-level `saved_event_target` -> False; only global, or the
  popup's scope not read -> undecided (whether a global target answers in an event scope was NOT checked in game).
  `events_db.target_facts(facts, ts)` adds both name sets; `_popup_view` and `watch_events.describe` build the scope
  before picking. The watcher's dump is often older than a popup that has just opened: then all variants are listed,
  `list_popups` (which exports) decides.
- Verified: unit tests only (fake event test.43). Not seen on a live popup yet.
- Shell app: `startDock()` now also spawns `camera_home.py --watch`. Cause of "not focused on the empire": the game
  was already running when the app opened, so `launch_game.py` (the only starter) never ran. Takes effect at the next
  app start; a second watcher exits by itself.

## 2026-12-17: numbered names, missing-in-action fleets, observation-post mission (open)
- **Numbered names (unit-tested, not yet seen live).** A `%SEQ%` name's format (`$ORD$ Fleet`, `Unit $R$`, `Wing $CC$`) uses
  the keys ORD / ORD0 / C / CC / CC0 / CCC / HEX / R. `localisation/english/name_system_l_english.yml` also has lines with
  those very keys: they are the game's number *rules* ("n100+10+...th"), not texts. The follow-references loop resolved
  `$ORD$` to that rule, so the minister saw "n100+10+…th Fleet". `localisation._number_text` now writes the number itself
  (ORD0 / CC0 / HEX count from 0; CC / CC0 two digits, CCC three, HEX three hex digits, R roman) and `_follow` never
  resolves those keys.
- **Missing in action (save 2228.03.04, science fleet 372 after an emergency jump).** The fleet is in no system:
  `movement_manager.coordinate.origin=4294967295`; top level `mia_type=mia_emergency_ftl` (the other value used by the
  alerts is `mia_return_home`); expected return `return_date` (NOT `movement_manager.path.date`, corrected 2026-12-18); the system it returns to
  `movement_manager.target.coordinate.origin`. The start date is not in the save. `mia_type` stays in the save after the
  fleet is back, and a normal jump is in no system either: see "missing or only jumping" (2026-12-18). `fleets_of` rows carry `mia {type, what, back_on, returns_to}`;
  `fleet_orders` passes it on with a warning; econsum no longer lists such a ship as stuck and prints MISSING IN ACTION.
- **Observation-post mission: reading is there, setting is TODO(RE).** `list_primitives` shows each post's
  `mission.mission`. The setter is a player command that is not in `docs/command_catalog.md` under any telling name
  (the binary has no RTTI; strings found: `observation_station_window`, `observation_station_missions`; `set_mission` is
  the script effect, which is not the command layer). To find it: record PostCommand while the mission is changed once in
  the UI, on a test game, not on the campaign.

## 2026-12-18: the galaxy map slides to a corner while nobody touches the game (mouse left on the window edge)

- **Measured (campaign 9, paused, cursor over the chat right of the game, and also under another window):** after every
  re-frame the camera moved at a constant about -340 x / +84 y units per second and reached the corner (-1000, 1000)
  in 5 s (`camera_frame` samples). The camera watcher re-frames once per away episode, so the view stayed there.
- **Cause (fits every sample; SDL's behaviour is from its public source, not read out of the game binary):** SDL is
  linked statically (window class `SDL_app`). On `WM_MOUSELEAVE` it sets its mouse position to the real cursor clamped
  to the window, a point on the window edge, and the game edge-scrolls on that position for as long as the cursor is
  away, also in the background and after every posted click (the parked cursor jumps back = another leave). A posted
  `WM_MOUSEMOVE` alone does not last: SDL asks for leave tracking again and Windows answers with a leave at once.
- **Fix (`native/src/mainthread.cpp`, `park_mouse`):** the window hook lets SDL handle the leave, then hands the original
  window procedure one `WM_MOUSEMOVE` at the client centre and drops the leave that echoes back. A leave while a mouse
  button is down is passed through untouched (drag). When the subclass is installed with the cursor already away
  (game start, hot reload) one `WM_MOUSELEAVE` is posted so the same path runs.
- **Verified live:** before the fix -558,779 -> -1000,1000 in 4 s; with the fix -174,629 -> -174,629 over 15 s directly
  after a hot reload and over 10 s after a posted move, cursor right of the game the whole time. Health check 42 pass.
  Not verified: the path after a real posted click (`game_ui.click`), not run because it would touch the campaign.
- Static check: `test_mouse_is_parked_off_the_window_edge_when_it_leaves`.

## 2026-12-18: shipyard queue layout, first-surveyor-only `surveyed_by`, duplicate build orders

- **Shipyard queue (verified on a 2230.02 dump, structure only).** `starbase_mgr.starbases.<id>.shipyard_build_queue` = queue id
  (4294967295 = no shipyard). `construction.queue_mgr.queues.<qid>` = `{type=ships, items={ids in queue order}}`; the `items`
  key is absent when the queue is empty. `construction.item_mgr.items.<id>` = `none` or `{progress, progress_needed, resources,
  buildable_ship {ship_design_implementation {design}, orbitable {starbase}}}`. Action `shipyard_queue` (read-only). Live: Sol
  (starbase 0) empty queue, a starbase without a shipyard says so, a foreign starbase is refused. Row parsing ran on two real
  non-empty ship queues from the dump (keys / progress only). Not seen: one of OUR yards with something queued; any
  `buildable_ship_*` kind other than `buildable_ship` (none in the dump; such an item is listed with its kind only).
- **`surveyed_by` holds only the FIRST surveyor (verified live, 2230.02).** Uzun (167): all 17 bodies name another empire,
  Yeelon (153): 11; for both the game refuses the outpost ("not fully surveyed") and would accept a survey order. So a body
  first surveyed by someone else can still be unsurveyed for us, and the save cannot tell which. `rank_outpost_targets` now
  takes the game's per-system answer as the decider: `survey_complete_per_game`, `first_surveyed_by_other_empire`, and when
  the game says "not complete" while the save shows 0 open bodies, `unsurveyed_planets: 1` with `unsurveyed_is_minimum: true`.
  This narrows the older note that planets another empire surveyed first read "Already surveyed!": true for some, not all.
- **Two ships holding the same build target: the survivor is unknown (TODO(RE)).** The old text named the ship earlier in
  `owned_fleets` as the one that keeps the order; in campaign 9 the game kept the other. `stale_build_orders` now names both
  ships (`other_fleet_id`, `other_state` = building / queued) and predicts nothing unless one of them is already building.
  Unit-tested only; no live duplicate existed to check against.

## 2026-12-18: layered status for the minister and its sub-ministers (tick layers, steward hand-back, reminder diff)
Minister request: a full tick plus the full watchlist reminder on every prompt cost too many input tokens once Sonnet
sub-ministers (steward, colony minister) each read them. Built by two Sonnet agents from a spec, reviewed and run live
(read-only, campaign 9, 2233.02-2233.05) by the tool maker.
- **`tick.py` layers** (`.claude/skills/stellaris-minister/scripts/`, logic in `tick_lib.py`, `econsum.py` is a wrapper that
  still exports `call` / `ROOT` for the nine scripts importing them):
  - no flag = the old full report, now in domain order. Same labels as before; `IDLE REPORT` is split per domain and
    `IDLE civil ships` prints once under science and once under constructors.
  - `--brief` = header, `STOCKS`, `ALERTS n`, a `CHANGES` count and the unread steward-report line.
  - `--domain a,b` = only those sections (`DOMAIN_CALLS` decides which read actions run, so a narrow tick is also cheaper
    on the pipe).
  - `--since last|DATE` = change lines against a stored snapshot (`tick_state.json` in the skill dir, gitignored);
    `--reader NAME` keeps a separate "last" per sub-minister. No snapshot at or before the date = said so, nothing guessed.
  - `--set-floor RES=N|none`, `--floors` = stock floors; a stock under its floor is an alert and shows in `STOCKS`.
- **`steward_report.py`** = the hand-back a sub-minister writes instead of a prose summary: `add order|escalation|note
  "<text>" [--result accepted|refused] [--date] [--who]`, `show [--peek] [--all]`. `show` marks entries read; `--brief`
  shows the unread count (`steward_report.json`, gitignored).
- **Reminder hook** (`tools/watchlist.py`): after the first full reminder in a session only changed or newly due items
  are injected, with one count line for the rest (`parse_reminder`, `diff_reminder`, `dedupe_text`); the state file is
  deleted after a compaction (`compact_hooks.dedupe_state_path`) so the next prompt gets the full text again.
  - The refresh cache and lock were one file in `%TEMP%` for every checkout: a run from a worktree (other
    `watchlist.json`) could feed its text to the minister. Now per checkout (`cache_file`, sha1 of the root path).
  - History key = session id + `agent_id` (`dedupe_key`). The hooks reference documents `agent_id` / `agent_type` on events
    fired inside a subagent; it does NOT say whether a subagent shares the parent's `session_id` or whether
    UserPromptSubmit fires for a subagent's prompt, so both ids go into the key and neither case can eat the other's diff.
- **Known gaps (not built):** the header prints `pause=?` because no read action reports the pause state (the only probe,
  `actions_events._is_paused`, toggles `game_paused` twice = a write); `--since` shows no leader changes; no outpost cost
  in the brief; "no commander" warnings and missing-in-action fleets raise no alert.
- Verified: unit tests (`test_tick_lib.py`, `test_steward_report.py`, `test_watchlist_dedupe_items.py`,
  `test_hook_gating.py`), every flag above run against the live campaign. Not verified: the hook from a real subagent
  prompt (only by test payloads).

## 2026-12-18: paused flag read, status gaps closed, wait_month arguments, parameter hints

Minister-reported gaps after the layered status went live. Paused flag by the tool maker; the rest by Sonnet agents from
specs, diffs reviewed and run read-only on campaign 9 (2234.08.04).
- **Paused flag (`kGamePausedFlag`, 4.6.2).** The console `game_paused` handler (xref of "Toggled paused state to ")
  does `cmp byte ptr [r9+disp32],0; sete sil` with r9 = the in-game idler (`*kInGameIdler`): one byte on the idler,
  1 while paused. The displacement comes from the match (`scan::disp32`, 0x594 on 4.6.2, never hardcoded) and is
  rejected outside 1..0x4000. `lifecycle_status` now carries `paused: true|false|null` (null = not in a game, signature
  missed, unreadable, or a byte that is neither 0 nor 1). `actions_events._is_paused` prefers this read and only falls
  back to the old probe (toggle `game_paused` twice = two writes) when it is null. `tick.py` header prints
  `paused` / `running`, `pause=?` only for null.
- **Outposts in the status.** `fleet_orders` outpost orders carry `system_id`; the facts include `owned_system_ids` and
  `outpost_price {resources, kind, source}` = the best known price of ONE MORE outpost (`base` / `paid_now` /
  `last_paid`), never a per-target price (what a given target will cost is not modelled). The constructors domain prints
  `OUTPOSTS on order` with that label and `affordable now: no|unknown` for queued ones (the price is taken when an order
  starts; a queued order that cannot be paid then vanishes silently), alert `outpost_unaffordable:<system>`.
  `--since` reports `outpost built at <system>` and `queued outpost dropped`.
- **Leaders and commanders.** `--since` lists leaders new / gone / reassigned / council changes and fleet commander
  changes; the fleet domain prints `NO COMMANDER` for military fleets without one, alert `no_commander:<fleet_id>`.
- **`wait_month.py`** takes `N` (months) or `Nd` (days), `--help` prints the usage without touching the clock, anything
  else is refused before the game is unpaused (it used to treat a typo as the default and run the clock).
- **Unknown action parameters** name the closest accepted ones (`_did_you_mean` in `actions_core.py`).
- Verified live (read only): `--brief`, `--domain constructors`, `--since last` (showed `outpost built at Zoldiore`),
  `wait_month.py --help` and a refused bad argument. Unit tests only: the queued-outpost cost text, the unaffordable
  alert, leader and commander change lines.

## 2026-12-18: list_build_options carries each building's jobs and upkeep (definition files, not memory)

Minister gap: it could not tell which buildable building adds jobs. `building_defs.py` reads `common/buildings/*.txt`
(+ `inline_scripts`, `scripted_variables`) and adds to every building row of `list_build_options`: `jobs_added`,
`jobs_conditional`, `upkeep`, `upkeep_conditional`, `adds_jobs` (true / false / "conditional"), `job_info_unresolved`.

- Unit (verified against the UI numbers on planet 239): the `job_*_add` amounts are workforce, **100 = one job slot**
  (`jobs_note` says so in the output). 200 enforcer = 2 jobs.
- Triggers are evaluated three-valued (True / False / unknown) against the player's own country, read from the save:
  `has_authority`, `is_gestalt`, `is_regular_empire`, `is_hive_empire`, `is_machine_empire`, `is_wilderness_empire`
  (origin), `is_fallen_empire*` and `fallen_empire_*` country flags (never true for a player), `has_civic` (in the
  government civics list or not), `has_valid_civic` **negative only**: the game doc says "has a certain civic and its
  validated", so lacking the civic is False, having it stays unknown (validity is not in the save). Every other trigger
  is unknown and the block is reported under `*_conditional` with the trigger text. Nothing is guessed.
- Verified live (read-only, campaign 9, planet 239, 2234): 17 buildings, 15 true / 1 conditional / 1 false, 0 unresolved.
  The one conditional is the soldier building (`has_knights_zone`, `has_modifier = slave_colony`: planet state).
- Known gap (static count): 9 of 515 building definitions put a multiplier on upkeep through a modifier block; those
  rows report the base upkeep only.
- Static check: `_py_recursion` in `test_static_pitfalls.py` used to match bare function names only, so two recursive
  methods of the new module passed. It now follows `self.m()` / `cls.m()` inside one class
  (`test_recursion_scan_sees_methods`). That found 5 older recursive methods (trigger evaluators over script
  definitions in `actions_government.py` and `actions_species.py`, depth = nesting of a definition file): frozen in
  `_KNOWN_RECURSIVE_METHODS`, not converted. New code gets no exemption.

## 2026-12-18: GamePausedFlag confirmed in both states (campaign 9)

Reported by the minister, not read by the tool maker: `lifecycle_status` gave `paused=false`, state `in_game` during a
running `wait_month` in 2234.08 (the steward's reading), and `paused=true` six times with the date unchanged while paused
at 2234.11.03. The tick header's paused / running text was not looked at while running (same flag, different printer).

## 2026-12-18: popups the window hook never sees (first contact) - shown options decided from the event script

- Symptom (minister, popup 202 `first_contact_critters.15`): `list_popups` listed every ethic variant of the option
  and `answer_event` refused without `force`, claiming the popup was opened before the core loaded. First-contact
  windows do not pass the hooked window factory, so the core never records which options the game drew
  (`shown_options` null on the wire; an empty observed list is also sent as null).
- Fix (Python only): when the game gives no list, each option's `trigger` / `allow` is evaluated from the event
  definition for our country (`events_db.option_state`). `list_popups` rows carry `shown_source`: `game` (observed),
  `script` (decided from the definition) or null (undecided). Options the script hides are dropped, undecided ones
  stay listed and marked. `answer_event` refuses a script-hidden index with the reason, accepts a script-shown one
  without `force`, and needs `force` only for an undecided one. The watcher line is built from the same view; the
  core's event and the catch-up row carry no option count or keys, so the watcher fills them from the definition
  (missing that raised KeyError on every live popup; `test_watcher_takes_the_events_the_core_really_sends`).
- Verified: 16 unit tests (`tests/unit/test_popup_shown_fallback.py`); read-only against the 2236.10.01 snapshot,
  UNE (fanatic egalitarian, xenophile): `first_contact_critters.15` -> 4 defined options, only index 3 listed,
  source `script`, matching the game script's NOR materialist / spiritualist / gestalt trigger.
  Not verified: answering such a popup on the live campaign (no write tests on the minister's game).
- Still undecided: anything behind `is_homicidal` (its scripted trigger includes `has_menace_perk`, an unknown leaf)
  and `has_policy_flag`; such options stay listed with both text variants (`action.1` option 0,
  `first_contact.15` option 0).
- TODO(RE): the native route by which first-contact windows are created, so the core can record the real list.

## 2026-12-18: set_research refuses while the area is busy - hint names switch_research
- Minister, 2237.09: `set_research tech_galactic_ambitions` -> accepted false, "this technology cannot be researched now", while
  society was on `tech_space_whale_weapon_1`. This is the game's own rule (the pick validator wants the area idle), not a
  bridge fault; `switch_research` (cancel + pick, pipe op `research_switch`) already covers it and the minister had not found it.
- Verified on 4.6.2: `sig CancelResearch` / `sig ResearchBuilder` 1 hit each; `switch_research {dry_run: true}` ok; the minister
  then did the real switch and the 2237.09.03 dump shows society current = `tech_galactic_ambitions`.
- Change: `actions_reports.research_refusal_hint(research, tech)` (pure, from the snapshot's research block: busy area ->
  names the current tech and `switch_research`; already researching; not an option; idle area -> None, no invented cause).
  `server.py set_research` adds it as `hint` on a refusal only, inside try/except so the refusal is never masked.
  `server.py` is not hot-reloaded: the hint is live from the next MCP server restart. Helper checked against the live dump;
  the refused-call path through the server is covered by unit tests only (not run live: no restart yet).

## 2026-12-18: "build accepts a replacement the listing never offers" is a listing gap, not a loose validator
- Report (minister, 2237): `build` took `building_foundry_1` replacing a luxury residence on Earth although
  `list_build_options` never offered a foundry there.
- Verified live (read-only, Earth = planet 3): the government zone (`zone_default`, zone 171) holds 6 / 6 buildings.
  The native new-slot batch (`build_dry_batch`, no slot argument) accepts 0 of 515 building keys there because the
  zone is full; the same validator called with the building's own slot (`pipe.build_building(..., dry_run=True,
  slot=position)`) accepts 15 types. `building_foundry_1` carries `building_sets = { industrial foundry }` and
  `zone_default` excludes generator / mining / farming sets, not industrial: the UI offers the same replacement.
- Fix (Python only): `list_build_options {planet_id, replace_building_id}` lists what the game accepts on that
  building's slot (~1.6 s for 515 keys, 2 ms each); the normal listing carries `zones` with `buildings_n`,
  `new_options_n` and, for a zone that takes no new building, `replaceable_building_ids` + a hint. `build` and the
  listing share `_replace_target` (capital / `can_demolish = no`, building not on the planet, wrong zone refused).
- Not verified: an actual replacement order through the new listing (the campaign is the minister's; dry run only).

## 2026-12-18: resettle_pops dry run returns a cost preview when the policy forbids resettlement
- Report (minister, campaign 9): under `resettlement_not_allowed` the dry run answered only "Has Policy Resettlement
  Allowed", so the price of a move was unknown until after a policy change that locks for 10 years.
- Game files: cost = sum of the `resettlement_cost` blocks of the pop category whose trigger holds
  (`common/pop_categories/*.txt`, the blocks come through `inline_script = pop_categories/resettlement_costs...`),
  times min(group size, 100) / 100. `@resettlement_energy = 100`, `@resettlement_unity = 10`; the unity block is off
  for the civics corvee_system / machine_ota_updates / hive_subsumed_will. Moving the last pops of a colony adds
  50 influence. Multipliers pop_resettlement_cost_mult / pop_organic_resettlement_cost_mult are NOT applied by the
  tool (not read from the game; the preview says so).
- Fix (Python only): `resettle_pops {dry_run: true}` always carries `preview` (moves, base_cost, target free housing,
  `housing_short_by`, last-pop influence); when the policy forbids it also `blocked_by: policy` and `policy`
  (current option, the `set_policy` arguments, whether the game accepts the change now, consequences). The real
  call under the forbidding policy is still refused before the game is asked.
- Verified live 2239.03.04, read only: Earth worker group 2500 -> 100 moves, 100 energy + 10 unity; civilian group
  9 -> 9 energy + 0.9 unity; `game_accepts_change_now: true`. Not verified: the previewed cost against a real move
  (the campaign is the minister's), and the size of `planet_resettlement_unemployed_mult +1`.

## 2026-12-18: District demolish (`demolish_district`), 4.6.2
Minister gap: a colony could not remove a district level through the tools.
- Signature `kDistrictDemolishUi` (1 hit) sits in the UI's make-and-post helper, the function the DESTROY_DISTRICT_DESC
  confirmation dialog calls with (colony id, district type). `+0x0f` = rel32 of the demolish command's vtable.
- Command object 0x30: standard 0x20 header, `+0x20` u32 **colony id** (not the planet id), `+0x28` pointer to the
  district **type** (the kDistrictDb entry, not an instance). Validate = slot 0x40 `bool(this)` with **no reason
  argument**; it only checks "this colony has a district of this type" and dereferences the type pointer (null crashes).
  It checks neither ownership nor `can_demolish`. Execute (slot 0x48) removes one level. The helper posts a fresh 0x30
  block with PostCommand(obj, 0); the bridge does the same (no object to construct or free).
- The bridge therefore adds what the UI enforces: native side = planet must be ours, type must exist in the district
  database; Python side (`actions_planets._demolish_district`) = colony is ours, the type is built there (level >= 1),
  the type is not `can_demolish = no` in `common/districts` (4.6.2: only `district_crashed_slaver_ship`), the planet is
  not occupied (conservative; whether the UI greys the button under occupation is TODO(RE)).
- One level per call. A real call re-reads the save and reports `level_before` / `level_after` / `demolished`, and
  returns `ok: false` when the level did not move.
- Static only, not established: execute may silently keep the last level of a "protected" district (capital / required
  district: inference from a flag in the removal routine) although validate accepts it; what `[type+8]` is; whether
  demolishing refunds anything. Sister commands seen but not wired: demolish building (vtable in the same family,
  colony id + building instance id + a third id that is probably the country) and downgrade building.
- Verified live 2240.08.03 (paused, dry runs only): `sig DistrictDemolishUi: 1 hit(s)`, `planet build ready: ...
  demolish=1`, health check 43 pass / 0 fail. The game's validator accepts `district_city` on Earth (level 4) and
  rejects a type the colony lacks; the native layer answers "unknown district type" for a key not in the database and
  "no such planet" for a bogus id; the action refuses an absent type and an unknown planet before the game is asked.
  District levels identical before and after the dry runs. NOT verified: a real demolish (the campaign is the
  minister's; first real use should report `level_before` / `level_after`), and the native not-ours refusal on a
  foreign colony.

## 2026-12-18: "stalled" colony ship was a slow one; fleet rows carry the arrival date
- Minister 2240.08.03: colony ship 1924 "did not move for a quarter" in Iswyria (77) with `colonize_planet_order` /
  `orbit_planet_order` for Zoldiore II (4246), and earlier "sat ~2 years in Iram". [verified from the campaign's five
  autosaves + `minister_c9`, read-only] It was never stuck: system 294 (2238.07) -> 352 (2239.01) -> 184 (2239.07) -> 53
  (2240.01) -> 77 (2240.07), and inside 77 from (10.9, -90.6) on 07.01 to the exit lane at (17.4, -155.8) on 08.03 with
  `state = move_wind_up`, `ftl_windup = 138` of `ftl_total_windup = 150`. Sublight speed works out at ~3.4 units / day
  (a system is ~450 units across), so one system takes a quarter or more.
- `movement_manager.path.date` of a MOVING fleet = expected arrival at the end of the whole route: 2240.11.02 in the
  2238.07 save, 2240.11.01 in every save since 2239.01. An idle fleet keeps the date and nodes of an old path
  (constructor 409: `move_idle`, path.date 2243.04.28, 25 nodes), so the date counts only while `state != move_idle`.
  Other fields: `time_since_last_path_update` is NOT days since it last moved (874 on a ship that moved the same month);
  `ftl_windup` counts up to `ftl_total_windup` (150 for a hyperlane jump; unit not measured, TODO(RE)).
- `Snapshot.fleets_of` rows (list_fleets, fleet_orders) now carry `movement` ("flying", "charging hyperlane jump
  (138/150)", or the raw state name for states not seen yet) and, when the date lies ahead, `arrives` +
  `arrives_in_days` (12 x 30-day calendar). Test: tests/unit/test_fleet_arrival.py.

## 2026-12-18: "stalled" fleets were on schedule; the tick now compares positions (verified on autosaves, read-only)
- Campaign-9 autosaves 2239.01 - 2241.01: no fleet of ours stalled. Fleet 2 (construction ship) moved through systems
  53 -> 184 -> 294 -> 121 -> 270 with the arrival date steady at 2241.08.26-28; only its order name changed
  (`build_orbital_station_order` -> `orbit_planet_order`, 2240.01 -> 2240.07). Colony ship 1924 was charging a jump.
- `movement_manager.state` values seen for our fleets: `move_idle`, `move_system`, `move_wind_up`. `coordinate` =
  `{origin, x, y}`; `ftl_windup` / `ftl_total_windup` (150) exist only during wind-up. Every moving fleet changed
  position or wind-up between two samples, so "same position and same charge a month apart" is the stall signature.
- Bug: `fleet_orders` copies named keys and dropped `movement` / `arrives` / `arrives_in_days` (added to `fleets_of`
  in 28bc15b), so tick.py never saw them. Fixed; rows of moving fleets also carry `position: [system_id, x, y]`.
- tick_lib: fleet domain prints `UNDER WAY` (id, name, class, movement, destination, arrival; longest trip first, 8
  shown); `diff_facts` reports "has not moved since <date> although under way" only when the two snapshots are >= 30
  days apart and position + movement text are identical. Not seen live yet (no real stall exists to test against).

## 2026-12-18: starting a special project that needs no ship (`start_special_project`)
- Minister gap: project 6 `AMOEBAS_PACIFICATION_PROJECT` (3000 physics) could not be started; the fleet order answers
  "We don't need a ship to research this project". The Situation Log "Research" button sends its own command.
- Command (static, v4.6.2; layout in the `kSpecialProjectStartCmd` comment in signatures.h): 0x30 bytes, +0x20 country,
  +0x24 project ID, +0x28 int 1, +0x2c bool 0 = exactly what the game's own builder sends (start only, no fleet gets
  an order). Validate slot 0x40 takes no reason argument, so a refusal has no text.
- The validator does not check that the project needs no ship. The action adds it from the definition files
  (`common/special_projects/*.txt`: a non-empty `requirements` block = needs a ship / fleet / leader; 393 of 733) and
  refuses those, unknown definitions and projects that are not open, before the game is asked.
- Save: the country's `events.special_project` keeps finished projects with `status=completed`; `list_special_projects`
  now skips them and carries `needs_ship`, `cost`, `department`.
- Verified live (paused, 2242.05.03, dry runs only): signature 1 hit; "game accepts starting special project 6";
  bogus ID "game rejected starting special project 4294967290"; health check 44 pass / 0 fail.
- NOT verified: the real start (the minister's call), what the validator says when research is already running on it,
  and whether a started shipless project shows `days_left` in the save.

## 2026-12-18: a shipless special project is researched by a research field and suspends its technology

Verified from saves only (92 saves scanned, all countries incl. AI, and campaign 9's autosaves followed 2240.01 - 2242.06);
we have not started one live yet.
- `tech_status.<area>_queue = { { progress= special_project=<id> date= } { progress= technology="tech_x" date= } }`.
  The project is the FIRST item. The technology keeps its place behind it with its progress frozen (tech_ftl_inhibitor
  324.43896 in four consecutive half-year saves; tech_cloning 3066.33 in two) and advances again once the project is gone
  (657.48756 five months later). The project took about the field's whole monthly output (~64 points a month).
- The field is the project definition's `department` minus `_technology`.
- NOT verified: whether `set_research` on that field can put a technology back in front while the project is queued, and
  whether a project's cost is scaled the way technology cost is (difficulty, empire size).
- Code: `gamestate.research_queue(c)` is the one reader of the queues (`Snapshot.research()['current']`, items for a
  project carry `kind: special_project`, `key: special_project:<id>`; a technology behind one carries
  `waiting_behind_special_project`). `list_special_projects` rows carry `in_research`; `start_special_project` refuses a
  project that is already in a queue and returns `research_effect` (area, suspended technology, months at current output);
  `research_advice` reports a project at the front instead of reading it as a technology (it returned tech None before).
- Pitfall met while editing: a helper inserted between `@action(...)` and its `def` silently moves the decorator to the
  helper; `test_action_params_match_signature` catches it.

## 2026-12-18: the repository went public; personal details are refused where they enter (verified)
- Before publication the history was rewritten (fast-export, filter, fast-import): the Windows account name inside old
  blobs became `you`, `.claude/handoff/toolmaker.md` was dropped from every earlier commit. Commit hashes quoted in
  these notes before this date are from the old history: find a commit by its subject (`git log --grep`).
- `tools/check_private.py` is the one definition of "personal": user profile paths with a real name, desktop-app
  session ids and bare UUIDs, mail addresses other than the no-reply ones, common token shapes, the local account name
  and the lines of `.git/info/private_terms.txt`. Modes: `tracked`, `staged`, `message <file>`, `push`, `history [rev]`.
  It runs in `.githooks/pre-commit`, `commit-msg`, `pre-push` (enable per clone: `git config core.hooksPath .githooks`),
  in `tests/unit/test_static_pitfalls.py` and in CI over the full history. Tried: a staged file with a profile path and
  a message with a session id were both refused and HEAD did not move; a push range containing the old handoff file
  was refused; a clean message and an empty range pass.
- Hook commands in `.claude/settings.json` use `$USERPROFILE`: Claude Code on Windows runs hooks through Git Bash
  (observed parent chain python.exe <- bash.exe <- claude.exe); under cmd / PowerShell the same strings fail.
  `.mcp.json` uses `${USERPROFILE}`, expanded by Claude Code in `command` and `env` (`claude mcp list` on a probe file).
- `.githooks/*` is `eol=lf` in `.gitattributes`: with `core.autocrlf=true` a CRLF hook fails under Git for Windows sh.

## 2026-12-18: the galaxy map also slides to the corner while the game is the foreground window and the cursor is off it

- **Measured twice (campaign 9, cursor resting over the chat, 780 px right of the game):** with the game as the
  foreground window `camera_frame` read (-1000, 1000) for 6 s, and a re-frame to (-240, 616) only reached about
  (-827, 965) and stayed there (the glide and the edge scroll in balance). One minute later, same cursor position, another
  program's dialog in the foreground: the same re-frame held (-240, 616) over 5, 5 and 8 s, also after a posted
  `WM_MOUSELEAVE` and a posted `WM_MOUSEMOVE`. So `park_mouse` (previous entry) covers the background case only.
- **How the game got the foreground with nobody clicking it:** a window that had the foreground closed (a test window of
  ours) and Windows activated the next window in z-order, the game. Nothing in the repository activates the game.
- **Cause, inferred, not read from the binary:** while it is active the game (or SDL's mouse capture path) reads the real
  cursor position, which no window message of ours replaces.
- **Not built.** Two ways: the `GetCursorPos` hook (open offer, needs the user's yes), or the core handing the foreground
  to the chat window when the game is activated without a click while the lock is on (the game process is the one
  Windows allows to give the foreground away). Until then: tools of ours never open a visible window, and a recording
  is worthless while the game is the foreground window with the cursor away.

## 2026-12-18: timelapse recorder (`tools/timelapse.py`, `app/timelapse_render.js`)
- **Capture** = `PrintWindow(hwnd, dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)` into a memory bitmap, `StretchBlt` HALFTONE
  down to `--width`, own PNG writer. Works while the game window is covered or not the foreground window; posts nothing,
  activates nothing (static check `test_timelapse_never_activates_moves_or_shows_a_window`). Verified live: foreground
  window unchanged across a recording.
- **Trigger**: by game date (`--every-days`, date from one `effect log` receipt, ~0.3 s of main thread, at most every
  15 s) or by wall clock (`--every-seconds`). In both modes a paused game gets no frames; the pause flag is read with
  the `lifecycle_status` pipe op (one memory read).
- **Pitfall (cost a campaign month)**: the console line `game_paused` with no argument is not a read, it TOGGLES the
  pause. Read the flag with `lifecycle_status`; `test_a_paused_game_gets_no_frames_in_seconds_mode` covers the recorder.
- **Render** = a hidden Electron window (`show: false`) draws the PNGs on a canvas and encodes with `MediaRecorder`
  (mp4 avc1 or webm vp9, whichever the extension asks for); the GIF comes from an own encoder (median-cut palette, LZW)
  in `app/timelapse_page.js`. No ffmpeg, no new download. A worktree has no `app/node_modules`: point
  `STELLARIS_ELECTRON` at the main checkout's `electron.exe`.
- **Pitfall**: `canvas.captureStream()` + `requestFrame()` loses about one frame a second in a hidden window (37 of 40
  frames reached the file at 12 fps, 34 of 40 at 6 fps, mp4 and webm alike). Frames go in through a
  `MediaStreamTrackGenerator` as `VideoFrame`s with their own timestamps instead: 41 samples for 40 pictures (the
  last one is the closing repeat). The render checks itself: frame count read from the container (`stsz` / webm
  blocks), duration, size, and three frames compared in brightness with the pictures they were made from.
- A recording is only as good as the camera: see the entry above (the map slides while the game is the foreground
  window with the cursor off it). `tools/camera_home.py --watch` keeps the territory framed otherwise.

## 2026-12-18: five minister gaps (popups, outposts, month wait)
- **Build orders in the save** (`build_orbital_station_order`, campaign 9, 2247): `in_progress`, `progress`, `cost`,
  `resources`, `can_reach`. No start date, no days left. Observed in live dumps: orders at progress 9 -> 13, 28 and 29
  all with `in_progress=no` and `cost=0`; `in_progress=yes` was never seen. So `building` in a fleet order row =
  `progress > 0 or in_progress`, and `progress` is passed on raw (unit not established, probably days). Verified
  live on the read side only (rows of the player's constructors); nothing was ordered to test it.
- **`check_outpost` without `fleet_id`**: system checks + `cost`, no game dry run (the dry run needs a ship), and a
  `needs_construction_ship` note. Verified live on system 0 (influence 60, alloys 90).
- **`has_menace_perk`** (inside `is_homicidal` / `values_others`, which gate first-contact options): menace perks come
  from crisis levels (`common/crisis_levels`) of a crisis path, and only six ascension perks open one
  (`activate_crisis_progression`: become_the_crisis, behemoths, cosmogenesis, defender_of_the_galaxy_nomads,
  force_of_will, galactic_hyperthermia; nothing else in common/ or events/ uses the effect). **How a save stores a
  perk was never observed** (no dump holds a `menp_` string). Rule: a `menp_` id anywhere in the country block =
  that perk; none found and no crisis-path ascension perk = no perks; none found but such a perk = unknown, the
  option stays undecided. Verified live: `action.1` options [True, True, True] for our country.
- **Popup text**: planet / colony `GetName` and `GetStarName` resolve only for our own planets (fog); what stays
  unresolved is listed in the row's `unresolved`. Unit-tested only: no popup was open to read.
- **Watcher popup line** (`tools/watch_events.py`): options come before the body, the line is cut at 1500 characters
  with the options kept whole. Unit-tested only.
- **`wait_month.py` false stall**: not reproduced (20 live probes). The doubled `game_paused false` / `true` lines in
  the bridge log are the `unpause` / `pause` tool followed by the script's own call, not two scripts. The script now
  stops on the game's pause flag (`lifecycle_status`) after 3 s; a date that does not move while the flag says running
  is called frozen only after 90 s (the date read is an `effect log` receipt and can lag behind a busy main thread).

## 2026-12-18: nine minister gaps (leaders, research ETA, missing ships, popups)
Python only; implemented by a subagent from a spec (first six) and by the tool maker (last three), reviewed and
checked read-only against the live dump of 2250.01 / 2250.04. Nothing native changed.
- **`assign_council` said "not confirmed"** although the seat was filled: the before/after facts had no council
  entry. The leaders fact now carries `|council:<position id>`. Unit-tested only (a write).
- **`list_leaders`**: rows carry `species_id` / `species` / `species_class`; the ruler and councillors are not idle.
  Live: 13 leaders, all Human, none idle.
- **`research_advice` ETA 0**: saved progress can exceed the cost in the tech file (the real cost carries empire-size
  and other modifiers that are not in the save). Then `eta_months` is None with `cost_at_least` and a note; an ETA
  computed from the file cost is marked `eta_is_lower_bound`.
- **Missing ship with a past return date**: `mia.overdue` when `back_on` is before the snapshot date (the save keeps
  the old date until the fleet is back); the tick and the idle report no longer call such a ship idle or scientist-less.
- **`fleet_orders fleet_id=`**: one id or a comma list; unknown ids come back in `not_found`.
- **`answer_event`**: reports `open_popups_after` and `paused_after`; `resume=true` continues the game only when the
  answer worked, no popup is left and the game is paused (`resumed` / `resume_skipped`). It also returns
  `read_back_confirmed` once the answered popup has left the game's open list: an event answer need not move any
  number the before/after comparison looks at, so `confirmed` was always false. Unit-tested only (a write).
- **`has_policy_flag`** (first-contact options, e.g. `owner = { has_policy_flag = first_contact_attack_allowed }`): the
  country block lists the flags of the policies in force as `policy_flags = { "diplo_stance_expansionist"
  "unrestricted_wars" ... }` (22 entries live, among them `first_contact_proactive`). In the list = holds, not in it =
  does not, no list = undecided. Live: of the 231 options of all first-contact events, 14 stay undecided for us.
- **`[This.System.GetName]` in a first-contact popup**: a contact of ours carries `location = <system id>`
  (`first_contacts.contacts[id]`); `System` and `Solar_System` are the same link, also for our fleets. Live: contact 4
  -> "Kehines", contact 35 -> "Tronde".

## 2026-12-18: a wait that ends with popups open says so
- Minister: `wait_month` printed `paused 2250.1.2 -> 2250.4.3` with no note while popups were open. Not a missed stop:
  the wait reached its target date. Popups that do not pause the game never set the pause flag, so the STOPPED rule
  (pause flag, 3 s) cannot see them.
- `lifecycle_status` now carries `open_popups` (length of the pipe's `list_popups`, a memory read, no export; null
  outside a game or when the list cannot be read). `wait_month.py` reads it once after its final pause and appends
  `(N popup(s) open - check list_popups)` to the end line, whatever ended the wait.
- Verified live, read-only (game running, 2250): status returned `open_popups: 0`, equal to the raw list. The end line
  itself is unit-tested only (`test_wait_month_stall.py`); running the script would advance the minister's game.
- The minister's `confirmed: false` on `assign_council` / `answer_event` at 2250.04.03: the bridge log's last
  `answer_event` is 14:08:25, the fix (d3a7700) was merged at 14:11:37, so those calls ran on the old code.

## 2026-12-18: pre-FTL popups, exclusive options, and a dump that is too fresh after a write
- `[From.GetName]` / `[From.Capital...]` in preftl popups: the window itself shows the `from` country, so its name is
  fair to read. A foreign capital (and its star) resolves only when the event's `location` points at it, e.g.
  `location = from.capital_scope.solar_system`; otherwise the text stays in `unresolved`.
- `exclusive_trigger` on descriptions and options is now read as a condition. TODO(RE), our rule, not proven: an
  exclusive entry that holds wins; plain ones are decided only when every exclusive one is False.
- A write made while the game runs has no before/after export, so readers reused a dump under 30 s old and showed an
  envoy idle right after `assign_envoy`. `_mark_write` now sets the dump's mtime an hour back, so every process
  exports again (the paused path exports by itself). `_wait_dump_written` ignores such a backwards step at the same
  size; before, a process waiting for its own export could have taken it for the finished file.
- An accepted first-contact `assign_envoy` returns `first_contact` with the ordered envoy, not the pre-order row.
- Verified on the real event files and the 2252.01.03 dump with a made-up popup row (nothing sent to the game):
  preftl.180 gets its title and nested keys, preftl.1100 its planet, nothing unresolved; of the seven preftl.180
  options two are shown, four hidden, one undecided. Unit-tested only: a real popup on screen, `assign_envoy` and a
  write on a running game.

## 2026-12-18: queue_stations, project texts, ordered outposts in the target lists
- `queue_stations {fleet_id}` Shift-queues the free station targets, nearest first from where the ship's orders end, each a
  normal game-checked build order. It stops where stock - queued builds - `keep_minerals` runs out: the game drops a queued
  build without a message when the stock is short at its start. A planet with `shipclass_orbital_station` in the save is no
  target (2252.10.04: the game refused all 129 of them). `list_station_targets` uses the same list: 32 requests, not 161.
- The game still ACCEPTS a planet that another ship has only queued (not started), so the tools skip ordered planets themselves.
- TODO(RE), cause not found: fleet 1574 had `automate_fleet_order` without a sub-order from 2245.01 to 2246.07 while planets
  5236, 967, 5230 and 5237 had no station; the game accepted each as a manual order; minerals were about 1134. Untested
  ideas: wrong mode / flags for constructors (our defaults, mode 2 and flags 3, were recorded from a science ship), sites
  the automation excludes, a mineral reserve.
- An automated constructor's build sits in `automate_fleet_order.sub_order`; `_constructor_orders` now reads it, so such a
  station no longer shows as a free target.
- Special projects: title = localisation `<KEY>`, text = `<KEY>_DESC`. Only `[From.GetName]` / `[From.GetPlanetMoon]` are
  filled in, with the project's planet; `[This...]` stays as written. `same_option_group_as` in the definition gives
  `alternative_to` among open projects at the same place. "Only one can be done" is our reading of that key, not proven.
- Outpost target lists carry `outpost_ordered` (ship, under way / queued, building, progress).
- Verified live, read-only (2252.10.04): project texts, 14 and 15 as alternatives, four queued outposts, the queueing loop
  with dry-run requests (existing orders ignored, so that something was free). No real `queue_stations` order sent yet.

### Zone slots that take nothing yet (2026-12-18, verified on the campaign 9 save and by dry runs)
- `slot_city_02` (also `slot_city_04`, `slot_city_05`, `slot_resort_02`) unlocks with `has_upgraded_capital` = the colony's capital
  building has `capital_tier` >= 2. A fresh colony is tier 1, and every `build_zone` dry run answers
  "Requires: Planetary Capital Upgrade". Remedy: `list_building_upgrades {planet_id}` -> `upgrade_building`.
- `list_zone_slots` gives `why_empty` (the three most common refusals, cut at 200 characters, rest counted in `why_empty_other_zones`) when `can_build` is empty; `growth_report` has
  `zone_slots_locked_by_capital_upgrade` and, like `upgrade_report`, no longer counts those slots as fillable.
- A construction ship with the same station order in saves months apart may simply be travelling: three ships were on 8-12 jump
  trips. Compare `movement_manager.coordinate.origin` across the saves before calling an order stuck.
- The colony capital upgrade (`building_colony_shelter` -> `building_capital`) that opens `slot_city_02` is refused below 1000
  sapient pops (game text from `list_building_upgrades`, verified live on four colonies, 2253).

## 2026-12-18: a finished council agenda was never announced in peacetime
Minister, 2254.01. The `agenda_ready` alert (game_alerts, since 2026-12-04) was fine, but only `war_loop.py` prints those
alerts; the peacetime path (`wait_month.py`, then `tick.py`) reads `idle_report`, which had no agenda check. `idle_report` now
lists `agenda_ready` and `agenda_not_set`, and a failed live read lands in its `errors`; `tick.py` shows all three as alerts.
Rule: a new peacetime reminder belongs in `idle_report` (tick shows unknown kinds by itself); `game_alerts` alone is not seen.

## 2026-12-18: anomalies - list, direct order, reminder (4.6.2)
- Command "research anomaly": vtable 0x25b05a8, 0x30 bytes (clone slot 0x60 allocates exactly that). +0x20 fleet id, +0x24 planet
  id, +0x28 queue mode: 2 = replace, 1 = append. Validator slot 0x40 returns the refusal text. Signature `AnomalyResearchCmd`, 1 hit.
  The validator is verified live by dry runs (accepts, and "There is no route..."). **No real order sent yet**: the queue modes are
  static reading only.
- Known anomalies = `country.events.anomalies` (planet ids). `planet.anomaly` (category) is filled for unsurveyed planets too, so
  only the country list may be shown (fog). Level = `common/anomalies/*.txt` `level` (may be a file-local `@variable`).
- Days = defines `SCIENCE_SHIP_ANOMALY_RESEARCH_DAYS`, 19 values, middle = equal levels. Scientist level = `level` +
  `bonus_skill_level`. Confirmed by the game's refusal texts: 1 / 2 / 3 / 4 / 6 levels short = 60 / 180 / 420 / 600 / 1320 more days
  than the 120 of equal levels. Traits and modifiers are not included.
- `current_order.automate_fleet_order.settings_anomalies` = what the automation does now; `last_automation_settings` = only the last
  choice in the UI.
- `idle_report` item `anomalies_waiting`: ours, done within 365 base days by a present scientist, and no science ship on it.
- `build_station replace_current=true` on a station under construction (minister, 2254.04, paused): the game kept the running build,
  refused the second order ("already performing this order") and dropped the orders behind it. The old text claimed lost progress.
- First real `queue_stations`: 8 of 8 orders accepted, ship at 9 orders. Whether all eight get built is still to be observed.

## 2026-12-18: fleet automation ran explore + survey whatever was chosen (4.6.2)
- Minister, 2254.04: `automate_science_ship` with anomalies + digsites was accepted; the order kept explore + survey. Cause: the
  tick boxes travel twice, as the name list and as the u16 at model+0x30, and the order's ten yes / no settings come from the u16.
  The bridge sent the recorded constant 3 (= explore + survey) every time, for constructors too.
- Bits (static; same order as the keys in `current_order.automate_fleet_order`): 0x001 `settings_explore`, 0x002 `settings_survey`,
  0x004 `settings_anomalies`, 0x008 `settings_astral_rifts`, 0x010 `settings_digsites`, 0x020 `settings_gravity_snares`,
  0x040 `do_special_projects`, 0x080 `construct_mining_stations`, 0x100 `construct_research_stations`,
  0x200 `construct_observation_posts`. Table: `kAutomationBits` in `actions.cpp`; the caller can no longer pass flags.
- This supersedes "flags 3" in the older automation notes, and is the likely cause of the constructors that sat automated for years
  without building (fleet 1574 above, Ganges 2215): not proven, watch the next automated constructor.
- The science ship's panel (builder 0x13a4760) offers gravity snares; the constructor's offers only mining, research and
  observation stations. The option moved accordingly.
- `automate_fleet` reads the settings back (`settings_now`, `settings_confirmed`, `settings_warning`). `automate_science_ship`
  uses the same native path but does not read back.
- TODO(RE): `AUTOMATION_OPTION_REQUIRES_PARENT` ("Enable $NAME$ Automation to toggle this option", used by 0x139d150): which option
  needs which parent is not established.
- Live on 2254.10.01 (core reloaded, health 45/0/0): dry runs accepted for science ships (anomalies + digsites, explore + survey,
  special projects) and constructors (mining + research, observation posts); an unknown name is refused by the core and by Python;
  orders and settings of all eight ships unchanged. A dry run does not show which settings the order ends up with: that is still to be
  seen in the first real `automate_fleet` (`settings_confirmed`).
- `save_game` on a taken name (game returns 1) said "save requested" next to the error; it now gives only the error and `file_written`.

## 2026-12-18: outposts are priced by distance (the quote was the last order paid)
Seen by the minister (2254): `check_outpost` said 60 influence for all ten systems tried; Amanyea, three jumps from our border, was
charged 180. Cause: the price of the last paid order was quoted for any target; the low-stock warnings assumed the same (or 75 / 90).
- Rule: influence = (`EXPANSION_COST_BASE` + `EXPANSION_COST_DISTANCE` x (jumps - 1)) x the country's cost modifier; both defines are
  75, so it is 75 x jumps before modifiers. Jumps = hyperlane jumps from our nearest system. Alloys showed no distance effect.
- Evidence: 111 paid outpost orders in the saves, all at one jump but two at two jumps (135 = 2 x 67.5, 180 = 2 x 90), plus Amanyea
  (180 at three against 60 at one). Not established: how a modifier on the distance part combines, and where `EXPANSION_COST_MAX`
  (1000) applies; the tools do not model the cap (it would take more than 13 jumps).
- Now: border price = a paid order / its own jumps (the jumps noted when the order is first seen, because the border can move), else the
  game files. `check_outpost` has `cost` {price, jumps, source} with and without a ship; `list_outpost_targets` / `rank_outpost_targets`
  carry `influence_estimate`; queued outposts are priced one by one, counting what the same ship builds earlier as ours by then;
  `tick.py` shows each order's own price. All of it is an estimate until the order is paid.
- A queued outpost in a system that is already ours is reported as stale and no longer counted in the queue's cost (live 2254.11.12:
  constructor 409 still had one for Orvall, dist 0). What the constructor does when it gets there is not observed.
- Refund: replacing a paid outpost order without `append` gives its influence back (+120 seen once).
- Live, read-only, on 2254.11.12: one jump 60, two 120, three 180 (Amanyea 180, as charged), four 240.
- `automate_fleet`: `settings_confirmed` seen on a science ship in the campaign. Constructors still unproven.
  - Later on 2026-12-18: constructor 2441, automated, did order a station by itself. By 2257.05.02 it had started a second one by itself too
    (seen in play by the minister), so automation carries on from station to station.

## 2026-12-18: missing or only jumping (false missing-ship alarm, and the wrong return date)
Seen by the minister (2255): `tick.py` and `fleet_orders` called a ship missing that was in an ordinary hyperlane jump.
- `mia_type` stays in the save for good, and between two systems the origin is 4294967295 for a normal jump too. The old rule "no system +
  `mia_type`" therefore matched every later jump of a ship that had once retreated.
- 92 saves, fleets in no system with `mia_type`: all 34 in state `move_galaxy` have no `return_date`; all 412 others (408 `move_idle`,
  4 `move_system`) have one. Fleets in a system never have one.
- `return_date` is the real date of return. Consecutive saves: before it 199 of 199 still missing, after it 69 back and 13 not (one
  due that very day; the saves of 2498 have `mia_reinforce` fleets due years earlier that never came back).
- `movement_manager.path.date`, which the tools quoted until now, is the plan of the journey before: on the live dump of 2255.01.01 it
  was earlier than `return_date` for all seven missing fleets, by 44 days to over three years. The "overdue" ships reported earlier
  (Marco Polo 2249) were probably just not due yet; not checked.
- Now: `gamestate.missing_in_action(f)` is the only place that decides (a unit test keeps `mia_type` out of other files); used by
  `fleets_of`, the wartime lines, the stall alarm and its clock, and `war_watch.py`, which had tagged any ship with an old flag.
- Live, read-only, on 2255.01.03: seven fleets missing, all with `return_date`; Explorer (372) and Marco Polo, both with an old flag,
  not reported. Neither was inside a jump at that moment, so the jump case itself rests on the saves and the unit tests.

## 2026-12-18: queued special projects, and the greeting option decided from visible opinion
`research_project append` (minister gap: a project replaced the survey queue of the ship).
- 4.6.2, static reading only: project command vtable 0x25afd08, execute 0xb5d5d0, validate 0xb5def0. Field +0x2c is the mode: 2 replaces the
  orders (what the UI click sent in the 2026-12-03 recording), 1 queues behind them, 0 a special insert that is not used here.
- The validator does not look at the mode, so a passing dry run says nothing about the queueing. No real queued project observed yet.

Greeting options of `action.1` (minister gap: `answer_event` wanted `force`, because it could not tell whether the option was open).
- The condition asks for opinion modifiers the other empire has of us. The save has them per relation, and the contact screen lists the
  same ones, so `events_db._opinion_of_us` reads only those, and only for `who = root` in a country event.
- Target facts are kept for countries we can already talk to; before communications they stay undecided. They only decide shown / enabled
  and are never printed. A flag with `@` in its name (`flag@root`) and `owner` / `controller` inside a foreign scope stay undecided.
- Live, read-only, 2256.03.20: all normal empires we know are decided; creatures, pirates and nomads stay undecided.
  No such popup was open, so `answer_event` itself is unit-tested only.

Outpost price by distance, confirmed by a payment: Vhallas cost exactly the quoted 180 influence + 90 alloys. It was taken when the
constructor (Mekong) set off, not when building started.

## 2026-12-18: survey append, names for queued projects, dropped orders in systems somebody took
Minister gap (2256): `survey_system append=true` replaced the whole queue, yet came back ok + confirmed.
- 4.6.2, static reading. Survey command vtable 0x25b04f0, execute 0xb57bb0: it clears the fleet's orders when the byte at +0x3c is 0. The
  UI writes +0x3c from input-state vtbl[0x28] (Shift) and +0x3d from vtbl[0x38] (another modifier key, TODO(RE)). There is no kind byte.
- Build command vtable 0x25b0210, execute 0xb550c0: +0x3c kind, +0x3d append, +0x3e the other modifier. This one was right all along.
- The core had used the build layout for both, so a survey was always sent with "replace".
- A paused order with `append` now also compares the fleet's queue before and after (`queue_replaced_warning` when queued ids are gone).
- A queued project is `collect_data_fleet_order = { special_project = <id> ... }` in the save, seen on constructor 2 (project 19) behind
  three build orders. That is the first real proof that `research_project append` queues.
- Verified on a real order (2256.06.02, paused, after the reload): a survey with append on a science ship with 22 queued orders gave 43;
  the old ones (order ids 64-85) kept their place, the new ones are 86-106, and the current order did not change. `queued_orders_rest`
  in the fleet lists now sums up what comes after the first 8.
- Dropped construction orders carry `taken_by` when another empire owns the system now. Vhallas: influence went from 79 (2256.02.08) to
  262 (2256.03.20), which would fit a refund of the 180 paid; the moment itself was not watched.

Project requirements come in two forms. Besides `requirements`, 40 definitions on 4.6.2 carry only a `triggered_requirement` (fleet-scope
trigger; nearly all ask for a construction ship). The reader ignored it, so they were listed as `needs_ship: false` and
`start_special_project` would have started them without a ship; it now refuses them. Found on AUTOMATED_SHIPYARD_PROJECT, live 2256.06.02.

## 2026-12-18: diplomatic refusals without a reason text
Minister gap (2256): a non-aggression pact with the Avarrian was refused with "(no reason text)" although the AI acceptance was +50 and
every visible condition in the script's `possible` block was met.
- `requires_actor_independence` / `requires_recipient_independence` default to yes (header of `common/diplomatic_actions/00_actions.txt`).
  They are not part of `possible`, so they have no fail_text, and the validator leaves its reason string empty.
- Dry runs, 2256.10.02: the pact is refused without text for both subjects of one overlord and for our own subject; the overlord itself
  passes. Both foreign agreements say `can_subject_do_diplomacy = yes`, so that term does not lift the rule.
- An embassy that exists already (`embassy = yes` in our relations row) is refused without text too.
- `propose_diplomacy` and `list_diplomatic_options` add `likely_reason` in these cases. It is our inference, not the game's words; when
  neither case fits, nothing is added. An overlord we have not met is not named.

## 2026-12-18: an outpost target first surveyed by another empire
`check_outpost` said likely_ok and `tick.py` listed "OUTPOST ready" for Lothandra (system 164, 2256.11) while the game refused the order as
not fully surveyed. Both used the save's `surveyed_by`, which names only the first surveyor. They now ask the game (survey dry run with one
of our science ships, as `system_survey` does): False = blocker, and `fully_surveyed` becomes false in `list_outpost_targets`; null = the
game could not be asked, said as a warning. Only targets the save calls complete are asked.

## 2026-12-18: a hot reload while the dock hides the game
The reload at 22:32 left the new core without its main-thread dispatcher: `enum_cb` skipped windows that are not visible, and the dock had
hidden the game because another program was in front. The pipe thread tries for 120 s before it opens the pipe, so `reload_core.py` gave up
after 30 s; the pipe came up at about 22:35 with `dispatcher_ready: false`, and every later request looks for the window again.
- The lookup now also takes a hidden, unowned `SDL_app` window once it has been hidden for 3 s (a cold start creates the window before it
  shows it). Verified 2026-12-18 23:05: one reload with the game hidden throughout; the window was found 8.6 s after it was released and
  the health check passed 46 of 46.
- `reload_core.py` refuses to unload a core whose dispatcher is not ready: the hooks would come off on the pipe thread.

## 2026-12-18: excavating an archaeological site
The player's order is the command at `kExcavateSiteCmd` (layout in `native/src/signatures.h`). `list_dig_sites` and `excavate_site` use it.
Dry runs on a live game (2258.05.02): the game accepted an open site for all three science ships. First real
order, sent by the minister at 2258.05.02 (paused): `confirmed: true`, the old order replaced by
`excavate_archaeological_site_fleet_order` behind a move to the system, and two `research_project append` orders queued after it. Not seen
yet: the ship arriving and the dig making progress. Unknown: whether the game's validator looks at the site's `visible_to`; the Python layer filters on it.
Seen later: the ship arrived and began the dig; after its first roll the site was still at stage 1 of 4.

## 2026-12-19: what an edict costs, and a council stance in the before/after check
- Edict cost and upkeep are the script's amount x `value:edict_size_effect` = 1 + 0.01 per point of `country.empire_size` over
  `EMPIRE_SIZE_BASE` (100, `common/defines`). Verified in play: base 15 at size 214 was charged 32.1. `list_edicts` now shows the scaled
  amounts, `size_multiplier`, and `paid_this_month` (`budget.current_month.expenses.edicts`).
- Live at 2259.04.02, size 216: the two active edicts come to 86.4 unity, the budget charged 26.4. The 60 between them fits an edict fund of
  60 (inferred; the fund itself was not read). Edict cost / upkeep modifiers are not in the figures.
- Some edicts have several cost blocks (`zro_crystal`, the drone campaigns); these used to show no cost at all. Blocks with a trigger are
  listed under `conditional`; a multiplier that is not the size effect is named in `multiplier_not_applied`, its amount left at the base.
- The unity -5.1 for `map_the_stars` (2202) stays unexplained: the size effect can only raise a cost.
- `galactic_community_act` reported `confirmed: false` for a stance that was taken: no fact looked at resolutions. The new fact
  `resolutions` holds our stance on every resolution being voted on or proposed. The fact reads the live state correctly; a real stance
  order with the new check has not been seen yet.

## 2026-12-19: "Already surveyed!" is an answer about one ship
Dry runs at 2261.09 to 2261.10: a science ship at Dimm (459) was told "Already surveyed!" for Cervantes (221), an open system the game accepted
from our three other science ships. The same ship was told "There is no route" for 9 of the 11 open targets asked and accepted for none.
- So the text does not prove that a system is finished. `_game_survey_status` now asks every science ship: any acceptance = open, "Already
  surveyed!" from all = finished, anything else = cannot tell. `survey_system` lists `ships_the_game_would_accept` when it is refused.
- Not proven: that the missing route causes the wrong text; why Cervantes gets this text and the other nine get "no route".
- Unexplained: why the game finds no route from Dimm. `_route` finds one through Twax'Ihdar and Tendor space, and the save shows
  `borders = yes` with both, so `find_route` and the route check of `move_fleet` can be too optimistic for such a ship.

## 2026-12-19: an Ok-only diplomacy window was missed, and where a secret pledge is stored (v4.6.2)
- Minister 2264.12: the "Pledge Secret Fealty" window (see "Incoming diplomacy windows" above) came and went with sender, recipient
  and status -1. The fields were read AFTER the opener returned; for an Ok-only window the action object was already unreadable or
  replaced by then. `diplo_view.cpp` now reads vtable, sender +0x20, recipient +0x24 and key +0x30 BEFORE calling the original, and a
  status is reported only while the same action is still there (so a dead window is never "waiting for an answer").
  Built and loaded is not proof: the capture is UNVERIFIED until the next real window (look for "from N to M" in the bridge log line).
- `watch_events.py` prints one `diplo_window` line per new window, also when it is already closed again; `wait_month.py` names open
  windows when the date stops; `lifecycle_status.open_diplo_windows` is None when the bridge could not be asked.
- Storage (verified in a 2264.07 save): the pledge is only on the PLEDGING subject's side, `relations_manager.relation[]` entry with
  `country=<us>` and `secret_fealty=yes`. Our own relation entry has nothing. `list_diplomatic_standing.secret_fealty_to_us` and
  `list_war_options.subjects_pledged_to_us` read it.
- A pledge can be withdrawn without any window that we noticed (pledged 2264.01.09, gone 2264.12.09): check it before planning `wg_allegiance`.
- `list_war_options` now tries every goal in common/war_goals (the fixed list lacked `wg_allegiance`). About 65 goals are refused with
  no text: only their number is returned. A pact or truce refuses all goals with one sentence: returned as "every war goal".

## 2026-12-19: exact habitability from the game (v4.6.2)
- The save stores habitability only for pop groups that already live on a planet; for a colony target we had only a guess from the climate group.
- `sub_b29f60(int64* out, species*, planet*, country*, planet_class*, breakdown = 0, 0)` returns the UI's number, fixed point 100000 = 100%.
  planet = planet table entry + 0x20, its class pointer at +0x128 (read from two code sites that must agree). For an uncolonised planet the UI
  passes the viewing country, and so do we. Signatures `kHabitability`, `kHabClassCheck`; read-only op `habitability` {pairs: "planet:species,..."}.
- Verified live (paused, 2265.11.02): 27 of 27 pop-group species on our 7 colonies gave exactly the save's value (0.2 to 1.0), 5 ms for all.
  Two uncolonised planets gave plausible values (ocean: Human 0.8; desert: Namarian 0.9), not compared with the colonise dialog on screen.
- Used by `list_colony_targets`, `system_survey`, `rank_outpost_targets` (founder species) and `growth_levers` (`habitability_by_species`, from the
  save). Fair play: only for bodies we surveyed. `value_score` still uses the guess. Not seen live: a target in `need_outpost_first`.

## 2026-12-19: six minister gaps of 2265 (v4.6.2, Python only)
- Prices in events: `resource_stockpile_compare = { resource = energy value >= 1000 }` is now decided for `list_popups` / `answer_event`, only on a
  snapshot exported for that call (an old one would decide wrongly). `mult`, script variables and a plain `value = N` stay undecided. Verified
  with two real events against our real stock (`precursor.311` option 0, `preftl.180` option 1: undecided before, True now). Applies only where the
  game gave no list of shown options of its own.
- `set_designation`, `set_planet_automation`, `set_planet_automation_setting` came back `confirmed: false` although they worked: no compared fact held
  them. New fact group `colony_settings` (colony `final_designation` and `automation.settings`, our colonies only). An order that changes nothing
  still has no change to show: the two automation actions add `read_back_confirmed`.
- A proposal can wait for our answer with no window ever listed (embassy, 2265). `list_diplo_windows.pending_without_window` names them and
  `watch_events.py` prints a `diplo_proposal` line once it was seen without a window in two rounds. Not yet seen with a real proposal.
- `watch_events.py` exports once for a popup whose text names something and which no dump on disk holds yet; otherwise the line says the names are
  not resolved. Not yet seen with a real popup.
- `colonize`: the price is that of the colony ship design, not a fixed 150 / 150 / 150. `survey_system`: the save names one surveyor per body (the
  first), so a system can look surveyed and still need our own survey.
- Unit tests can no longer trigger a live export (`conftest.py`, `_no_live_export`).

## 2026-12-19: the 400-frame recording of 2243-2253 shows the empire in its first 43 frames only
- Frames 1-43 (2243.12.07 - 2244.12.02) show the territory, mean brightness about 35. In frames 44-400 the map view is on
  empty space (stars and the UI panels, brightness about 6; only 65 and 319 are brighter). Looked at: frames 100 and 400.
  Likely the edge scroll of "the galaxy map also slides to the corner" above; the camera was not logged, so not proven.
- `timelapse.py record` does not notice: it has no check of what the picture shows. Look at a late frame before rendering,
  or add a check (not built).
- Rendering those 400 frames wrote the mp4 (2.9 MB) but failed the render's own check ("frame 100 has mean brightness 33.2, the
  picture it was made from has 6.0") and made no GIF. Not investigated; possibly the seek returned an early frame.
- Size: about 0.36 MB a frame at 1280 px, so 12 frames a game year are about 4.4 MB.

## 2026-12-19: the timelapse recorder skips views without the empire
- `timelapse.py record` now reads the camera once per due frame (`camera_frame`, moves nothing) and projects the positions of our systems into the
  window (`camera_home.project` / `share_in_view`). Less than 60 % in view (`MIN_SHARE`) = the frame waits and is taken once the empire is back;
  each frame line carries `in_view`. No bridge or no dump = unknown, and the frame is still taken.
- Verified live, read-only: 53 systems, share 1.0 at camera (-276, 616, height 1026). Drawn onto a picture of the game, the projected points sit on the
  stars near the centre and drift up to a few dozen pixels toward the edges (perspective): good enough for a share, not for a click.
- The skip itself was only tested in unit tests (camera at the corner (-1000, 1000)); the old frames have no camera data to replay.
- The sliding of the map is not fixed: a long slide leaves a gap in the recording instead of empty pictures.

## 2026-12-19: shorter answers, name hints, and the pause command that toggles (Python only)
- `fields` / `where` on every action (`actions_core.shape_output`, wired in `_with_arg_check`): `fields` keeps keys at any depth ("a.b" = b under a),
  `ok` / errors / warnings / snapshot date always stay; a field found nowhere returns `fields_not_found` + `fields_available`. `where` keeps matching
  rows of every table that has the keys (`where_matched`), errors when no table has them, and is refused for write actions and `batch`.
  Live 2289.04: `fleet_orders` 5862 -> 1390 characters with four fields and `mcpcall.py -c` (compact, one row per line).
- `run_action list_actions {search}` = matching actions with parameters; without search the names only (3.5 KB; the MCP tool's full list is 112 KB).
- Unknown action -> `suggest_action` (aliases, fixed tools, near names); unknown or missing parameter -> near names and their descriptions.
- The MCP library silently drops argument names a tool does not have: `run_action {name, args: {...}}` ran without its parameters. `server.py`
  now refuses them (`_refuse_unknown_arguments`). Needs a server restart in long-lived sessions; `mcpcall.py` starts a fresh server each time.
- Console `game_paused` without an argument TOGGLES and is refused; read `lifecycle_status.paused`, set with `game_paused true|false`.

## 2026-12-20 Governor posts take the colony id; ours had governed nothing
- Save facts (campaign 9, 2304.11): all 36 governors of other empires have `location.id` = colony id, and that colony has
  `governor = <leader>`. The 4 governors our `assign_leader` had placed carried the PLANET id; none of our 11 colonies had a
  `governor`, and the colony that happened to be number 3 (another empire's) named ours.
- The validator of the assign command accepts type 1 with any number (planet id, colony id, 77777777): a dry run proves
  nothing here. The 2026-11-30 note "colony id refused" does not reproduce.
- Fix: `assign_leader {planet_id}` and `auto_fill_governors` send `planets[pid].colony`; a world without a finished colony is
  refused. Readers match on the colony id only. A post that is no colony of ours is reported: `governs_nothing` in
  `list_leaders` (idle), `governors_governing_nothing` in the vacancies, "misplaced governor" in the alerts. The standing
  auto-governor policy re-posts such leaders before it hires.
- **Verified in a save (2305.02.05):** after real postings with the colony id, colonies 3, 239, 5001, 4246 and 320 each carry
  `governor = <the posted leader>`, and that leader's `location.id` is the colony id.
- A ruler cannot govern: the game refused ours for three colonies, and 0 of 31 other rulers has a planet post. His left-over
  post is no longer reported, auto-fill skips him, and a refused `assign_leader` says so (`why_not`).

## 2026-12-20 Deposits of our own systems, megastructure build progress, designation guard, watchlist edit (Python only)
- `habitat_targets`: each planet lists the deposits that yield something, each system has `system_deposits` (base yield of every surveyed body,
  stars / moons / asteroids included), and `under_construction` names the habitats already being built. `query_gamestate deposit.<id>` works for
  deposits on surveyed bodies of systems we own; anything else stays refused and the refusal names `system_survey`.
- Save facts: an unfinished habitat / megastructure is NOT in the `megastructures` section. It exists only as the construction ship's
  `current_order.build_megastructure_fleet_order` (`type`, `planet`, `progress`, `in_progress`). `progress` counts days, 1 per game day:
  76 (2330.07.01), 256 (2331.01.01), 436 (2331.07.01), 616 (2332.01.01), 796 (2332.07.01) in the campaign 9 autosaves. Base time is the type's
  `build_days` (habitat 1800); how build-speed modifiers act on it is not established, so the field is `days_left_without_speed_bonus`.
- `list_megastructures.under_construction` and the order rows of `list_fleets` / `fleet_orders` carry that progress.
- `set_designation` without a designation used to mean "automatic" and silently dropped a chosen one; it is refused now, `auto` is explicit.
- `watchlist_edit {id, note?, check?, until?}` changes an entry in place; "none" clears check / until.
- Verified live, read-only (2332.07): deposits, the UNS Mekong build (838 of 1800 days), the blank-designation refusal, own and foreign deposit
  queries. `auto` and `watchlist_edit` are covered by unit tests only.

## 2026-12-20: merge rule for fleets (hook-enforced)
- `actions_alerts.mergeable_fleets`: own military / transport fleets grouped by (system, class, move target, current_order kind,
  set_escort leader for transports). Skipped: in combat (`combat.in_combat_with`), `merge_exempt.json`, a pending merge-move, MIA.
  Leash / escort-leader / plan fleets sort first so the merge keeps them.
- Military groups: command size = sum of the ship size `size_multiplier` over the fleet's designs; limit =
  `_command_limit_estimate` (base 50 + command_limit_add, then x(1 + command_limit_mult), then x `galaxy.command_limit_galaxy_mult`).
  Whether the galaxy multiplier scales only the base: TODO(RE), static-only (the save value is 1 in campaign 9).
- Hook: the merge section is a loud kind in `tools/watchlist.py` (repeats every prompt; the `en route` merge-on-arrival hint only
  when it changes). `merge_exempt.json` mtime is part of the hook cache key.
- Verified live, read-only (2338.08): empire_stats gives fleet_command_limit_est 230 (five techs), no merge groups; the only two
  military fleets sharing a system (#2 and #3 at 113) were both in combat, and 145 + 140 would exceed 230 anyway.

## 2026-12-20: third-party armies at invasion targets, invasion outcomes (verified live, read-only, 2349.07)
- Micaw 2348.05: our invasion won but the League of Tendor (not at war with us) had 22 armies there and got the planet.
  `actions_war.third_party_armies(s, pid)`: armies of anyone but us and the owner, on the planet (army `colony` = the planet's
  colony id) or embarked (`ship`) in fleets at or flying to its system. Fog: nothing unless the system is in
  `actions_combat._vision`; inbound fleets only from visible systems. Shown in land_armies (hostile ones join the 1.5x
  strength check), list_invasion_targets, ground_combat, game_alerts `invasion_contested`.
- Outcomes: `update_invasions` (pure) over the local `.claude/skills/stellaris-minister/invasions.json` (gitignored);
  entries come from ground_combat battles and land_armies landings. won / went_to_other (controller is a third country,
  in sight) / owner_changed (out of sight) / failed / never_landed (60 days) / unknown. Alerts `invasion_lost`,
  `invasion_result` for 30 days.
- Live: Foosh'ro (Saphiban) had League of Tendor 22 armies 5350 HP on the planet. Its controller reads 16777225
  (not a country id; unexplained, pre-existing, TODO(RE)).

## 2026-12-21: a map tooltip stays up with nobody touching the game (the parked mouse hovered the map)

- **Seen by the user, confirmed by a PrintWindow grab (campaign 9, paused, cursor over the chat):** the tooltip
  "United Nations of Earth / Member of the Galactic Concord" stood at the client centre (1000, 696) of the 2000x1392
  window, over our empire emblem. `park_mouse` (2026-12-18 entry) hands SDL the client centre after every leave, and
  the game hovers whatever map object lies there.
- **Fix (`native/src/mainthread.cpp`):** the park point is on the top bar, `(width - 300, 18)`. `interface/main.gui`
  "topbar" is a full-width 36 px container with a background (blocks the map) and no tooltip; the resources end near
  x 1040, the `time_window` widgets take the right 226 px; `EDGE_SCROLLING_PIXELS = 3` (common/defines) is the
  edge-scroll border. A window narrower than 1400 px keeps the centre.
- Static check: `test_parked_mouse_hovers_nothing`.
- **Verified live (2351.01.02, hot reload, health 47/0/0):** a PrintWindow grab after the reload shows no map tooltip
  and no top-bar tooltip at the park point.

## 2026-12-21 Minister gaps at 2366.10 (370874b)
- **Planet deficits:** `deficit_costs` now has `by_planet` (cost per colony, per resource) and `planets_paying`. The
  tick economy domain calls it, prints `PLANET DEFICITS <total> trade/mo on N planets` with the top four colonies and
  each one's costliest resource, and raises alert `planet_deficits` at >= 150 trade/mo (`DEFICIT_ALERT`).
- **Economy score lag:** the saved `economy_power` matched the previous month's budget, not the current one (minister
  2366.10, one save; static fit, the refresh code is not reversed). `_econ_power_parts` adds `computed_last_month`,
  `saved_minus_last_month` and a `compare` note; `computed` stays the current month (the econ track still uses it).
- **Unfilled monthly buy with a big stock:** order 39 (60 consumer goods) was skipped at 2354.02 with ~1,418 trade
  in stock, so the inferred cause (start-of-tick trade value short of every buy) does not explain it. Now the
  skipped order's cost is estimated from `trade_order_prices.json`; when the start value covers the other buys plus
  that cost, the text says the cause is unknown (TODO(RE)) and the row goes to local
  `.claude/skills/stellaris-minister/unexplained_trade_skips.jsonl` (gitignored) for later reverse engineering.
  Without a stored price the old text stays unless the start value is >= 5x the buys + 500.
- **Science ships "stuck":** automated with no sub-order = the auto-survey found nothing in reach. Re-automating does
  not help (5 ships flagged again right after it). The tick line and SKILL.md now say survey_system / move /
  reassign; the alert is one per set, key `science_no_target:<sorted ids>`.
- Tests: `tests/unit/test_minister_gaps_2366.py`. Verified: unit tests only; not yet seen on a live tick.

## 2026-12-22 Minister gaps 2382 (tick feedback)
- **VICTORY line:** the tick now keeps the economy breakdown's `computed_last_month` and `saved_minus_last_month`
  (the saved score lags a month, see 2366) and years left to the victory year.
- **Last month's skipped buys:** `list_monthly_trades` returns `skipped_last_month` = orders that ran this month
  but not last month. Orders younger than `LAST_MONTH_GRACE_DAYS = 76` (`new_trade_order_ids(s, grace_days=76)`)
  are left out: they did not exist at last month's tick. Tick line `SKIPPED LAST MONTH`, alert
  `order_skipped_last_month:<res>` (with the current stock).
- **Buy budget (inferred, not read from the game):** `buy_budget` = {trade_stock, buys_cost_est, unpriced_ids,
  short, note}. Cost = amount x unit price from local `trade_order_prices.json`; when a buy has no stored price
  the estimate is max(priced sum, this month's trade spend). Tick line `TRADE SHORT`, alert `trade_short_for_buys`.
- **Strategic resources:** the tick balance prints every non-zero resource line, not only the basic ones.
- **Deficit situations:** a stage's `triggered_modifier` blocks (e.g. job output penalties on artisans / foundry
  workers in the consumer-goods / alloys deficit situations) are now in `list_situations` rows as `stage_effects`
  [{modifier, applies, when}]. `applies` = the potential evaluated for our country by `_CountryTriggers` (new atoms
  `is_catalytic_empire`, `country_uses_consumer_goods`, `owner` unwrap); None = not decided here (also when the
  snapshot has no country). `list_situations approaches=false` skips the pipe check of approaches (the tick uses
  it). Tick line `DEFICIT SITUATIONS`, alert `deficit_situation:<type>`.
- Tests: `tests/unit/test_minister_gaps_2382.py`. Verified: unit tests only; not yet seen on a live tick.
  Still open (TODO(RE)): why order 39 was skipped with ~1,418 trade in stock.

## 2026-12-22 Naval capacity: empty defence seat penalty, `naval_capacity_breakdown`
- Minister 2390.04: cap fell 728 -> 546 with nothing in the tools saying why. Cause: the defence council seat
  (`councilor_defense`, a commander) was empty; `00_defines` `NAVAL_CAPACITY_NO_LEADER_PENALTY = -0.25`.
  **Verified**: the minister refilled the seat and the cap came back. Siblings `TECH_RESEARCH_NO_LEADER_PENALTY` and
  `DIPLOMACY_WEIGHT_NO_LEADER_PENALTY` (-0.25, "for not having the relevant council position") are mapped to the
  research (scientist) and state (official) seats: **static only**, not seen in game.
- `list_council` vacant rows carry `empty_cost`; idle todo / alerts / tick COUNCIL VACANT carry the cost.
  `empire_stats.naval_defense_seat` {vacant, max_if_filled_est}; tick NAVAL line + alert `naval_seat_penalty`;
  tick delta flags a cap drop > 5% (and names the seat when it went vacant that month).
- `naval_capacity_breakdown` (read-only): live max, used, base (`NAVAL_CAPACITY_BASE` = 50), `country_naval_cap_add`
  total by console `check_modifier_value` probes (integer only -> ceiling; 2 probes with the remembered value, else
  binary search over [-1000, 20000]), filled jobs x untriggered job `country_modifier.country_naval_cap_add`,
  implied multiplier, change since the last recorded month (`%LOCALAPPDATA%\stellaris_mcp\naval_history.json`).
  Built and unit-tested; not yet run live.

## 2026-12-22 naval_capacity_breakdown: named "other" sources (static, save + game files)
- `other_sources` / `other_sources_total` / `other_sources_unresolved` / `unexplained` split the probed additions beyond
  jobs. Game files: every definition under technology, traditions, ascension_perks, governments/civics, starbase_modules,
  starbase_buildings, megastructures, traits, relics, static_modifiers holding `country_naval_cap_add`, split into fixed
  blocks and triggered ones (a block with potential / trigger or named triggered_*; the definition's own top-level potential
  is a build condition and does not count). Save: tech_status technology/level are parallel lists (repeatable level x
  per-level value; whether `level` counts finished levels only is not verified), traditions, ascension_perks, civics +
  origin, seated councillors' traits (councilor_modifier only), our starbases' modules / buildings (has_starbase_building
  conditions checked on the same starbase, e.g. anchorage +3 with naval_logistics_office), owned megastructures by type,
  relics, timed modifiers. Other conditions are listed, not evaluated. Unit-tested; ran on a 2390 dump without errors.

## 2026-12-22 Minister gaps 2392 (move read-back, stance output, own transports, idle ETA)
- `move_fleet` (and every internal caller through the raw dict) adds a `post_check` spec; `actions_core._apply_post_check`
  re-reads the fleet after the command (once more after 0.5 s if it looks dropped). Kept = at dst, dst in
  target_coordinate / target.coordinate, route ends at dst, or (append) any current order / queue. Else
  `order_dropped_warning` + confirmed=False, with likely reasons (war systems on the route, hostile fleets, in combat).
  Seen live: Transport Fleet 17 idle at Bidiza with no order after an accepted move; cause TODO(RE).
  Also game_route (names), game_eta, route_note when the game's route differs from our BFS (BFS = fewest jumps, the
  game routes by travel time - find_route says so).
- Idle fleets keep an old `path.date` in the save: `gamestate.fleet_arrival` returns it only when not move_idle and in the
  future (alerts our_war_fleets, war_watch).
- War hp lines name the save date; the save can lag the battle screen (starbase 100% vs 42% not reproduced; a live hull
  read is TODO(RE)).
- `set_fleet_stance`: fleet_id alias, top-level ok + output; empty output on a non-refused fleet = ok False.
- `list_ground_forces`: our_transports (fleet, system, armies, health / max_health) + our_transports_total.
  Unit-tested (tests/unit/test_minister_gaps_2392.py); not yet run live.

## 2026-12-22 - design_options / list_shipyards (minister gap 2392: energy weapons vs a shield-heavy enemy)
- Built (Python, read-only, unit-tested; live check after merge): `design_options {enemy_fleet_id | shields_pct/armor_pct/hull_pct, slot}`
  ranks the top-tier weapons our techs allow per slot by damage against the target's shields / armor / hull mix (layered
  estimate with penetration), lists armor / shield components, and gives the `set_policy` calls for `weapon_preference` /
  `defense_preference` (each option runs `refresh_auto_generated_ship_designs`, so auto designs follow). `list_shipyards
  {fleet_ids}` lists our shipyard starbases with jumps / lane length / days estimate per fleet (days per length unit from
  our moving fleets) and the nearest per fleet.
- Component templates: `prerequisites` (all needed), `upgrades_to` (next tier) now kept by `actions_combat.components()`.
- TODO(RE): custom ship designs. The designer command (docs/command_catalog.md, commands_designers.cpp) is not recorded;
  needs a UI recording with the game paused and the minister's consent. Until then only the policy route exists.

### 2026-12-22 design_options: part potential filter (static, game files 4.6.2)
- Component `potential = { from = { ... } }` is the empire check the designer applies: 473 parts need
  `country_uses_bio_ships` (= `uses_ship_category = bio_ship`: `bio_ship` in the `ship_kinds` of the country's
  `graphical_culture`, save key `country.N.graphical_culture`, e.g. "humanoid_01"; bio cultures = biogenesis_01 / _02 /
  _01_fallen_empire), 32 need `is_galvanic_empire` (a `*galvanic_symbiosis` civic), 1 `has_origin`. Other potential keys
  (is_arkship_ship, ship_uses_*, is_ship_size) pick the hull, not the empire. `actions_design.usable_components` drops parts
  whose `from` block is false; not-understood ones stay, marked `potential: unchecked`.
- Weapon type advice = largest sum over slots of each type's best vs_target_per_day (best multiplier alone picked explosive
  live). Defenses: strongest part per (adds, size). list_shipyards flags days_est as rough when calibrated on a 1-2 jump trip.
- Same day, live 2394.06: the Tachyon Lance (X slot) made energy win the summed score; type advice now sums S / M / L
  only (weapon_type_scores_sml). Extra-large utility parts (01_mutation_utilities_components.txt, Grand Archive, no
  potential, tamed space fauna hulls) are left out of defenses.

- 2026-12-22 (verified on saves 2394.07.02 and 2394.10.03) Occupied starbases in wartime: the save's country
  `owned_fleets` (and so `owned_system_ids`) keeps the de-jure owner of an occupied starbase; the system star planet's
  `controller` is the live holder and matches `list_fleets_live`. Saphiban 113: owner 0, controller 16777225; Brius 140 /
  Twaxdar 481: owner enemy, controller 0. Tools now use `actions_core._system_controllers` for our starbases
  (list_starbase_options / list_shipyards), system_defenses owner (+ save_owner / occupied), move-drop reasons and
  war routes. Whether the game lets the occupier build at an occupied starbase is left to the build dry run.

## 2026-12-22 minister gaps 2400 (Othari war) - built, unit-tested, not run live yet
- `enemy_targets {war_id?, country_id?}` (actions_war): enemy systems = star controller or de-jure owner is a war enemy; kept
  when in `_vision` or our country is in the system's `discovery`. Starbase level only in sight; colonies = enemy-owned planets
  with a colony; per military / transport fleet: `_route` jumps, `path_length`, days_est via `actions_design.route_estimate`
  (shared with list_shipyards: `travel_calibration` + `route_estimate`).
- campaign_plan arrivals (`_arrival_row`): eta = `gamestate.fleet_arrival` (path.date only while state != move_idle and the
  date lies ahead) with `eta_source`; an idle fleet with a stale path to the target is "NOT ordered to the target".
- war_watch: sentinel 4294967295 (hyperlane transit) no longer counts as one of our systems; an enemy fleet in transit
  keeps its last-seen system ("in hyperlane transit (last seen at X)") instead of "moved our system: 4294967295".
- Tests: tests/unit/test_minister_gaps_2400.py.

## 2026-12-22 minister gaps 2408 (Othari war) - built, unit-tested; only repair_status checked on a real dump
- `enemy_targets`: also lists systems our country has visited (discovery) and enemy starbases known through military intel
  (intel tier >= 1); co_belligerents named; fleets whose move stalled are listed in `stalled_moves`.
- run_action: an unexpected exception inside an action becomes ValueError "internal tool error in <name>: ..." (cause kept)
  and goes to LOCALAPPDATA/stellaris_mcp/action_errors.jsonl; batch (`raw`) uses the same wrapper.
- `gamestate.move_stall`: a fleet with a move order whose position has not changed while the path date passed counts as
  stalled. campaign_plan `_arrival_row` shows "MOVE STALLED", plus target_warning / move_stalled; speed calibration
  (`actions_design._journeys`) skips stalled journeys (`stalled_note`); war_watch prints "ALERT move stalled" once per fleet.
  Why the game stalls a move is TODO(RE).
- war_watch report / report_live and war_loop name where positions come from (save date vs live read).
- war_loop / fleet_in_combat report the starbase apart from fleets; `_combat_assessment` adds hostile fleets found in the
  system (`found_in_system: True`).
- New actions `find_system {name}` (known systems by name, fog-filtered) and `repair_status` (hull / armor per fleet with a
  trend from LOCALAPPDATA repair_history.json). Verified offline on the 2410.10.18 dump: fleet 1514 hull 70% / armor 58.7%.
  The game's repair rule (rate, where it applies) is TODO(RE): the tool only reports observed trends.
- Alert `planet_gained` (actions_alerts `colony_changes`): colonies gained since the last baseline, shown for 30 days;
  baseline resets on a campaign switch.
- Tests: tests/unit/test_minister_gaps_2408.py.

## 2026-12-22 minister gaps 2409.11 (6495601) - built and unit-tested only, not run live
- economy_plan `price_calibration`: spot quotes are one-lot prices; the game charged -1040/month for orders the plan priced at
  net 0 (+717 income). Factor per side = budget `trade_expenses` / `trade_income` `.monthly_trades.trade` over the sum of
  standing amount x spot quote; buy factor >= 1, sell factor <= 1 (conservative); no executed orders -> factor 1 + note.
  The game's price-impact rule (how volume moves the price) is TODO(RE): one factor at the current volume, so a much bigger
  order still costs more than planned. Rerun after the 1st.
- days_est ~10x too slow: the stored calibration (LOCALAPPDATA fleet_speed_calibration.json, 2408.11.14) said 65.8 days per
  lane length unit, measured on two stuck fleets before move_stall existed. Campaign 9 autosaves 2410.07 / 2411.07: healthy
  journeys 1.6-1.8 days per unit; lanes 10-63 long (median 28); ships carry no `speed` key in the save (speed scaling never
  applies). Now: a sample needs the stored path to end at the target (the game may store only a chunk of a long path) and a
  rate in (0, 4]; a stored calibration outside that is ignored; route_estimate names the skipped samples.
- enemy_targets: a never-explored, out-of-sight system is listed when our military intel tier >= 1 names its starbase above
  outpost (same rule as intel_report), with `known_from: military intel only (never explored)`.
- Tests: tests/unit/test_minister_gaps_2409.py.

## 2026-12-22 minister gaps 2411.01 (d91208c) - built and unit-tested only, not run live
- Popup unrest.4055 (back a revolt on another empire's planet): desc / tooltip use `[revolt_situation.owner.GetName]` and
  `[revolt_situation.target.GetName]`; `revolt_situation` is a saved event target pointing at a situation
  (`situations.situations.<id>`: `country=` = owner, `target={type=planet id=..}`). Option A's tooltip ends with
  "This may be considered an act of war" - picking it started a war against the planet owner and its pacts/federation.
  The save's `type` string for a situation in `saved_event_target` is TODO(RE) (not seen yet): a type starting with
  `situation`, or an unknown type whose id exists in `situations.situations`, is read as a situation.
- answer_event now refuses an option whose text says "act of war" without accept_danger; list_popups shows
  `act_of_war_warning` (owner, overlord, defensive pacts from `relations_manager.relation[].defensive_pact=yes`,
  federation `members`, at_war_with_us; unmet countries stay unnamed).
- War names: `name={key=NAME_WAR_OF_REVOLT variables={ {key=Root.Target.GetName value={key=..}} }}` - the `[...]` in the
  loc string is the variable's key, filled from `variables`.
- A country can vanish from `country` while a `war` still lists it (Othari 16777225): `Snapshot.country()` raised
  KeyError in the stall hook. Use `country_or_empty` for any id that is not ours.
- Tests: tests/unit/test_minister_gaps_2411.py.

## 2026-12-22 Minister gaps 2416: fleet_speed, deficit_costs discoverability (unit-tested + run on the 2412.01 save)
- Ships have no top-speed field. `ships.<id>.speed` exists only while moving and is the current sublight speed (~0.11
  in move_wind_up), not the top speed. Top speed estimate from game files: `common/ship_sizes` `max_speed = @speed_*`
  (scripted_variables 03: very_slow 80, slow 100, default 120, fast 140, very_fast 160; corvette very_fast, frigate /
  destroyer fast, cruiser default, battleship / titan slow) x (1 + `ship_base_speed_mult` of the parts: thrusters 0.25 /
  0.5 / 0.75 / 1.25) x (1 + `ship_speed_mult`: afterburners 0.1 / 0.2, some size modifiers). How the game stacks the two
  mults and the empire-wide speed modifiers are TODO(RE), not checked in game.
- Design: `ship_design_implementation.upgrade` (if not 4294967295 and in ship_design) is used before `design`.
- 2412.01 save: 3rd Fleet 1514 = Adder corvettes 280, Actium battleship 280, Swansea destroyers 294 -> no design holds
  it back (x1.05). Its `mia_type = mia_return_home` is stale (origin 117): use `gamestate.missing_in_action`, never
  mia_type alone (test_fleet_mia pitfall check caught a first draft that did).
- `deficit_costs` already split the "Planetary Deficits" budget line per planet; its description was Chinese only, so
  list_actions "planetary deficits" missed it. English first words added. Tests: tests/unit/test_minister_gaps_2416.py.

## 2026-12-22 Minister gap 2418.07: fleet_travel (unit-tested + run on the 2418.07.01 save)
- `fleet.<id>.movement_manager`: `state` (move_system / move_idle / move_wind_up ...), `coordinate {x y origin}`,
  `path.node[]` = `coordinate {x y origin}` + `ftl` (only `jump_hyperlane` / `jump_bypass` seen), `last_ftl_jump {from
  {coordinate}, to, jump_method, bypass_*}`. Consecutive nodes in the same `origin` system = an in-system sublight leg;
  an origin change = a jump.
- Verified on the save: `ships.<id>.speed` = current units/day = speed x defines `SHIP_SPEED_SCALE = 0.045` (fleets at
  3.60 = 80 x 0.045, science ships too, 40+ ships within 10%).
- Transport Fleet 17 (40 Cowpens, 14.09 units/day = effective 313 >= design 280): 14 jumps, 5294 sublight units left
  (~378 per system, Elissa 756) = ~376 days at full speed. The game's arrives_in_days 516 leaves ~140 days = ~10 days a
  jump, against `HYPERLANE_WINDUP = 150` micro updates (15 days base): windup modifiers and in-lane time are TODO(RE).
  The trip is slow because of sublight crossings, not a slow ship. Action `fleet_travel` (actions_design.fleet_travel)
  shows this; defines are read from the game files, never assumed. Tests: tests/unit/test_minister_gaps_2418.py.

## 2026-12-22 Minister gap 2418.07: fleet HP in combat_assessment, shipyard repair rule (unit-tested + run on the save)
- combat_assessment already simulated from current hull / armor / shields; it just never said so. `ours.condition` now
  gives hull / armor / shields / total % of max. When we start below 90% total or a layer below 75%, `why` opens with the
  damage and `matchup.if_repaired` re-runs the simulation at full HP ("repair first" when the outcome changes). Fleet
  1514 on the save: hull 38 / armor 2 / shields 100 / total 59%; loses ~day 32 now, ~day 63 at full repair.
  `power_check.note`: military_power does not drop with damage.
- Repair rule, static from the game files (localisation 4.6.2): concept_shipyard_repairs = ships "in orbit of, or docked
  with, allied starbases and shipyards" get hull / armor regen rating +40, out of combat only; concept_regeneration =
  1 rating point = 0.01% of max per day and +400% repair out of combat (defines OUT_OF_COMBAT_*_REGEN_MULT = 5). Hence
  ~2% of max per day before building mults (starbase building orbit_modifier ship_repair_hull_mult 0.3). Static modifier
  ship_orbit_repair (+0.4) is "applied when the ship is orbiting a planet where repairs are possible".
  STARBASE_SELF_REPAIR_TIMER_DAYS = 30 is for the station itself; any delay for ships is TODO(RE).
- Contradiction seen on the save: fleets 1514 and 727 idle in orbit of the planet our starbase orbits (1514: starhold 69,
  Procyon A), damaged 358 days ago, still hull 38% / armor 2%. By the rule they should be full after ~50 days. Why the
  engine does not repair them is unknown (TODO(RE)). repair_status now gives repair_expected / repair_reason /
  expected_full_in_days and a `warning` when the HP contradicts the rule. Tests: tests/unit/test_minister_gaps_2418.py.

## 2026-12-22 Minister gap 2419.01: claims on our systems, repair blocker candidates (f887323; unit-tested + run on the 2418.07 and 2419.01 saves)
- `list_claims_on_us {war_id?, only_occupied?}`: for each of our systems claimed by another met country, it lists the claimants
  (claim count, date, at war with us), the controller, our colonies there with their controllers, `occupied_by_claimant`
  and `lost_in_status_quo`. `list_wars` rows in `our_systems_enemy_occupies` now carry `claimed_by` / `controller_claims_it`.
  Rule source: WAROVERVIEW_STATUS_QUO_DESC (an occupier keeps the occupied systems it claims). **Verified** on the 2419.01
  save (claims data, 6 systems that would go to country 12). **Unverified**: whether colonies in such a system change owner too.
- repair_status `possible_blockers`, set when a fleet sits at our starbase and is damaged: `stale_mia_record` (the fleet is back on the
  map but still carries `mia_type`; `gamestate.stale_mia_record`) and `enemy_occupied_colony_in_system`. Each has a `test`
  (merge or split the fleet; retake the planet, or use another starbase). The HP-contradiction warning lists them.
  Evidence from Procyon (355) at 2418.07: fleets 1514 and 727 were idle at our starhold 69 (no shipyard) for 104 and 357 days
  after combat without repairing. Both had a stale MIA record, and colony 409 was held by country 1. The starbase itself
  repaired. Across all countries, some fleets with a stale MIA record did repair, so the correlation is weak. Both
  candidates are **TODO(RE)**, neither is verified.

### 2026-12-22 minister gap 2421: forced retreat and slow fights in combat_assessment (a99c868; unit-tested only)
- Case: the verdict said "we win, enemy destroyed ~day 103, keep ~80%". Fleets 727 and 1514 started at 63% condition,
  lost ships, and went `mia_emergency_ftl` with no order about 34 days into the battle at Sol. The enemy had fleets
  there plus the captured starfortress.
- Defines (**verified** in common/defines): SHIP_DISENGAGE_HEALTH_THRESHOLD 0.5, SHIP_DISENGAGE_BASE_CHANCE 0.75,
  SHIP_DISENGAGE_MAX 0.5, SHIP_DISENGAGE_FRIENDLY_TERRITORY_MULT 1.25, COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL 14,
  EMERGENCY_FTL_LOST_RISK 0.05 / DAMAGE_RISK 0.25 / DAMAGE_AMOUNT 0.75, TRANSPORT_RETREAT_HEALTH_THRESHOLD 0.75.
- Model: `_layered_fight(..., retreat={'health','min_days'})`. A side whose groups can all retreat disengages on
  the first day its pooled (armor+hull)/(armor_max+hull_max) is below the threshold, and leaves on that day but
  not before min_days. Starbases have `can_retreat=False`. The pooled ratio stands in for per-ship disengage rolls.
  **Inferred, not documented**: a fleet auto-FTLs once its ships disengage (from the minister's observation).
- `_sim_verdict` names the earliest event: "forced retreat" / "enemy breaks off" / "we win" / "we lose" /
  "no decision". It appends SLOW after day 30 and UNREALISTIC after day 100 (constants in actions_combat).
- `_combat_assessment` with no system_id: when all given enemy fleets sit in one system (not MIA) whose starbase
  owner is hostile to us, that starbase joins the enemy side (`system_auto_included`).
- Not modelled: the per-ship chances, the friendly territory x1.25, the no_retreat doctrine / trait, FTL losses.
- No ROE or retreat-threshold setting exists. The closest controls are `set_fleet_stance` (evasive / passive) and
  the manual `emergency_retreat` action.

## Peace terms and hostile bombardment (2026-12-22, minister gap 2421.07)
- Peace terms, static RE only (v4.6.2): the war overview's term index 1 / 2 / 3 means force demands / status quo /
  surrender. The peace action ctor maps it to +0x64 = 2 / 0 / 1; 4 means none. So `+0x64` 0 = status quo,
  1 = we surrender, 2 = we demand their surrender. The old "1 = DEMANDING_SURRENDER" line above was the AI reading
  the offer it receives. `offer_peace` now takes `term` (status_quo / surrender / demand_surrender). A real surrender
  needs `accept_losses=true`. Verified: unit tests only; dry runs in game still to do.
- What a term hands over comes from `common/war_goals`. `cede_claims` is absent (all eligible claims), `occupied_only`
  or `no`. `surrender_acceptance` is the AI modifier. The `on_accept` custom_tooltips word the effect.
  wg_humiliation: surrender_acceptance -25; the winner gets +100 influence and the loser gets `humiliated` for 3600 days.
  Which claims count as "eligible" is TODO(RE).
- Bombardment save fields on a planet: `last_bombardment` (0.01.01 = never), `orbital_devastation`, `bombardment_damage`,
  `orbital_bombardment_damage_armies` / `_pops`. `colony.pop_to_kill_from_devastation` is a pop group ID, not a count.
  An attacking fleet shows in `movement_manager.orbit.orbitable.planet` and has a `ground_support_stance`.
  Checked on the 2421.07.01 save: Earth showed devastation 69.04 with Thari "Raging Sea" in orbit.
  `bombardment_status.our_planets_bombarded` and the HIGH alert `planet_bombarded` list these planets, with a history in
  `bombarded_planets.json`.

## 2026-12-22 minister gap 2364.05 (Othari war: co-belligerent peace, attack_fleet without a reason)
- Peace offers come only from the primary on each side. As a co-attacker (Nharr leads), all three offer_peace
  dry runs were refused by the game with "Only the main attacker or defender can send offers". Verified in game.
  `list_wars` now gives `our_role` (our own `call_type` in the war's attackers / defenders) and `our_war_leader`.
  `offer_peace` refuses before sending anything when our role is not `primary`.
- `wg_absorption` in that war was the war's own `defender_war_goal` (`have_defender_war_goal = yes`), not a tool
  mix-up. End-threat goals (`wg_end_threat_swarm`) have `surrender_acceptance -1000`. The game added "Our war goal
  does not permit us to do this" to surrender / demand_surrender there.
- attack_fleet (fleet_follow) on a fleet already fighting ours in the same system: game_ok, but the save showed no
  change. The action now reads the save before the order: target gone, already in combat with it, same system, or
  `current_order` already naming the target (that order's key name is TODO(RE); any value equal to the target id
  counts). The confirmation wrapper turns this `unconfirmed_hint` into the warning. Verified: unit tests only.

## 2026-12-22 minister gap 2367.11: species rights of a species with its own entry (captured hive mind on Twax Prime)
- Save: `standard_species_rights_module.species_rights` holds per-species entries; species 103 (captured hive mind,
  3,167 pops) had its own entry `citizenship_purge` / `purge_normal`, while `default` says `citizenship_full`.
- **Core bug (static RE, build OK, not reloaded yet):** `rights_raw` read the settings via kSrGetSettings (sub_8d8ea0) =
  the category default only, hence "species 103 already has citizenship_full". It was right only for species without
  their own entry. An applied change on such a species would have copied the default's other slots onto it.
  Fix: the third call in kSpeciesRightsUi, `kSrGetSpecies = 0x77` -> sub_8d8990(module, species, uint8_t* explicit_out),
  is the per-species lookup (explicit entry first, then the default); messages end in "(own settings)" / "(default
  settings)". Python `_send_right` refuses non-dry changes on a species with its own entry unless a dry-run probe
  carries that marker (an old core is detected), and flags `readback_conflict` when the core says "already has" but the
  save differs.
- **Game rule (from the game files, checked on the 2367 dump):** without BioGenesis a lonely hive-mind pop
  (`is_lonely_hive_mind_pop`, common/scripted_triggers/00_scripted_triggers.txt) may only take citizenship_purge
  (others fail with `lonely_hive_mind_pops_kill_themselves_citizenship`) and purge_normal (others:
  `lonely_hive_mind_pops_kill_themselves_purge_type`). Not a tool bug. The game's command validator still never checks
  potential / allow, so the Python evaluator is the only gate.
- Evaluator: scripted triggers in rights conditions expand (yes -> AND body, no -> NAND body; has_*_dlc, $param$ and
  country-scope bodies stay), proper if / else_if / else chain (several ifs plus else in one block -> undecided),
  `always` atom (was undecided before!), `uncertain_triggers` per option. set_citizenship takes every citizenship type.
- Verified: unit tests (tests/unit/test_minister_gaps_2367.py) and the 2367.11 dump (Python side only). Not verified in
  game: the new core's per-species read (needs a reload).

## 2026-12-22 Core reload for gap 2367.11 (verified in game)
- `tools/reload_core.py` copies `native/build/bridge_core.dll` of the checkout it runs from. Run from the main checkout
  it loaded that checkout's 2026-12-14 build (the fresh core was built in the worktree): health 42 pass / 5 fail
  (`unknown op: habitability`, demolish / anomaly / excavation / special-project rejects returned None). A second
  reload from the worktree a few minutes later (game paused) loaded the new core: health 47 pass / 0 fail.
- Guard: reload_core now refuses a dll older than any `native/src/*.cpp|*.h` (`--allow-stale` overrides) and warns
  when the new `core_build` is older than the old one.
- Verified: `set_species_right` dry run on Nharr (species 8, rights_entry species_rights) -> "game accepts ...
  (slot +0x20, own settings)"; species 103 `living_standard_normal` refused by the game-file potential
  (`is_purged_not_neutered`).

### 2026-12-22 minister gap 2370.05: monthly buy budgets priced at the first recorded price
- Order 39 (buy 110 consumer goods) skipped on 2370.05.01; list_monthly_trades said "start value covered every buy, cause
  unknown". trade_order_prices.json kept only the FIRST price per order (3.455 from 2353.05) as the drift baseline, and
  unfilled_monthly_trades / monthly_buy_budget priced buys with it. The market stood at ~7/unit: 110 x 7 = ~770 > ~720
  trade at the tick, so the known cause (not enough trade value on the 1st, inferred) fits.
- Fix: the alerts check now also writes `unit_last` / `last_date` (latest one-lot quote). `actions_market._order_unit`
  prefers it; a price older than PRICE_FRESH_DAYS (45) or a first-only price is stale. A stale price never reports
  "covered" (None = inconclusive, nothing logged to unexplained_trade_skips.jsonl). Both checks multiply by an execution
  factor = what the game charged for this month's executed buys / their amount x recorded unit (>= 1, like
  actions_economy.price_calibration). Budget gets `tight` + `stale_price_ids` (tick line TRADE TIGHT).
- Unit-tested only (tests/unit/test_minister_gaps_2370.py, static check in test_static_pitfalls.py); the price rule of
  execution is still TODO(RE).

## 2026-12-22 Minister gap 2371.04: one-off stockpile spends (stock_changes, c074dcf)
- Symptom: food 386 -> 65, minerals 350 -> 123 in one month (2371.03 -> 04) while the budget forecast said +26 / +124.
- Verified on the 2371.07 / 2371.10 dumps: the budget (current_month / last_month) has only monthly categories, no one-off
  section. Queued builds are `construction.item_mgr.items.<id> = {queue, paying_country, progress, progress_needed,
  resources {what was charged}, buildable_<kind> {...}}`; some entries are `<id>=none`. Kinds seen: planet_building /
  planet_replace_building / planet_upgrade_building {building, planet, zone[, replace_building|upgrade_building]},
  district {district, planet}, clear_deposit_blocker {deposit, planet}, starbase_upgrade {starbase_upgrade, starbase},
  ship {ship_design_implementation{design}, orbitable{starbase}}. Starbase building/module and megastructure kinds not
  seen yet (handled generically). 2371.04's drop = building_clone_vats on planet 133, 350 minerals + 350 food.
- Planet `owner` was missing on planet 133 in the dump: name lookups read the planet ids directly.
- Tool: every alerts check writes stock_ledger.json (stock, forecast net incl. monthly trades, paid items; 240 records;
  future-dated records dropped; reset by load_game). stock_changes explains intervals; LOW alert one_off_spends (> 100).
- Static check test_skill_state_files_are_gitignored_and_ledgers_reset_on_load caught colony_roster.json and plans.json
  missing from .gitignore. Unit-tested + smoke-tested on the real dump; not yet run through the live MCP server.

## 2026-12-22: minister gap 2373.08 - refit order shown for months, shipyard empty, cruisers never refitted
Minister report (campaign 9): the 2nd Fleet (fleet 727) showed a refit order for months, the Sol shipyard queue stayed
empty, military power did not change, and `query_gamestate ships.<id>` refused our own ships.
Verified from the dumps:
- 2373.09.02: the order is `fleet.current_order.upgrade_design_at_orbitable_fleet_order = {orbitable {starbase=0},
  queue=3, self_upgrading, can_reach, order_id, status = [{ship, upgrade_implementation {design}, build_queue_item,
  value, status}]}`. 21 ships `upgrade_none`; 3 cruisers (design 268437937 -> 16778600) `upgrade_waiting`, value 54.4368,
  build_queue_item 4294967295 (none). Shipyard queue 3 (Sol, simultaneous=2) had no construction items.
- 2373.11.01: fleet 727's order is only `aggressive_stance_fleet_order`; the 3 cruisers still have
  `ship_design_implementation.upgrade = 16778600`. So the refit order ended without refitting them. 2374.03.01: same,
  plus fleets 1514 (30 ships) and 50334637 (6) with upgrades due and no refit order.
Not known: what `value` is (equal for ships of one design; maybe the refit cost), and why the game never created the
build items (TODO(RE)).
Tool change: action `refit_status(fleet_id=None)`: fleets with a refit order (per ship status, from -> to design,
build item, value, shipyard queue items, `stalled`) and `upgradable_without_refit_order` (ships whose `upgrade` names
a design). The fog filter now allows `ships.<id>` for ships of our own fleets. Unit-tested
(tests/unit/test_minister_gaps_2373.py); smoke-tested on the 2374.03.01 dump only.
- 2026-12-22 follow-up (minister 2374.05): `stalled` showed while the fleet still flew to Sol (dump 2374.05.01:
  `movement_manager.state = move_system`, inside system 4, `path.date` = arrival 2374.05.11). refit_rows now has
  `en_route` (state not move_idle) and `arrives` (path.date); only an idle fleet counts as stalled. Rows carry
  `from_design_id`: the old and new design can render the same name ("Heraclea" -> "Heraclea", 268437937 -> 16778600).
  Dump 2374.07.01: fleet 727 move_idle at the starbase, 3 cruisers still upgrade_waiting with no build item, queue
  empty, so `stalled` = true. Why the game creates no build item is still unknown (TODO(RE)).

### 2026-12-22 refit_status: refit target can be an outdated design (minister 2374.07, 2nd Fleet)
- Verified in dumps 2374.09.06 / 2374.10.10: the 2nd Fleet refit was not stuck for good. At 09.06 one cruiser was
  `upgrade_upgrading` with a shipyard item (38 / 54.44), two `upgrade_waiting` with none; by 10.10 the first was
  `upgrade_done`. So one shipyard item at a time per queue, the others wait: normal, not a stall.
- Verified: the order's `upgrade_implementation.design` (16778600, role gunship) was no longer in our
  `ship_design_collection`; the ships' own `ship_design_implementation.upgrade` named 50333046 (role artillery). Both
  render "Heraclea": the auto-designer re-issued the name with a different role. The order keeps its old target, and a
  refitted ship stays due for the new design afterwards.
- refit_rows rows now carry from_role / to_role, target_outdated (target not in our design list) and
  current_upgrade_design_id / current_upgrade_role (when the ship's upgrade field differs from the order's target).
- Inferred, not verified: why nothing was being built at 2374.07.01 (the minister may have re-issued; order_id 75).

## 2026-12-23: minister gap 2375.04 - refit ships stay upgrade_waiting (static RE of 4.6.x; tool: refit_status estimate)
Symptom: 2nd Fleet 727, three cruisers upgrade_waiting with build_queue_item none for months, fleet idle at Sol, shipyard
queue empty, re-issuing the order changed nothing. VS = verified-static (exe read on disk), G = static guess; nothing
here is verified in game yet.
- Order layout (VS): per-ship array at order+0x30, count +0x3c, 0x28-byte entries; save writer e30e90: +8 ship,
  +0xc upgrade_implementation, +0x14 build_queue_item, +0x18 status (0 none, 1 waiting, 2 upgrading, 3 done,
  4 canceled), +0x20 value (int64, fixed point 1e5).
- `value` (VS) = refit time in days, set once at order creation (dfb9a0 ctor -> dfd350 init: slot 0x58 time / slot 0x50,
  which is 1.0 for this buildable); never updated and not a cost. Ineligible ships get status 0 there.
- waiting -> build item (VS): order update dfbd70 (order vtable slot 0x68) calls sub_dfc050 once the fleet is at the
  shipyard (order+0x61 / finished move sub-order: G). Per waiting ship it runs (a) shipyard valid and shipyard+0x4d == 0,
  (b) CanBuild c1a720 (design / construction-type checks, refusal STARBASE_CANNOT_UPGRADE_CONSTRUCTION_TYPE), (c) the
  resource gate sub_89e340. (a)/(b) failing drops the ship to upgrade_none for good; (c) failing changes nothing, the
  ship is retried on the next update. Success: sub_89e550 queues the item, status 2. Upgrading ships whose item vanished
  go back to waiting.
- The resource gate (VS, compare meaning G): per ship, that ship's GROSS refit cost (refund not deducted, all
  resources, x (1 + modifier 0xc5)) against the stockpile (country+0x2f40 vfunc 0xb8). Not a fleet total, no shipyard
  capacity check; ships in array order, later ones see what is left (if charging happens at queue time: G). Only the UI
  tooltip (f9b510 via c1b230) sums the fleet (FLEET_UPGRADE_CANT_AFFORD_NOW/EVER_TOOLTIP, MISSING_TREASURY).
- Cost (VS): c13f50 -> dd0c80 -> dd0d30. A section whose template changes costs the full new section; added components
  cost in full; removed parts fill refund pools x FLEET_UPGRADE_SECTION_COST_REFUND_MULT 0.75 / COMPONENT 0.90 (gated by
  ship-size flags), refund clamped to <= cost (sub_8cf8f0). Each cost entry is raised to at least oldSize+0x2f8[i] (G).
  c13f50 then multiplies cost and refund by (1 + modifier 0xc5), clamped <= 1.0 under a game-rule bit.
  FLEET_UPGRADE_TIME_COST_MULT 0.5 is only in the time function c140b0: time = max(1, gross / full design cost) x build
  time x 0.5.
- SIGs (make_sig, unique in 4.6.x; not in signatures.h, no native op uses them yet):
  - dfc050 `48 89 5C 24 08 55 56 57 41 54 41 55 41 56 41 57 48 8B EC 48 81 EC 80 00 00 00 4C 8B F9 48 8B 15 ?? ?? ?? ?? 48 85 D2 74 ?? 48 8B 01 44 8B 40 40 41 8B C0 25 FF FF FF 00 3B 42 20 73 ?? 8B C8 48 03 C9 48 8B 42 18 48 8B 7C C8 08 48 85 FF 74 ??`
  - dfbd70 `48 89 5C 24 20 48 89 54 24 10 55 56 57 48 8B EC 48 83 EC 50 48 8B D9 48 89 4D D0 48 8D 45 28 48 89 45 D8 80 79 61 00 0F 85`
  - 89e340 `40 55 41 54 41 55 41 56 41 57 48 81 EC 90 00 00 00 48 8D 6C 24 20 48 89 9D A0 00 00 00 48 89 B5 A8 00 00 00 48 89 BD B0 00 00 00 49 8B F9 4D 8B F0 48 8B F2 48 8B D9 48 8B 01 FF 50 08 84 C0 0F 84 ?? ?? ?? ?? 80 7B 4D 00 0F 85`
  - c13f50 `48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 41 57 48 83 EC 70 49 8B E9 49 8B F0 4C 8B 8C 24 A0 00 00 00 4C 8B C5 E8`
  - dd0c80 `48 89 5C 24 08 48 89 6C 24 10 48 89 74 24 18 57 48 83 EC 30 48 8B 41 40 48 8B D9 48 83 C1 40 49 8B F9 49 8B F0 48 8B EA FF 90 90 00 00 00 4C 8B 15`
  - dd0d30 `4C 89 4C 24 20 4C 89 44 24 18 48 89 4C 24 08 55 56 57 41 54 41 55 41 56 41 57 48 81 EC 90 01 00 00 48 8D 6C 24 20 48 89 9D B8 01 00 00 4D 8B F0 8B DA 48 8B F9 48 8B 81 18 05 00 00 48 81 C1 18 05 00 00 FF 50 10 48 63 97 44 0A 00 00 85 D2 78 ?? 3B 50 2C 7D ?? 4C 69 EA 10 01 00 00`
  - 8cf8f0 `48 89 5C 24 08 48 8B 01 48 8B DA 4C 8B D1 4C 63 58 0C 4D 85 DB 7E ?? 33 C0 0F 1F 80 00 00 00 00 48 8B 0B`
  - c140b0 `40 55 41 54 41 55 41 56 41 57 48 81 EC F0 00 00 00 48 8D 6C 24 30 48 89 9D F0 00 00 00 48 89 B5 F8 00 00 00 48 89 BD 00 01 00 00 4D 8B E1 4D 8B F8 8B DA 4C 8B E9 4C 8B 35`
  - dfb9a0 `40 55 53 56 57 41 54 41 55 41 56 41 57 48 8D 6C 24 E1 48 81 EC 98 00 00 00 4C 63 B2 2C 03 00 00`
- Tool (this commit): actions_combat.part_costs() (section / component base costs from the game files, file-local
  @vars first) and actions_war.refit_gross_estimate(); refit_rows adds refit_cost_estimate + short_of to each waiting
  row without a build item and waiting_for_resources to the fleet. Estimate leaves out modifier 0xc5 and the size
  minimum. Dump 2376.10.01: 1,322 / 1,564 / 1,564 alloys needed vs 1,244 in stock (crystals 4.7 vs 73) - consistent
  with the alloy gate. The 2372.06 ledger charge (42.56 alloys net) shows the charged figure is far lower (refund
  netted, modifiers): G why.
- Open TODO(RE): name of modifier 0xc5; what vfunc 0xb8 compares; when the cost is charged and the refund credited;
  shipyard+0x4d; ship+0x510 bit 7; sub_dfd7b0 / order+0x61; update frequency; the ship-size bit-14 term (sub_c1ef00,
  0x3396dd0).

## 2026-12-23 Cancelling / re-targeting a refit order (minister gap 2377.12)
- Ask: fleet 727 waits for alloys on a refit to a replaced auto-design; `fleet_upgrade` is refused "This Fleet is
  already being upgraded." (validator text; it checks the fleet's current order before anything else).
- The UI has no "cancel this order" command. A non-append order replaces the fleet's order (verified earlier, see the
  2026-12-17 fleet-order entries), so the UI way to drop a refit is any move order; an in-place move to the star of
  the current system keeps the fleet where it is.
- Static only (G): the refit order's vtable slot 0x60 (dfcdb0, "on end / cancel") walks the order's ship rows and
  removes their build items from the shipyard queue (sub_89e040). That replacing the order calls slot 0x60 is a guess
  from the vtable shape, not traced. Whether a ship already in the shipyard is refunded is unknown: TODO(RE).
- Tool: actions_war `cancel_fleet_upgrade {fleet_id, dry_run}` (non-append `fleet_move` target_type 1 to the system's
  star; refuses a fleet on a hyperlane; warns about ships that hold a build item; post_check `refit_cancel` reads the
  next snapshot and warns if the order is still there) and `upgrade_fleet replace=true` (dry run: the move's dry run +
  new_targets with the current auto-design and its gross cost estimate; live: move, then retry the upgrade order up to
  3 s while the old order ends; a refusal then says the fleet has no refit order). Unit-tested only; not run in game.
- Verified in game 2378.07.14 (campaign 9, fleet 727): `cancel_fleet_upgrade` after the in-shipyard ship had finished;
  the post_check read the refit order back as gone. The remaining upgrade_waiting ship (no build item) stayed
  unrefitted. Still open: what happens to a ship that holds a build item when its order is replaced (refund).

## 2026-12-23 Minister gap 2407.01: naval cap 589 -> 530 = federation fleet contribution (verified live)
- Cause: our federation (id 0) enacted `law_category_fleet_contribution = fleet_contribution_low` about 2406.10.02
  (`federation_progression.timed_modifier.items` holds `federation_law_category_fleet_contribution_cooldown` with days left of
  `@cooldown = 3600`). `common/federation_laws/02_fleet_contribution.txt`: `federation_fleet_contribution_factor` none 0 /
  low 0.1 / medium 0.2 / high 0.3; loc "Members transfer 10% of their Naval Capacity to the federation". 589 x 0.9 = 530.1,
  which matches the live top-bar value.
- Save layout: country `federation = <id>`; `federation[id].federation_progression.laws` maps law category -> law; the federation
  name is a template (`key = "%ADJ%"`), render it with `localisation.render`.
- `naval_capacity_breakdown` now returns `federation_contribution` (law, factor, enacted_est, cooldown days left,
  `max_before_contribution_est`, `transferred_est`), takes the share out before `implied_mult`, says it in `explain`, and
  `since_last_record.federation_contribution` shows a law change. Changing the law is a federation law vote; no tool for it yet
  (`action_vote_for_federation_law` is only a known diplomatic action label).
- Not done: the other `country_naval_cap_mult` sources (edicts, policies, ethics, traditions, civics, agenda, resolutions) are still
  lumped in `implied_mult`; the console whitelist only allows `country_*_cap_add` probes.

## Downgrade a building (2026-12-23, static only, v4.6.2; minister gap 2430.09)
- Planet view sub_16ab5d0 opens one dialog (ctor sub_11ae790) for DOWNGRADE_BUILDING and DESTROY_BUILDING. DOWNGRADE when
  sub_4adb30(type) (the type's upgrade-from list, count +0x61c / array +0x610, has a root other than the type itself) and
  !(building +0x1a8 & 1). Bit 1 (mask 2) of +0x1a8 is the disabled flag; bit 0 is unknown.
- Confirm -> sub_11b19e0(&colony, &building, &country): sub_eec030 (the building is on the colony), then a 0x30-byte command,
  vtable 0x2584c08: +0x20 colony ID, +0x24 building ID, +0x28 country ID; PostCommand. Validator slot 0x40 = sub_784fb0, no
  reason text; it does not check a lower tier or ownership. Execute sub_eee270 fires on_action "on_building_downgraded".
  (Vtable 0x2584b50 / sub_f03ad0 is the destroy / remove-holding branch.)
- Signature kBuildingDowngrade (1 hit at 0x11b1adb, the sub_eec030 call), vtable from the rel32 at +0x3e. Pipe op
  `building_downgrade {colony_id, building_id, dry_run}`; the core refuses flag bit 0. Action `downgrade_building
  {planet_id, building_id}`: refuses types with no lower tier, and the capitals (two lower tiers: which one the game picks is
  unverified); reads the type back from a fresh save (`confirmed`). Not yet run in game (needs a core reload).
- 2026-12-23, verified live (core reloaded, game paused at 2431.03): health 48/0, `sig BuildingDowngrade: 1 hit(s)`. Dry runs
  accepted by the game's validator for two disabled factory_3 (flags=2): planet 3 / building 1312 (colony 2264924160) and
  planet 409 / building 16778440 (colony 58), both to factory_2. A real downgrade is the minister's; still unverified: the executed
  type change and whether the disabled flag survives it.
- 2026-12-23, verified live (the minister's two real sends, dump of 2431.04.13): the game does NOT drop one tier. It kills the
  old record (`killed=yes`, same id) and builds the ROOT of the upgrade chain as a NEW building id in the same `position`:
  factory_3 -> building_factory_1 on both colonies (Earth: new id 33556301, pos 0; planet 409: new id 1896, pos 3), absent
  from the 2431.01.01 autosave. The new building has no disabled flag (it is switched on again). It executed while the game was
  paused. The tool's earlier "one tier" claim (factory_3 -> factory_2) was wrong: `_building_downgrades` now maps a type to its
  chain root and leaves out branching chains (the capitals); the action reads the replacement back (`old_killed`,
  `new_building_id`, `type_now`, `enabled_now`; `confirmed` = old killed and the new type is the root). strategic_report's
  downgrade savings use the root too. To reach a middle tier: downgrade, then upgrade normally.
- 2431.05, live (the minister downgraded 4 physics_lab_2): all 4 executed (dump 2431.05.10: physics_lab_1 ids 1897-1900; the old
  records are GONE from `buildings=`, no `killed=yes` record), yet each returned `confirmed: false, type_now: physics_lab_2`.
  The command runs on a later tick: one export 0.5 s after the send can still show the old building. The read-back now
  polls up to 4 exports (0.5 s apart) until the old record is killed or gone or a replacement appears.

## war_status (2026-12-23, minister gap 2442.12; verified on the dump 2443.10.20)
- Our wars: `war=` entries whose `attackers` / `defenders` list a `{country=<us>}`; `call_type` is primary / alliance / ...;
  `attacker_war_exhaustion` / `defender_war_exhaustion` are fractions (0.21 = 21%).
- Occupation of a system: the system belongs to us by starbase owner (`_system_owners`), and its first planet's
  `controller` is not us. Occupied colony: planet with `colony`, `owner` = us, `controller` != us.
- Foreign armies on our planets: `army=` entries keyed by `colony` (a colony id, not a planet id: map via the planet's
  `colony` field) with `owner` != us. Live check: CoM held Bidiza 299, Twaxdar 481, Yiriam 583 and colony Twax Prime
  (planet 76) with 3 armies, 1200 hp; allies Nharr / Thari, enemies Bryll / CoM, matching the war screen.

## 2026-12-23 war_guard (emperor 2448: strong fleets idled while CoM held Eltheen, Li'e and Iswyria)
- `actions_war.war_guard_of(s, ws)` / action `war_guard`, printed by war_loop each step (every ALERT stops at step end) and
  warsum. Checks: our system held or with visible hostile warfleets and no fleet of ours >= that power in it or ordered to
  it / a neighbour; fleet >= 2000 power idle (move_idle, not in combat, not in a hostile-owned / held system) or
  move_stall while something of ours is held / raided; such a fleet in foreign territory while a system is unanswered
  (one line per fleet); threat lines for hostile fleets in / next to our territory with hyperlane jumps per strong fleet.
  war_loop also stops when a system / colony of ours is newly held during war (`newly_held`).
- Ownership of fleets: `country.fleets_manager.owned_fleets` (fleet records have no owner). Destination:
  `movement_manager.target_coordinate.origin` (4294967295 = none). Leashes (`leashes.json`, `{fid: sid}`, no expiry)
  exempt a fleet from the idle / abroad checks. Hostile power counts fleets only (no starbases). Jumps ignore closed borders.
- Verified read-only on the dump 2448.12.09: 4 held systems, 2 answered by Storm Surge -> Eltheen; Iswyria / Bidiza and
  raids at Saphiban (10740), Zoldiore (16191) unanswered; 1st / 2nd Fleet idle at Brius 2 jumps from Saphiban flagged.

## 2026-12-23 war_map (minister gap 2449: one wartime picture, orders ready to send)
- `run_action war_map` (actions_war.war_map_of, pure; read-only on the game, one save read). Threats = visible hostile military
  fleets + transports in our territory or <= 3 jumps of it (hyperlane BFS, closed borders ignored), power, system owner,
  moved since the last snapshot. Strong = our fleets >= 2000 with order / destination / ETA / idle / stalled since.
  Assignments per threatened system (summed hostile power; our territory first): nearest free unleashed fleet not in combat
  with >= 1.5x ('send'; on equal jumps the weakest that wins) / already there or heading there or to a neighbour ('answered') /
  nearest fleets that together reach it ('combine') / 'outmatched' / 'no_free_fleet'. Holdings = occupied systems/colonies.
- Hostile destinations are NOT reported (the UI does not show them): only the lane a hostile fleet in transit is on.
- Move memory: `.claude/skills/stellaris-minister/war_map_last.json` (gitignored), keyed by snapshot date: a new date shifts cur
  to prev, the same date compares with the same prev again, so the hook and war_loop can both call it on one dump.
- war_loop.py: prints the lines each step ("map: ..."), stops at war when `assignment_signature` (sid:status:ids;...) differs
  from the previous step / the start. Prompt hook (tools/watchlist.py): `【WAR MAP】` block first while at war, a loud kind
  (repeats every prompt, never folded into "unchanged").
- Verified on dump 2448.12.09 (static: no game command sent): 10 threats, 6 strong, 6 assignments, 4 holdings; block 3.6 s per
  new dump (cached by dump mtime). Known: 'combine' may pull fleets 11-26 jumps away (nearest available, no distance cap).

### 2026-12-23 war_map: COMBINE rally point + FAR flag (minister feedback 2449)
- COMBINE no longer sends every fleet straight at the target (they arrive one by one and lose one by one). `rally`: the
  system <= 2 jumps from the target, not the target, with no visible hostile group and not held by a hostile
  (`_system_controllers`), minimising the slowest fleet's jumps, then our territory, then nearness. `move_fleet` goes to the
  rally; `rally.then` = merge_fleets (all picked ids) + move_fleet to the target. No such system: note + line say so.
- `far_jumps` / `far_note` on SEND / COMBINE whose moving fleets are > WAR_MAP_FAR (10) jumps away; lines show `FAR Nj`.
- Verified on dump 2448.12.09 (pure read): Zoldiore combine rallies at Zaurak (2 jumps, slowest 11); Sarack / Xraneax /
  Tendor sends flagged FAR 18 / 20 / 26. Jumps still ignore closed borders (find_route for the real path).

### 2026-12-24 Repair: the starbase rule, stuck combat records, send_to_repair; STALLED counts sublight (minister 2450.12)
- Repair rule (verified, `common/game_rules/00_rules.txt:1559` `can_orbitable_repair_ships`): a starbase repairs at
  starport level or above, or as citadel / juggernaut / mercenary enclave / arkship, or with module
  `waystation_repair_bay`, and only while its station is not disabled (save: the station ship has `disabled = yes`).
  Outposts never repair. Mega shipyards also repair (not modelled). `actions_combat._starbase_docks` applies it
  (`can_repair`, `station_orbits_planet` = the planet a fleet must orbit).
- Stuck combat record (CORRELATION ONLY, TODO(RE)): an ordinary fight resets `fleet.combat.start_date` to 0.01.01 when it
  ends. Campaign 9 dump 2451.05.18: Black Tide 33557205 kept start_date 2441.04.27 (begun in system 472, now at Sol),
  Typhoon 184552736 2434.02.15, 3rd Fleet 1514 2449.12.15, no opponent in `in_combat_with`; none of them regained hull or
  armor for years, not even component regen, while Storm Surge beside them (record reset) did.
  `gamestate.stuck_combat_record` = record >= 30 days old with no live opponent. The old gamestate comment "start_date is
  the last fight, unusable" was wrong and is corrected.
- `send_to_repair {fleet_id, dock_system_id?, dry_run?}`: normal record -> move_fleet to the dock's planet; stuck record
  -> `fleet_split` of ALL ships into a new fleet (fresh record; the pipe accepts an all-ships split, verified by dry run;
  Python `split_fleet` still refuses it), new fleet found by diffing `fleets_live`, then moved. A split loses the fleet name
  and template. Real send not yet verified (owed: does the new fleet repair).
- war_map `repair` / lines `REPAIR <id> <name> <cond>% at <sys>: <why>, nearest dock X(id) Nj -> send_to_repair`: our fleets
  not in combat, not leashed, not committed to an assignment, below 90% condition, for which `repair_gap` says they are not
  repairing. Not alerts (war_loop does not stop on them). Smoke on dump 2452.02.16: Black Tide 43% at Sol listed.
- move_stall false STALLED on 1st / 2nd Fleet: short trips are dominated by sublight travel inside systems, ~0.11-0.14 days
  per sublight unit (94 days for lane 41 + sublight 691; 60 days for lane 46 + sublight 468). Allowed days now
  10 x lane + 0.5 x sublight (`STALL_DAYS_PER_SUBLIGHT`); the row has `sublight`. Smoke 2452.02.16: 727 / 50334637 / Typhoon
  no longer flagged; the Feggor 2408 case (1440 days for lane 22) still is.

## 2026-12-24 war_map / war_watch fixes (minister reports 2451 A-D) - unit-tested only, no live smoke yet
- Jumps in war_map / war_guard now follow `_route`'s passability (`_passable`, `_jumps_from`): a system behind closed
  borders no longer counts as N jumps away by plain lane count.
- ALERT STUCK reworked: immediate `holds no path` when ordered away with no path and not in transit; after 20+ days the
  alert fires only when the path ends at the fleet's own system, the eta is past (None), or the eta slipped by at least
  max(30, dwell/2) days. A slow but progressing move (stable eta) is no longer STUCK. Memory move_since =
  `id@at>dest|since|first_eta` (old entries without an eta are tolerated).
- `PATH SHORT` lines: the game's path ends before the destination (blocked route); strong rows carry stuck_days,
  stuck_why, path_ends_short.
- Assignments skip stuck fleets (`skipped_stuck`) and a fleet/target pair that has stayed suggested for 90 days without
  the fleet getting closer (`skipped_bad_route`, WAR_MAP_BAD_ROUTE_DAYS). Hysteresis: last run's holder of a threat gets
  2 jumps of credit in the pick order, so near-ties no longer flip the assignment every run.
- war_watch (`report` and `report_live`): only warships make "our system" / "next to our fleets" (a lone transport raised
  ALERTs); the tag names our strongest fleet there, e.g. `[next to our fleet 7 Home Guard at Home]`. The history file keeps
  the bare category, so a different fleet of ours being near does not re-trigger "moved".

## 2026-12-24 Fleet Repair button (send_to_repair rewrite, minister 2451 Sol reports)
- Docked vs orbiting (verified on the 2451 save): a fleet docked at a starbase shows
  `movement_manager.orbit.orbitable = {starbase = X}`. `move_fleet` to the starbase's planet leaves it at
  `{planet = P}`, which does **not** dock and does **not** repair. The old send_to_repair (split, then move to the dock's
  planet) therefore never repaired anything (Sol, split fleet 150998267). `repair_status.at_our_starbase`, `repair_gap`
  and `_repair_expectation` now test the docked starbase id, not the system.
- The Repair button (FLEET_VIEW_REPAIR) click handler is 0x16d60d0, anchor 0x16d6172 = `kRepairBuilder` (4.6.2, 1 hit;
  static read). It news a 0x30 repair order (vtbl 0x25c6520, +8 = global default sub-object 0x3358200, constants as in
  signatures.h) and posts it through the **generic fleet-order command**, the same class as the science-ship Automate
  command (`kAutomationBuilder`: same vtbl / validate / clone). Correction: in that command +0x24 is the **player
  country id** (validate compares it with fleet+0x448, the owner), not an "automation type id" as noted before.
- Native op `fleet_repair {fleet_id, dry_run}` (`actions::fleet_repair`): builds order + command like the UI, validate
  with a PdxString reason (the game's refusal text comes back), dry_run stops after validate, else clone + PostCommand;
  then destroys its own order the way the UI does (`vf[0x38]` then `vf[0](order, 1)`). init checks the builder's alloc /
  command vtbl / validate / clone / post against the pointers resolved from the research and automation builders and
  logs REJECTED on any mismatch.
- send_to_repair = that button: refuses not-ours / starbase / nothing damaged / live battle, short-circuits when idle and
  docked at a repairing starbase, reports `starbase_here` (with `as_of` + `station_disabled`), our nearest repairing dock
  (an estimate: the game picks the dock itself) and any open combat record (info only). `dock_system_id` is gone.
- war_map REPAIR lines carry `[as of DATE]`, so a "station disabled" from an older snapshot is visibly older than a
  fresh send_to_repair (minister report A).
- Live 2454.06.09 (paused, core reloaded: `sig RepairBuilder: 1 hit(s)`, `repair builder: ok`, `repair=1`): dry_run
  accepted for 150998267 / 33555151 / 50334637, a bogus fleet refused (no reason text). Live on 150998267: the save then
  shows `current_order = { repair_fleet_order = { exclude_allied=no home_base=no sub_order = { orbit_planet_order = {
  orbitable = { starbase = 0 } star = { planet = <star id> } sub_order = { move_to_system_point_order ... } } } } }`,
  i.e. the game picked our Sol star fortress (starbase 0, 2 shipyards) and moves to dock at it, `orbit` emptied while
  moving. Still to verify after unpause: orbit becomes `{starbase = 0}` and the hull rises. The minister's other
  non-repairing fleets (1st Fleet orbiting Procyon A planet 403 next to starbase 69) fit the same planet-orbit cause.

## 2026-12-24 war_map / merge fixes from minister report 2454 a-d (ffc144d)
- (a) PATH SHORT is now flagged only when there is no lane route from the end of the fleet's movement path to its
  destination. Verified on dump 2454.08.19: six fleets in `move_wind_up` carried one-jump `movement_manager` paths
  (the game stores only the leg ahead, not the full route), so a short path is normal and not a sign of a bad order.
- (b) move_stall: for a partial path, the allowed time now includes the rest of the lane route from the path end
  (`_lane_route` + `STALL_SUBLIGHT_PER_JUMP`), so a fleet whose path is shorter than its route is not called STALLED.
- (c) Federation fleets. Marker verified: the fleet's ship designs carry `ship_owner_type = federation`
  (`gamestate.is_federation_fleet`). The game refuses a mixed merge with "You cannot merge your own fleets with
  Federation fleets" (minister's live merge_fleets). In the dump, Typhoon 184552736, Tsunami 251661517, 100666675 and
  150998267 are federation fleets; our fleets 727, 33555151 and 50334637 are not. war_map COMBINE now issues one merge per kind
  (own / federation), and scattered_fleets / mergeable_fleets group them by kind. TODO(RE): can two federation fleets
  merge with each other? Not tested live; the tools assume yes.
- (d) A fleet already in combat at the threatened system answers that threat. It gets no SEND / move order.
- Repair verified: after send_to_repair, the save showed FLEET_REPARATIONS_DONE for 150998267 at the Sol starbase,
  and its hull was full by 2454.06.09. This closes the 2026-12-24 repair item still to verify.

## 2026-12-24 Repair at allied docks (minister 2454.08)
- Verified live: send_to_repair works. 4th 150998267 hull 25.4 -> 100 by 2454.08.01 (armor 0 -> 100 by 08.19), 5th 33555151
  43.1 -> 100, both docked at Sol.
- The game's Repair order (`current_order = { repair_fleet_order = { exclude_allied = no home_base = no can_reach = yes ... } }`)
  picks allied docks too: the 2nd 727 sat in Sanach (system 21), docked at `orbit = { orbitable = { starbase = 468 } }`,
  a starbase that is not ours (fog denies its entry, so its level is unknown). While docked the order has no sub_order.
- repair_gap / war_map REPAIR now trust a repair_fleet_order with can_reach != no (no REPAIR line); can_reach = no
  is flagged. repair_status rows carry `game_repair_order` and `docked_at_other_starbase`.
- TODO(RE): does repair_fleet_order clear itself once the fleet is fully repaired? It is assumed to.

### 2026-12-24 assign_envoy mission names (minister 2454)
- Report: `assign_envoy {leader_id 67109186, country_id 33554459, mission improve_relations}` "printed nothing", envoy still idle.
  Verified: the bridge log has no `assign_leader 67109186` line at all, so no order reached the game. `improve_relations`
  (the save's assignment name that list_envoys prints) was not a valid mission and the call raised before the pipe.
- Fix (d6e49ff): the save's names are aliases (improve_relations / harm_relations / spy_networks / first_contact_system),
  case-insensitive; a bad mission or a missing country says "no order was sent"; improve / harm / recall results carry
  `order` and `state` (as ordered, list_envoys shows it from the next snapshot / refused). Unit-tested only, not live.
- Verified live 2026-12-24: the same call returned ok, output "leader 67109186 assigned", order mission improve; list_envoys (max_age_s 0) shows 67109186 on improve_relations with 33554459.

## Moves dropped under aggressive_stance_fleet_order; war_map ALERT IDLE; bombardment stance (2026-12-24, minister 2457.09)
- Seen (bridge log + save, not verified as cause): 2nd Fleet 727 and Tsunami 251661517, `fleet_stance aggressive`, at Avar (2)
  with the hostile planet Avar Prime 63, were ordered one jump into Navi (185 / 188) with the game running: every
  `move_fleet` came back rc=1, then the save held `current_order = aggressive_stance_fleet_order {target 4294967295,
  bombard_target 4294967295, return_coordinate {target {type 2, id 63}}, can_reach yes}`, state move_idle orbiting 63, no
  path. Hypothesis TODO(RE): the order the game gives an aggressive fleet engaging hostiles in its system replaces a player
  move out of it. Untested retry: set_fleet_stance passive first, then move_fleet, aggressive again on arrival (a stance
  change after the move in the same pause cancels the move - known pitfall). Dump 2458.03.03: 727, Tsunami and Typhoon
  still at Avar under that order, 67-140 days idle, no hostile fleet in sight.
- `move_post_check` now echoes `game_order` (order key, fleet_stance, target, returns_to) on a dropped move and, for
  aggressive_stance_fleet_order, puts the retry recipe first in order_dropped_warning.
- war_map `ALERT IDLE`: a strong fleet idle > 7 days (WAR_MAP_IDLE_NEAR_DAYS), >= 50% condition, not stalled, with a visible
  hostile military fleet of no more power in its system or 1 jump out; per fleet+hostile pair at most every 30 days (memory
  `idle_alerted`; the same snapshot date always repeats it, so hook / war_loop / reruns agree). Names the game order and the
  stance hint. Fleets only: hostile planets / starbases next to an idle fleet are not covered.
- Per-fleet bombardment stance: none to set in 4.x. `fleet.ground_support_stance` is a save field with no fleet button;
  `bombardment_status` used to print it as `stance` (default 'selective'), which read as a per-fleet setting. Rows now show
  `fleet_stance` and `save_ground_support_stance` and a fleets_note: the empire policy `orbital_bombardment` governs.

### Update 2026-12-24 (minister 2458.03): the passive recipe is withdrawn
- Verified live: `set_fleet_stance 727 passive`, then `move_fleet` 727 to Navi 310 - rc=1, dropped again; the fleet then held
  no current order at all and stayed idle 55 days. So the stance is not the cause. `attack_fleet` 727 -> hostile fleet
  83889471 (follow_order) moved it at once, via 29 towards enemy-held Furud 292.
- Dump 2458.06.10: 727 has no combat opponents and no stuck record; Navi 310 is held by country 12 (at war) with starhold 41,
  the lane 2-310 is direct (length 21); planet 63 has owner 12, controller 0. Why the game drops a move into Navi: TODO(RE).
- `move_post_check` (4c019c1) always echoes `game_order` on a drop (order key or None, fleet_stance, order_id, state, target,
  returns_to) and names attack_fleet / a move to a neighbouring system first as what worked; ALERT IDLE hint likewise.
- Owner labels: `find_route` path rows used the controller as `owner` (`_route` returns `_system_controllers`: Avar 2 read UNE,
  ours by occupation) while `list_invasion_targets` used `_system_owners` (CoM). Both now show the true owner as owner; the
  occupier goes in `controller` (find_route) / `system_controller` (list_invasion_targets) only when it differs. Passability
  still uses the controller.
- Open, TODO(RE): does a passive fleet on follow_order engage on arrival (the minister sets aggressive after contact).
- Minister 2458.11.09: no dropped Navi move went through after unpausing (the fleet sat with no order until re-ordered).
  move_fleet into Almach 546 (CoM, hostile starbase) was kept for 727 / Tsunami / Typhoon (orbit_planet_order, sub
  move_to_system_point_order), so hostile-held systems are not dropped in general. Dump 2458.12.01: move_fleet targets the
  orbit-0 star in both (Navi 185 pc_b_star, Almach 342 pc_g_star, both controller 12); no megastructure / bypass in either;
  flags alike. Navi-specific cause still TODO(RE). Passive follow_order engagement still untested (727 went aggressive
  before contact; the follow order survived the stance change).

### 2026-12-24 Transport route-danger guard (emperor 2458.12.23: TF21 / TF22 routed Rasalas -> Fuelia onto Werewolf 6.3k)
- Built (65afc2b, 8a11839): `actions_war.transport_route_danger` for `route_guarded` fleets (shipclass_transport, or
  military < ROUTE_WEAK_POWER 1000). A path system (start excluded) is dangerous for (a) a visible hostile warfleet in it,
  (b) a neighbour holding an at-war empire's warfleet stronger than our cover there, or (c) control by a country at war with us
  and no cover. An escort clears everything: our warfleet >= 1000 at the same start with the same destination, or attack_fleet
  following our own warfleet. Starting in danger = escape: (b) dropped. It returns a staging system (last own safe system
  before the first danger, else the nearest own safe one) and an escort (strongest own warfleet within 8 jumps of staging).
  Wired in move_fleet / park_fleet / attack_fleet (target ignored when not stronger) / land_armies; force=true warns.
  embark_armies refuses with a hostile warfleet in the spawn system. war_map: ALERT TRANSPORT DANGER for guarded fleets already
  moving (rest of save path.node from `at`, extended by _route); war_loop stops, the hook shows it.
- Verified live 2458.12.23: move_fleet 318769837 (TF22) Alpha Centauri -> Avar dry_run was refused before any pipe call:
  Rasalas (b), Fuelia (a), Hoedus (b), all Werewolf 83889471; staging Bidiza 299, escort Tsunami 251661517.
  war_map alerted three weak warfleets (50332321, 134219687, 134220014) en route to Aesir via Fuelia.
- Save fact: movement_manager path.node lists a system more than once (Rasalas twice in a row); dedupe before per-system logic.
- Known: a forced transport re-alerts on every war_map / war_loop step until it is out of danger. Positions come from the
  snapshot, so an escort ordered seconds earlier only counts after a fresh snapshot.

## 2026-12-24 Minister Stop guard (paused and idle) - built, hook NOT registered yet
- Minister 2458.12.23: three turns in a row ended with the game paused and no war_loop / wait_month running.
- `tools/stop_guard.py stop` is a Stop hook: blocks (`{"decision":"block","reason":...}`) when role = minister
  (compact_hooks.role_of), lifecycle_status says in_game + paused, no hold, and no python process whose command line has
  war_loop.py / wait_month.py (Get-CimInstance Win32_Process, ~1.3 s). Passes on stop_hook_active (the second stop of a turn,
  after the minister answered), pipe down, front end, running game, unknown pause, failed process scan, any exception.
- Hold: `tools/stop_guard.py hold "<reason>" [--minutes N]` writes `.claude/skills/stellaris-minister/hold.json`
  (gitignored), capped at 30 min; `release` ends it; `status` prints what the hook would decide.
- war_loop's normal exhaustion prints "LOOP ENDED - restart me".
- Verified: stdin payload with a main-checkout cwd blocked on the paused campaign (2458.12); worktree cwd passed; a 1-minute
  hold passed. Not live: the Stop entry in `.claude/settings.json` was refused by auto mode (config change); needs the user.

## 2026-12-24 Idle-fleet alerts (minister 2459.04.08, 2ae126b) - unit-tested, not yet seen live
- war_map emits `ALERT IDLE FLEET <id> ...` for an own military fleet (not federation, not transports) that has no
  order (or only `_IDLE_ORDERS` kinds) for 30 days in own territory or 7 days abroad, or that follows a fleet whose
  position has not changed for 10 days. Days come from war_map_last.json `pos_since` / `quiet_since`; with empty
  memory the clock starts at the first run, so nothing fires before the thresholds pass. Re-alert every 15 days.
- Follow target is `fleet.<id>.current_order.follow_order.fleet` (not `.target.fleet`); the target's position is
  used only if it is visible (fog guard).
- Each line names a remedy: the fleet's war_map assignment (move_fleet), an attackable visible threat, or
  `fleet_hold {fleet_id, reason, until_date}` which writes the local, gitignored
  `.claude/skills/stellaris-minister/fleet_holds.json` (remove=true clears; expired holds are ignored).
- `fleet_roster` lists every own military fleet: position, order kind, days in place, hold, and refreshes the same
  position memory.

## 2026-12-24 Threat blind spot: held systems and our fleets (minister 2459, 88ea381) - unit-tested, not yet seen live
- Case: a Werewolf-class hostile fleet sat next to the Navi systems we had occupied; war_map / war_guard only watched
  owned territory + N jumps, so nothing fired.
- `actions_core.our_held_systems(s)`: systems whose starbase we control plus systems with a planet we control but do
  not own. `_visible_systems` now seeds from owned | held (feeds combat `_vision`, `nearby_fleets`, warsum).
- war_map: threat BFS seeds from owned | held; a hostile fleet in or one jump from a system holding our military or
  transport fleet is a threat too (`where` = "a system we hold" / "next to our fleet(s) ...").
- `ALERT HOSTILE NEAR`: hostile warfleet >= 300 power outside our owned territory (war_guard covers that) within one
  jump of a held system or next to our fleet; or a hostile transport in / next to a held planet's system. Skipped
  when war_map already answered that system. Re-alert after 30 days (memory `hostile_near_alerted`, `fid>sid`).
  Line carries our power within one jump (stronger / weaker / none) and the war_map plan.
- war_guard: threat edge includes held systems and their neighbours ("in a system we hold" / "next to a system we hold").

## 2026-12-24 Hostile starbases and combat foes as danger (minister 2459, Entropy's Maw 276; commit 09b200d)
- Save chain for a system's starbase: `galactic_object[sid].starbases` -> `starbase_mgr.starbases[id]` (`station` = a
  ship id, `level` = `starbase_level_*`) -> `ships[station].fleet` -> the starbase fleet (`ship_class
  shipclass_starbase`, `military_power`). Verified on dump 2463.06.20: CoM starbases 858 Yunak 463, 538 Gutkow 553,
  1465 Nugaan 581 (starhold, 3972).
- Whose starbase = the system controller (`_system_controllers`), not the owned_fleets owner (that keeps the de-jure
  owner of an occupied starbase; static reading, the occupied case is not seen live). `_hostile_starbases` keeps
  visible armed ones whose controller is hostile; rows carry `starbase`, `level`, `de_jure_owner` when it differs.
- `_combat_foes`: live `combat_opponents` of our fleets, any owner (starbases, monsters). `_foe_row` adds
  `fighting_us`, `combat_since` (the foe's combat.start_date).
- Route guard (`transport_route_danger`): a hostile starbase in a system and a fleet fighting ours there count like
  rule (a) "in the system"; a starbase is not a rule (b) neighbour danger (it does not move).
- war_map: a hostile starbase is a threat row (kind `starbase`) when it fights one of our fleets or its system is
  one of our fleets' at/dest; anything fighting our fleets is listed whatever its owner. Line `STARBASE <country> <id>
  (<power>) at <sys>(<id>): fighting our fleet(s) since X | our fleet(s) there or heading there`. Starbases get no
  HOSTILE NEAR / IDLE / moved: lines.
- `gamestate.move_stall` is None in a live battle or in transit (coordinate origin 4294967295): no "re-issue the
  move" advice for a fleet held by a battle.
- Live smoke on dump 2464.02.01: war_map runs, no starbase rows (no fleet of ours at / heading to / fighting one).

## 2026-12-24 war_map slow responders, ALERT SLOW MOVE, stale merge-moves (minister 2459) - 52f9661
- war_map: each own fleet gets `eta_days` (snapshot date -> game path arrival date). A fleet heading to a threat whose
  `eta_days > WAR_MAP_SLOW_ETA_DAYS` (120) keeps its order but no longer answers the threat: the assignment lists it as
  `slow_responders` (line suffix `(too slow: <id> arrives <date> (<N>d))`) and picks a nearer fleet.
- Any move (not in combat, dest != at) arriving after `WAR_MAP_VERY_SLOW_ETA_DAYS` (180): `ALERT SLOW MOVE fleet <id>
  <name> at <sys> -> <dest> arrives <date> (<N> days, <hops> jumps)`; deduped per `fid>dest` for 30 days
  (memory `slow_move_alerted`, forgotten once the move ends or changes).
- merge_moves.json entries: war_loop's live check (`enforce_merge_moves_live` with a base snapshot) stamps `since`;
  after `MERGE_MOVE_STALE_DAYS` (14) the entry no longer exempts its fleets from stalled / scattered / mergeable alerts
  (`actions_fleets.active_merge_move_fleets`); after `MERGE_MOVE_EXPIRE_DAYS` (30) with >1 fleet left it is dropped
  with status `merge never landed in N days, move dropped`. The manual `enforce_merge_moves` passes no base: no stamping.
- Live smoke on dump 2465.01.19: war_map runs; Tsunami 158-day move (under 180) not alerted, no threats to assign.

## 2026-12-24 Targeting: enemy_targets compact / fleet_id / limit, idle next-target hint, move_fleet target owner (minister 2459)
- `enemy_targets` defaults to compact: each target row carries `nearest_fleet` {fleet_id, fleet, jumps, days_est}
  instead of every fleet's `routes` (compact=false restores them). `fleet_id` (one of our military / transport fleets,
  else ValueError) gives each row `route` for that fleet only, default limit 10; `limit` trims and sets `targets_omitted`.
- Ranking: (occupied_by_us, min_jumps, system_id). Systems we already hold still count as targets (the enemy owns
  them) but go last; `occupied_by_us_count` says how many. Found in the live smoke on 2465.07.16: the first three rows
  were Davassa / Almach / Nugaan, all occupied by us with a fleet sitting there.
- war_map ALERT IDLE FLEET: an undamaged fleet abroad now gets "move_fleet {fleet_id, system_id} (next target ...,
  held by ..., Nj)" from `_war_map_enemy_held` (systems held by an empire at war with us that we know of or see).
- move_fleet (military fleets, wartime only): target system held / owned by an empire neither us nor at war with us
  -> warning "target owner ... (not at war with us): the fleet will not fight there".
- Verified live (read-only): enemy_targets {limit:3} and {fleet_id:727, limit:3} on 2465.07-08 dumps. CI 842346e green.

## 2026-12-24 war_map: occupied unclaimed, bombard stalled, idle constructors (minister 2459)
- `_list_claim_targets` now includes distance 0 (systems we occupy), so claim_system can price them.
- `occupied_unclaimed`: enemy systems we control (occupation ctx, fog as list_wars) without our claim. Only claimed
  occupations change hands at a status-quo peace. `claim_cost_estimate` = base claim cost from the defines
  (`_CLAIM_DEFINES`), times (1 + CLAIM_COST_MULT_OFFENSIVE_WAR) when we attack the owner, capped by CLAIM_COST_MAX;
  before modifiers, so claim_system {dry_run:true} has the real number. ALERT CLAIM AFFORDABLE (war_loop stops) when
  influence >= estimate, once per system per 30 days (memory `claim_affordable_alerted`).
- `bombard_stalled`: our warfleet in orbit of an enemy colony for 30d+ (`pos_since`) whose planet `last_bombardment`
  is older than 15d or never (a date starting '0.' = never). Shows in_combat, hostile starbase in system, fleet_stance,
  the orbital_bombardment policy and orbital_devastation; not an alert.
- `idle_constructors`: shipclass_constructor fleets, not moving, order idle or automate_fleet_order with no sub-order,
  30d+ in the same system (memory `constructor_idle_since` "sys|date", restarts when the system changes). The tick's
  IDLE civil-ship line does not run inside war_loop, so these went unseen in wartime.
- These three sections run in their own try: a fault is `section_errors` + a "WAR_MAP SECTION ERROR" line, war_map
  carries on (a minimal test snapshot without owned_system_ids broke all of war_map before this).
- Unit tests only (8 new); live hit owed. CI 5bce167.

## 2026-12-24 leader_vacancies founder official, strategic_buy_short (minister 2459)
- `leader_vacancies` adds `founder_official_recruitable` (the highest-level founder-species `official` in the pool) only when a
  council seat or a governorship is empty; `vacancy_lines` prints `founder-species official recruitable for the empty
  council seat / governorship: <name> #<id> L<n> <species>, <cost> unity [recruit_leader {leader_id}, then assign]`.
  Founder species = same species name as `founder_species_ref` (`_same_kind_as_founder`).
- Alert `strategic_buy_short` (HIGH): a monthly BUY of rare_crystals / volatile_motes / exotic_gases
  (`actions_economy.STRATEGIC`) whose last-month fill is under half the order while that stock is under 20; orders newer
  than the grace period are skipped. It replaces `monthly_trade_not_filled` / `_alternating` for that row (no duplicate).
  Logic in `actions_alerts.strategic_buy_short_text`. Unit-tested only (tests/unit/test_leader_trade_advice.py); no live hit yet.
- Still open: leader-pool alert dedupe and the trade part-fill reason, waiting for the minister's example.

## 2026-12-24 minister 2461-2468 batch: hold broken, bombard order, dropped moves, trade budget, war_loop stops (912617e)
All unit-tested only; no live hit yet.
- war_map `ALERT HOLD BROKEN <fid> <name> at <sys>: <why>`: a `fleet_hold` entry that carries `system_id` is broken when
  the fleet is elsewhere and neither heading there nor in combat, or is there without an `orbit_planet_order` on a planet of
  that system (`galactic_object[sys].planet`). A broken hold no longer silences IDLE FLEET / NOT BOMBARDING; memory
  `hold_broken_alerted` (`fid@system`, 30 d re-alert). Holds without `system_id` (older entries) are never broken.
  `fleet_roster` hold dict gains `broken`. Logic: `actions_war.hold_broken`, `_war_map_hold_broken`.
- NOT BOMBARDING skips a fleet only when `actions_alerts.bombard_order_planets(current_order)` hits an enemy colony in the
  system; a plain orbit / idle stay is reported ("in orbit of X without an orbit_planet_order"). BOMBARD STALLED rows carry
  `bombard_order`; the line names the missing order and the remedy (`move_fleet {fleet_id, planet_id}`).
- move_fleet records dropped moves in local `moves_dropped.json` (`actions_fleets.dropped_moves(fid, date)`) and returns a
  `suggested_move` hint; enemy_targets (fleet_id route) ranks rows with `move_dropped_recently` after undropped ones
  (sort: occupied_by_us, dropped, jumps, id). Learns only from moves made after this deploy.
- Claim spend check: `actions_core._POST_CHECKS['claim_spent'] = ('actions_war', 'claim_spent_post_check')` (registration
  moved out of actions_war).
- Market: `list_monthly_trades.buy_budget` (`actions_market.monthly_buy_budget`: buys vs trade value, `short` True/None,
  projected trade net); orders added within the grace period go to `new_orders_pending`, not `unfilled` (they wait for the
  next 1st, `next_first`; inferred, not read from game code). Lot sizes verified: minerals 100, alloys 25, consumer_goods 50;
  energy / food 100 per older notes, unverified (`lot_size_note`).
- war_loop STOP prints `also due (N):` with every other due ALERT line (`war_watch.due_alert_lines`, capped); war_watch keeps
  an answered threat quiet only while it stays put and war_map still assigns the answer (`_answered_hold`, `_answer_gone`).
- Per-prompt hook governor line made stable (`stable_governor_line`); leader_vacancies keeps the figures.
- Follow-up (minister 2468.09, Nugaan II 6149): the held fleets were transports waiting for warfleet 727's bombardment.
  A held transport needs no orbit of its own. Its hold is broken when no warfleet of ours keeps an orbit_planet_order on an
  enemy colony of the hold system ("the bombardment it waits for stopped"). war_map's `mine` lists warfleets only, so held
  transports are read from the fleet section. Unit-tested only.

### 2026-12-24 minister 2469: undated merge-move pinned "pending merge-move" for 2 years
- TF31 83886737 sat ALERT-BAR stalled with reason "pending merge-move" from 2467.12 on. merge_moves.json held
  `{fleet_ids: [83886737, 134219900], system_id: 581}` with no `since`: merge_fleets registered it undated and only
  war_loop's 2-day live enforce stamped dates, so `merge_move_active` (undated = active) never let it go stale.
  By 2469.11 both fleet ids were gone from list_fleets (merged / regrouped by hand); why the merge never landed is not known.
- Fix: merge_fleets stamps `since` from the live console date at registration; `active_merge_move_fleets` stamps
  undated entries with the snapshot date (saved), so the 14-day stale / 30-day expiry runs without war_loop; war_loop
  runs enforce_merge_moves_live once at start too. Unit-tested only.
- Checked: war_loop stops on ALERT HOLD BROKEN (war_map `alerts` list, end-of-step stop).

## 2026-12-24 minister 2470.02.28: invasion "never landed" while the transport was still on its way
- False positive: invasions.json marked Euterpe 658 never_landed 60 days after land_armies, while TF22 184551885 still had an
  orbit_planet_order on 658 with a land_armies_order queued (fleet `order` block), was charging a jump, path.date 2470.03.30.
- Fix (actions_war.update_invasions): before never_landed / unknown, `_invasion_still_under_way` looks through our owned fleets
  for an orbit_planet_order or land_armies_order on the planet (current_order tree and the queued `order` block; target
  orbitable.planet or planet). Such a fleet keeps the entry pending until INVASION_LATE_DAYS (30) past its
  movement_manager.path.date (no date = keeps it), capped at INVASION_ORDER_MAX_DAYS (180) after the landing was recorded.
  The never_landed text now says no fleet has such an order due. Unit-tested only (test_invasion_third_party.py).
- Data point (no change): 727's orbit_planet_order on Euterpe 658 dropped for a 5th time, roughly every 1-2 months, with no
  order from us. war_map HOLD BROKEN and NOT BOMBARDING caught it live each time. Cause not established (static-only guess:
  the game clears orbit orders when the bombardment target changes state).

## 2026-12-24 minister 2470.04.11: landing stalled with the order still on the fleet
- Seen: TF22 184551885 arrived at Euterpe 658 on 2470.03.30 with an orbit_planet_order current and a land_armies_order
  queued (fleet `order` block). It did not land for 12 days and no ground battle started. Re-issuing land_armies landed it
  at once. Why the game sat on the queued order is not established (TODO(RE); a static-only guess is that an
  orbit_planet_order never completes, so a queued order behind it never starts).
- Tool (actions_war._war_map_landing_stalled, war_map advisory section `landing_stalled`): ALERT LANDING STALLED for our
  transport that is not in transit, moving or in combat, and has a land_armies_order (current or queued) on a planet in its
  system. The planet must be neither owned nor controlled by us, with no ground battle there (ground_combat_status), for
  WAR_MAP_LANDING_STALL_DAYS (5). The waiting time is counted from the first war_map run that saw this (memory
  landing_wait_since "planet|date"). path.date is only shown, because a fleet that sat in the system before the order would
  otherwise alert at once. Re-alert after 10 days (landing_stalled_alerted). The alert names the remedy land_armies
  {fleet_id, planet_id}. Unit-tested only.
- Data point (no change): Tsunami's orbit order on Mullineux dropped within 42 days, and 727's orbit order dropped for the
  6th time. HOLD BROKEN and NOT BOMBARDING fired correctly.

## 2026-12-24 fleet_hold kind park / bombard (minister 2470.07.22)
- Gap: two federation fleets held "deliberately parked" at home (no orbit order ever) got ALERT HOLD BROKEN ("no
  orbit_planet_order on a planet here") and, because a broken hold stops silencing, ALERT IDLE FLEET.
- Fix: holds carry `kind`. `park` = sits there on purpose, broken only by leaving the hold system (not heading back, not in
  combat). `bombard` = needs an orbit_planet_order on a planet of the hold system (the 2468 rule). fleet_hold `kind` param;
  default at set time: bombard when the fleet has an orbit order on a planet of its system, else park. Older holds without a
  kind (`hold_kind`): park when the hold system has no enemy colony, else bombard (transports: the 2468.09 rule).
- Data point (minister, static observation only): Tsunami's orbit on Mullineux 560 (Sanopel 264), re-issued 2470.06.06, had
  decayed to aggressive_stance by 2470.07.22 (~45 days), the same pattern as 727's orbit drops. Cause still unknown.
- Unit-tested only; live hit owed on the next war_map with the two parked federation fleets.

## 2026-12-24 status-quo peace gap (minister 2470.08, campaign 9) - unit-tested only
- The CoM war ended 2470.08.10 in a status quo; war_loop ran on until 08.30 and stopped on a false "invasion of Euterpe FAILED:
  our armies are gone" (TF22 sat in orbit with 28 armies).
- war_loop: `known_wars` (war_status names) is kept from the start; `peace_stop` (tick_lib.peace_lines) stops with
  "PEACE: war <name> (<id>) ended (<WAR_ENDED / DIPLO_ACTION_OFFER_PEACE message texts of the last 90 days>)", plus
  "no war left: back to the peacetime loop" at 0 wars. Runs before ground_report and on the live-war check. An unreadable
  war_status never counts as peace. Message type names are from common/message_types/00_message_types.txt.
- update_invasions: an entry is marked at_war while its owner / controller is at war with us; result ended_by_peace when
  that is no longer so. failed / ended_by_peace / never_landed record armies_aboard_in_system (our embarked armies:
  army.ship -> ships.fleet -> movement_manager.coordinate.origin); "FAILED ... our armies are gone" only when there are none.
- watchlist fleet check: a stall (alert_when_stalled) triggers only while at war unless stall_in_peace: true; power_below
  and expect_system are unchanged. Test pitfall: the first import of actions_registry reloads every part, which drops a
  monkeypatch set before it - import the registry first.

## 2026-12-24 Tech cost and research ETA (minister 2472.08 gap: research_advice showed only the file cost, get_research no cost)
- Verified (campaign 9 dump 2473.10 - 2474.02): the save holds no tech cost. `tech_status.<area>_queue` items carry only
  technology / progress / date; the real cost is the file cost times a game multiplier (empire size above
  EMPIRE_SIZE_BASE x EMPIRE_SIZE_TECH_COST_PENALTY, difficulty scaling, modifiers; not modelled term by term).
- Method (`actions_reports.cost_multiplier` / `tech_cost_view`): multiplier = last progress / file cost of a completed tech
  whose completion was seen within 60 days of that progress (a close lower bound), same tier first, scaled by the
  empire-size term between the sample's size and now. Samples at the time: tier 5 science_nexus 4.141, tier 4
  cruiser_hull_2 3.862, tier 3 mine_dark_matter 3.597. Estimates may run a little low. Repeatables: not estimated.
- Verified: the budget's research income is NOT the rate that goes into the tech. Sentry array: 455/month income,
  ~756/month measured progress over 92 days (2473.11.01 - 2474.02.01); society 385 vs 524, engineering 426 vs 708
  (research speed modifiers, presumably). `progress_rate` prefers: tracker anchor >= 60 days old; budget x the speed
  measured on the area's previous tech; average since the queue date; budget only.
- Verified: progress is written to the save in lumps (0 change over 3 months, then +756 in 2 days), so rates are only
  measured over >= 60 days.
- The tracker (`track_research`) was sampled only by watchlist collect, which did not run for 3 game years
  (2470.08 - 2473.10, war_loop play); get_research / research_advice now sample too. An older cached snapshot (<= 90
  days behind) is skipped; a reload resets progress state but keeps completed samples and speeds.

## 2026-12-24 SPECIAL_PROJECT_OUT_OF_REACH (minister 2476.05, static only, 4.6.2)
- Seen live: `fleet_research_project` dry-run for project 41 GRIMACING_PLANET_PROJECT (scope planet 3418, a moon in system
  291 of our subject with open borders) refused with "We have no way to reach this project"; projects 38 (scope
  ambient_object) and 40 (scope ship) accepted the same ships. Our BFS route 171 -> 291 exists (5 jumps), so not borders.
- The reason is emitted by sub_e06d10 (rcx project, rdx fleet, r8 reason PdxString); callers are the validate function
  0xb5def0 (at 0xb5e235, 0xb5e4d4) and execute 0xb5d5d0 (at 0xb5d960). Two failure paths:
  (a) sub_e07570(project, out, fleet): fleet owner (fleet+0x448 -> country table) -> scans country+0x2990 (count +0x299c)
      for an item with +0x1c == project+0x28; item missing or its vtbl+0x38 false -> location system 0xffffffff -> refused;
      otherwise sub_90d500 gives the coordinate. TODO(RE): what vtbl+0x38 tests (likely "location known / valid").
  (b) sub_f5bd00(fleet+0x510, system, 0, 0): the fleet's path check (shares FLEET_NO_PATH_SYSTEM_LOCKED, calls sub_d8a660).
- Tool: research_project adds `likely_reason` and list_special_projects `out_of_reach_check` when the game text is the
  out-of-reach one: no route -> check 'path' with blocked_by; route -> 'location_for_our_empire' with a "move the ship into
  the project's system and retry with dry_run" suggestion. Pending: the minister's retry from inside system 291.
- 2026-12-24 live follow-up (minister 2476.11): the same research_project {UNS Darwin 16780351, project 41} was ACCEPTED
  with dry_run and then posted for real. At that point Darwin sat idle in Emer (171), 5 jumps from 291, so neither the
  project's system nor borders were needed. At 2476.05 the refusal text already showed "Has 1/1 Science Ship(s) in orbit"
  next to "no way to reach". Likely cause: the ship was moving or on another order at .05, which fits path (b) (the fleet's
  pathing at that moment) better than (a). Not proven: no save was compared. The tool check was renamed
  `location_for_our_empire` -> `not_borders`; its hint is now "retry when the ship is idle".

## 2026-12-24 dangerous research guard (minister 2480.08)
Auto-research picks is_dangerous techs by AI weight without asking (tech_jump_drive_1 ran to 75%). get_research now marks dangerous rows (from common/technology is_dangerous via _tech_defs) and lists dangerous_now [{area, tech, position, auto_research, progress_pct}]; tick WARN + alert, watchlist kind dangerous_research, set/switch_research refuse without allow_dangerous. Verified live 2481.04.02: the jump drive option carries dangerous:true.

## 2026-12-24 shipyard colony ships, parallel builds, shipyard_cancel (minister 2497.05)
- Verified (dump 2497.06-2497.10): a colony ship in a starbase shipyard queue is
  `buildable_colony_ship{ship_design_implementation{design}, orbitable{starbase}, colonization_data{species}}`,
  progress_needed 360; progress ran ~1.07/day (31.9 at 05.01 -> 78.1 at 06.13).
- Verified: the queue entry carries `simultaneous` (Sol shipyard queue: '2'); Saphiban (4 shipyard modules) reports 4.
  Fallback when absent: count of `shipyard` values in the starbase `modules` dict, minimum 1.
- Verified: `country.modules.standard_expansion_module.expansion_list` entries hold target_planet,
  construction_queue and construction_queue_item - this is why `colonize` refuses a planet with a queued ship
  ("already in expansion plan"). `galaxy.victory_year='300'` -> game end 2500.01.01.
- Verified live 2497.10: `shipyard_cancel` dry run (queue_item move=remove) accepted for Sol item 2399141975.
  Static-only / unverified: that the real remove also drops the expansion_list entry so the planet can be
  colonized again from another yard; first real cancel by the minister settles it.
- Tools: shipyard_queue colony rows + eta_days (slot scheduling at 1 progress/day) + after_game_end;
  colonize without starbase_id picks the soonest-ETA shipyard (c76ddfa).
- 2026-12-24 verified live by the minister (2498.02, paused): a real `shipyard_cancel` refunds the full cost
  (alloys / consumer goods / food +200 each) and drops the expansion_list entry - `colonize` of the same planet
  from another yard then dry-runs clean. ship_ready_in_days matched the slot scheduling (423 days behind builds).

### 2026-12-24 colony ship flight time (984626a; verified live 2499.03 / 2499.08)
- Colonizer fleets (`fleet.ship_class == 'shipclass_colonizer'`) under way ran 1.89-2.57 game days per hyperlane length unit, median ~2.2 (probe 2499.03, 9 ships); about 70 days a jump on our lanes. Build time alone (360 progress, ~1 a day) badly underestimates the landing: minister 2499.02 had 7 of 8 ships judged in time land after 2500.01.01.
- `colony_flight` = Dijkstra over hyperlane `length` through `actions_war._passable` (destination always allowed), rate = median of our moving colonizers from `travel_calibration`, else the calibration median. Live 2499.08 dry runs: Gilprim 7 jumps / 181 length -> 439 days flight, Zaurak 6 / 136.9 -> 332 days (~2.4 days/length).
- A fleet's UNDER WAY ETA (`fleet_arrival`) is the game's own `path.date`; the game re-estimates it as the path is recomputed (Hope 2501.03 -> 2500.11 seen), so a moving ETA is the game, not a tool bug.

### 2026-12-24 victory score: market buys and the economy figure (minister, campaign 9 end, verified live)
- The economy figure used by the end-game score did not follow monthly market buys: it updated once in the closing months (2499.10 -> 2499.11, 43.2k -> 58.2k score), then stayed at 12,145 in both 2499.12 and 2500.01 although the 2499.12.01 buys put last month's economy figure at 34,394. A final buying burst must land several months before the end date; trade stock itself scores nothing.
- Campaign 9 final (2500.01.01): rank 4 of 19, score 44,464, 2nd among regular empires.
- Correction (same day, minister 2500.03): the game did not stop at 2500.01.01. It ran on to 2500.02.19 with no end screen, and the December buys did reach the score late: 62,470, rank 2 overall, 1st among regular empires. So the economy figure lags by more than one month near the end; it is not frozen. The "rank 4, 44,464" line above is the 2500.01.01 reading, not a final result. Why no end screen appeared is unknown (TODO).

### 2026-12-24 why campaign 9 did not end at 2500.01.01 (static rule + dump reading)
- `common/game_rules/00_rules.txt` `can_win_timed_victory`: fail_text VICTORY_CONDITION_CRISIS_IN_PROGRESS when `any_country { is_crisis_faction = yes, NOT is_country_type = awakened_marauders }`; fail_text VICTORY_CONDITION_WAR_IN_HEAVEN_IN_PROGRESS when global flag `war_in_heaven_ongoing` is set (war_in_heaven_events.txt sets it and removes it at the end).
- `is_crisis_faction` is not in script_documentation/triggers.log. Static reading: a country whose type has `end_game_crisis = yes` or `mid_game_crisis = yes` in common/country_types (the rule's own awakened_marauders exception has mid_game_crisis = yes). Not verified; whether a player-made crisis counts is TODO(RE).
- Dump 2500.11.02: country 268435470 type `extradimensional` (Unbidden), contacted; global flags `extradimensional_invasion_happened`, `crisis_stage_1`, `galactic_focus_crisis_unbidden`, `galactic_community_crisis_fighting`; `no_war_in_heaven` set, no `war_in_heaven_ongoing`. So the live Unbidden crisis is the most likely reason the end screen did not appear. Whether the game ends as soon as the crisis country is gone (past the year) is not verified.
- Tool: `victory_status` now gives victory_possible / victory_blocked_by / crisis_countries (contacted only; others counted) / war_in_heaven.

## 2026-12-26 Real stockpile caps via check_modifier_value (verified live 2638.02)
- Cap of resource r = `max` in `common/strategic_resources/00_strategic_resources.txt` + our `country_resource_max_add`
  + `country_resource_max_<r>_add` (resources with a fixed max take no modifiers). `country_resource_max_mult` is not real.
- Read with the leader-capacity probe (`trigger AND = { is_scope_type = country is_ai = no check_modifier_value = { ... } }`),
  bisection on integers; live 2638.02: common add 30000, CG add 0 -> CG cap 45000 (minister saw the clip at 45,000; the
  old estimate said 50,000). First read 25.8 s of main-thread time (~0.85 s / probe while running); with the saved hint
  (`%LOCALAPPDATA%\stellaris_mcp\resource_cap_hint.json`) one NOR probe, 0.8 s. A bogus modifier answers FALSE to `> -99999999`.
- Code: `actions_alerts.read_game_caps` (cached per snapshot date) -> `cap_estimates` / `near_caps` cap_source 'game',
  `stockpile_caps`, `game_alerts`, market cap guard; estimate fallback when the probe cannot run.

## 2026-12-27 Army recruitment queues; the stance order in orbit keeps bombarding (minister 2662.09)
- Army queues [verified, dump 2662.09]: recruits do not go into the planet's build_queue. Each planet that recruits has its own
  `construction.queue_mgr.queues.<id>` with `type=army`, `owner=<country>`, `location={ type=2 id=<planet id> }`,
  `simultaneous=1`, `items={ ... }`; each item in `construction.item_mgr.items.<id>` has `queue`, `progress`,
  `progress_needed` (assault_army 90 = `time` in common/armies, one point a day) and `buildable_army={ army_type=... }`.
  19 assault armies queued at one planet = ~1710 days. Code: `Snapshot.army_queue_ids` / `army_queue_rows`,
  planet_queue `army_queue`, list_ground_forces `army_queues`, recruit_army ETA (`_recruit_eta`, slow warning > 180 days).
  Fog: our own queues / items are readable through query_gamestate, others raise FogError.
- Bombarding [verified, dump 2662.11.01]: once a fleet sits in orbit the game rewrites its `orbit_planet_order` into
  `aggressive_stance_fleet_order = { return_coordinate = { target = { type=2 id=<planet> } } }` and the bombardment goes on:
  planet 6253's `last_bombardment` equals the snapshot date. **Supersedes the 2468 note** ("in orbit without
  orbit_planet_order bombards nothing"). Rule now: `actions_alerts.fleet_bombards` = planets of a bombard order, plus the
  orbit planet when its `last_bombardment` is 0-5 days old (BOMBARD_FRESH_DAYS). Used by invasion_targets, war_map NOT
  BOMBARDING / HOLD BROKEN and fleet_hold.

## 2026-12-27 - Hostile starbase not engaged; fleet combat_stats date (minister 2665.08)
- Verified (dump 2665.09.01, fog off): 1st / 2nd / 3rd Fleet (aggressive_stance_fleet_order, target none) sat in Gozam 554
  next to the NEX citadel (fleet 882, station ship 2242, orbit planet 5890 = the star) at 80000/80000 with no combat.
  We are at war with NEX (war 201326596, defender via subject call), the station is not disabled, and range is not the
  reason: a ship about 16 units away, COMBAT_DETECT_RANGE_MULT 1.05. Since 2663, combat in 554 happened only while a
  NEX warship (one new build from the citadel yard) was there. The same pattern holds at system 2 (station 12).
- Verified: fleet `fleet_stats.combat_stats.date` and `combat.start_date` read `0.01.01` for every fleet. The ships'
  `last_combat_activity` carries the real date. combat_log now reports the ships' date (combat_record_date keeps the
  stats date).
- Dump 2665.11.01: 1st and 2nd Fleet ships have last_combat_activity 10.22, the station 10.18. The station is at
  armor 73294 and shields 35392 (hull still 80000), and the fleets orbit NEX colonies 5893 / 6249. What started that
  fight is not known.
- TODO(RE): why an idle aggressive fleet does not open combat with a lone hostile starbase, and whether move_fleet
  onto the station's orbit planet does. war_map's ALERT HOSTILE STARBASE NOT ENGAGED (>= 10 days, re-alert every 30)
  suggests that move as untested. The attack_fleet starbase hint no longer claims "auto-engages at war".
- Verified in game (minister, 2665.12 to 2666.01): move_fleet {planet_id:5890} (the star the citadel orbits) on 2nd
  Fleet, already in Gozam with aggressive stance, started combat. Its orders became aggressive_stance_fleet_order with
  sub-order orbit_planet_order on target 5890, and it was still moving inside the system (arrives 01.03) when combat_log
  showed last_combat_date 2665.12.30, armor at 71%. The 10.22 fight also came right after an in-system move between
  orbits. Working rule: a fleet that has parked does not open fire on a lone starbase; moving it toward the station's
  orbit body does. The alert and the hint now give this as the order. The cause is still TODO(RE); the idea that it is
  engagement range measured from where the fleet parked is a guess.
- Reported in game (minister, 2666.02): the move does not keep the fight going. 2nd Fleet parked on 5890 stopped firing.
  Its last combat stayed at 2666.01.25, armor held at 71% and the citadel was never disabled. Working rule: moving in
  opens contact, parking ends it. war_map's alert now tells a fleet that is already on the station's orbit body to move to
  another body in the system and back. That advice is not verified; the alert repeats after 10 quiet days. The cause
  is still TODO(RE).
- Fixed (2666.02 report): the two alerts gave the same fleet opposite orders. ALERT NOT BOMBARDING said to leave the star
  for a colony, and HOSTILE STARBASE NOT ENGAGED said to stay on the star. NOT BOMBARDING now names the live hostile
  starbase in that system and asks for one job per fleet.
- Reported in game (minister, 2666.03): the move is not reliable. 1st Fleet moved onto the citadel's star 5890 and no
  combat started. The 2665.12 "moving in opens contact" rule is withdrawn. The alert and the attack_fleet hint now
  offer the move only as something to try, and point at starbase_engagement.
- Dump 2666.04.01 (fog off, static reading, my own RE): 1st, 2nd and 3rd Fleet (aggressive, move_idle, 14-98 map units
  from the station) have no `combat.in_combat_with`, and neither has the citadel fleet 882 (full health, valid_for_combat).
  Each ship weapon keeps `targeting_module = { target = { type = 0 id = <ship> } }`, plus a cumulative `shots_fired`. Not
  one weapon of our fleets aims at station ship 2242. They hold destroyed ships (`<id> = none` in ships), a live NEX ship
  in system 535, or no target. The citadel's own weapons also aim at destroyed ships. Reading: targeting is stuck on
  stale targets on both sides. Whether that is the cause, and what makes the engine pick a new target, is TODO(RE).
  Map coordinates and weapon range are assumed to use the same units, which is unverified.
- New read-only action starbase_engagement (2666.04). For each of our fleets beside a hostile armed starbase it reports
  stance, orbit body, distance, our weapon ranges and in_combat. It tallies weapon targets (station / ship here / ship
  elsewhere / destroyed / none) and the shots fired since its previous call (history in
  LOCALAPPDATA/stellaris_mcp/starbase_engagement_history.json). Its verdicts are STALE TARGETS, out of range, and fired
  no shot. Unit-tested only.
- 2026-12-27, minister 2666.04: combat_assessment said the citadel was "not fighting our fleets" while our ships'
  last_combat_date had just moved to 04.24. Both were right. The visibility reads the station's `combat.in_combat_with`
  at the snapshot, and the contact lasted about a tick (no damage taken, battles 59->60). The wording is now "not in
  combat with our fleets at this snapshot", plus a station_hp_note.
  Dump 2666.06.02 (fog off, my own RE) shows no damage-dealt counter on our side. Fleet `fleet_stats.combat_stats` is
  `{fleet: [], date: 0.01.01}`. A ship has `last_damage` (the date it last took damage) and per-weapon `shots_fired`
  only. So starbase_engagement's shots delta is the only own-side evidence of firing. The station's own
  `last_damage` / hp are enemy data and stay behind the fog rule (hp only while it fights us or with intel >= 2).
- 2026-12-27 (minister 2666.07, dump 2666.08.01, read with fog=False for RE only): a fleet keeps `current_order` (our
  warfleets: `aggressive_stance_fleet_order {target 4294967295 return_coordinate {target {type 2 id <planet>}}}` - the
  stance order targets nothing and returns to the body it was parked at) and an `order_id` that increments with each
  order given. `movement_manager {state path.date coordinate}` is the map position; `combat.coordinate` is NOT a
  position: it is the point of the fleet's last battle, kept after it ends (dump 2666.10.01: 2811 of 3214 fleets differ
  from their map position, crowds of fleets share a system's 0,0; our three Gozam fleets and the citadel share one point
  because they last fought there; `combat.start_coordinate` likewise). Citadel 2242 at 2666.10.01: hull / armor / shields
  all at max, no `last_damage` key (never damaged), empty `targeting_module`, last_combat_activity 08.06; the 3rd Fleet
  (order_id 36) now orbits 5892 at map distance ~27, so an in-system move_fleet does change the map position. starbase_engagement now stores position / orbit / order_id per
  call and says NOT MOVED when order_id rose but the position stayed (cannot tell "never moved" from "went and came back").
  attack_fleet on a starbase: game refuses follow/attack with no reason text (dry runs 2665.08, 2666.07; verified).
- 2026-12-27 (minister 2666.11-12, verified once): toggling a fleet's stance passive -> aggressive does not reset its weapon
  targets or start combat with the hostile citadel (2nd Fleet: 0 shots, not in combat a month later). A stance change raises
  the fleet's order_id like a move does, so starbase_engagement's NOT MOVED counts it as an order; the save does not record
  which kind of order it was.
- 2026-12-27 (minister 2666.12, verified): landing on a planet whose `controller` is a country not at war with us (League of
  Tendor, an ally, occupied Gozam II first with 5 armies) takes nothing: our 21 armies had no defenders to fight and the holder
  kept it. land_armies now refuses such a planet without force (third_party_controller, fog-limited to our vision);
  list_invasion_targets and war_map's invasion lines flag it as held_by_third_party.
- 2026-12-27 (minister 2667.04, verified on the live dump once): leaving the system and coming back did not reset weapon
  targets either. The 1st Fleet went Gozam 554 -> Tendor 300 -> Gozam between 2667.02.01 and 04.01: still 37 of 45
  weapons on destroyed ships, 0 at the citadel, no shots. A round trip leaves the map position equal, but the save shows it:
  `movement_manager.last_ftl_jump` = {from {x, y, origin = departure system}, to, fleet, jump_method, bypass_from/to} (no
  date) and an idle fleet's `path.date` = the end of its last journey (2667.03.30 here). starbase_engagement stores the jump's
  departure point per call and reports WENT AND CAME BACK instead of NOT MOVED; NOT MOVED now says when no journey ended since
  the previous call (round trip ruled out).

### 2026-12-27: move_fleet onto the planet a fleet already orbits; stopped bombardment (minister 2667.07)
- Verified (fog-off dump 2667.08.01): 1st Fleet 100665484 and fleet 150997438, both aggressive, idle in orbit of the NEX colony
  Gal'Karaska 5893 (Gozam 554, our ground battle running), hold `aggressive_stance_fleet_order {target 4294967295,
  bombard_target 4294967295, return_coordinate {target {type 2 id 5893}}}` - the same in-orbit shape that kept bombarding in
  the 2662.11 dump. So "no orbit_planet_order" is normal there, not the cause. The minister's `move_fleet {planet_id: 5893}`
  came back confirmed and changed nothing (no new order). 5893 last_bombardment 2667.04.17 (bombardment_damage 30.4); 1st
  Fleet's last_ftl_jump Tendor 300 -> 554, path.date 2667.05.27: bombardment stopped around when the fleets left and came back.
- Verified same dump: planet 188 (colony 80) was bombarded 2667.08.01 while ground battle 251658243 ran on it: a ground battle
  alone does not stop bombardment. Policy orbital_bombardment_indiscriminate. Planet keys carry no `orbital_devastation`
  (the devastation field the war tools read may always be 0: unverified, not changed).
- Why the bombardment stopped: TODO(RE). No bombard command in docs/command_catalog.md.
- Tool: move_fleet refuses an explicit planet_id the fleet already orbits idle (already_in_orbit, bombardment state; force
  sends), its post-check adds bombard_warning when the fleet orbits an enemy colony it does not bombard. move_post_check used
  to count any move inside the fleet's own system as kept (at == dst), so it could never see this case.

### 2026-12-27 Bombardment restart by an in-system move (minister 2667.11, verified once, live)
- 2nd Fleet idle in orbit of Gal'Karaska 5893 (last_bombardment 2667.04.17, ~6 months without bombardment) was sent with
  move_fleet {planet_id: 6249} to Ka'Tanab, another enemy colony in the same system (ETA 2667.10.23). At 2667.11.01 it was
  in orbit of 6249 with aggressive_stance_fleet_order, last_bombardment 2667.11.01, bombarding: true: bombardment started
  within ~8 days of arrival. The live NEX citadel 882 in the system did not prevent it. Gal'Karaska was taken by invasion
  on 2667.11.01, so whether a move away and back restarts bombardment of the same planet is still untested; why 5893
  stopped stays TODO(RE).
- war_map NOT BOMBARDING suggested Gozam II 5892, an enemy colony held by the League of Tendor (not at war with us).
  Fixed: only colonies an enemy holds are suggested; ones held by a country not at war with us are named as skipped.

## 2026-12-28 declare_war inside a federation starts a federation war vote, not a war (verified, campaign 9, 2700.11)
- Minister: `declare_war` 16777226 wg_wipe_them_out passed the dry run; the real send returned ok (bridge log `rc=1 proposal
  sent to country 16777226 (the other side decides)`), no change, no war. We are the president of a 6-member federation.
- `common/diplomatic_actions/00_actions.txt` action_declare_war: requires_alliance_vote / requires_unanimous_vote / auto_accepted.
  The federation law (law_category_war_declaration_vote: unanimous / majority / majority_hegemony / president, 3600-day law
  change cooldown via the modifier federation_law_category_war_declaration_vote_cooldown, president vote needs
  centralization 4) sets `federation_progression.action_settings.action_declare_war.vote_type` = unanimous_vote /
  majority_vote / leader.
- Save after the send: `federation.proposed_law_votes_cooldowns` gained `{token, target 16777226, start_date 2700.11.01}`;
  the result came as our message `type DIPLO_ACTION_DECLARE_WAR, localization ACTION_DECLARE_WAR_VOTE_FAILED, date
  2700.11.10, vote = [{country, resolution yes|no|neutral}], diplomatic_action_3rd_party.action_declare_war {actor,
  recipient, waiting_for_vote yes, timeout 2701.05.01, attacker_war_goal}`: one member no, four neutral -> failed.
- The validator (dry run) checks only our side; the vote is decided by the AI members. Tool: `_federation_war_vote`
  (actions_war) adds `federation_vote` (rule, members, last_vote) to declare_war / list_war_options; declare_war's real
  send says "a federation war vote was started, not a war". What the cooldown entry blocks (resubmit delay,
  FEDERATION_VOTE_RESUBMIT_DELAY = 180?) and whether a president-vote declaration is immediate: TODO(RE). The native
  text "proposal sent (the other side decides)" is still the old one (core not rebuilt). No tool changes a federation law yet.

## 2026-12-28 Federation law proposals; the Federations DLC; market sells that "changed nothing" (campaign 9, 2701.02)
- Command `action_vote_for_federation_law` id 0x4135 (static, from the command catalog + the class layout): +0x20 = the
  proposing country (us), +0x24 = the federation leader, +0x50 = the law (pointer into the federation law database,
  signature FedLawDb, 1 hit on 4.6.2). New native op `federation_law {law, leader_country, dry_run}` (empire.cpp) builds it,
  validates at slot 0x40 with a PdxString reason and posts it. BUILT ONLY: the live core has no such op until a reload;
  which UI path posts this command (and whether the UI fills more fields) stays TODO(RE). Not sent live yet.
- `common/federation_laws`: every war-declaration law except declare_war_unanimous_vote has `potential = { host_has_dlc =
  Federations }`, and that DLC is not installed here (dlc folder list). So the federation screen offers no other war law: the
  unanimous rule cannot be changed in this game. `list_federation_laws` lists such laws under `not_offered` with the reason;
  `set_federation_law` refuses a law whose potential fails (the game's validator may be looser than the UI).
- declare_war resend: `resubmit_after_est` = cooldown start_date + FEDERATION_VOTE_RESUBMIT_DELAY (00_defines.txt, 180 days),
  for the 2700.11.01 vote 2701.05.01 - the same date as the message's `timeout`. UNVERIFIED that a send before it is refused.
- Market, minister's `market sell zro 16` reported `confirmed: false, changes: []` at ~31.8 a unit: the bridge log shows every
  zro sell of that session posted (price falls on consecutive sells, 80 units per 16 lots) with one after-export each and no
  0.5 s re-read, so the paused confirmation path saw a non-empty diff. changes:[] was NOT reproduced from the logs (a `fields`
  filter on the call is the likeliest cause); asked the minister for the raw result next time.
- Real flaw found on the way: `market_cap_post_check` learned a cap whenever the receiving stock gained less than the trade
  gives, also when the trade was not in the save at all (a trade cap learned at 117,741 was later passed, 120k). It now also
  reads the paid resource: when neither the paid nor the received stock moved it returns `trade_dropped_warning` (re-read
  after 0.5 s, confirmed false) and learns nothing. A paid-but-short trade still learns the cap.

## 2026-12-29 load_game stuck at the main menu after launch_game.py (minister 2710.01)
- Timeline (bridge log): the game quit cleanly 2026-12-28 21:17:48 (`detached (process exit)`, no crash folder, game date
  2710.01.10; nothing of ours closed it, cause unknown). The minister ran `tools/launch_game.py`; pid 143448 attached
  00:11:02, its window was re-created at 00:11:44 (two handles within a second), then load_game posted one WM_CLOSE and
  returned `90 秒内游戏没退出` with the game at the main menu; a main-thread request timed out ~00:13:14. A second try
  (pid 141032, attached 00:14:36) loaded fine.
- Why the close did not land is NOT verified. Candidates: the handle was stale (window re-created while starting), the main
  menu ignores or confirms WM_CLOSE while it is still loading, or a hidden SDL_app window was picked.
- Fix (static + unit-tested, not reproduced live): `_close_game` re-finds the window and re-posts WM_CLOSE every 10 s;
  when the game was not in a campaign (state front_end / no pipe) it runs `taskkill /F /IM stellaris.exe` after 45 s; a game
  still in_game after exit_to_menu is never killed. load_game needs no running game (no game -> it just launches).

## 2026-12-29 new_game: the shell app's lock overlay took the New Game clicks (minister 2711, verified)
- Symptom: `new_game` at the main menu failed with "the empire dialog did not open after two clicks on New Game".
- Cause (verified by WindowFromPoint): the New Game point (client 140, 430 at 2000x1392) lies on the shell app's lock
  overlay (`app/overlay.html`, title "Stellaris Minister lock", exstyle 0x8200000 = NOACTIVATE | NOREDIRECTIONBITMAP).
  It covers the whole docked game and takes the real mouse, so the engine never saw the cursor on the button although
  the posted button messages reached the game window.
- Fix: `game_ui.uncover` makes the overlay click-through for the length of one click (WS_EX_TRANSPARENT |
  WS_EX_LAYERED, what Electron's setIgnoreMouseEvents sets) and `restore` puts the old exstyle back. Checked live on
  the running overlay without clicking: WindowFromPoint returned the game during it, the overlay again after it, and
  its exstyle came back as 0x8200000. Any other window on the point raises CoveredError naming it. Needs no restart
  of the shell app. The full new_game run after the fix is not verified yet.
- Timelapse: `effect log` at the main menu faulted in the game every 15 s (0xC0000005 in the bridge log, caught).
  `tools/timelapse.py read_game_date` now runs the probe only while lifecycle_status says in_game.
- Game speed: the console has `speed <speed>` ("Sets the game speed", from strings in the binary only, never run).
- Follow-up 2026-12-29, verified: the minister's first new_game after 96b39b3 started the UNE campaign
  (2200.01.01, difficulty ensign = the game's "Normal"). Difficulty / galaxy settings are not stored in any file of
  the user dir (settings.txt, pdx_settings.txt, game_data.json grepped): the setup screen keeps them in memory, so
  new_game has no difficulty choice yet. TODO(RE): the difficulty control of the game-details dialog, or the setup
  object it writes.
- Pitfall: a test click on New Game while lifecycle_status already says in_game lands on the galaxy map. Check
  the state right before any front-end click (new_game_from_menu does; a hand-written probe must too).

### 2026-12-29 Game speed: `set_game_speed` (keys; VERIFIED live 2200.11.26)
- Verified (minister, campaign 10, 2200.01.01): console `speed 4` answers "Unknown command" in 4.6.2; `game_paused false` works.
- Static: `interface/main.gui` has `decrease_speed` / `increase_speed` buttons and the `time_description` text
  (localisation GAME_SPEED_0..5 = Paused, Slowest, Slow, Normal speed, Fast, Fastest), no shortCut on either button.
- `set_game_speed` posts the engine's default speed keys (numpad - x4 to clamp at speed 1, then numpad + x (n-1);
  VK_SUBTRACT 0x6D scan 0x4A / VK_ADD 0x6B scan 0x4E) with `keyboard.post_key`, no focus. That the engine reacts to
  posted numpad keys is NOT verified yet: the game was paused when it was built. While unpaused the action measures
  game days per real second before and after. Fallbacks if it does nothing: VK_OEM_PLUS / VK_OEM_MINUS, or a click on
  the top bar buttons through game_ui. Current speed in memory: TODO(RE).
- VERIFIED (minister, campaign 10, 2200.11.26): posted numpad keys reach the engine. Speed 5 ran about 3.5 game days
  per second (35 days in under 10 s) against 1.17 at the default speed. The first call's after window read 0.0 because
  wait_month paused at the month end: a stopped date or a pause now reports `paused_during_measurement`, not `changed`.

## 2026-12-29 list_build_options: districts of another district set (verified live on Earth, campaign 10)
- Minister 2201.10 thought the mining district queued in August "did not go through": it was in Earth's queue all along
  (planet_queue position 3, paid). The false alarm came from list_build_options, which listed `district_hab_mining` on Earth
  as `district_cap` with the game's refusal "Mechanized Mining Uses district set habitat This Colony can only support 0".
- The refusal of another set's district reads like a cap when it is affordable (`_classify_build` only caught
  "Uses district set" in the unaffordable branch). The UI lists only the planet's own set.
- Fix: `_district_sets` reads `district_set = X` of each top-level class in common/planet_classes (colonizable classes carry
  it; stars / asteroids / gas giants do not: no filtering there); a refused row whose message names another set, and whose type
  the planet does not already have, is dropped. Earth = pc_continental = standard.

## 2026-12-29 Colonize with an existing colony ship (`colonize fleet_id=`, op `fleet_colonize`) - static only

Minister 2203.02: a colony ship built with `build kind=ship ship_size=colonizer` could not be sent anywhere. The right-click
Colonize order is a 0x88-byte command, vtable 0x25b02c8 (4.6.2), built by the factory sub_b6d9a0 (signature
`kColonizeFleetCmd`, unique hit; vtables at rel32 +0x37 command, +0x8e / +0x7b the two vtables of the +0x30 sub-object).
- Layout: +0x20 fleet ID, +0x24 planet ID, +0x28 u8 append (0 = execute clears the fleet's orders), +0x29 u8 passed to
  sub_d89120 (the AI sends 0), +0x30 a 0x58-byte sub-object (vtbl 0x2533fb0, int 0, qword 0, empty std::string at +0x18 with
  cap 0xf at +0x30, byte +0x38, inner vtbl 0x2534028 at +0x40, +0x48 / +0x50 null).
- Validate (slot 0x40) sub_b567f0 ignores +0x30 (builds its own). It refuses WITHOUT a reason text when the fleet is invalid or
  busy, fleet+0x1280 == 0xa, or the planet fails sub_f2a6d0; other refusals come from the order's vtbl[0xa0].
- Execute 0x48 sub_b564e0, clone 0x60 sub_b6c9b0, slot 0 sub_1cb2a0 = destructor (destroys +0x30 via sub_2d4370; flag 1 frees).
- The AI builder sub_d57290 does: stack command, validate, heap clone, post (sub_c91860), sub_2d4370 on the stack copy. The
  bridge does the same, with vt[0](c, 0) on the stack copy.
- Python: the tool checks the fleet is ours and shipclass_colonizer, and refuses a planet whose system is not ours ("not in
  our borders", both the build path and the fleet path, dry run too). Not verified live yet.

## 2026-12-29 An order without append replaces a construction ship's build queue silently (observed once)
- Campaign 10, 2203.05.15, two construction ships, `outpost` without append (build_outpost command 0x259add0):
  fleet 2 kept its in-progress current order (Proxima Centauri, `in_progress=yes`, progress 31) and lost its queued
  order (Alpha Centauri B). Fleet 383 lost a current order that was paid but not started (the 100 minerals were refunded)
  and its queued order. Both calls answered game_ok with no message. Seen once; whether a running build always survives is not verified.
- Tool side (static): `actions_expansion.orders_a_replace_drops(s, fleet_id)` lists the orders such a call would take away
  (queued ones + a current one not in progress, from `actions_alerts._constructor_orders`). `outpost` and the MCP
  `build_outpost` refuse when the list is not empty (append=true queues behind, replace_queue=true drops them on purpose).
  `build_station` only warns (`dropped` / `queue_warning`), since a plain call is its documented way to clear the queue.
- Pipe: a native error without output (e.g. an op the loaded core does not know) now reaches tools as
  `output: "bridge error: ..."`; before, ~80 actions returned `output: null`.

## 2026-12-29 A colony ship from plain `build kind=ship` carries no colonists
- Verified in the dump (campaign 10, 2207.05): the AI's colony ships have `colonization_data={ species=<id> }` in the
  `ships` section. Ours, ship 1453 (built 2204.02.10 with `build kind=ship ship_size=colonizer`, the plain build-ship
  command, which takes no species), has no colonization_data at all.
- Seen twice: `colonize fleet_id=458 planet_id=231` (2205.11 and 2206.12) answered game_ok, the save comparison gave
  confirmed:false, changes:[], and no colony came. The validator accepts the order. That it is dropped on arrival because
  the ship is empty is inferred, not watched. The colony-ship item with colonists is `buildable_colony_ship{...
  colonization_data{species}}` (above), which `colonize {planet_id, species_id}` builds.
- Tool side: `_build kind=ship` refuses a colonizer design. `colonize fleet_id` refuses a fleet whose ships have no
  colonization_data species (`colonists_missing`; a ship missing from the section is not counted). A real order gets a
  read-back post check `colonize_fleet`: a `colonize_planet_order` in current_order/order, or auto_movement targeting the
  planet.
- Today's date for arrival_date / game-end checks now comes from an `effect log` receipt (`live_game_date`), not the
  snapshot's date. The dry run snapshot can be 300 s old, which is months of game time at speed 5: the dry run gave an
  arrival date in the past.

## 2026-12-29 Fleet Stop command (fleet_stop / stop_fleet) - VERIFIED live 2249.05, 4.6.2
- Minister 2247.10.11: constructor 1636 on `automate_fleet_order` (sub_order `build_orbital_station_order`); outposts with
  append never ran, `outpost` without append got "already performing this order", `move_fleet` queued behind it. The old
  note "any normal order ends automation" was wrong for appended orders.
- The fleet panel's "Stop and remove all actions for selected fleets" button: execute slot news a 0x40-byte command
  (`kFleetStopCmd` in signatures.h, vtbl read from the AOB). Layout: 0x20 header, +0x20 player, +0x28 fleet-id vector
  (same vector type / assign as the merge command). Validate returns a bool only (no reason text). Execute clears current
  orders, the order queue (fleet +0x510) and the arrival effect - expected to drop the automation; NOT seen live yet.
- Python: `stop_fleet` (read-back `stopped_confirmed` from a fresh save), `automate_fleet off=true` delegates to it;
  outpost / build_station / move_fleet refuse an appended order behind automation (dry run warns, `automation_warning`).

## 2026-12-29 A plain order ends fleet automation (VERIFIED live, minister 2247.10)
- `outpost {replace_queue: true}` (no append) on freshly built constructor 16778626 replaced its
  `automate_fleet_order` with the outpost order and the outpost started. New construction ships spawn already automated,
  so an appended order on a fresh ship hits the same trap as on 1636.
- 1636's earlier plain outpost was refused by the game only because system 365 was already queued on that ship
  ("This Ship is already performing this order"), not because of the automation.
- Tool text now points to a plain order first (it replaces the automation), stop_fleet second. An appended order
  behind automation is still refused (dry run warns). The fleet_stop native command itself stays static-only.

## 2026-12-29 fleet_stop VERIFIED live (minister 2249.05, 4.6.2)
- stop_fleet on constructor 1636: dry run "game accepts stopping 1 fleet(s)"; before current_order automate_fleet_order,
  queued 3, automated true; real stop: stopped_confirmed true, after current_order null, queued 0, automated false.
- The save diff also showed stockpile minerals +100.0: inferred to be the refund of the station build it had under way
  (not checked against the build's cost). Game was running when it was sent; no crash.

## recruit_leader read-back (2026-12-29, unit-tested only)
- A real hire now reads the save back (`post_check` 'recruit' -> `actions_leaders.recruit_post_check`): the leader id must be in our
  `owned_leaders`, else `recruit_dropped_warning` and confirmed false. Trigger: minister 2265, a recruit (Adila Gowon) was
  reported done but the leader was not ours; the raw result was lost, so the cause is unknown. The pool leaders also carry
  `country = us`, so the 'leaders' facts diff could show pool churn as a change. **Assumed, not verified:** a pool leader
  keeps its id when hired. A live recruit that warns while list_leaders shows the leader would disprove that.
- Running path: the "not verified" note is now skipped for any `*_dropped_warning`, not only `order_dropped_warning`.

## 2026-12-29: the camera watcher frames again when the map slides away
- The user saw only empty space. Nothing was watching: a desktop app restart (15:57) had ended the shell app and the watcher it
  started. What moved the camera was not logged; the edge scroll of 2026-12-18 fits but is not proven for this case.
- Also a gap by design: one frame per absence, so a slide after that frame stayed. Now `camera_home.py --watch` reads the camera
  every 30 s while the user is away and frames again when under half of the framed systems are in view (galaxy map only, never
  while the user is at the game). If the game keeps the foreground with the cursor off it, the map slides again after each frame.

## 2026-12-29: two construction ships with an outpost order for the same system
- Seen once (2271.05 -> 2273.07, Maaz 539): the order queued on fleet 2091 behind a habitat did **not** lapse when fleet 1636 was
  sent to the same system. When the habitat finished, 2091 started its copy and was charged 67 influence + 90 alloys; giving 2091
  a move order refunded both. The game's validator (dry run) accepts the second order without a word.
- `outpost` / `build_outpost` now refuse a real order when another of our construction ships holds an outpost order for that
  system (`duplicate_of`: fleet, under way / queued). `outpost allow_duplicate=true` sends it anyway with a warning; a dry run
  only warns. Unit-tested on hand-built snapshots, not run live.

## 2026-12-29: the economy score counts monthly market buys gross; busy envoys
- Verified on the live save (2274.07.27) with energy bought 60 and sold 80 a month: `budget.<month>.trade_income.monthly_trades`
  holds the gross buys (energy 60), `trade_expenses.monthly_trades` the gross sells (80), `trade_balance` the net (-20). The
  saved economy_power was 1981.7; the estimate from the net was 1921.7, exactly the 60 energy short. `_econ_month` now reads
  `trade_income` and falls back to `trade_balance` when it is missing.
- `monthly_trade_fills` compared net with net per resource, so with a buy and a sell of one resource a skipped side could hide.
  Changed the same day (minister 2279.10, a food buy that seemed skipped on 2279.10.01): one row per resource and side, read
  from `trade_income` (buys) and `trade_expenses` (sells), falling back to the net when either block is missing. Alerts and
  tick keys of a skipped sell carry `side: sell` / `:sell`. Unit-tested; the cause of the skip itself is still unknown.
- `assign_envoy` moved a working envoy without a word (2274.07, off improve_relations with a Fallen Empire). A real order now
  refuses when `leader.location` is a live post (type not none, assignment not none, first contact still in progress), naming the
  post and the idle envoys; `allow_reassign=true` moves it, a dry run warns, recall and the same post again are not guarded.
  Unit-tested on hand-built snapshots, not run live.

## Leader posts: the full type / task numbers, federation representative (2026-12-29, static + dry runs)
Read from the save-token converters in stellaris.exe (task reader RVA 0x3d4b40 / writer 0x3d4a90, location type reader 0xacdd40 /
writer 0xacdbd0; RVAs are for this build only, never use them in code). They agree with every post we had measured before.
- location type: 0 none, 4 empire, 5 galactic_community, 6 federation, 7 spy_network, 8 first_contact_system
- task: 0 improve_relations, 1 harm_relations, 2 galactic community / imperium, 3 federation, 5 first_contact, 8 spy_network, 10 idle
- Federation representative = {type 6, task 3, target = federation id}. Id 0 is a valid federation: compare with `is not None`.
  It takes an OFFICIAL, not an envoy (game files: official `can_be_assigned_to_federation = yes`, envoy `no`). Live dry runs on
  federation 0: officials accepted, commander / idle scientist / envoy refused. The validator accepts tasks 3, 10 and 0 alike and
  a federation id that does not exist, so it proves neither: Python checks membership. Task 3 VERIFIED by the first real order (end of 2283.12): the save shows
  `location = {type federation, assignment federation, id 0}` and `federation.0.federation_progression.envoy` lists the leader.
- Galactic community = {type 5, task 2, target 4294967295}: static only, no tool sends it.
- `assign_leader {leader_id, federation: true}` sends it; an official with another post needs `replace=true` (a dry run warns).
  `assign_envoy mission: federation` refuses and points there.
- A council seat (`council_location`) is separate from `location`: 31 of 47 seated leaders in the save of 2283.11 hold a second
  post, so a seat is no conflict. VERIFIED for the federation post: the councillor sent kept the seat.
- Fog: `query_gamestate federation.<id>` is allowed for a federation we are a full member of (cohesion, experience, laws), no other.

## Monthly buy budget: prices three years old (2026-12-29)
- `trade_order_prices.json` was written only by the alerts check (`game_alerts`), and `tick.py` reads `list_monthly_trades`
  instead. On 2284.02.01 the buy total still used the prices of 2281.04.10; only the execution factor (spent / recorded price x
  amount) kept the sum near the truth (988 against ~995 at current quotes), while single orders were far off (gas 20.51, quote 13.10).
- `actions_market.refresh_order_prices` now quotes each resource + side once per snapshot date whenever the orders are listed. A
  refused quote keeps the old record, still marked stale.
- More evidence for "buys are paid from the trade value before the month's income" (inferred from saves, TODO(RE)): 2284.02.01
  started with 1039 trade, three buys (~995) ran, gas (~105) and food (~160) were skipped although +271 income came that day.
- Federation cohesion went from -35.45 (2284.01.01) to -32.525 (2284.02.01) in the first month with an official on the
  federation post; what else feeds cohesion was not checked.

## Monthly buy budget: a removed order read as an execution factor (2026-12-29)
- `trade_expenses.monthly_trades.trade` of `current_month` keeps the cost of an order removed after the 1st until the next 1st.
  `_buy_factor` divided that spend by the standing orders only, so the factor rose and `short` was falsely true (minister 2284.06).
- `_buys_without_order` compares the gross buys (`trade_income.monthly_trades`, where `trade` is the sells' proceeds) with the
  amounts the standing orders ran with; any excess means the factor is not measurable: 1.0 plus a sentence in `note`. That spend
  is then no floor for unpriced orders either. Unit-tested only (`test_buy_factor_removed_order.py`), not seen live.
- A sell skipped last month is no longer blamed on uncovered buys; why sells run short is unknown (TODO(RE)).

## Monthly sell skipped for lack of goods (2026-12-29)
- 2286.10.02: 'sell 100 food' ran 0 (100 the month before). Food stock 199.25, structural net +108.43, no food trade ran: ~91
  before the month's income, ~199 after it. So a sell seems to be judged on the stock BEFORE the income of the 1st, as buys
  are on the trade value. Inferred from this one save, not confirmed in the game code (TODO(RE)).
- `unfilled_monthly_trades` checks a sell against its own goods first (`stock_at_tick_start_est`, `stock_short`) and blames the
  trade value only when the start value is below the executed buys; neither fits = cause unknown, logged.

## Upgrade refusals name technologies that are already researched (2026-12-29)
- Dry run of `upgrade_building` on the Earth capital: `not enough resources: minerals 1800.00 (have 1113.32) | Lacking |1 687 |1
  Galactic Administration`, with tech_galactic_administration researched (minister 2287.01). Same for building_factory_2 and
  building_generator_districts_4. So a tech name in a refusal does not mean it is missing.
- Likely the game marks met / unmet prerequisites with icons, which `pdx_string_plain` strips. Inferred, raw text not read (TODO(RE)).
- `_upgrade_tech` compares the target's prerequisites with our researched techs after a refusal: `missing_tech`, or `tech_ok` + `note`.
  The native text is passed on unchanged. Other blockers (e.g. building_system_capital: sapient_pop_amount >= 5000) are not checked.

## hunt_monsters: a stance order is not a task (2026-12-29)
- `_hunt_monsters` took only fleets with no `current_order` at all. A fleet standing still usually keeps one
  (`aggressive_stance_fleet_order`, a finished orbit or move), so two idle fleets at Awarth were skipped (minister 2287.06).
- `_hunter_busy` uses `actions_war._fleet_order_kind` (same rule as ALERT IDLE FLEET); a fleet that fights, moves, has queued
  orders or bombards an enemy colony (`fleet_bombards`) stays out. A refusal names the strong enough fleets and what they do.
- Same strict test still in the scattered-fleets list of `actions_alerts.py` (`'idle': not f.get('current_order')`): not changed.

## hunt_monsters: the travel limit without a game date (2026-12-29)
- 2290.03.08: a 9-jump hunt came back `ok: true, eta: null` (3 reads in about 1 s, no `path.date`), so `max_travel_days` = 180 was
  never applied; later the same order had `path.date` 2291.11.10, ~600 days. Likely the game had not computed the path yet when
  it was read (inferred, TODO(RE)).
- Now 5 reads; still no date = `days_est` (`actions_design.route_estimate`, rough) is held against the limit; no estimate =
  `limit_checked: false` plus a warning. Each pick carries `days_est` / `days_basis`, in the dry run too. A limit already passed by
  the estimate is not refused before the order: the game's own date is asked first. Unit-tested only (`test_hunt_monsters.py`).

## hunt_monsters: a hunt follows its target into danger (2026-12-29)
- Minister 2292.01: the 1st Fleet (power 2247) arrived in Tiyana Vek among 13 Tiyanki herds. Read in the autosaves: 2290.07.01 the
  target (power 535) stood alone at Olbers; by 2291.01.01 it was in Tiyana Vek and our fleet's own `target_coordinate` was
  Tiyana Vek too (arrival 2291.12.30). A follow order (`follow_order`, `attack_when_in_range`) is re-routed when its target jumps.
- Tiyana Vek was outside our sight the whole time, so its strength must not be told. Our own fleet's destination is ours to know:
  `risky_hunts` reports a hunt whose destination we do not see (`unseen`, no strength given) or whose visible path / destination
  holds hostile fleets together > 0.5 x the hunter (`outnumbered`). Shown by `hunt_monsters` and as the important alert `hunt_at_risk`.
- `_route_threats` judged every fleet singly (13 small herds passed); it now sums per system (`_hostile_by_system`), and
  `beatable_monsters` skips a target whose visible company is too strong for our strongest fleet (`not alone`).
- Checked offline on the four autosaves: silent 2290.07.01, `unseen` 2291.01.01 and 2291.07.01, `outnumbered` 2292.01.01.

## 2026-12-30 Subject agreement proposal (propose_subjugation) - static only, not yet run in the game
- Diplomatic action id 0x2eb2, vtable 0x25bc6c0, object size 0x1e8. The factory 0xad1a40 does build it (the 2026-12-02
  entry said the subject classes were not in the factory).
- Slot 0x70 = name function. Slot 0x38 (action, sender, recipient) sets the sides: overlord id at +0x70, subject id at
  +0x74 when +0x50 == 0. Loyalty values at +0x1e0 / +0x1d8.
- Terms at +0xc0, assigned with 0x88efd0 from the preset's terms (preset +0x80). Default preset 0x5d72e0(db, subject,
  overlord), preset potential 0x5d7460. Preset fields: +0x20 key, +0x71 null preset, +0x231 hidden.
- Script side: base acceptance -50, both sides at peace, the recipient does not have to be independent.
- Pipe ops `subjugate` {target_country, preset?, dry_run?} and `subject_presets` {target_country}. The native guard refuses
  unless we end up as the overlord; the Python layer also blocks `action_ask_to_become_subjugated` in propose_diplomacy,
  so no tool can offer us as somebody's subject.

## 2026-12-30 Travel estimate twice too low (route_estimate)
- Minister 2301.05.07: Constructor 2, 590 -> 403, 8 jumps, lane length ~212: `days_est` 243, the game's date about 484 days away.
  The rate came from another fleet's last 1-2 jumps, scaled by `ships/<id>/speed`.
- `speed` in the save is the velocity at the moment of the save, not the top speed (one science ship: 5.19 and 10.53 in two saves).
  Never scale by it.
- Read from 60 autosaves of campaign 10 up to 2302 (46 journeys): 1-jump remainders measure 0.42 to 3.5 days per length unit, so they
  are no sample. Medians of journeys of 6+ jumps: colonizer 3.11 (5 samples), constructor 2.39 (2), military 1.68 (2), science 1.84
  (9), transport 1.75 (3). The constructor and military values rest on two samples each.
- Now: the fleet's own journey if it has 3+ jumps left, else our fleets of the same ship class with 3+ jumps left, else the last
  stored measurement of the class (dates later than today are ignored: another campaign), else the class median above. `days_est`
  is null only when a lane length is unknown. The reported route now gives 507 days. Technologies and drives that change the speed
  are covered only by a fresh measurement, not by the class medians.

## 2026-12-30 Texts of the subject proposal
- "Lacking |1 N" in the refusal of `subjugate` is influence (icon stripped). Dry runs 2302.03.05 at 28.26 influence: Lacking 72
  (preset_protectorate) and 97 (preset_vassal), so 100 and 125 = AGREEMENT_PROPOSE_INFLUENCE_COST 50 + 5 per loyalty point (defines).
  The tool now writes "Lacking 72 influence".
- The AI acceptance text can hold decimal values; the parser cut them at the point and the rest went into the next key
  (".0 Has an Imperialist Faction", minister 2302.01). Exact raw text not captured; the parser now reads decimals.

## Envoy reassignment lock (2026-12-30, read from seven saves and the current dump of campaign 10)
- Save: `leaders.<id>.cooldown` = days left before an envoy can take another post. 360 when posted, one less per day (306 on
  2302.01.01, 304 on 01.03, 126 on 07.01), the line is absent once it has run out. The game's texts give 360 for improve, harm,
  spy network and first contact.
- An envoy replaced on a first contact becomes idle and keeps the REST of its own lock (298 on 2303.11.10, 247 on 2304.01.01);
  being replaced starts no new lock. The game refuses it: "Cannot move for another 298". A first contact has room for one envoy
  and the second order replaces the first without a warning.
- `list_envoys` shows locked_days / can_move_from; `assign_envoy` refuses to replace a locked envoy unless `allow_strand=true`
  (allow_reassign does not cover it). For spy networks the replacing itself is inferred, not seen.
- Not known: whether a recall is refused during the lock.

## 2026-12-30: rivalries in the save, and why a new one came back unconfirmed (verified in saves)
- Our rivalry = `is_rival=yes` + `rival_date` in OUR `relation` entry about them (declared 2302.09.08, rival_date 2312.09.08 =
  declared + MIN_RIVAL_YEARS 10: before it the rivalry cannot be ended). Their entry about us does not change. There is no key `rivalry`.
- The before/after check of `propose_diplomacy` / `answer_proposal` / `declare_war` left rivalries (and `subject`) out: `confirmed: false`
  for a rivalry that stood. `list_diplomatic_standing` looked for `rivalry`, so it never showed one. Both now use
  `gamestate.RELATION_FLAGS`; `hostile` is not part of the check (it changes without an order).
- `list_diplomatic_standing` adds `our_rivalry_locked_until`. Test: tests/unit/test_rivalry_confirm.py.

## 2026-12-30: event-spawned fauna has its own country types (read in the game files)
- `drone_faction` (Mining Drone Expansion / Aggressive Mining Drone Expansion, an4_events.txt), `crystal_faction` (Cracked Crystalline
  Shard, an4_events.txt) and `amoeba_faction` (Life Tree Protectors, anomaly_events_3.txt) are ordinary fauna under a country of their
  own; `is_drone_country_type`, `is_crystal_country_type`, `is_amoeba_country_type` count them with their family. The drone and crystal
  ones start NEUTRAL (set_faction_hostility), like Tiyanki. All three are in `HUNT_TYPES` now.
- `asteroid_faction` (an asteroid heading for a planet, observation_events.txt) stays out of the hunt.
- `hunt_monsters` with `target_ids` gives a reason for every named fleet that is no target; an unseen fleet and a missing id read the same.

## 2026-12-30: origin 4294967295 in a visible set shows fleets anywhere (seen live, 2305.06)
- Every fleet in no system (between two systems, missing in action) has `movement_manager.coordinate.origin` 4294967295. `nearby_fleets`
  and `fleet_positions` added our own fleets' origins to the visible set, so one fleet of ours in hyperspace listed all foreign fleets in
  no system, empires included: a fog-of-war leak.
- `actions_core.fleet_system_id(f)` returns the system or None; all visible sets use it. A fleet of ours on a lane gives no sight of
  the system it is heading for in these two tools. `fleet_positions` names such fleets under `our_fleets_in_no_system`.
- Tests: tests/unit/test_fleets_in_no_system.py and a static check in test_static_pitfalls.py.

## 2026-12-30: clearing a planet blocker (static on 4.6.2, the order itself not seen live yet)
- The planet view queues a CAddBuildableToQueueCommand on the planet's own queue. Buildable 0x18 bytes: +0 vtable (`kClearBlockerBuildable`),
  +8 u32 deposit ID, +0xc u32 colony ID. In the save: `construction.item_mgr.items.<id>.buildable_clear_deposit_blocker {deposit, planet}`.
- What the shared validator (sub_bdc7e0) does, for every buildable: buildable slot 0x90, queue and country valid, the stockpile check
  (country+0x2f40, vfunc 0xb8), then sub_89e140: queue disabled (`QUEUE_DISABLED`), else the buildable's slot 0x60 with the reason text.
- For a blocker, slot 0x60 is sub_4d2450: owner, `can_be_cleared_potential`, `can_be_cleared`, bombardment, already being cleared. So the
  conditions in the files (ranger lodge, civics, origins) are checked by the game. A check of `prerequisites` was not found: Python refuses.
- The view also refuses a planet under colonization before it makes the command; `clear_blocker` does the same (`colonizing_species`).
- Blockers = deposits whose category has `blocker = yes` (134; 5 with can_be_cleared always = no). Test: tests/unit/test_clear_blocker.py.

## 2026-12-30: a federation member cannot sign a non-aggression pact or a guarantee (minister 2309.11)
- Both came back "(no reason text)" from the Zum and the Cowhig (in no federation, no subjects) while we are in a federation.
- Guarantee: script rule. `potential` of action_guarantee_independence has a textless `NOT = { exists = alliance }` for both sides
  (`alliance` = the federation scope, script docs).
- Pact: INFERRED, no script rule or game text found. Newest and a middle save of every campaign folder (28 saves, not independent):
  58 `non_aggression_pledge`, 42 `defensive_pact`, 13 `guarantee` rows, none with a federation member on either side.
- The save calls the pact `non_aggression_pledge`, not `non_aggression_pact`.
- When another obstacle has a text (no embassy), the game shows only that one. So `_federation_block` is reported as `likely_reason`
  for a blank refusal and as `also_blocked_by` next to a game text. Test: tests/unit/test_blank_diplo_refusal.py.

## 2026-12-30: federation levels, our representative and a stopped income (minister 2326.02)
- `common/federation_types/*.txt`: `<type>.levels.level_N.experience` (`@xp_to_level_N`: 1200, 2400, 4800, 9600) is the span of level N;
  the save's `federation_progression.experience` is cumulative. Levels 2 to 5 start at 1200 / 3600 / 8400 / 18000 (2 and 3 checked
  against saves, 4 and 5 inferred from the same rule).
- The save has no monthly cohesion change; at cohesion -100 the federation lost 8 experience a month in our saves. The tick measures the
  cohesion change against its own last look.
- Our representative = a leader in our `owned_leaders` with `location = { type=federation id=<federation> }`; only full members
  (`members`, not `associates`) are treated as having the post.
- The influence that stopped was budget category `federation` (`country.budget.current_month.income`). In 6 saves 2302-2326 no
  category / resource flickered to 0, so `income_by_category` applies no filter.
- `federation_status`, `income_by_category`, tick alerts `federation_no_representative`, `federation_cohesion`, `income_lost`,
  game_alerts `alert_federation_no_representative`. Test: tests/unit/test_federation_status.py.

## Monthly trade skips: the order's own price limit (2026-12-31, INFERRED from the skip log, game code not read)
- Of the 40 skips logged as "cause unknown" up to 2387.07 (all buys), 36 were quoted above the order's own maximum price, from
  9.18 against 9.0 up to 36.3 against 22, market fee included. Left over: two rows quoted on the 1st itself, far under the
  limit; one 11.56 against 18; one 24.78 against 25 (motes, 2387.07.15).
- So a limited order is most likely skipped when the price with the fee is past its limit on the 1st. Not tested: whether an
  order past its limit ever ran. TODO(RE): the comparison in the game's monthly trade run.
- A bigger quote hardly moves the price (motes 2388.01.01: 22.816 for 1 lot, 22.946 for 3); the days between the 1st and the
  quote do. The tool therefore calls a quote within 5% of the limit "probably reached" and still logs that skip.

## Monthly buys skipped with ample trade value and far under the limit: a third cause, UNKNOWN (2026-12-31)
- Campaign 10, order 46 (buy 200 energy, limit 2) did not run on 2397.09.01. Seen 2397.10: energy 0 last month and 200 this month,
  trade stock 2675 against 551 for all buys, quotes 1.168 / 1.27. Neither known cause (trade value at the tick, price limit) fits.
- The autosaves 2396.01, 2396.07, 2397.01, 2397.07 and 2398.01 (current + last month each) show both the energy and the food buy
  executed in all ten months. A save keeps two months of budget only: a skip in another month leaves no trace later.
- `skipped_last_month_trades` estimates last month's start value (stock now minus the balances of both budget months; one-off
  market deals may be missing) and blames the trade value only when it did not cover the buys. Skips without a known cause go
  to the skip log once per month and order (`skipped_month`); `wait_month.py` reads every month it passes. TODO(RE): the monthly trade run.

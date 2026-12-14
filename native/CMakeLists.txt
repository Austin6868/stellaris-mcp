cmake_minimum_required(VERSION 3.24)
project(stellaris_mcp_bridge LANGUAGES CXX ASM_MASM)

if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "只支持 x64：请在 x64 Native Tools / vcvars64 环境里构建")
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# 静态 CRT：DLL 不依赖 vcruntime140.dll 等运行库，放进游戏目录即可用
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

# M4：加载器 version.dll（输出名必须是 version.dll——游戏 exe 导入的就是 VERSION.dll）。
# 只做导出转发 + 加载 / 热更换核心，尽量不改；它变了才需要重启游戏。
add_library(version SHARED
  src/loader.cpp
  src/log.cpp
  src/proxy_stubs.asm
  src/version.def
)
target_compile_definitions(version PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX UNICODE _UNICODE)
target_compile_options(version PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/W4 /utf-8>)
set_target_properties(version PROPERTIES OUTPUT_NAME "version")

# M4：核心 bridge_core.dll —— 全部游戏逻辑，可在游戏运行中热更换（native\deploy.ps1 core）
add_library(bridge_core SHARED
  src/actions.cpp
  src/camera.cpp
  src/commands.cpp
  src/core_entry.cpp
  src/empire.cpp
  src/events.cpp
  src/diplo_view.cpp
  src/fleet.cpp
  src/game.cpp
  src/hook.cpp
  src/ipc.cpp
  src/json_lite.cpp
  src/log.cpp
  src/mainthread.cpp
  src/market.cpp
  src/planet_build.cpp
  src/scan.cpp
)
target_compile_definitions(bridge_core PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX UNICODE _UNICODE)
# C4201：匿名 union（游戏字符串布局要用）
target_compile_options(bridge_core PRIVATE /W4 /utf-8 /wd4201)

# 转发正确性测试：加载构建出的 version.dll，和系统 version.dll 的结果逐项对比
add_executable(proxy_test tests/proxy_test.cpp)
target_compile_definitions(proxy_test PRIVATE UNICODE _UNICODE)
target_compile_options(proxy_test PRIVATE /W4 /utf-8)

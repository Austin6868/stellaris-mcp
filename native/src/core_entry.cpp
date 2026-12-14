// M4：核心 bridge_core.dll 的入口。全部逻辑（特征码、钩子、管道、主线程队列、玩家指令）都在这里，可被加载器热更换。
#include <windows.h>

#include <cstdio>
#include <string>

#include "actions.h"
#include "camera.h"
#include "commands.h"
#include "diplo_view.h"
#include "events.h"
#include "fleet.h"
#include "empire.h"
#include "market.h"
#include "planet_build.h"
#include "game.h"
#include "hook.h"
#include "ipc.h"
#include "loader_api.h"
#include "log.h"
#include "mainthread.h"

namespace {
HMODULE g_self = nullptr;
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_self = module;
        DisableThreadLibraryCalls(module);
    }
    return TRUE;
}

extern "C" __declspec(dllexport) int bridge_core_init(const bridge::LoaderApi* api) {
    bridge::log::init(g_self);
    if (!api || api->abi != bridge::kLoaderAbi) {
        bridge::log::write("ERROR: loader ABI mismatch (got %u, want %u); core not started", api ? api->abi : 0,
                           bridge::kLoaderAbi);
        return 0;
    }
    bridge::log::write("==== bridge_core attached (core built %s, loader built %s)", bridge::log::module_build_stamp(),
                       api->loader_build);
    bridge::mainthread::set_main_thread_id(api->main_tid);
    bool game_ok = bridge::game::init();
    bool cmd_ok = game_ok && bridge::commands::init();
    bool act_ok = game_ok && bridge::actions::init();
    bool ev_ok = game_ok && bridge::events::init();
    bool dv_ok = game_ok && bridge::diplo_view::init();  // optional: only the incoming diplomacy window ops need it
    (void)dv_ok;
    bool cam_ok = game_ok && bridge::camera::init();  // optional: view only
    (void)cam_ok;
    bool pb_ok = act_ok && bridge::planet_build::init(bridge::actions::game_alloc_fn(), bridge::actions::post_command_fn());
    bool mk_ok = act_ok && bridge::market::init(bridge::actions::game_alloc_fn(), bridge::actions::post_command_fn(),
                                                bridge::actions::resource_db_global());
    bool fl_ok = act_ok && bridge::fleet::init(bridge::actions::game_alloc_fn(), bridge::actions::post_command_fn());
    bool em_ok = act_ok && bridge::empire::init(bridge::actions::game_alloc_fn(), bridge::actions::post_command_fn());
    char status[360];
    snprintf(status, sizeof status,
             "{\"core_build\":\"%s\",\"loader_build\":\"%s\",\"console_hook\":%s,\"command_recorder\":%s,"
             "\"actions\":%s,\"event_hook\":%s,\"planet_build\":%s,\"market\":%s,\"fleet\":%s,\"empire\":%s}",
             bridge::log::module_build_stamp(), api->loader_build, game_ok ? "true" : "false", cmd_ok ? "true" : "false",
             act_ok ? "true" : "false", ev_ok ? "true" : "false", pb_ok ? "true" : "false", mk_ok ? "true" : "false", fl_ok ? "true" : "false", em_ok ? "true" : "false");
    bridge::ipc::set_status_json(status);
    bridge::ipc::set_reload_hook(api->request_reload);
    if (game_ok) {
        bridge::ipc::start();
    } else {
        bridge::log::write("game init failed; core idle (no IPC)");
    }
    return game_ok ? 1 : 0;
}

extern "C" __declspec(dllexport) int bridge_core_shutdown() {
    bridge::log::write("bridge_core shutdown requested");
    bridge::mainthread::begin_stop();
    bridge::events::begin_stop();  // 唤醒正在 wait_events 的管道线程
    bool ipc_ok = bridge::ipc::stop(3000);
    // 拆钩子、还原窗口过程：在主线程上做（被钩的函数只在主线程跑，这样不会有人正好执行到一半）
    bool main_ok = false;
    auto r = bridge::mainthread::run_final_task(
        [&main_ok](std::string& out) {
            int n = bridge::hook::uninstall_all();
            main_ok = bridge::mainthread::remove_subclass();
            out = "hooks removed: " + std::to_string(n);
            return main_ok;
        },
        5000);
    if (!r.executed) {
        // 主线程分发器不可用（比如窗口从没建好）：只能在当前线程拆钩子
        int n = bridge::hook::uninstall_all();
        main_ok = bridge::mainthread::remove_subclass();
        bridge::log::write("shutdown: main-thread task unavailable (%s); removed %d hook(s) off-thread", r.error.c_str(), n);
    } else {
        bridge::log::write("shutdown: %s, unsubclass=%d", r.output.c_str(), main_ok);
    }
    bridge::mainthread::fail_pending();
    bool safe = ipc_ok && main_ok;
    bridge::log::write("bridge_core shutdown %s", safe ? "complete (safe to unload)" : "INCOMPLETE (core will be kept loaded)");
    return safe ? 1 : 0;
}

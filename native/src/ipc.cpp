#include "ipc.h"

#include <windows.h>

#include <cstdio>
#include <map>
#include <string>
#include <vector>

#include "actions.h"
#include "commands.h"
#include "json_lite.h"
#include "log.h"
#include "mainthread.h"

namespace bridge::ipc {
namespace {

std::string id_field(const std::map<std::string, json::Value>& req) {
    auto it = req.find("id");
    if (it == req.end()) return "null";
    if (it->second.kind == json::Value::Number) {
        char buf[32];
        snprintf(buf, sizeof buf, "%.0f", it->second.num);
        return buf;
    }
    if (it->second.kind == json::Value::String) return json::quote(it->second.str);
    return "null";
}

std::string error_response(const std::string& id, const std::string& msg) {
    return "{\"id\":" + id + ",\"ok\":false,\"error\":" + json::quote(msg) + "}";
}

std::string task_response(const std::string& id, const mainthread::Result& r) {
    char head[160];
    snprintf(head, sizeof head, "{\"id\":%s,\"ok\":%s,\"game_ok\":%s,\"tid\":%lu,\"ms\":%.1f,\"output\":", id.c_str(),
             r.executed ? "true" : "false", r.game_ok ? "true" : "false", r.tid, r.wait_ms);
    std::string resp = head + json::quote(r.output);
    if (!r.error.empty()) resp += ",\"error\":" + json::quote(r.error);
    return resp + "}";
}

double num(const std::map<std::string, json::Value>& req, const char* k, double dflt, bool* present = nullptr) {
    auto it = req.find(k);
    bool ok = it != req.end() && it->second.kind == json::Value::Number;
    if (present) *present = ok;
    return ok ? it->second.num : dflt;
}

std::string handle(const std::string& line) {
    std::map<std::string, json::Value> req;
    std::string err;
    if (!json::parse_flat_object(line, req, err)) return error_response("null", "bad json: " + err);
    std::string id = id_field(req);
    auto op = req.find("op");
    if (op == req.end() || op->second.kind != json::Value::String) return error_response(id, "missing op");

    if (op->second.str == "ping") {
        bool ready = mainthread::ensure_installed();
        char buf[160];
        snprintf(buf, sizeof buf, "{\"id\":%s,\"ok\":true,\"bridge\":\"M3\",\"main_tid\":%lu,\"dispatcher_ready\":%s}",
                 id.c_str(), mainthread::main_thread_id(), ready ? "true" : "false");
        return buf;
    }
    if (op->second.str == "exec_console") {
        auto l = req.find("line");
        if (l == req.end() || l->second.kind != json::Value::String || l->second.str.empty())
            return error_response(id, "exec_console needs non-empty string 'line'");
        if (l->second.str.find('\n') != std::string::npos) return error_response(id, "'line' must be a single line");
        unsigned timeout = 15000;
        auto t = req.find("timeout_ms");
        if (t != req.end() && t->second.kind == json::Value::Number && t->second.num > 0 && t->second.num < 600000)
            timeout = static_cast<unsigned>(t->second.num);

        mainthread::Result r = mainthread::execute(l->second.str, timeout);
        bridge::log::write("ipc exec \"%.200s\" -> executed=%d game_ok=%d tid=%lu %.1fms out=\"%.200s\"%s%s",
                           l->second.str.c_str(), r.executed, r.game_ok, r.tid, r.wait_ms, r.output.c_str(),
                           r.error.empty() ? "" : " err=", r.error.c_str());
        char head[160];
        snprintf(head, sizeof head, "{\"id\":%s,\"ok\":%s,\"game_ok\":%s,\"tid\":%lu,\"ms\":%.1f,\"output\":", id.c_str(),
                 r.executed ? "true" : "false", r.game_ok ? "true" : "false", r.tid, r.wait_ms);
        std::string resp = head + json::quote(r.output);
        if (!r.error.empty()) resp += ",\"error\":" + json::quote(r.error);
        return resp + "}";
    }
    if (op->second.str == "record_commands") {
        auto on = req.find("on");
        auto mx = req.find("max");
        bool enable = on != req.end() && on->second.kind == json::Value::Bool && on->second.b;
        int max = (mx != req.end() && mx->second.kind == json::Value::Number) ? static_cast<int>(mx->second.num) : 50;
        commands::set_recording(enable, max);
        return "{\"id\":" + id + ",\"ok\":true,\"recording\":" + (enable ? "true" : "false") + "}";
    }
    if (op->second.str == "recent_commands") {
        auto mx = req.find("max");
        int max = (mx != req.end() && mx->second.kind == json::Value::Number) ? static_cast<int>(mx->second.num) : 20;
        return "{\"id\":" + id + ",\"ok\":true,\"commands\":" + commands::recent_json(max) + "}";
    }
    if (op->second.str == "research") {
        auto t = req.find("tech");
        if (t == req.end() || t->second.kind != json::Value::String || t->second.str.empty())
            return error_response(id, "research needs string 'tech' (e.g. tech_lasers_2)");
        std::string key = t->second.str;
        auto r = mainthread::run_task([key](std::string& out) { return actions::research(key, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "automate_fleet") {
        bool has_fleet = false;
        double fleet = num(req, "fleet_id", -1, &has_fleet);
        if (!has_fleet || fleet < 0) return error_response(id, "automate_fleet needs number 'fleet_id'");
        // options：逗号分隔（极简 JSON 不支持数组），默认 勘探 + 勘测
        std::string csv = "AUTOMATION_EXPLORE,AUTOMATION_SURVEY";
        auto o = req.find("options");
        if (o != req.end() && o->second.kind == json::Value::String && !o->second.str.empty()) csv = o->second.str;
        std::vector<std::string> opts;
        size_t pos = 0;
        while (pos <= csv.size()) {
            size_t c = csv.find(',', pos);
            std::string item = csv.substr(pos, c == std::string::npos ? std::string::npos : c - pos);
            if (!item.empty()) opts.push_back(item);
            if (c == std::string::npos) break;
            pos = c + 1;
        }
        auto fid = static_cast<uint32_t>(fleet);
        auto mode = static_cast<int32_t>(num(req, "mode", 2));
        auto flags = static_cast<uint16_t>(num(req, "flags", 3));
        auto r = mainthread::run_task(
            [=](std::string& out) { return actions::automate_fleet(fid, opts, mode, flags, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_outpost") {
        bool hf = false, hs = false;
        double fleet = num(req, "fleet_id", -1, &hf), sys = num(req, "system_id", -1, &hs);
        if (!hf || !hs || fleet < 0 || sys < 0)
            return error_response(id, "build_outpost needs numbers 'fleet_id' and 'system_id'");
        auto fid = static_cast<uint32_t>(fleet);
        auto sid = static_cast<uint32_t>(sys);
        auto r = mainthread::run_task([=](std::string& out) { return actions::build_outpost(fid, sid, out); }, 15000);
        return task_response(id, r);
    }
    return error_response(id, "unknown op: " + op->second.str);
}

bool write_all(HANDLE h, const std::string& s) {
    size_t off = 0;
    while (off < s.size()) {
        DWORD w = 0;
        if (!WriteFile(h, s.data() + off, static_cast<DWORD>(s.size() - off), &w, nullptr)) return false;
        off += w;
    }
    return true;
}

void serve_client(HANDLE pipe) {
    std::string buf;
    char chunk[4096];
    for (;;) {
        DWORD n = 0;
        if (!ReadFile(pipe, chunk, sizeof chunk, &n, nullptr) || n == 0) return;  // 客户端断开
        buf.append(chunk, n);
        if (buf.size() > (1 << 20)) {
            write_all(pipe, error_response("null", "request too large") + "\n");
            return;
        }
        size_t pos;
        while ((pos = buf.find('\n')) != std::string::npos) {
            std::string line = buf.substr(0, pos);
            buf.erase(0, pos + 1);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) continue;
            if (!write_all(pipe, handle(line) + "\n")) return;
        }
    }
}

// 每个客户端一个线程；命令最终都进 mainthread 的同一个队列（线程安全），由主线程按顺序执行
DWORD WINAPI client_thread(LPVOID param) {
    HANDLE pipe = static_cast<HANDLE>(param);
    serve_client(pipe);
    FlushFileBuffers(pipe);
    DisconnectNamedPipe(pipe);
    CloseHandle(pipe);
    return 0;
}

DWORD WINAPI thread_main(LPVOID) {
    bridge::log::write("ipc thread started, pipe %ls (multi-client)", kPipeName);
    // 等游戏窗口建好再挂主线程分发器（加载期间可能要几十秒）；没建好也照样开管道，ping 会报告 dispatcher_ready=false
    for (int i = 0; i < 240 && !mainthread::ensure_installed(); ++i) Sleep(500);
    for (;;) {
        HANDLE pipe = CreateNamedPipeW(kPipeName, PIPE_ACCESS_DUPLEX,
                                       PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                       PIPE_UNLIMITED_INSTANCES, 1 << 16, 1 << 16, 0, nullptr);
        if (pipe == INVALID_HANDLE_VALUE) {
            bridge::log::write("ERROR: CreateNamedPipe failed, GetLastError=%lu; retry in 2s", GetLastError());
            Sleep(2000);
            continue;
        }
        BOOL connected = ConnectNamedPipe(pipe, nullptr) ? TRUE : (GetLastError() == ERROR_PIPE_CONNECTED);
        if (!connected) {
            CloseHandle(pipe);
            continue;
        }
        HANDLE t = CreateThread(nullptr, 0, client_thread, pipe, 0, nullptr);
        if (t) {
            CloseHandle(t);
        } else {
            bridge::log::write("ERROR: CreateThread(client) failed, GetLastError=%lu", GetLastError());
            DisconnectNamedPipe(pipe);
            CloseHandle(pipe);
        }
    }
}

}  // namespace

void start() {
    HANDLE t = CreateThread(nullptr, 0, thread_main, nullptr, 0, nullptr);
    if (t) {
        CloseHandle(t);
    } else {
        bridge::log::write("ERROR: CreateThread(ipc) failed, GetLastError=%lu", GetLastError());
    }
}

}  // namespace bridge::ipc

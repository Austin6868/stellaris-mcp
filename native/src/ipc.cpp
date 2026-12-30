#include "ipc.h"

#include <windows.h>

#include <cstdio>
#include <atomic>
#include <map>
#include <mutex>
#include <string>
#include <vector>

#include "actions.h"
#include "camera.h"
#include "commands.h"
#include "diplo_view.h"
#include "events.h"
#include "market.h"
#include "planet_build.h"
#include "fleet.h"
#include "empire.h"
#include "json_lite.h"
#include "log.h"
#include "mainthread.h"

namespace bridge::ipc {
namespace {

void (*g_reload)() = nullptr;  // 加载器提供的"请求热更换"
std::string g_status;             // 核心初始化时生成的状态 JSON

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
        char buf[256];
        snprintf(buf, sizeof buf,
                 "{\"id\":%s,\"ok\":true,\"bridge\":\"M4\",\"core_build\":\"%s\",\"main_tid\":%lu,"
                 "\"dispatcher_ready\":%s,\"reloadable\":%s}",
                 id.c_str(), bridge::log::module_build_stamp(), mainthread::main_thread_id(), ready ? "true" : "false",
                 g_reload ? "true" : "false");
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
    if (op->second.str == "wait_events") {
        // 长轮询：{after_seq, timeout_ms}。最多等 60 秒；热更换时立刻返回（stopping=true）
        double after = num(req, "after_seq", 0);
        double tmo = num(req, "timeout_ms", 25000);
        if (tmo < 0) tmo = 0;
        if (tmo > 60000) tmo = 60000;
        return "{\"id\":" + id + ",\"ok\":true," +
               events::wait_json(static_cast<uint64_t>(after < 0 ? 0 : after), static_cast<unsigned>(tmo)).substr(1);
    }
    if (op->second.str == "camera_frame") {
        // View only: {x, y, height} in camera units sets the galaxy-map camera target; without them it only reports.
        bool hx = false, hy = false, hh = false;
        float x = static_cast<float>(num(req, "x", 0, &hx));
        float y = static_cast<float>(num(req, "y", 0, &hy));
        float h = static_cast<float>(num(req, "height", 0, &hh));
        if ((hx || hy || hh) && !(hx && hy && hh)) return error_response(id, "camera_frame needs x, y and height together (or none)");
        bool set = hx;
        auto r = mainthread::run_task([set, x, y, h](std::string& out) { return camera::frame(set, x, y, h, out); }, 5000);
        return task_response(id, r);
    }
    if (op->second.str == "market_trade") {
        auto rs = req.find("resource");
        bool has_l = false;
        double lots = num(req, "lots", 0, &has_l);
        if (rs == req.end() || rs->second.kind != json::Value::String || !has_l)
            return error_response(id, "market_trade needs resource, lots, and optional sell / dry_run");
        auto sl = req.find("sell");
        bool sell = sl != req.end() && sl->second.kind == json::Value::Bool && sl->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string res = rs->second.str;
        int l = static_cast<int>(lots);
        auto r = mainthread::run_task([res, l, sell, dry](std::string& out) { return market::trade(res, l, sell, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_dry_batch") {
        // 只读批量校验：{kind: district|building|ship, planet_id, zone_id, starbase_id, keys: "a,b,c"}（ship 时 keys 为设计 ID）
        // → {results: {key: {ok, msg}}}。一次主线程任务里逐个调游戏的校验（不投递）。
        auto k = req.find("kind");
        auto ks = req.find("keys");
        if (k == req.end() || k->second.kind != json::Value::String || ks == req.end() || ks->second.kind != json::Value::String)
            return error_response(id, "build_dry_batch needs kind and keys");
        std::string kind = k->second.str;
        uint32_t pid = static_cast<uint32_t>(num(req, "planet_id", -1));
        uint32_t zid = static_cast<uint32_t>(num(req, "zone_id", -1));
        uint32_t sid = static_cast<uint32_t>(num(req, "starbase_id", -1));
        uint32_t spc = static_cast<uint32_t>(num(req, "species_id", -1));
        uint32_t dsg = static_cast<uint32_t>(num(req, "design_id", -1));
        std::vector<std::string> keys;
        size_t pos = 0;
        const std::string& csv = ks->second.str;
        while (pos <= csv.size() && keys.size() < 2000) {
            size_t c = csv.find(',', pos);
            std::string one = csv.substr(pos, c == std::string::npos ? std::string::npos : c - pos);
            if (!one.empty()) keys.push_back(one);
            if (c == std::string::npos) break;
            pos = c + 1;
        }
        std::string results;
        auto r = mainthread::run_task(
            [&](std::string& out) {
                uint32_t me = actions::player_country_id();
                results = "{";
                for (size_t i = 0; i < keys.size(); ++i) {
                    std::string msg;
                    bool ok = false;
                    if (kind == "district") ok = planet_build::build_district(pid, keys[i], me, true, msg);
                    else if (kind == "building") ok = planet_build::build_building(pid, zid, keys[i], me, true, msg);
                    else if (kind == "ship") ok = planet_build::build_ship(sid, static_cast<uint32_t>(strtoul(keys[i].c_str(), nullptr, 10)), me, true, msg);
                    else if (kind == "colonize")
                        ok = planet_build::colonize(static_cast<uint32_t>(strtoul(keys[i].c_str(), nullptr, 10)), spc, dsg,
                                                    sid == 0xffffffffu ? 0 : sid, "", me, true, msg);
                    else if (kind == "sb_module" || kind == "sb_building" || kind == "sb_upgrade")
                        // 恒星基地：starbase_id；槽位用 zone_id 传（不传 = 0）
                        ok = planet_build::starbase_build(kind == "sb_module" ? 0 : kind == "sb_building" ? 1 : 2, sid, keys[i],
                                                          zid == 0xffffffffu ? 0 : static_cast<int>(zid), me, true, msg);
                    else if (kind == "perk") ok = empire::pick_perk(keys[i], me, true, msg);
                    else if (kind == "decision") ok = empire::enact_decision(keys[i], pid, me, true, msg);
                    else if (kind == "claim")
                        ok = empire::claim_system(static_cast<uint32_t>(strtoul(keys[i].c_str(), nullptr, 10)), me, true, msg);
                    else if (kind == "policy") {
                        // 键 = "政策:选项"
                        auto colon = keys[i].find(':');
                        ok = colon != std::string::npos &&
                             empire::set_policy(keys[i].substr(0, colon), keys[i].substr(colon + 1), me, true, msg);
                    }
                    else if (kind == "army") ok = planet_build::build_army(pid, keys[i], spc, me, true, msg);
                    else if (kind == "designation") ok = planet_build::set_designation(pid, keys[i], me, true, msg);
                    else if (kind == "recruit")
                        ok = empire::recruit_leader(static_cast<uint32_t>(strtoul(keys[i].c_str(), nullptr, 10)), me, true, msg);
                    else if (kind == "edict_on" || kind == "edict_off") ok = empire::edict(keys[i], kind == "edict_on", me, true, msg);
                    else msg = "unknown kind";
                    results += (i ? "," : "") + json::quote(keys[i]) + ":{\"ok\":" + (ok ? "true" : "false") + ",\"msg\":" + json::quote(msg) + "}";
                }
                results += "}";
                out = "ok";
                return true;
            },
            30000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"results\":" + results + "}";
    }
    if (op->second.str == "habitability") {
        // Read only: {pairs: "planet:species,..."} -> {results: {"planet:species": {ok, raw, msg}}}; raw 100000 = 100%.
        auto ps = req.find("pairs");
        if (ps == req.end() || ps->second.kind != json::Value::String)
            return error_response(id, "habitability needs pairs (\"planet:species,...\")");
        std::vector<std::pair<uint32_t, uint32_t>> pairs;
        for (const char* p = ps->second.str.c_str(); *p;) {
            char* e = nullptr;
            unsigned long a = strtoul(p, &e, 10);
            if (e == p || *e != ':') return error_response(id, "bad pair list");
            p = e + 1;
            unsigned long b = strtoul(p, &e, 10);
            if (e == p || (*e && *e != ',')) return error_response(id, "bad pair list");
            if (pairs.size() >= 1000) return error_response(id, "at most 1000 pairs per call");
            pairs.emplace_back(static_cast<uint32_t>(a), static_cast<uint32_t>(b));
            p = *e ? e + 1 : e;
        }
        std::string results;
        auto r = mainthread::run_task(
            [&](std::string& out) {
                uint32_t me = actions::player_country_id();
                results = "{";
                for (size_t i = 0; i < pairs.size(); ++i) {
                    std::string msg;
                    int64_t v = 0;
                    bool ok = planet_build::habitability(pairs[i].first, pairs[i].second, me, v, msg);
                    char row[120];
                    snprintf(row, sizeof row, "%s\"%u:%u\":{\"ok\":%s,\"raw\":%lld,\"msg\":", i ? "," : "", pairs[i].first,
                             pairs[i].second, ok ? "true" : "false", static_cast<long long>(v));
                    results += row + json::quote(msg) + "}";
                }
                results += "}";
                out = "ok";
                return true;
            },
            15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"results\":" + results + "}";
    }
    if (op->second.str == "colonize") {
        bool hp = false, hs = false, hd = false;
        double pid = num(req, "planet_id", -1, &hp);
        double sp = num(req, "species_id", -1, &hs);
        double dz = num(req, "design_id", -1, &hd);
        double sb = num(req, "starbase_id", 0);
        if (!hp || !hs || !hd || pid < 0 || sp < 0 || dz < 0)
            return error_response(id, "colonize needs planet_id, species_id, design_id (and optional starbase_id, designation)");
        auto dg = req.find("designation");
        std::string desig = (dg != req.end() && dg->second.kind == json::Value::String) ? dg->second.str : "";
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid), S = static_cast<uint32_t>(sp), D = static_cast<uint32_t>(dz),
                 B = static_cast<uint32_t>(sb);
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::colonize(P, S, D, B, desig, actions::player_country_id(), dry, out); },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "upgrade_building") {
        bool hp = false, hb = false;
        double pid = num(req, "planet_id", -1, &hp);
        double bid = num(req, "building_id", -1, &hb);
        auto t = req.find("type");
        if (!hp || !hb || t == req.end() || t->second.kind != json::Value::String)
            return error_response(id, "upgrade_building needs planet_id, building_id, type");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid), B = static_cast<uint32_t>(bid);
        std::string key = t->second.str;
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::upgrade_building(P, B, key, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "clear_blocker") {
        bool hp = false, hd = false;
        double pid = num(req, "planet_id", -1, &hp);
        double did = num(req, "deposit_id", -1, &hd);
        if (!hp || !hd || pid < 0 || did < 0) return error_response(id, "clear_blocker needs planet_id, deposit_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid), D = static_cast<uint32_t>(did);
        auto r = mainthread::run_task([=](std::string& out) { return planet_build::clear_blocker(P, D, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_zone") {
        bool hp = false, hd = false, hs = false;
        double pid = num(req, "planet_id", -1, &hp);
        double did = num(req, "district_id", -1, &hd);
        double sid = num(req, "slot_id", -1, &hs);
        auto t = req.find("type");
        if (!hp || !hd || !hs || t == req.end() || t->second.kind != json::Value::String)
            return error_response(id, "build_zone needs planet_id, district_id, slot_id, type");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid), D = static_cast<uint32_t>(did), S = static_cast<uint32_t>(sid);
        std::string key = t->second.str;
        auto r = mainthread::run_task([=](std::string& out) { return planet_build::build_zone(P, D, S, key, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_army") {
        bool hp = false;
        double pid = num(req, "planet_id", -1, &hp);
        auto t = req.find("type");
        if (!hp || pid < 0 || t == req.end() || t->second.kind != json::Value::String) return error_response(id, "build_army needs planet_id, type");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid);
        std::string key = t->second.str;
        uint32_t S = static_cast<uint32_t>(num(req, "species_id", -1));
        auto r = mainthread::run_task([=](std::string& out) { return planet_build::build_army(P, key, S, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_platform") {
        bool hs = false, hd = false;
        double sid = num(req, "starbase_id", -1, &hs);
        double did = num(req, "design_id", -1, &hd);
        if (!hs || !hd || sid < 0 || did < 0) return error_response(id, "build_platform needs starbase_id, design_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sid), D = static_cast<uint32_t>(did);
        auto r = mainthread::run_task([=](std::string& out) { return planet_build::build_platform(S, D, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_template_add") {
        bool ht = false, hd = false;
        double tid = num(req, "template_id", -1, &ht), did = num(req, "design_id", -1, &hd);
        if (!ht || !hd || tid < 0 || did < 0) return error_response(id, "fleet_template_add needs template_id, design_id (count)");
        int count = static_cast<int>(num(req, "count", 1));
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t T = static_cast<uint32_t>(tid), D = static_cast<uint32_t>(did);
        auto rm = req.find("remove");
        bool remove = rm != req.end() && rm->second.kind == json::Value::Bool && rm->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::fleet_template_add(T, D, count, remove, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "queue_item") {
        // {item_id, move: remove|top|up|down|bottom, count (up / down), dry_run}
        bool hi = false;
        double iid = num(req, "item_id", -1, &hi);
        auto mv = req.find("move");
        std::string how = (mv != req.end() && mv->second.kind == json::Value::String) ? mv->second.str : "";
        int qop = how == "remove" ? 0 : how == "top" ? 1 : how == "up" ? 2 : how == "down" ? 3 : how == "bottom" ? 4 : -1;
        if (!hi || iid < 0 || qop < 0) return error_response(id, "queue_item needs item_id and move (remove|top|up|down|bottom)");
        int count = static_cast<int>(num(req, "count", 1));
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t I = static_cast<uint32_t>(iid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::queue_item(I, qop, count, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "set_designation") {
        // {planet_id, designation(空 = 自动), dry_run}
        bool hp = false;
        double pid = num(req, "planet_id", -1, &hp);
        if (!hp || pid < 0) return error_response(id, "set_designation needs planet_id (and designation, empty = automatic)");
        auto dg = req.find("designation");
        std::string key = (dg != req.end() && dg->second.kind == json::Value::String) ? dg->second.str : "";
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::set_designation(P, key, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "starbase_build") {
        // {kind: module|building|upgrade, starbase_id, type, slot, dry_run}
        auto k = req.find("kind");
        auto t = req.find("type");
        bool hs = false;
        double sid = num(req, "starbase_id", -1, &hs);
        double slot = num(req, "slot", 0);
        if (k == req.end() || k->second.kind != json::Value::String || t == req.end() || t->second.kind != json::Value::String ||
            !hs || sid < 0)
            return error_response(id, "starbase_build needs kind (module|building|upgrade), starbase_id, type, slot");
        int kind = k->second.str == "module" ? 0 : k->second.str == "building" ? 1 : k->second.str == "upgrade" ? 2 : -1;
        if (kind < 0) return error_response(id, "kind must be module, building or upgrade");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string key = t->second.str;
        uint32_t S = static_cast<uint32_t>(sid);
        int SL = static_cast<int>(slot);
        auto r = mainthread::run_task(
            [=](std::string& out) { return planet_build::starbase_build(kind, S, key, SL, actions::player_country_id(), dry, out); },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "assign_leader") {
        // {leader_id, type, target, task(默认 10), dry_run}
        bool hl = false, ht = false, hg = false;
        double lid = num(req, "leader_id", -1, &hl);
        double ty = num(req, "type", -1, &ht);
        double tg = num(req, "target", -1, &hg);
        double tk = num(req, "task", 10);
        if (!hl || !ht || !hg || lid < 0 || ty < 0 || ty > 255) return error_response(id, "assign_leader needs leader_id, type, target");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t L = static_cast<uint32_t>(lid), T = static_cast<uint32_t>(tg), K = static_cast<uint32_t>(tk);
        uint8_t Y = static_cast<uint8_t>(ty);
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::assign_leader(L, Y, K, T, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "empire_stats") {
        int64_t nc = -1;
        int wars = -1;
        auto r = mainthread::run_task([&](std::string& out) {
            nc = empire::naval_cap_max_raw();
            wars = empire::war_count_raw();
            out = "ok";
            return true;
        }, 15000);
        if (!r.executed) return task_response(id, r);
        char buf[200];
        snprintf(buf, sizeof buf, "{\"id\":%s,\"ok\":true,\"naval_capacity_max\":%s,\"wars\":%s}", id.c_str(),
                 nc < 0 ? "null" : std::to_string(nc / 100000.0).c_str(), wars < 0 ? "null" : std::to_string(wars).c_str());
        return buf;
    }
    if (op->second.str == "diplo_pending") {
        std::string js;
        auto r = mainthread::run_task([&](std::string& out) { js = empire::diplo_pending_json(actions::player_country_id()); out = "ok"; return true; },
                                      15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"pending\":" + js + "}";
    }
    if (op->second.str == "diplo_propose") {
        auto a = req.find("action");
        bool ht = false;
        double tgt = num(req, "target_country", -1, &ht);
        if (a == req.end() || a->second.kind != json::Value::String || !ht || tgt < 0)
            return error_response(id, "diplo_propose needs action (e.g. action_offer_peace) and target_country");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string act = a->second.str;
        uint32_t T = static_cast<uint32_t>(tgt);
        auto r = mainthread::run_task([=](std::string& out) { return empire::propose(act, T, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "federation_law") {
        auto l = req.find("law");
        bool hl = false;
        double ldr = num(req, "leader_country", -1, &hl);
        if (l == req.end() || l->second.kind != json::Value::String || l->second.str.empty() || !hl || ldr < 0)
            return error_response(id, "federation_law needs law (a common/federation_laws key) and leader_country");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string law = l->second.str;
        uint32_t L = static_cast<uint32_t>(ldr);
        auto r = mainthread::run_task([=](std::string& out) { return empire::federation_law(law, L, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "subjugate" || op->second.str == "subject_presets") {
        bool ht = false;
        double tgt = num(req, "target_country", -1, &ht);
        if (!ht || tgt < 0) return error_response(id, "this operation needs target_country");
        uint32_t T = static_cast<uint32_t>(tgt), player = actions::player_country_id();
        if (op->second.str == "subject_presets") {
            auto r = mainthread::run_task([=](std::string& out) { return empire::subject_presets(T, player, out); }, 15000);
            return task_response(id, r);
        }
        auto p = req.find("preset");
        std::string preset = p != req.end() && p->second.kind == json::Value::String ? p->second.str : "";
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return empire::subjugate(preset, T, player, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "offer_peace") {
        bool ht = false;
        double tgt = num(req, "target_country", -1, &ht);
        double war = num(req, "war_id", -1);
        int32_t TERM = static_cast<int32_t>(num(req, "term", -1));
        if (!ht || tgt < 0) return error_response(id, "offer_peace needs target_country (and optional war_id)");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t T = static_cast<uint32_t>(tgt);
        int32_t W = static_cast<int32_t>(war);
        auto r = mainthread::run_task([=](std::string& out) { return empire::offer_peace(W, T, TERM, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "diplo_answer") {
        auto k = req.find("key");
        if (k == req.end() || k->second.kind != json::Value::String) return error_response(id, "diplo_answer needs key (string) and accept");
        uint64_t key = strtoull(k->second.str.c_str(), nullptr, 10);
        auto a = req.find("accept");
        bool acc = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return empire::diplo_answer(key, acc, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "recruit_leader") {
        bool hl = false;
        double lid = num(req, "leader_id", -1, &hl);
        if (!hl || lid < 0) return error_response(id, "recruit_leader needs leader_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t L = static_cast<uint32_t>(lid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::recruit_leader(L, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "dismiss_leader") {
        bool hl = false;
        double lid = num(req, "leader_id", -1, &hl);
        if (!hl || lid < 0) return error_response(id, "dismiss_leader needs leader_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t L = static_cast<uint32_t>(lid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::dismiss_leader(L, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "set_situation_approach") {
        bool hs = false;
        double sid = num(req, "situation_id", -1, &hs);
        auto k = req.find("approach");
        if (!hs || sid < 0 || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "set_situation_approach needs situation_id and approach");
        std::string ap = k->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::set_situation_approach(S, ap, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "set_war_goal") {
        bool hw = false;
        double wid = num(req, "war_id", -1, &hw);
        auto k = req.find("war_goal");
        if (!hw || wid < 0 || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "set_war_goal needs war_id and war_goal");
        std::string key = k->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t W = static_cast<uint32_t>(wid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::set_war_goal(W, key, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "start_operation") {
        bool hn = false, ht = false;
        double net = num(req, "network_id", -1, &hn), tgt = num(req, "target_country", -1, &ht);
        auto k = req.find("operation");
        if (!hn || !ht || net < 0 || tgt < 0 || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "start_operation needs operation, network_id, target_country");
        std::string key = k->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t N = static_cast<uint32_t>(net), T = static_cast<uint32_t>(tgt);
        auto as = req.find("auto_start");
        bool auto_start = as != req.end() && as->second.kind == json::Value::Bool && as->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::start_operation(key, N, T, actions::player_country_id(), dry, out, auto_start); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "set_citizenship") {
        bool hs = false;
        double sid = num(req, "species_id", -1, &hs);
        auto k = req.find("citizenship");
        if (!hs || sid < 0 || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "set_citizenship needs species_id and citizenship");
        std::string key = k->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::set_citizenship(S, key, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "galactic_community") {
        auto w = req.find("what");
        if (w == req.end() || w->second.kind != json::Value::String) return error_response(id, "galactic_community needs what");
        std::string what = w->second.str, key;
        auto k = req.find("type");
        if (k != req.end() && k->second.kind == json::Value::String) key = k->second.str;
        bool hr = false;
        double rid = num(req, "resolution_id", -1, &hr);
        if (what == "propose" ? key.empty() : (!hr || rid < 0))
            return error_response(id, "galactic_community needs resolution_id (or type for propose)");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t R = hr && rid >= 0 ? static_cast<uint32_t>(rid) : 0;
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::galactic_community(what, R, key, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "lifecycle_status") {
        auto r = mainthread::run_task([](std::string& out) { out = empire::lifecycle_status_json(); return true; }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "save_game") {
        auto k = req.find("name");
        if (k == req.end() || k->second.kind != json::Value::String) return error_response(id, "save_game needs name");
        auto o = req.find("overwrite");
        bool ow = o != req.end() && o->second.kind == json::Value::Bool && o->second.b;
        std::string name = k->second.str;
        auto r = mainthread::run_task([=](std::string& out) { return empire::save_game(name, ow, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "exit_to_menu") {
        auto r = mainthread::run_task([](std::string& out) { return empire::exit_to_menu(out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "launch_new_game") {
        auto r = mainthread::run_task([](std::string& out) { return empire::launch_new_game(out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "disband") {
        auto k = req.find("ids");
        auto w = req.find("what");
        if (k == req.end() || k->second.kind != json::Value::String || w == req.end() || w->second.kind != json::Value::String)
            return error_response(id, "disband needs what (fleets|ships), ids (\"a,b\")");
        bool ships = w->second.str == "ships";
        std::vector<uint32_t> ids;
        for (const char* q = k->second.str.c_str(); *q;) {
            char* e = nullptr;
            unsigned long v = strtoul(q, &e, 10);
            if (e == q) break;
            ids.push_back(static_cast<uint32_t>(v));
            q = *e == ',' ? e + 1 : e;
        }
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return empire::disband(ships, ids, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "embark_armies") {
        auto k = req.find("army_ids");
        if (k == req.end() || k->second.kind != json::Value::String) return error_response(id, "embark_armies needs army_ids (\"a,b,c\")");
        std::vector<uint32_t> ids;
        for (const char* q = k->second.str.c_str(); *q;) {
            char* e = nullptr;
            unsigned long v = strtoul(q, &e, 10);
            if (e == q) break;
            ids.push_back(static_cast<uint32_t>(v));
            q = *e == ',' ? e + 1 : e;
        }
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return empire::embark_armies(ids, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "ascension_info") {
        auto k = req.find("colony_ids");
        if (k == req.end() || k->second.kind != json::Value::String) return error_response(id, "ascension_info needs colony_ids (\"a,b,c\")");
        std::vector<uint32_t> ids;
        for (const char* q = k->second.str.c_str(); *q;) {
            char* e = nullptr;
            unsigned long v = strtoul(q, &e, 10);
            if (e == q) break;
            ids.push_back(static_cast<uint32_t>(v));
            q = *e == ',' ? e + 1 : e;
        }
        std::string js;
        auto r = mainthread::run_task([&](std::string& out) { js = empire::ascension_info_json(ids, actions::player_country_id()); out = "ok"; return true; },
                                      15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"ascension\":" + js + "}";
    }
    if (op->second.str == "automation_state") {
        // {colony_ids: "a,b,c"} -> {automation: {殖民地: 0/1/-1}, auto_research_bits}
        auto k = req.find("colony_ids");
        std::vector<uint32_t> ids;
        if (k != req.end() && k->second.kind == json::Value::String) {
            for (const char* q = k->second.str.c_str(); *q;) {
                char* e = nullptr;
                unsigned long v = strtoul(q, &e, 10);
                if (e == q) break;
                ids.push_back(static_cast<uint32_t>(v));
                q = *e == ',' ? e + 1 : e;
            }
        }
        std::string js;
        int bits = -1;
        auto r = mainthread::run_task([&](std::string& out) {
            js = empire::automation_state_json(ids);
            bits = empire::auto_research_bits(actions::player_country_id());
            out = "ok";
            return true;
        }, 15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"automation\":" + js + ",\"auto_research_bits\":" + std::to_string(bits) + "}";
    }
    if (op->second.str == "planet_automation") {
        // {colony_id, on, scope: 0 本殖民地 / 1 星区 / 2 全国, dry_run}
        bool hc = false;
        double cid = num(req, "colony_id", -1, &hc);
        if (!hc || cid < 0) return error_response(id, "planet_automation needs colony_id, on");
        auto o = req.find("on");
        if (o == req.end() || o->second.kind != json::Value::Bool) return error_response(id, "planet_automation needs on (true/false)");
        bool on = o->second.b;
        int scope = static_cast<int>(num(req, "scope", 0));
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(cid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::set_planet_automation(C, on, scope, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "support_candidate") {
        bool hl = false;
        double li = num(req, "leader_id", -1, &hl);
        if (!hl || li < 0) return error_response(id, "support_candidate needs leader_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t L = static_cast<uint32_t>(li);
        auto r = mainthread::run_task([=](std::string& out) { return empire::support_candidate(L, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "terraform") {
        bool hp = false, hl = false;
        double pl = num(req, "planet_id", -1, &hp), li = num(req, "link_id", -1, &hl);
        if (!hp || !hl || pl < 0 || li < 0) return error_response(id, "terraform needs planet_id, link_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pl), L = static_cast<uint32_t>(li);
        auto r = mainthread::run_task([=](std::string& out) { return empire::terraform(P, L, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "building_toggle") {
        bool hc = false, hb = false;
        double col = num(req, "colony_id", -1, &hc), bid = num(req, "building_id", -1, &hb);
        if (!hc || !hb || col < 0 || bid < 0) return error_response(id, "building_toggle needs colony_id, building_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(col), B = static_cast<uint32_t>(bid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::toggle_building(C, B, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "building_downgrade") {
        bool hc = false, hb = false;
        double col = num(req, "colony_id", -1, &hc), bid = num(req, "building_id", -1, &hb);
        if (!hc || !hb || col < 0 || bid < 0) return error_response(id, "building_downgrade needs colony_id, building_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(col), B = static_cast<uint32_t>(bid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::downgrade_building(C, B, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "starbase_downgrade") {
        bool hs = false;
        double sb = num(req, "starbase_id", -1, &hs);
        if (!hs || sb < 0) return error_response(id, "starbase_downgrade needs starbase_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sb);
        auto r = mainthread::run_task([=](std::string& out) { return empire::downgrade_starbase(S, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "building_state") {
        bool hb = false;
        double bid = num(req, "building_id", -1, &hb);
        if (!hb || bid < 0) return error_response(id, "building_state needs building_id");
        uint32_t B = static_cast<uint32_t>(bid);
        auto r = mainthread::run_task([=](std::string& out) { out = std::to_string(empire::building_state(B)); return true; }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "favorite_job") {
        bool hc = false, hj = false;
        double col = num(req, "colony_id", -1, &hc), jid = num(req, "job_id", -1, &hj);
        if (!hc || !hj || col < 0 || jid < 0) return error_response(id, "favorite_job needs colony_id, job_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(col), J = static_cast<uint32_t>(jid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::toggle_favorite_job(C, J, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "job_limit") {
        bool hj = false, hl = false;
        double jid = num(req, "job_id", -1, &hj), lim = num(req, "limit", -1, &hl);
        if (!hj || !hl || jid < 0 || lim < 0) return error_response(id, "job_limit needs job_id, limit (save units: 100 = one job)");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t J = static_cast<uint32_t>(jid);
        int64_t L = static_cast<int64_t>(lim * 100000.0 + 0.5);
        auto r = mainthread::run_task([=](std::string& out) { return empire::set_job_limit(J, L, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "reinforce_template") {
        bool ht = false;
        double tid = num(req, "template_id", -1, &ht);
        if (!ht || tid < 0) return error_response(id, "reinforce_template needs template_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t T = static_cast<uint32_t>(tid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::reinforce_template(T, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "resettle") {
        bool hp = false, hc = false;
        double pg = num(req, "pop_group_id", -1, &hp), col = num(req, "colony_id", -1, &hc);
        if (!hp || !hc || pg < 0 || col < 0) return error_response(id, "resettle needs pop_group_id, colony_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pg), C = static_cast<uint32_t>(col);
        auto r = mainthread::run_task([=](std::string& out) { return empire::resettle(P, C, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "upgrade_platforms") {
        bool hs = false;
        double sid = num(req, "starbase_id", -1, &hs);
        if (!hs || sid < 0) return error_response(id, "upgrade_platforms needs starbase_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::upgrade_platforms(S, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "monthly_trade") {
        // {what: add|update|remove, resource, sell, amount, price, item_id, dry_run}
        auto w = req.find("what");
        auto k = req.find("resource");
        if (w == req.end() || w->second.kind != json::Value::String || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "monthly_trade needs what (add/update/remove) and resource");
        int what = w->second.str == "add" ? 0 : w->second.str == "update" ? 1 : w->second.str == "remove" ? 2 : -1;
        std::string key = k->second.str;
        auto sl = req.find("sell");
        int type = (sl != req.end() && sl->second.kind == json::Value::Bool && sl->second.b) ? 1 : 0;
        int amount = static_cast<int>(num(req, "amount", 0));
        int price = static_cast<int>(num(req, "price", 0));
        int item = static_cast<int>(num(req, "item_id", -1));
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::monthly_trade(what, key, type, amount, price, item, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "planet_automation_setting") {
        // {colony_id, setting, on, scope, dry_run}
        bool hc = false;
        double cid = num(req, "colony_id", -1, &hc);
        auto k = req.find("setting");
        auto o = req.find("on");
        if (!hc || cid < 0 || k == req.end() || k->second.kind != json::Value::String || o == req.end() || o->second.kind != json::Value::Bool)
            return error_response(id, "planet_automation_setting needs colony_id, setting, on");
        std::string key = k->second.str;
        bool on = o->second.b;
        int scope = static_cast<int>(num(req, "scope", 0));
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(cid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::planet_automation_setting(C, key, on, scope, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "automation_resource") {
        // {resource, allow, dry_run}
        auto k = req.find("resource");
        auto a = req.find("allow");
        if (k == req.end() || k->second.kind != json::Value::String || a == req.end() || a->second.kind != json::Value::Bool)
            return error_response(id, "automation_resource needs resource, allow");
        std::string key = k->second.str;
        bool allow = a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::automation_resource(key, allow, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "reform_civics") {
        // {civics: "a,b,c"（改革后的全部公民性；空 = 只读当前）, dry_run}
        auto k = req.find("civics");
        std::vector<std::string> keys;
        if (k != req.end() && k->second.kind == json::Value::String) {
            std::string cur;
            for (char ch : k->second.str) {
                if (ch == ',') { if (!cur.empty()) keys.push_back(cur); cur.clear(); }
                else if (ch != ' ') cur += ch;
            }
            if (!cur.empty()) keys.push_back(cur);
        }
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        if (keys.empty()) {
            std::string cur;
            auto r = mainthread::run_task([&](std::string& out) { cur = empire::current_civics(actions::player_country_id()); out = "ok"; return true; }, 15000);
            if (!r.executed) return task_response(id, r);
            return "{\"id\":" + id + ",\"ok\":true,\"civics\":\"" + cur + "\"}";
        }
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::reform_civics(keys, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "agenda_state") {
        auto r = mainthread::run_task([](std::string& out) { out = empire::agenda_state_json(); return true; }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "council_agenda") {
        // {launch: true} 或 {agenda: key}, dry_run
        auto l = req.find("launch");
        bool launch = l != req.end() && l->second.kind == json::Value::Bool && l->second.b;
        auto k = req.find("agenda");
        std::string key = (k != req.end() && k->second.kind == json::Value::String) ? k->second.str : "";
        if (!launch && key.empty()) return error_response(id, "council_agenda needs launch:true or agenda:<key>");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::council_agenda(launch, key, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "auto_research") {
        // {area: 0 物理 / 1 社会 / 2 工程, on, dry_run}
        bool ha = false;
        double area = num(req, "area", -1, &ha);
        auto o = req.find("on");
        if (!ha || o == req.end() || o->second.kind != json::Value::Bool) return error_response(id, "auto_research needs area (0/1/2), on");
        bool on = o->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        int A = static_cast<int>(area);
        auto r = mainthread::run_task(
            [=](std::string& out) { return empire::set_auto_research(A, on, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "ascend_colony") {
        bool hc = false;
        double cid = num(req, "colony_id", -1, &hc);
        if (!hc || cid < 0) return error_response(id, "ascend_colony needs colony_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t C = static_cast<uint32_t>(cid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::ascend_colony(C, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "decision") {
        bool hp = false;
        double pid = num(req, "planet_id", -1, &hp);
        auto k = req.find("decision");
        if (!hp || pid < 0 || k == req.end() || k->second.kind != json::Value::String) return error_response(id, "decision needs planet_id, decision");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t P = static_cast<uint32_t>(pid);
        std::string key = k->second.str;
        auto r = mainthread::run_task([=](std::string& out) { return empire::enact_decision(key, P, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "declare_war") {
        bool ht = false;
        double tid = num(req, "target_country", -1, &ht);
        auto g = req.find("war_goal");
        if (!ht || tid < 0 || g == req.end() || g->second.kind != json::Value::String) return error_response(id, "declare_war needs target_country, war_goal");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t T = static_cast<uint32_t>(tid);
        std::string wg = g->second.str;
        auto r = mainthread::run_task([=](std::string& out) { return empire::declare_war(T, wg, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "claim") {
        bool hs = false;
        double sid = num(req, "system_id", -1, &hs);
        if (!hs || sid < 0) return error_response(id, "claim needs system_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t S = static_cast<uint32_t>(sid);
        auto r = mainthread::run_task([=](std::string& out) { return empire::claim_system(S, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "policy_names") {
        auto r = mainthread::run_task([=](std::string& out) { return empire::policy_names(out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "set_policy") {
        auto pk = req.find("policy");
        auto ok_ = req.find("option");
        if (pk == req.end() || ok_ == req.end() || pk->second.kind != json::Value::String || ok_->second.kind != json::Value::String)
            return error_response(id, "set_policy needs policy, option");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string pol = pk->second.str, opt = ok_->second.str;
        auto r = mainthread::run_task([=](std::string& out) { return empire::set_policy(pol, opt, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "pick_perk" || op->second.str == "edict") {
        // pick_perk {perk, dry_run}；edict {edict, activate(默认 true), dry_run}
        bool is_perk = op->second.str == "pick_perk";
        auto k = req.find(is_perk ? "perk" : "edict");
        if (k == req.end() || k->second.kind != json::Value::String || k->second.str.empty())
            return error_response(id, is_perk ? "pick_perk needs perk" : "edict needs edict (and optional activate, dry_run)");
        auto a = req.find("activate");
        bool on = a == req.end() || a->second.kind != json::Value::Bool || a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string key = k->second.str;
        auto r = mainthread::run_task(
            [=](std::string& out) {
                return is_perk ? empire::pick_perk(key, actions::player_country_id(), dry, out)
                               : empire::edict(key, on, actions::player_country_id(), dry, out);
            },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_move") {
        // {fleet_id, target_id, target_type(默认 1 = 星球), append, dry_run}
        bool hf = false, ht = false;
        double fid = num(req, "fleet_id", -1, &hf);
        double tid = num(req, "target_id", -1, &ht);
        double tt = num(req, "target_type", 1);
        if (!hf || !ht || fid < 0 || tid < 0) return error_response(id, "fleet_move needs fleet_id, target_id");
        auto a = req.find("append");
        bool app = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid), T = static_cast<uint32_t>(tid);
        uint8_t TT = static_cast<uint8_t>(tt);
        auto r = mainthread::run_task(
            [=](std::string& out) { return fleet::move(F, T, TT, app, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_target_order") {
        // {order: build|survey, fleet_id, target_type, target_id, system_id, kind, dry_run}
        auto o = req.find("order");
        bool hf = false;
        double fid = num(req, "fleet_id", -1, &hf);
        if (o == req.end() || o->second.kind != json::Value::String || !hf || fid < 0)
            return error_response(id, "fleet_target_order needs order (build|survey), fleet_id, target_type, target_id, system_id");
        bool survey = o->second.str == "survey";
        int32_t tt = static_cast<int32_t>(num(req, "target_type", 3));
        int32_t ti = static_cast<int32_t>(num(req, "target_id", -1));
        int32_t sy = static_cast<int32_t>(num(req, "system_id", -1));
        uint8_t kd = static_cast<uint8_t>(num(req, "kind", 0x0a));
        auto ap = req.find("append");
        bool app = ap != req.end() && ap->second.kind == json::Value::Bool && ap->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return fleet::target_order(survey, F, tt, ti, sy, kd, app, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_stance") {
        bool hf = false, hs = false;
        double fid = num(req, "fleet_id", -1, &hf);
        double st = num(req, "stance", -1, &hs);
        if (!hf || !hs || fid < 0) return error_response(id, "fleet_stance needs fleet_id, stance (0 passive / 1 aggressive / 2 evasive)");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid);
        int S = static_cast<int>(st);
        auto r = mainthread::run_task([=](std::string& out) { return fleet::set_stance(F, S, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_land") {
        bool hf = false, ht = false;
        double fid = num(req, "fleet_id", -1, &hf);
        double tid = num(req, "target_id", -1, &ht);
        if (!hf || !ht || fid < 0 || tid < 0) return error_response(id, "fleet_land needs fleet_id, target_id");
        auto a = req.find("append");
        bool app = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid), T = static_cast<uint32_t>(tid);
        auto r = mainthread::run_task([=](std::string& out) { return fleet::land_armies(F, T, app, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_megastructure") {
        bool hf = false, hp = false;
        double fid = num(req, "fleet_id", -1, &hf), pid = num(req, "planet_id", -1, &hp);
        auto k = req.find("type");
        if (!hf || !hp || fid < 0 || pid < 0 || k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "build_megastructure needs fleet_id, planet_id, type");
        std::string key = k->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid), P = static_cast<uint32_t>(pid);
        auto r = mainthread::run_task(
            [=](std::string& out) { return fleet::build_megastructure(F, P, key, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_upgrade") {
        bool hf = false, hs = false;
        double fid = num(req, "fleet_id", -1, &hf);
        double sid = num(req, "starbase_id", -1, &hs);
        if (!hf || fid < 0) return error_response(id, "fleet_upgrade needs fleet_id (and starbase_id)");
        auto a = req.find("append");
        bool app = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid), S = hs ? static_cast<uint32_t>(static_cast<int64_t>(sid)) : 0xffffffffu;
        auto r = mainthread::run_task([=](std::string& out) { return fleet::upgrade(F, S, app, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_follow") {
        bool hf = false, ht = false;
        double fid = num(req, "fleet_id", -1, &hf);
        double tid = num(req, "target_fleet_id", -1, &ht);
        if (!hf || !ht || fid < 0 || tid < 0) return error_response(id, "fleet_follow needs fleet_id, target_fleet_id");
        auto a = req.find("append");
        bool app = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t F = static_cast<uint32_t>(fid), T = static_cast<uint32_t>(tid);
        auto r = mainthread::run_task([=](std::string& out) { return fleet::follow_attack(F, T, app, actions::player_country_id(), dry, out); },
                                      15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_merge" || op->second.str == "fleet_stop") {
        // {fleet_ids: "1,2,3", dry_run}
        const bool stopping = op->second.str == "fleet_stop";
        auto ks = req.find("fleet_ids");
        if (ks == req.end() || ks->second.kind != json::Value::String)
            return error_response(id, stopping ? "fleet_stop needs fleet_ids (csv)" : "fleet_merge needs fleet_ids (csv)");
        std::vector<uint32_t> ids;
        const std::string& csv = ks->second.str;
        size_t pos = 0;
        while (pos < csv.size() && ids.size() < 100) {
            size_t c = csv.find(',', pos);
            std::string one = csv.substr(pos, c == std::string::npos ? std::string::npos : c - pos);
            if (!one.empty()) ids.push_back(static_cast<uint32_t>(strtoul(one.c_str(), nullptr, 10)));
            if (c == std::string::npos) break;
            pos = c + 1;
        }
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [ids, dry, stopping](std::string& out) {
                return stopping ? fleet::stop(ids, actions::player_country_id(), dry, out)
                                : fleet::merge(ids, actions::player_country_id(), dry, out);
            },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_research_project") {
        // {fleet_id, project_id, append, dry_run}
        auto f = req.find("fleet_id");
        auto pr = req.find("project_id");
        if (f == req.end() || f->second.kind != json::Value::Number || pr == req.end() || pr->second.kind != json::Value::Number)
            return error_response(id, "fleet_research_project needs fleet_id and project_id");
        uint32_t fid = static_cast<uint32_t>(f->second.num);
        uint32_t pid = static_cast<uint32_t>(pr->second.num);
        auto a = req.find("append");
        bool append = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [fid, pid, append, dry](std::string& out) { return fleet::research_project(fid, pid, actions::player_country_id(), append, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_research_anomaly") {
        // {fleet_id, planet_id, append, dry_run}
        auto f = req.find("fleet_id");
        auto pl = req.find("planet_id");
        if (f == req.end() || f->second.kind != json::Value::Number || pl == req.end() || pl->second.kind != json::Value::Number)
            return error_response(id, "fleet_research_anomaly needs fleet_id and planet_id");
        uint32_t fid = static_cast<uint32_t>(f->second.num);
        uint32_t pid = static_cast<uint32_t>(pl->second.num);
        auto a = req.find("append");
        bool append = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [fid, pid, append, dry](std::string& out) { return fleet::research_anomaly(fid, pid, actions::player_country_id(), append, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_excavate_site") {
        // {fleet_id, site_id, append, dry_run}
        auto f = req.find("fleet_id");
        auto pl = req.find("site_id");
        if (f == req.end() || f->second.kind != json::Value::Number || pl == req.end() || pl->second.kind != json::Value::Number)
            return error_response(id, "fleet_excavate_site needs fleet_id and site_id");
        uint32_t fid = static_cast<uint32_t>(f->second.num);
        uint32_t pid = static_cast<uint32_t>(pl->second.num);
        auto a = req.find("append");
        bool append = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [fid, pid, append, dry](std::string& out) { return fleet::excavate_site(fid, pid, actions::player_country_id(), append, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_colonize") {
        // {fleet_id, planet_id, append, dry_run}
        auto f = req.find("fleet_id");
        auto pl = req.find("planet_id");
        if (f == req.end() || f->second.kind != json::Value::Number || pl == req.end() || pl->second.kind != json::Value::Number)
            return error_response(id, "fleet_colonize needs fleet_id and planet_id");
        uint32_t fid = static_cast<uint32_t>(f->second.num);
        uint32_t pid = static_cast<uint32_t>(pl->second.num);
        auto a = req.find("append");
        bool append = a != req.end() && a->second.kind == json::Value::Bool && a->second.b;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [fid, pid, append, dry](std::string& out) { return fleet::colonize_with_fleet(fid, pid, actions::player_country_id(), append, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "start_special_project") {
        // {project_id, dry_run}
        auto pr = req.find("project_id");
        if (pr == req.end() || pr->second.kind != json::Value::Number) return error_response(id, "start_special_project needs project_id");
        uint32_t pid = static_cast<uint32_t>(pr->second.num);
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [pid, dry](std::string& out) { return fleet::start_special_project(pid, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_emergency_ftl") {
        // {fleet_id, dry_run}
        auto f = req.find("fleet_id");
        if (f == req.end() || f->second.kind != json::Value::Number) return error_response(id, "fleet_emergency_ftl needs fleet_id");
        uint32_t fid = static_cast<uint32_t>(f->second.num);
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task(
            [fid, dry](std::string& out) { return fleet::emergency_ftl(fid, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_split") {
        // {fleet_id, ship_ids: "1,2,3", dry_run}
        auto f = req.find("fleet_id");
        auto ks = req.find("ship_ids");
        if (f == req.end() || f->second.kind != json::Value::Number || ks == req.end() || ks->second.kind != json::Value::String)
            return error_response(id, "fleet_split needs fleet_id and ship_ids (csv)");
        uint32_t src = static_cast<uint32_t>(f->second.num);
        std::vector<uint32_t> ids;
        const std::string& csv = ks->second.str;
        size_t pos = 0;
        while (pos < csv.size() && ids.size() < 201) {
            size_t c = csv.find(',', pos);
            std::string one = csv.substr(pos, c == std::string::npos ? std::string::npos : c - pos);
            if (!one.empty()) ids.push_back(static_cast<uint32_t>(strtoul(one.c_str(), nullptr, 10)));
            if (c == std::string::npos) break;
            pos = c + 1;
        }
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto into = req.find("into_fleet_id");  // optional: move the ships into this existing fleet instead of a new one
        uint32_t dest = (into != req.end() && into->second.kind == json::Value::Number) ? static_cast<uint32_t>(into->second.num) : 0xFFFFFFFFu;
        auto r = mainthread::run_task(
            [src, dest, ids, dry](std::string& out) { return fleet::split(src, dest, ids, actions::player_country_id(), dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_ship") {
        bool has_s = false, has_d = false;
        double sid = num(req, "starbase_id", -1, &has_s);
        double did = num(req, "design_id", -1, &has_d);
        if (!has_s || !has_d || sid < 0 || did < 0) return error_response(id, "build_ship needs starbase_id, design_id");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t s = static_cast<uint32_t>(sid), g = static_cast<uint32_t>(did);
        auto r = mainthread::run_task(
            [s, g, dry](std::string& out) { return planet_build::build_ship(s, g, actions::player_country_id(), dry, out); },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "demolish_district") {
        bool has_p = false;
        double pid = num(req, "planet_id", -1, &has_p);
        auto t = req.find("type");
        if (!has_p || pid < 0 || t == req.end() || t->second.kind != json::Value::String || t->second.str.empty())
            return error_response(id, "demolish_district needs planet_id, type");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t p = static_cast<uint32_t>(pid);
        std::string key = t->second.str;
        auto r = mainthread::run_task(
            [p, key, dry](std::string& out) {
                return planet_build::demolish_district(p, key, actions::player_country_id(), dry, out);
            },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_district" || op->second.str == "build_building") {
        bool is_b = op->second.str == "build_building";
        bool has_p = false, has_z = false;
        double pid = num(req, "planet_id", -1, &has_p);
        double zid = num(req, "zone_id", -1, &has_z);
        auto t = req.find("type");
        if (!has_p || pid < 0 || t == req.end() || t->second.kind != json::Value::String || t->second.str.empty() ||
            (is_b && (!has_z || zid < 0)))
            return error_response(id, is_b ? "build_building needs planet_id, zone_id, type" : "build_district needs planet_id, type");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        uint32_t p = static_cast<uint32_t>(pid), z = static_cast<uint32_t>(zid);
        std::string key = t->second.str;
        bool has_s = false;
        int slot = static_cast<int>(num(req, "slot", -1, &has_s));
        auto r = mainthread::run_task(
            [is_b, p, z, key, dry, slot](std::string& out) {
                uint32_t me = actions::player_country_id();
                return is_b ? planet_build::build_building(p, z, key, me, dry, out, slot)
                            : planet_build::build_district(p, key, me, dry, out);
            },
            15000);
        return task_response(id, r);
    }
    if (op->second.str == "tradition_cost") {
        std::string cost;
        auto r = mainthread::run_task([&cost](std::string& out) { bool ok = actions::tradition_cost(cost); out = ok ? "ok" : cost; return ok; }, 15000);
        if (!r.executed || !r.game_ok) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"cost\":" + cost + "}";
    }
    if (op->second.str == "can_adopt_traditions") {
        // 只读批量：{keys: "a,b,c"} → {results: {key: {can, reason}}}，一次主线程任务里逐个问游戏（sub_516900）
        auto k = req.find("keys");
        if (k == req.end() || k->second.kind != json::Value::String)
            return error_response(id, "can_adopt_traditions needs string 'keys' (comma separated)");
        std::vector<std::string> keys;
        size_t pos = 0;
        const std::string& csv = k->second.str;
        while (pos <= csv.size() && keys.size() < 256) {
            size_t c = csv.find(',', pos);
            std::string one = csv.substr(pos, c == std::string::npos ? std::string::npos : c - pos);
            if (!one.empty()) keys.push_back(one);
            if (c == std::string::npos) break;
            pos = c + 1;
        }
        std::string results;
        auto r = mainthread::run_task(
            [&keys, &results](std::string& out) {
                results = "{";
                for (size_t i = 0; i < keys.size(); ++i) {
                    std::string why;
                    bool can = actions::adopt_tradition(keys[i], true, why);
                    results += (i ? "," : "") + json::quote(keys[i]) + ":{\"can\":" + (can ? "true" : "false") +
                               ",\"reason\":" + json::quote(why) + "}";
                }
                results += "}";
                out = "ok";
                return true;
            },
            15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"results\":" + results + "}";
    }
    if (op->second.str == "adopt_tradition") {
        auto t = req.find("tradition");
        if (t == req.end() || t->second.kind != json::Value::String || t->second.str.empty())
            return error_response(id, "adopt_tradition needs string 'tradition' (e.g. tr_discovery_adopt)");
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        std::string key = t->second.str;
        auto r = mainthread::run_task([key, dry](std::string& out) { return actions::adopt_tradition(key, dry, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "answer_event") {
        bool has_pid = false, has_idx = false;
        double pid = num(req, "player_event_id", -1, &has_pid);
        double idx = num(req, "option_index", -1, &has_idx);
        if (!has_pid || !has_idx || pid < 0) return error_response(id, "answer_event needs numbers 'player_event_id' and 'option_index'");
        auto f = req.find("force");
        bool force = f != req.end() && f->second.kind == json::Value::Bool && f->second.b;
        uint32_t p = static_cast<uint32_t>(pid);
        int i = static_cast<int>(idx);
        auto r = mainthread::run_task([p, i, force](std::string& out) { return events::answer(p, i, force, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "diplo_windows") {
        std::string list;
        auto r = mainthread::run_task([&list](std::string& out) { list = diplo_view::list_json(); out = "ok"; return true; }, 15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"windows\":" + list + "}";
    }
    if (op->second.str == "close_diplo_window") {
        double sq = num(req, "seq", 0, nullptr);
        uint64_t S = sq > 0 ? static_cast<uint64_t>(sq) : 0;
        auto r = mainthread::run_task([=](std::string& out) { return diplo_view::close(S, out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "list_popups") {
        std::string popups;
        auto r = mainthread::run_task([&popups](std::string& out) { popups = events::popups_json(); out = "ok"; return true; }, 15000);
        if (!r.executed) return task_response(id, r);
        return "{\"id\":" + id + ",\"ok\":true,\"popups\":" + popups + "}";
    }
    if (op->second.str == "game_info") {
        auto r = mainthread::run_task([](std::string& out) { return actions::game_info(out); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleets_live") {
        // {systems: "1,2,3"} -> 这些星系里的所有舰队 + 我方全部舰队（迷雾过滤由调用方决定传哪些星系）
        std::vector<uint32_t> sys;
        auto sv = req.find("systems");
        if (sv != req.end() && sv->second.kind == json::Value::String) {
            const std::string& t = sv->second.str;
            size_t i = 0;
            while (i < t.size()) {
                size_t j = t.find(',', i);
                if (j == std::string::npos) j = t.size();
                if (j > i) sys.push_back(static_cast<uint32_t>(std::strtoul(t.substr(i, j - i).c_str(), nullptr, 10)));
                i = j + 1;
            }
        }
        std::string js;
        bool ok = false;
        auto r = mainthread::run_task([&](std::string& out) {
            ok = fleet::fleets_live(sys, actions::player_country_id(), js);
            out = ok ? "ok" : "failed";
            return ok;
        }, 15000);
        if (!r.executed) return task_response(id, r);
        if (!ok) return error_response(id, "fleet table not readable");
        return "{\"id\":" + id + ",\"ok\":true,\"fleets\":" + js + "}";
    }
    if (op->second.str == "wars_live") {
        std::string js;
        bool ok = false;
        auto r = mainthread::run_task([&](std::string& out) { ok = actions::wars_live(js); out = js; return ok; }, 15000);
        if (!r.executed) return task_response(id, r);
        if (!ok) return error_response(id, "wars not readable (not in game?)");
        return "{\"id\":" + id + ",\"ok\":true,\"wars\":" + js + "}";
    }
    if (op->second.str == "research_queues") {
        std::string js;
        bool ok = false;
        uint32_t bits = 0;
        auto r = mainthread::run_task([&](std::string& out) {
            ok = actions::research_queues(js);
            bits = empire::auto_research_bits(actions::player_country_id());
            out = js;
            return ok;
        }, 15000);
        if (!r.executed) return task_response(id, r);
        if (!ok) return error_response(id, "research queues not readable (not in game?)");
        return "{\"id\":" + id + ",\"ok\":true,\"areas\":" + js + ",\"auto_research_bits\":" + std::to_string(bits) + "}";
    }
    if (op->second.str == "research_switch") {
        auto t = req.find("tech");
        auto c = req.find("cancel");
        if (t == req.end() || t->second.kind != json::Value::String || c == req.end() || c->second.kind != json::Value::String)
            return error_response(id, "research_switch needs string 'tech' and string 'cancel'");
        std::string key = t->second.str, old = c->second.str;
        auto d = req.find("dry_run");
        bool dry = d != req.end() && d->second.kind == json::Value::Bool && d->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return actions::research_switch(old, key, dry, out); }, 15000);
        return task_response(id, r);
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
        auto dr = req.find("dry_run");
        bool dry = dr != req.end() && dr->second.kind == json::Value::Bool && dr->second.b;
        auto r = mainthread::run_task(
            [=](std::string& out) { return actions::automate_fleet(fid, opts, mode, out, dry); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "fleet_repair") {
        bool has_fleet = false;
        double fleet = num(req, "fleet_id", -1, &has_fleet);
        if (!has_fleet || fleet < 0) return error_response(id, "fleet_repair needs number 'fleet_id'");
        auto fid = static_cast<uint32_t>(fleet);
        auto dr = req.find("dry_run");
        bool dry = dr != req.end() && dr->second.kind == json::Value::Bool && dr->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return actions::fleet_repair(fid, out, dry); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "build_outpost") {
        bool hf = false, hs = false;
        double fleet = num(req, "fleet_id", -1, &hf), sys = num(req, "system_id", -1, &hs);
        if (!hf || !hs || fleet < 0 || sys < 0)
            return error_response(id, "build_outpost needs numbers 'fleet_id' and 'system_id'");
        auto fid = static_cast<uint32_t>(fleet);
        auto sid = static_cast<uint32_t>(sys);
        auto dd = req.find("dry_run");
        bool dry = dd != req.end() && dd->second.kind == json::Value::Bool && dd->second.b;
        auto r = mainthread::run_task([=](std::string& out) { return actions::build_outpost(fid, sid, out, dry); }, 15000);
        return task_response(id, r);
    }
    if (op->second.str == "reload_core") {
        if (!g_reload) return error_response(id, "this bridge has no loader (not M4); restart the game to upgrade");
        g_reload();  // 异步：加载器在自己的线程里停掉本核心、换新核心；本连接随后会被关闭
        return "{\"id\":" + id + ",\"ok\":true,\"reloading\":true}";
    }
    if (op->second.str == "status") {
        return "{\"id\":" + id + ",\"ok\":true,\"status\":" + (g_status.empty() ? std::string("{}") : g_status) + "}";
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

// 每个客户端一个线程；命令最终都进 mainthread 的同一个队列（线程安全），由主线程按顺序执行。
// M4：线程句柄都记下来，stop() 时用 CancelSynchronousIo 打断阻塞的 ConnectNamedPipe / ReadFile 并等它们退出。
std::atomic<bool> g_stop{false};
std::mutex g_tm;
HANDLE g_accept_thread = nullptr;
std::vector<HANDLE> g_client_threads;

DWORD WINAPI client_thread(LPVOID param) {
    HANDLE pipe = static_cast<HANDLE>(param);
    if (!g_stop) serve_client(pipe);
    FlushFileBuffers(pipe);
    DisconnectNamedPipe(pipe);
    CloseHandle(pipe);
    return 0;
}

DWORD WINAPI thread_main(LPVOID) {
    bridge::log::write("ipc thread started, pipe %ls (multi-client)", kPipeName);
    // 等游戏窗口建好再挂主线程分发器（加载期间可能要几十秒）；没建好也照样开管道，ping 会报告 dispatcher_ready=false
    for (int i = 0; i < 240 && !g_stop && !mainthread::ensure_installed(); ++i) Sleep(500);
    while (!g_stop) {
        HANDLE pipe = CreateNamedPipeW(kPipeName, PIPE_ACCESS_DUPLEX,
                                       PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                       PIPE_UNLIMITED_INSTANCES, 1 << 16, 1 << 16, 0, nullptr);
        if (pipe == INVALID_HANDLE_VALUE) {
            bridge::log::write("ERROR: CreateNamedPipe failed, GetLastError=%lu; retry in 2s", GetLastError());
            Sleep(2000);
            continue;
        }
        BOOL connected = ConnectNamedPipe(pipe, nullptr) ? TRUE : (GetLastError() == ERROR_PIPE_CONNECTED);
        if (!connected || g_stop) {
            CloseHandle(pipe);
            continue;
        }
        HANDLE t = CreateThread(nullptr, 0, client_thread, pipe, 0, nullptr);
        if (t) {
            std::lock_guard lk(g_tm);
            // 顺手清掉已经结束的线程句柄
            for (auto it = g_client_threads.begin(); it != g_client_threads.end();) {
                if (WaitForSingleObject(*it, 0) == WAIT_OBJECT_0) {
                    CloseHandle(*it);
                    it = g_client_threads.erase(it);
                } else {
                    ++it;
                }
            }
            g_client_threads.push_back(t);
        } else {
            bridge::log::write("ERROR: CreateThread(client) failed, GetLastError=%lu", GetLastError());
            DisconnectNamedPipe(pipe);
            CloseHandle(pipe);
        }
    }
    bridge::log::write("ipc accept thread exiting");
    return 0;
}

}  // namespace

void start() {
    g_stop = false;
    g_accept_thread = CreateThread(nullptr, 0, thread_main, nullptr, 0, nullptr);
    if (!g_accept_thread) bridge::log::write("ERROR: CreateThread(ipc) failed, GetLastError=%lu", GetLastError());
}

bool stop(unsigned timeout_ms) {
    g_stop = true;
    std::vector<HANDLE> all;
    {
        std::lock_guard lk(g_tm);
        all = g_client_threads;
        g_client_threads.clear();
    }
    if (g_accept_thread) all.push_back(g_accept_thread);
    // 打断阻塞中的同步 I/O；对可能还没进入阻塞的线程多打几次
    ULONGLONG t0 = GetTickCount64();
    bool done = all.empty();
    while (!done && GetTickCount64() - t0 < timeout_ms) {
        for (HANDLE h : all) CancelSynchronousIo(h);
        DWORD n = static_cast<DWORD>(all.size());
        done = WaitForMultipleObjects(n, all.data(), TRUE, 100) == WAIT_OBJECT_0;
    }
    for (HANDLE h : all) CloseHandle(h);
    g_accept_thread = nullptr;
    bridge::log::write("ipc stopped (%zu thread(s)) %s", all.size(), done ? "cleanly" : "-- TIMEOUT, some threads still alive");
    return done;
}

void set_reload_hook(void (*fn)()) { g_reload = fn; }
void set_status_json(const std::string& json) { g_status = json; }

}  // namespace bridge::ipc

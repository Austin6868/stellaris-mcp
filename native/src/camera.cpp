// Galaxy-map camera target. Layout from the game's own code (signatures.h kCameraGoto / kCameraHeightToStep /
// kCameraStepReset; docs/re_notes.md "Galaxy camera"). The game's zoom routine (sub_10693f0) is NOT called: it drags the
// target towards the mouse cursor. Writing the target fields is what "goto" and the smooth zoom do; the per-frame
// smoothing then animates current -> target.
#include "camera.h"

#include <windows.h>

#include <cstdint>
#include <cstdio>
#include <cstring>

#include "log.h"
#include "scan.h"
#include "signatures.h"

namespace bridge::camera {
namespace {

// Holder-relative offsets. 0x448 / 0x44c / 0x450 / 0x484 are literal bytes of kCameraGoto; the camera object is
// holder + 0x218 (0x448 = camera + 0x230, the target block: x, 0, y, height, pitch - same layout as the current block
// at camera + 0x218). camera + 0x24c (step index) and camera + 0x274 (system id) are literals of kCameraStepReset /
// kCameraHeightToStep.
constexpr int kCam = 0x218;
constexpr int kCurX = kCam + 0x218, kCurY = kCam + 0x220, kCurH = kCam + 0x224;
constexpr int kTgtX = 0x448, kTgtMid = 0x44c, kTgtY = 0x450, kTgtH = kCam + 0x23c;
constexpr int kStep = kCam + 0x24c, kBusy = 0x484, kSystem = kCam + 0x274;

struct {
    uint8_t** holder = nullptr;  // global: map view holder
    float** steps = nullptr;     // global: float* to the galaxy zoom step heights
    int* count = nullptr;        // global: number of steps
} G;
bool g_ready = false;

uint8_t* find_one(const char* name, const char* pat) {
    int hits = 0;
    uint8_t* p = scan::find(scan::main_text(), pat, &hits);
    bridge::log::write("sig %s: %d hit(s)", name, hits);
    return hits == 1 ? p : nullptr;
}

struct State {
    bool ok = false;
    int system = 0, step = 0, nsteps = 0;
    uint8_t busy = 0;
    float x = 0, y = 0, h = 0;
    float steps[16] = {};
};

// Every read of game memory in one __try (the holder is null at the main menu).
bool read_state(State& s) {
    __try {
        uint8_t* h = *G.holder;
        if (!h) return false;
        s.system = *reinterpret_cast<int*>(h + kSystem);
        s.step = *reinterpret_cast<int*>(h + kStep);
        s.busy = *(h + kBusy);
        s.x = *reinterpret_cast<float*>(h + kCurX);
        s.y = *reinterpret_cast<float*>(h + kCurY);
        s.h = *reinterpret_cast<float*>(h + kCurH);
        int n = *G.count;
        const float* st = *G.steps;
        if (!st || n < 2 || n > 16) return false;
        s.nsteps = n;
        for (int i = 0; i < n; ++i) s.steps[i] = st[i];
        s.ok = true;
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

bool write_target(float x, float y, float height, int step) {
    __try {
        uint8_t* h = *G.holder;
        if (!h) return false;
        *reinterpret_cast<float*>(h + kTgtX) = x;
        *reinterpret_cast<float*>(h + kTgtMid) = 0.0f;
        *reinterpret_cast<float*>(h + kTgtY) = y;
        *reinterpret_cast<float*>(h + kTgtH) = height;
        *reinterpret_cast<int*>(h + kStep) = step;
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

}  // namespace

bool init() {
    uint8_t* a = find_one("CameraGoto", sig::kCameraGoto);
    uint8_t* b = find_one("CameraHeightToStep", sig::kCameraHeightToStep);
    uint8_t* c = find_one("CameraStepReset", sig::kCameraStepReset);
    if (a && b && c) {
        G.holder = reinterpret_cast<uint8_t**>(scan::rel32(a + sig::kCgHolder));
        G.steps = reinterpret_cast<float**>(scan::rel32(b + sig::kChSteps));
        G.count = reinterpret_cast<int*>(scan::rel32(b + sig::kChCount));
        g_ready = true;
    }
    bridge::log::write("camera ready: %d", g_ready);
    return g_ready;
}

bool frame(bool set, float x, float y, float height, std::string& out) {
    if (!g_ready) { out = "camera not available (signature missing)"; return false; }
    State s;
    if (!read_state(s)) { out = "no map camera (not in a game?)"; return false; }
    bool galaxy = s.system == -1;
    bool wrote = false;
    const char* why = "";
    if (set) {
        if (!galaxy) why = "not on the galaxy map";
        else if (s.busy) why = "camera is busy (scripted move)";
        else if (!(x == x) || !(y == y) || !(height == height)) why = "bad number";
        else {
            float lo = s.steps[0], hi = s.steps[s.nsteps - 1];
            if (height < lo) height = lo;
            if (height > hi) height = hi;
            int step = s.nsteps - 1;
            for (int i = 0; i < s.nsteps; ++i)
                if (s.steps[i] >= height) { step = i; break; }
            wrote = write_target(x, y, height, step);
            if (!wrote) why = "write failed";
        }
    }
    char buf[640];
    int n = snprintf(buf, sizeof buf,
                     "{\"galaxy_map\":%s,\"busy\":%s,\"x\":%.2f,\"y\":%.2f,\"height\":%.2f,\"step\":%d,\"wrote\":%s,"
                     "\"reason\":\"%s\",\"steps\":[",
                     galaxy ? "true" : "false", s.busy ? "true" : "false", s.x, s.y, s.h, s.step, wrote ? "true" : "false", why);
    for (int i = 0; i < s.nsteps && n < static_cast<int>(sizeof buf) - 32; ++i)
        n += snprintf(buf + n, sizeof buf - n, "%s%.0f", i ? "," : "", s.steps[i]);
    snprintf(buf + n, sizeof buf - n, "]}");
    out = buf;
    return !set || wrote;
}

}  // namespace bridge::camera

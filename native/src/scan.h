#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace bridge::scan {

struct Range {
    uint8_t* begin = nullptr;
    size_t size = 0;
};

// 主模块（stellaris.exe）的 .text 段
Range main_text();

// 在 range 里找 "48 8B ?? ..." 形式的特征码；count 返回匹配次数（找到第 2 个就停），返回第一个匹配
uint8_t* find(Range r, const char* pattern, int* count);

// 解 rel32：field 指向 4 字节有符号位移，目标 = field + 4 + disp
inline uint8_t* rel32(uint8_t* field) {
    int32_t disp;
    memcpy(&disp, field, 4);
    return field + 4 + disp;
}

// A struct displacement (disp32) inside a matched instruction: field points at the 4 bytes in the stellaris.exe image.
// Used for object offsets that move between game patches, so they are read from the game's own code, never hardcoded.
inline int32_t disp32(const uint8_t* field) {
    int32_t disp;
    memcpy(&disp, field, 4);
    return disp;
}

}  // namespace bridge::scan

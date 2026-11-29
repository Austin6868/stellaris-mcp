#pragma once
// 极简 JSON：只处理本项目协议需要的扁平对象 {"key": "string" | number | true/false/null, ...}。
// 不支持嵌套对象/数组（遇到会报错），够用且无第三方依赖。
#include <cstdint>
#include <map>
#include <string>

namespace bridge::json {

struct Value {
    enum Kind { Null, Bool, Number, String } kind = Null;
    bool b = false;
    double num = 0;
    std::string str;
};

// 解析一行；失败返回 false，err 写原因
bool parse_flat_object(const std::string& text, std::map<std::string, Value>& out, std::string& err);

// 把任意字节串编码成 JSON 字符串字面量（含引号）。合法 UTF-8 原样保留，其他高位字节按 Latin-1 转 \u00XX。
std::string quote(const std::string& s);

}  // namespace bridge::json

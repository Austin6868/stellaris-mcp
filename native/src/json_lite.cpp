#include "json_lite.h"

#include <cstdio>
#include <cstdlib>

namespace bridge::json {
namespace {

struct Parser {
    const std::string& s;
    size_t i = 0;
    std::string err;

    void ws() {
        while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\r' || s[i] == '\n')) ++i;
    }
    bool expect(char c) {
        ws();
        if (i < s.size() && s[i] == c) {
            ++i;
            return true;
        }
        err = std::string("expected '") + c + "'";
        return false;
    }
    static void put_utf8(std::string& o, unsigned cp) {
        if (cp < 0x80) {
            o += static_cast<char>(cp);
        } else if (cp < 0x800) {
            o += static_cast<char>(0xC0 | (cp >> 6));
            o += static_cast<char>(0x80 | (cp & 0x3F));
        } else {
            o += static_cast<char>(0xE0 | (cp >> 12));
            o += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            o += static_cast<char>(0x80 | (cp & 0x3F));
        }
    }
    bool string(std::string& out) {
        ws();
        if (i >= s.size() || s[i] != '"') {
            err = "expected string";
            return false;
        }
        ++i;
        while (i < s.size()) {
            char c = s[i++];
            if (c == '"') return true;
            if (c != '\\') {
                out += c;
                continue;
            }
            if (i >= s.size()) break;
            char e = s[i++];
            switch (e) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'u': {
                    if (i + 4 > s.size()) {
                        err = "bad \\u escape";
                        return false;
                    }
                    unsigned cp = static_cast<unsigned>(strtoul(s.substr(i, 4).c_str(), nullptr, 16));
                    i += 4;
                    put_utf8(out, cp);
                    break;
                }
                default: err = "bad escape"; return false;
            }
        }
        err = "unterminated string";
        return false;
    }
    bool value(Value& v) {
        ws();
        if (i >= s.size()) {
            err = "expected value";
            return false;
        }
        char c = s[i];
        if (c == '"') {
            v.kind = Value::String;
            return string(v.str);
        }
        if (s.compare(i, 4, "true") == 0) {
            v.kind = Value::Bool;
            v.b = true;
            i += 4;
            return true;
        }
        if (s.compare(i, 5, "false") == 0) {
            v.kind = Value::Bool;
            i += 5;
            return true;
        }
        if (s.compare(i, 4, "null") == 0) {
            i += 4;
            return true;
        }
        if (c == '-' || (c >= '0' && c <= '9')) {
            char* end = nullptr;
            v.kind = Value::Number;
            v.num = strtod(s.c_str() + i, &end);
            i = static_cast<size_t>(end - s.c_str());
            return true;
        }
        err = "unsupported value (nested objects/arrays not allowed)";
        return false;
    }
};

}  // namespace

bool parse_flat_object(const std::string& text, std::map<std::string, Value>& out, std::string& err) {
    Parser p{text};
    if (!p.expect('{')) {
        err = p.err;
        return false;
    }
    p.ws();
    if (p.i < text.size() && text[p.i] == '}') return true;
    for (;;) {
        std::string k;
        Value v;
        if (!p.string(k) || !p.expect(':') || !p.value(v)) {
            err = p.err;
            return false;
        }
        out[k] = v;
        p.ws();
        if (p.i < text.size() && text[p.i] == ',') {
            ++p.i;
            continue;
        }
        if (!p.expect('}')) {
            err = p.err;
            return false;
        }
        return true;
    }
}

std::string quote(const std::string& s) {
    std::string o = "\"";
    const auto* b = reinterpret_cast<const unsigned char*>(s.data());
    size_t n = s.size();
    for (size_t i = 0; i < n; ++i) {
        unsigned char c = b[i];
        if (c == '"') {
            o += "\\\"";
        } else if (c == '\\') {
            o += "\\\\";
        } else if (c == '\n') {
            o += "\\n";
        } else if (c == '\r') {
            o += "\\r";
        } else if (c == '\t') {
            o += "\\t";
        } else if (c < 0x20) {
            char buf[8];
            snprintf(buf, sizeof buf, "\\u%04X", c);
            o += buf;
        } else if (c < 0x80) {
            o += static_cast<char>(c);
        } else {
            // 合法 UTF-8 多字节序列原样拷贝，否则按 Latin-1 转义
            int len = (c >= 0xF0 && c < 0xF8) ? 4 : (c >= 0xE0) ? 3 : (c >= 0xC2 && c < 0xE0) ? 2 : 0;
            bool valid = len > 0 && i + len <= n;
            for (int k = 1; valid && k < len; ++k) valid = (b[i + k] & 0xC0) == 0x80;
            if (valid) {
                o.append(s, i, len);
                i += len - 1;
            } else {
                char buf[8];
                snprintf(buf, sizeof buf, "\\u%04X", c);
                o += buf;
            }
        }
    }
    o += '"';
    return o;
}

}  // namespace bridge::json

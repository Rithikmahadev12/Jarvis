// Small files under %LOCALAPPDATA%\jarvis-cat: a settings tweak the user can edit and notes for troubleshooting.
#pragma once

#include "Common.h"

#include <cstdlib>
#include <string>

namespace diag {

inline std::wstring Folder() {
    wchar_t buf[MAX_PATH];
    const DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", buf, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return L"";
    return std::wstring(buf, n) + L"\\jarvis-cat";
}

inline bool WriteText(const wchar_t* name, const std::wstring& text) {
    const std::wstring dir = Folder();
    if (dir.empty()) return false;
    CreateDirectoryW(dir.c_str(), nullptr);
    const int bytes = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    if (bytes <= 0) return false;
    std::string utf8(static_cast<size_t>(bytes), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), utf8.data(), bytes, nullptr, nullptr);
    HANDLE h = CreateFileW((dir + L"\\" + name).c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    const BOOL ok = WriteFile(h, utf8.data(), static_cast<DWORD>(utf8.size()), &written, nullptr);
    CloseHandle(h);
    return ok != FALSE;
}

// The whole number at the start of the file, or `fallback` when there is no file or no number.
inline int ReadInt(const wchar_t* name, int fallback) {
    const std::wstring dir = Folder();
    if (dir.empty()) return fallback;
    HANDLE h = CreateFileW((dir + L"\\" + name).c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                           OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return fallback;
    char buf[32] = {};
    DWORD got = 0;
    ReadFile(h, buf, sizeof(buf) - 1, &got, nullptr);
    CloseHandle(h);
    const char* start = buf;
    if (got >= 3 && static_cast<unsigned char>(buf[0]) == 0xEF && static_cast<unsigned char>(buf[1]) == 0xBB &&
        static_cast<unsigned char>(buf[2]) == 0xBF)
        start += 3;
    char* end = nullptr;
    const long v = std::strtol(start, &end, 10);
    return end == start ? fallback : static_cast<int>(v);
}

}  // namespace diag

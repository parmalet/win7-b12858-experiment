#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Win7 兼容补丁（内容替换式，不依赖行号）—— 用于 llama.cpp 主线 b12858（v1.1.0-dev）。

为什么不用 git apply patch：
  b12858 的 cpp-httplib 是 0.69.0 (0x004500)，v1.0.0 是 0x004200，
  行号与上下文都不同，且 b12858 比 v1.0.0 多了一处 CreateFile2 调用
  （is_file 目录检查，约第1167行）。原 win7-compat-v100.patch 只覆盖一处，
  漏掉这处会在 Win7 上触发 api-ms-win-core-file-l1-2-0 契约。
  本脚本按【调用文本】精确替换，不依赖行号。

覆盖的 Win8+ API（b12858 已逐字核对）：
  httplib.cpp:
    1. is_file() 里的 CreateFile2 (目录检查, 带 CREATEFILE2_EXTENDED_PARAMETERS) -> CreateFileW
    2. file.cpp open() 里的 CreateFile2                                          -> CreateFileW
    3. CreateFileMappingFromApp                                                  -> CreateFileMappingW
    4. MapViewOfFileFromApp                                                       -> MapViewOfFile
  httplib.h:
    5. #if defined(_WIN32_WINNT) && _WIN32_WINNT < 0x0A00
       -> #if 0 && ...  （跳过 "doesn't support Windows 8 or lower" 编译错误）

额外规避（非 Win8+ API，但 v142 工具链编译 b12858 必挂）：
  common/peg-parser.h:
    6. through(content, { { delimiter } }) 嵌套 braced-init 触发 VS2019 v142
       编译器内部错误 C1001（convert.cpp line 10985，CPU/CUDA 两条都中招）。
       改成显式 vector + 单个 common_peg_until_branch 赋值，语义完全等价。

替换用 Win7 API 语义说明：
  - CreateFile2(..., OPEN_EXISTING, NULL) -> CreateFileW(..., NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL)
  - 目录检查那处保留 FILE_FLAG_BACKUP_SEMANTICS（打开目录必需）
  - CreateFileMappingFromApp(h, NULL, PAGE_READONLY, size, NULL) -> CreateFileMappingW(h, NULL, PAGE_READONLY, 0, 0, NULL)
    （high/low size 都传 0 = 映射整个文件，只读语义一致）
  - MapViewOfFileFromApp(h, FILE_MAP_READ, 0, 0) -> MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0)
    （length=0 = 映射整个 section）

用法：python win7-b12858-patch.py <源码目录>
"""

import sys
import os
import io

CPP = os.path.join("vendor", "cpp-httplib", "httplib.cpp")
HPP = os.path.join("vendor", "cpp-httplib", "httplib.h")
PEG = os.path.join("common", "peg-parser.h")

# 每项：(说明, 原文, 替换文, 是否必须)
CPP_RULES = [
    # b12858 新增：is_file() 目录检查处的 CreateFile2（v1.0.0 无此调用）
    (
        "is_file: CreateFile2 -> CreateFileW (dir check)",
        "  CREATEFILE2_EXTENDED_PARAMETERS params{};\n"
        "  params.dwSize = sizeof(params);\n"
        "  params.dwFileFlags = FILE_FLAG_BACKUP_SEMANTICS; // Needed to open a directory\n"
        "  auto h = ::CreateFile2(wpath.c_str(), 0,\n"
        "                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,\n"
        "                         OPEN_EXISTING, &params);",
        "  // Win7 compat: CreateFile2 is Win8+; CreateFileW + BACKUP_SEMANTICS opens dirs\n"
        "  auto h = ::CreateFileW(wpath.c_str(), 0,\n"
        "                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,\n"
        "                         NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);",
        True,
    ),
    # file.cpp open() 处的 CreateFile2（与 v1.0.0 相同）
    (
        "open: CreateFile2 -> CreateFileW",
        "::CreateFile2(wpath.c_str(), GENERIC_READ,\n"
        "                    FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, NULL)",
        "::CreateFileW(wpath.c_str(), GENERIC_READ, /* Win7 compat */\n"
        "                    FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,\n"
        "                    FILE_ATTRIBUTE_NORMAL, NULL)",
        True,
    ),
    (
        "CreateFileMappingFromApp -> CreateFileMappingW",
        "::CreateFileMappingFromApp(hFile_, NULL, PAGE_READONLY, size_, NULL)",
        "::CreateFileMappingW(hFile_, NULL, PAGE_READONLY, 0, 0, NULL) /* Win7 compat */",
        True,
    ),
    (
        "MapViewOfFileFromApp -> MapViewOfFile",
        "::MapViewOfFileFromApp(hMapping_, FILE_MAP_READ, 0, 0)",
        "::MapViewOfFile(hMapping_, FILE_MAP_READ, 0, 0, 0) /* Win7 compat */",
        True,
    ),
]

HPP_RULES = [
    (
        "disable cpp-httplib Win8+ minimum check",
        "#if defined(_WIN32_WINNT) && _WIN32_WINNT < 0x0A00",
        "#if 0 && defined(_WIN32_WINNT) && _WIN32_WINNT < 0x0A00 /* Win7 compat */",
        True,
    ),
]

# VS2019 v142 (14.29.30133) 编译器 ICE 规避：
# b12858 的 peg-parser.h 里，through(content, { { delimiter } }) 用了嵌套 braced-init
# 去初始化 std::initializer_list<common_peg_until_branch>，v142 的 convert.cpp 会 C1001
# 内部编译错误（CPU/CUDA 两条链都中招）。改成显式构造 vector + 单个 branch：
#   common_peg_until_branch.delimiter 是 size_t，common_peg_parser 有
#   operator common_peg_parser_id()，赋值转换合法且语义完全等价。
PEG_RULES = [
    (
        "peg-parser: avoid v142 C1001 ICE (nested braced-init)",
        "    common_peg_parser through(const common_peg_parser & content, const common_peg_parser & delimiter) { return through(content, { { delimiter } }); }",
        "    common_peg_parser through(const common_peg_parser & content, const common_peg_parser & delimiter) {\n"
        "        std::vector<common_peg_until_branch> branches(1); /* Win7 compat: v142 ICE workaround */\n"
        "        branches[0].delimiter = delimiter;\n"
        "        return through(content, branches);\n"
        "    }",
        True,
    ),
]


def read_text(path):
    with io.open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write_text(path, text):
    with io.open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)


def patch_file(path, rules):
    if not os.path.isfile(path):
        print("MISSING FILE: %s" % path)
        return False
    text = read_text(path)
    ok = True
    for desc, old, new, required in rules:
        n = text.count(old)
        if n == 0:
            # 已打过补丁（含 'Win7 compat' 标记）视为成功
            if "Win7 compat" in new and "Win7 compat" in text:
                print("  SKIP (already patched): %s" % desc)
                continue
            print("  ERROR: pattern not found: %s" % desc)
            if required:
                ok = False
            continue
        if n > 1:
            print("  WARN: pattern appears %d times: %s (replacing all)" % (n, desc))
        text = text.replace(old, new)
        print("  OK: %s (%d)" % (desc, n))
    if ok:
        write_text(path, text)
        print("  WROTE: %s" % path)
    return ok


def main():
    if len(sys.argv) != 2:
        print("usage: python win7-b12858-patch.py <source_dir>")
        sys.exit(2)
    root = sys.argv[1]
    print("=== Win7 content patch for llama.cpp b12858 (cpp-httplib 0x004500) ===")
    a = patch_file(os.path.join(root, CPP), CPP_RULES)
    b = patch_file(os.path.join(root, HPP), HPP_RULES)
    c = patch_file(os.path.join(root, PEG), PEG_RULES)
    if not (a and b and c):
        print("FAILED: Win7 patch did not apply cleanly.")
        sys.exit(1)
    # 落地验证：所有 Win8+ API 必须消失
    cpp_text = read_text(os.path.join(root, CPP))
    hpp_text = read_text(os.path.join(root, HPP))
    peg_text = read_text(os.path.join(root, PEG))
    for bad in ("CreateFile2(", "CreateFileMappingFromApp(", "MapViewOfFileFromApp("):
        if bad in cpp_text:
            print("VERIFY FAILED: still contains %s" % bad)
            sys.exit(1)
    if "#if defined(_WIN32_WINNT) && _WIN32_WINNT < 0x0A00" in hpp_text:
        print("VERIFY FAILED: httplib.h Win8+ check still active")
        sys.exit(1)
    if "through(content, { { delimiter } })" in peg_text:
        print("VERIFY FAILED: peg-parser.h nested braced-init (v142 ICE) still present")
        sys.exit(1)
    # 版本指纹校验：确保打补丁的对象确实是 0x004500（b12858），不是别的版本
    if "0x004500" not in read_text(os.path.join(root, HPP)):
        print("WARNING: httplib.h version fingerprint 0x004500 not found - source may not be b12858.")
    print("=== Win7 patch applied and verified OK ===")


if __name__ == "__main__":
    main()

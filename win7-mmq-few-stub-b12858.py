#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
方案 C（b12858 版，2026-12-04）：把 v1.1.0-dev (b12858) 的 mmq-few.cu
外层守卫改成 `#if 0`，强制走文件末尾 stub（should_use_mmq_few 恒返回 false）。

与 v1.0.0 版（win7-mmq-few-stub.py）的差异 —— 不可混用：
  - b12858 守卫是 `#if !defined(GGML_USE_MUSA)`（v1.0.0 是 `!HIP && !MUSA`）；
  - b12858 的导出函数带 `ids` 参数（ids 张量，v1.1 新增）；
  - b12858 stub 文案是 "not supported on MUSA"（v1.0.0 是 "on HIP or MUSA"）。
故本文件用独立锚点，勿用 stock 版脚本替代。

目的：
  CUDA 11.4.3 的 nvcc + MSVC v142 编译 mmq-few.cu 的 cp.async/MMA constexpr 链
  （static constexpr __host__ __device__ + static_assert）会报
  "expression must have a constant value"（11.8 才修）。改成 `#if 0` 后：
    - 文件仍参与编译 -> 两个带 ids 的导出函数仍有定义 -> 链接不断；
    - constexpr 段被预处理跳过 -> 11.4.3 编译通过；
    - 调用点经 should_use_mmq_few 恒 false 自动回落到 MMVQ/MMQ 常规路径；
    - few-row 仅优化 batch 2-24，单请求 (-np 1) 用不到，性能零损失。

用法：python win7-mmq-few-stub-b12858.py <llama.cpp-src-dir>
幂等、带 stub 完整性自检。
"""
import sys
from pathlib import Path

OLD = "#if !defined(GGML_USE_MUSA)"
MARKER = "#if 0  /* scheme-C-stub: nvcc11.4 constexpr workaround (Win7 2026-12-04) */"
STUB_SIGN = "few-row MMQ is not supported on MUSA"
STUB_RET_FALSE = "return false;"


def fail(msg, code=1):
    print("[mmq-few-stub-b12858] FAIL: " + msg)
    sys.exit(code)


def self_check(txt):
    if STUB_SIGN not in txt:
        fail("stub branch marker not found: '%s' (wrong source layout?)" % STUB_SIGN, 5)
    idx = txt.find("bool ggml_cuda_should_use_mmq_few")
    if idx < 0:
        fail("ggml_cuda_should_use_mmq_few definition not found", 6)
    if STUB_RET_FALSE not in txt[idx:idx + 500]:
        fail("stub should_use_mmq_few does not return false", 7)
    print("[mmq-few-stub-b12858] SELF-CHECK OK: stub branch present, should_use_mmq_few -> false.")


def main():
    if len(sys.argv) < 2:
        fail("usage: win7-mmq-few-stub-b12858.py <llama.cpp-src-dir>", 2)
    root = Path(sys.argv[1])
    target = root / "ggml" / "src" / "ggml-cuda" / "mmq-few.cu"
    if not target.is_file():
        fail("mmq-few.cu not found: %s" % target, 3)

    raw = target.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)

    if any(MARKER in ln for ln in lines):
        print("[mmq-few-stub-b12858] ALREADY PATCHED (idempotent): outer guard is #if 0.")
        self_check(raw)
        return

    # 精确定位外层守卫整行：b12858 里 #if !defined(GGML_USE_MUSA) 仅出现 1 次（第 11 行）。
    hits = [i for i, ln in enumerate(lines) if ln.strip() == OLD]
    if len(hits) != 1:
        fail("expected exactly 1 outer guard line '%s', found %d at %s"
             % (OLD, len(hits), [h + 1 for h in hits]), 4)

    i = hits[0]
    eol = "\r\n" if lines[i].endswith("\r\n") else "\n"
    indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
    lines[i] = "%s%s%s" % (indent, MARKER, eol)
    target.write_text("".join(lines), encoding="utf-8", newline="")
    print("[mmq-few-stub-b12858] PATCHED line %d: outer guard -> #if 0 (constexpr path skipped)." % (i + 1))
    self_check(target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shuffle_sort.py —— 模拟 Hadoop 的 Shuffle & Sort 阶段

Hadoop 在 map 与 reduce 之间会：
  1. 按 key 分区（partition）
  2. 分区内按 key 排序（sort）
  3. 相同 key 归并到一起（group）

本脚本实现第 2、3 步：按"第一个 \t 之前的内容"排序。
用 Python 而非系统 sort，是为了 Windows / Linux 行为完全一致
（Windows 自带 sort 不支持 -t / -k 语义）。

内存控制：
  数据超过 SHUFFLE_MEM（默认 800MB）时自动落盘做外部排序 + k 路归并，
  模拟 Hadoop 的 spill 机制。

用法：
    python shuffle_sort.py                 # stdin -> stdout
    python shuffle_sort.py <in> <out>
"""
import heapq
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

MEM_LIMIT = int(os.environ.get("SHUFFLE_MEM", str(800 * 1024 * 1024)))
CHUNK = 200000


def key_of(line):
    i = line.find("\t")
    return line[:i] if i >= 0 else line


def _spill(buf):
    buf.sort(key=lambda x: x[0])
    path = "._shuffle_%d.tmp" % _spill.n
    _spill.n += 1
    with open(path, "w", encoding="utf-8", newline="\n") as t:
        for _k, l in buf:
            t.write(l)
    return path


_spill.n = 0


def merge_sorted(paths, fout):
    handles = [open(p, "r", encoding="utf-8", errors="replace") for p in paths]
    try:
        heap = []
        for idx, h in enumerate(handles):
            line = h.readline()
            if line:
                heap.append((key_of(line), idx, line))
        heapq.heapify(heap)
        while heap:
            _k, idx, line = heapq.heappop(heap)
            fout.write(line)
            nxt = handles[idx].readline()
            if nxt:
                heapq.heappush(heap, (key_of(nxt), idx, nxt))
    finally:
        for h in handles:
            h.close()


def sort_stream(fin, fout):
    buf = []
    tmps = []
    try:
        for line in fin:
            if not line.strip():
                continue
            buf.append((key_of(line), line))
            if len(buf) * 200 > MEM_LIMIT or len(buf) >= CHUNK:
                tmps.append(_spill(buf))
                buf = []

        if not tmps:
            buf.sort(key=lambda x: x[0])
            for _k, l in buf:
                fout.write(l)
            return

        if buf:
            tmps.append(_spill(buf))
        merge_sorted(tmps, fout)
    finally:
        for p in tmps:
            try:
                os.remove(p)
            except OSError:
                pass


def main():
    if len(sys.argv) >= 3:
        with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as fin, \
             open(sys.argv[2], "w", encoding="utf-8", newline="\n") as fout:
            sort_stream(fin, fout)
    else:
        sort_stream(sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()

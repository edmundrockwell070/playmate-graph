#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prep_jsonl.py —— 把 kg_games_raw.json（美化数组）转成 Hadoop 可直接分片的 JSON Lines

用途：Hadoop Streaming 的输入必须是"一行一条记录"，
      而采集脚本输出的 kg_games_raw.json 是缩进数组（317833 行），
      必须先转换为 jsonl，否则 map 端无法按行切分。

用法：
    python3 prep_jsonl.py ../data/raw/kg_games_raw.json ../data/raw/kg_games.jsonl
"""
import json
import os
import sys
from pathlib import Path


def main():
    raw_dir = Path(__file__).resolve().parents[1] / "data/raw"
    src = sys.argv[1] if len(sys.argv) > 1 else raw_dir / "kg_games_raw.json"
    dst = sys.argv[2] if len(sys.argv) > 2 else raw_dir / "kg_games.jsonl"

    with open(src, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict):
        data = list(data.values())

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)

    n = 0
    with open(dst, "w", encoding="utf-8", newline="\n") as out:
        for rec in data:
            out.write(json.dumps(rec, ensure_ascii=False))
            out.write("\n")
            n += 1

    size = os.path.getsize(dst) / 1024 / 1024
    print(f"[prep] 写出 {n} 行 -> {dst}  ({size:.2f} MB)")


if __name__ == "__main__":
    main()

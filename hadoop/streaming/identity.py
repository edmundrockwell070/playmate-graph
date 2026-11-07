#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恒等 reducer：mapper 已完成全部计算时使用（如 MR3 规则计算）"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

for line in sys.stdin:
    sys.stdout.write(line)

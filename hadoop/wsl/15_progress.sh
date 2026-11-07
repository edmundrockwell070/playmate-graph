#!/usr/bin/env bash
# 查看 MR 进度
L=${1:-/tmp/mr_out_mr1.log}
echo "=== 日志: $L ==="
[ -f "$L" ] || { echo "日志不存在"; exit 1; }
echo "--- 作业状态行 ---"
grep -aE 'Running job|map [0-9]+%|Job .*completed|Job .*failed|complete successfully' "$L" | tail -8
echo
echo "--- 结果/错误 ---"
grep -aE '\[mr|\[env\]|行$|行 |Exception|ERROR|FAILED|Traceback|Error:' "$L" | grep -av 'INFO' | tail -15
echo
echo "--- 最后 5 行 ---"
tail -5 "$L"

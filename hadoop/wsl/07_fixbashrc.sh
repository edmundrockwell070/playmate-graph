#!/usr/bin/env bash
# 第 6 步：让 non-login 非交互式 shell 也能用 hadoop
#
# ~/.bashrc 顶部的 `case $- in *i*) ;; *) return;; esac` 会拦截非交互 shell。
# 解法：把 source /etc/profile.d/hadoop.sh 插到该 return 之前。
set -e
BRC=/home/lab/.bashrc

if grep -q 'profile.d/hadoop.sh' "$BRC" 2>/dev/null; then
  echo "已存在，跳过"
else
  # 在文件最前面插入（必须在 case/return 之前）
  tmp=$(mktemp)
  {
    echo '# --- hadoop env (must be before non-interactive return) ---'
    echo 'if [ -f /etc/profile.d/hadoop.sh ]; then . /etc/profile.d/hadoop.sh; fi'
    echo '# --- end hadoop env ---'
    cat "$BRC"
  } > "$tmp"
  mv "$tmp" "$BRC"
  chown lab:lab "$BRC"
  echo "已插入到 ~/.bashrc 顶部"
fi

echo
echo "=== 验证 non-login 非交互 ==="
su lab -s /bin/bash -c 'hadoop version 2>&1 | head -1'
echo
echo "=== 验证 java / hdfs / yarn ==="
su lab -s /bin/bash -c 'echo "JAVA_HOME=$JAVA_HOME"; hdfs version 2>&1 | head -1; yarn version 2>&1 | head -1'

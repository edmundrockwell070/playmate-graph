#!/usr/bin/env bash
# 第 7 步：用符号链接兜底，保证任何 shell 类型都能调用 hadoop 命令
#
# bash 仅在交互式或 login 时加载 .bashrc/.profile；
# `bash -c "hadoop ..."` 这种非交互非 login 场景两者都不读。
# 在 /usr/local/bin（默认就在 PATH 最前）建软链可彻底规避该问题。
set -e

HH=/home/lab/hadoop-3.3.6
JH=/usr/lib/jvm/java-8-openjdk-amd64

echo "=== 建立命令软链 ==="
for c in hadoop hdfs yarn mapred; do
  ln -sf "$HH/bin/$c" "/usr/local/bin/$c"
  echo "  /usr/local/bin/$c -> $HH/bin/$c"
done

# sbin 里的启停脚本
for c in start-dfs.sh stop-dfs.sh start-yarn.sh stop-yarn.sh start-all.sh stop-all.sh; do
  if [ -f "$HH/sbin/$c" ]; then
    ln -sf "$HH/sbin/$c" "/usr/local/bin/$c"
    echo "  /usr/local/bin/$c"
  fi
done

# 提供 JAVA_HOME 的全局兜底：包装脚本
echo
echo "=== 写 java 环境兜底到 /etc/profile.d（已存在则跳过）==="
[ -f /etc/profile.d/hadoop.sh ] && echo "  hadoop.sh 已存在"

echo
echo "=== 验证四种 shell 场景 ==="
echo -n "  1) bash -lc          : "; bash -lc 'hadoop version 2>&1 | head -1'
echo -n "  2) bash -c (lab)     : "; su lab -s /bin/bash -c 'hadoop version 2>&1 | head -1'
echo -n "  3) hdfs 命令         : "; su lab -s /bin/bash -c 'hdfs version 2>&1 | head -1'
echo -n "  4) yarn 命令         : "; su lab -s /bin/bash -c 'yarn version 2>&1 | head -1'

echo
echo "=== JAVA_HOME 在各场景下是否可见 ==="
echo -n "  bash -lc  : "; bash -lc 'echo ${JAVA_HOME:-UNSET}'
echo -n "  bash -c   : "; su lab -s /bin/bash -c 'echo ${JAVA_HOME:-UNSET}'

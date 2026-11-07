#!/usr/bin/env bash
# 测试各镜像下载速度（各下 6MB 采样）
TAR=apache-hive-3.1.3-bin.tar.gz
URLS=(
  "https://mirrors.aliyun.com/apache/hive/hive-3.1.3/$TAR"
  "https://mirrors.huaweicloud.com/apache/hive/hive-3.1.3/$TAR"
  "https://repo.huaweicloud.com/apache/hive/hive-3.1.3/$TAR"
  "https://mirrors.cloud.tencent.com/apache/hive/hive-3.1.3/$TAR"
  "https://mirrors.tuna.tsinghua.edu.cn/apache/hive/hive-3.1.3/$TAR"
  "https://mirrors.ustc.edu.cn/apache/hive/hive-3.1.3/$TAR"
)
cd /tmp || exit 1
for u in "${URLS[@]}"; do
  sp=$(curl -sL --max-time 25 -r 0-6291456 -o /dev/null -w '%{speed_download}' "$u" 2>/dev/null)
  sp_mb=$(awk -v s="$sp" 'BEGIN{printf "%.2f", s/1048576}')
  code=$(curl -sIL --max-time 12 -o /dev/null -w '%{http_code}' "$u" 2>/dev/null)
  printf "  %-8s HTTP %s  %s MB/s  %s\n" "$sp_mb" "$code" "$sp_mb" "$(echo $u | sed 's|https://||;s|/apache.*||')"
done

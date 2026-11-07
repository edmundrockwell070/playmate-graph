#!/usr/bin/env bash
# 第 3 步：安装 Hadoop 3.3.6（单机伪分布式）
set -e

VER=3.3.6
TARBALL="hadoop-$VER.tar.gz"
DEST=/home/lab
URL_PRIMARY="https://mirrors.aliyun.com/apache/hadoop/common/hadoop-$VER/$TARBALL"
URL_FALLBACK="https://dlcdn.apache.org/hadoop/common/hadoop-$VER/$TARBALL"

cd /tmp

if [ -d "$DEST/hadoop-$VER" ]; then
  echo "已存在 $DEST/hadoop-$VER，跳过下载"
else
  echo "=== 下载 $TARBALL ==="
  if ! curl -fL --retry 2 --connect-timeout 20 -o "$TARBALL" "$URL_PRIMARY"; then
    echo "主源失败，改用 Apache 官方源"
    curl -fL --retry 2 --connect-timeout 20 -o "$TARBALL" "$URL_FALLBACK"
  fi
  ls -lh "$TARBALL"
  echo "=== 解压到 $DEST ==="
  tar -xzf "$TARBALL" -C "$DEST"
  chown -R lab:lab "$DEST/hadoop-$VER"
fi

echo
echo "=== 版本 ==="
su - lab -c "$DEST/hadoop-$VER/bin/hadoop version 2>&1 | head -3"

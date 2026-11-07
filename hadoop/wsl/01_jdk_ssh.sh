#!/usr/bin/env bash
# 第 1 步：安装 JDK + sshd（Hadoop 需要 ssh 到本机才能启停守护进程）
set -x
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq

# Hadoop 3.3.6 官方支持 Java 8 和 11；8 最稳
if apt-get install -y -qq openjdk-8-jdk-headless 2>/dev/null; then
  echo "INSTALLED: openjdk-8"
else
  echo "openjdk-8 不可用，改装 openjdk-11"
  apt-get install -y -qq openjdk-11-jdk-headless
fi

apt-get install -y -qq openssh-server openssh-client

echo "=== 版本 ==="
java -version 2>&1
javac -version 2>&1
ssh -V 2>&1

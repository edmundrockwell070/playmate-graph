#!/usr/bin/env bash
set -e
NEW=/mnt/c/Users/32137/Desktop/产品开发实践/_wslsetup/wsl.conf.new
rm -f /etc/wsl.conf.bak.
if [ ! -f /etc/wsl.conf.bak ]; then
  cp /etc/wsl.conf /etc/wsl.conf.bak
  echo "备份 -> /etc/wsl.conf.bak"
fi
cp "$NEW" /etc/wsl.conf
echo "=== /etc/wsl.conf ==="
cat /etc/wsl.conf

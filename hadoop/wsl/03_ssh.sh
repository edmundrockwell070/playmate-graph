#!/usr/bin/env bash
# 第 2 步：启用 sshd + 配置免密登录（Hadoop 启停依赖 ssh localhost）
set -e

echo "=== 启用并启动 ssh ==="
systemctl enable ssh --now 2>&1 | tail -3
systemctl is-active ssh

echo
echo "=== 生成 ssh 密钥（无密码）==="
su - lab -c '
  mkdir -p ~/.ssh && chmod 700 ~/.ssh
  [ -f ~/.ssh/id_rsa ] || ssh-keygen -t rsa -b 2048 -N "" -f ~/.ssh/id_rsa -q
  cat ~/.ssh/id_rsa.pub >> ~/.ssh/authorized_keys
  chmod 600 ~/.ssh/authorized_keys
  echo "key: $(ls -l ~/.ssh/id_rsa | awk "{print \$5\" bytes\"}")"
'

echo
echo "=== 配置 known_hosts 免确认 ==="
su - lab -c '
  ssh-keyscan -H localhost 2>/dev/null >> ~/.ssh/known_hosts
  ssh-keyscan -H 127.0.0.1 2>/dev/null >> ~/.ssh/known_hosts
  sort -u ~/.ssh/known_hosts -o ~/.ssh/known_hosts
  wc -l < ~/.ssh/known_hosts
'

echo
echo "=== 测试免密 ssh localhost ==="
su - lab -c 'ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new localhost "echo SSH_OK from \$(hostname)"'

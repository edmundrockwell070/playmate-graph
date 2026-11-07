# WSL2 环境安装脚本（可重复执行）

本目录是从零搭建 WSL2 Hadoop 环境的完整脚本，按编号顺序执行。
已在本机验证通过（Ubuntu 24.04 + Hadoop 3.3.6 + JDK 8）。

## 快速重装

```bash
# 在 Windows PowerShell 里执行
wsl -d Ubuntu-24.04 -u root -- bash /mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph/hadoop/wsl/01_jdk_ssh.sh
```

或把本目录拷进 WSL 后批量执行：

```bash
cd ~/wslsetup
for f in 01 02 03 04 05 06 07 08; do
  sudo bash ${f}_*.sh
done
```

## 脚本清单

| 脚本 | 作用 | 需要 root |
|---|---|---|
| `01_jdk_ssh.sh` | 装 openjdk-8 + openssh-server | ✅ |
| `02_writeconf.sh` | 写 `/etc/wsl.conf` 开启 systemd | ✅ |
| `03_ssh.sh` | 启用 sshd + 配置本机免密 | ✅ |
| `04_hadoop.sh` | 下载解压 Hadoop 3.3.6 | ✅ |
| `05_deploy.sh` | 部署配置文件 + 格式化 HDFS | ✅ |
| `06_fixenv.sh` | 环境变量写到 `/etc/profile.d` | ✅ |
| `07_fixbashrc.sh` | 处理 `.bashrc` 的 return 拦截 | ✅ |
| `08_symlink.sh` | `/usr/local/bin` 建包装脚本 | ✅ |
| `19_systemd.sh` | 生成 5 个 systemd unit | ✅ |
| `21_fixsystemd.sh` | 修正 unit（子命令顺序 + EnvironmentFile） | ✅ |
| `12_restart.sh` | 彻底重启 HDFS + YARN | ❌ |
| `28_smoke.sh` | MR 行数校验 + 导出 | ❌ |
| `30_startapi.sh` | 启动后端服务 | ❌ |

`conf/` 下是 4 个 Hadoop 站点配置文件，已针对 7.6 GB 内存调优：
- `yarn.nodemanager.resource.memory-mb=5120`
- `dfs.replication=1`（单机避免 under-replicated 告警）
- `dfs.permissions.enabled=false`（避免挂载盘权限问题）
- `yarn.app.mapreduce.am.env` 三项（否则 AM 找不到主类）

## 关键坑位（重装时必须注意）

详见 `../docs/WSL部署与展示手册.md` 第四节。摘要：

1. **必须用 systemd 托管**，否则守护进程随 `wsl.exe` 会话消失
2. **不能设 `HADOOP_CLASSPATH=.../*`**，通配符会让 `hadoop jar` 解析主类错位
3. **`-cmdenv` 必须放参数末尾**
4. **`-files` 必须用绝对路径**
5. **项目不能跑在 `/mnt/c`**
6. **`/usr/local/bin` 要用包装脚本不用软链**（软链会破坏 `$0` 路径推导）

## 恢复默认环境

```bash
# 停止并禁用服务
sudo systemctl disable --now hadoop-namenode hadoop-datanode hadoop-secondarynamenode hadoop-resourcemanager hadoop-nodemanager

# 删除 unit
sudo rm /etc/systemd/system/hadoop-*.service
sudo systemctl daemon-reload

# 恢复 wsl.conf
sudo cp /etc/wsl.conf.bak /etc/wsl.conf

# 删除 Hadoop（不影响项目数据）
rm -rf ~/hadoop-3.3.6 ~/hadoop-tmp
```

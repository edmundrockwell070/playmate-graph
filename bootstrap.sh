#!/usr/bin/env bash
# =============================================================================
#  bootstrap.sh —— 虚拟机一键部署：环境自检 -> MR -> Hive -> HBase -> 服务
#
#  设计原则：每一步都能单独重跑，失败不污染后续；关键步骤前后都做行数校验。
#
#  用法：
#    bash bootstrap.sh             # 全流程
#    bash bootstrap.sh check       # 只做环境自检
#    bash bootstrap.sh mr          # 只跑 MapReduce
#    bash bootstrap.sh hive        # 只建 Hive 表并挂分区
#    bash bootstrap.sh hbase       # 只导 HBase
#    bash bootstrap.sh api         # 只启动后端
# =============================================================================
set -uo pipefail   # 刻意不用 -e：单步失败要继续报告，而不是静默退出

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$HERE"

STEP=${1:-all}
PASS=0; FAIL=0; SKIP=0

C_OK='\033[1;32m'; C_NO='\033[1;31m'; C_WARN='\033[1;33m'; C_H='\033[1;36m'; C_0='\033[0m'

hr()   { echo -e "${C_H}────────────────────────────────────────────────────────────${C_0}"; }
head2(){ echo; hr; echo -e "${C_H} $*${C_0}"; hr; }
ok()   { echo -e "  ${C_OK}✔${C_0} $*"; PASS=$((PASS+1)); }
bad()  { echo -e "  ${C_NO}✘${C_0} $*"; FAIL=$((FAIL+1)); }
skip() { echo -e "  ${C_WARN}○${C_0} $*"; SKIP=$((SKIP+1)); }
note() { echo -e "    $*"; }

# =============================================================================
# 1. 环境自检
# =============================================================================
check_env() {
  head2 "1 · 环境自检"

  # --- 基础命令 ---
  for c in hadoop hdfs yarn python3; do
    if command -v $c >/dev/null 2>&1; then ok "$c 已安装"; else bad "$c 缺失"; fi
  done

  # --- Java（Hadoop 依赖）---
  if command -v java >/dev/null 2>&1; then
    note "$(java -version 2>&1 | head -1)"
    ok "java 已安装"
  else
    bad "java 缺失（sudo apt install openjdk-8-jdk）"
  fi

  # --- HDFS 存活 ---
  if hadoop fs -ls / >/dev/null 2>&1; then
    ok "HDFS 可访问"
    note "安全模式：$(hdfs dfsadmin -safemode get 2>/dev/null | awk -F: '{print $2}')"
  else
    bad "HDFS 不可访问 —— 先执行 start-dfs.sh"
  fi

  # --- YARN 存活 ---
  if yarn application -list >/dev/null 2>&1; then
    ok "YARN 可访问"
  else
    bad "YARN 不可访问 —— 先执行 start-yarn.sh"
  fi

  # --- 端口监听（本机进程视角）---
  for spec in "9870 NameNode-Web" "8088 YARN-Web" "9083 HiveMetastore" "9090 HBase-Thrift"; do
    set -- $spec
    if (echo > /dev/tcp/127.0.0.1/$1) >/dev/null 2>&1; then
      ok "端口 $1 ($2) 在监听"
    else
      skip "端口 $1 ($2) 未监听"
    fi
  done

  # --- Python 模块 ---
  python3 - <<'PY' >/tmp/_pycheck.txt 2>&1
mods = {
    "fastapi": "后端服务",
    "uvicorn": "ASGI 服务器",
    "pandas":  "数据处理",
}
for m, why in mods.items():
    try:
        __import__(m)
        print(f"OK|{m}|{why}")
    except ImportError:
        print(f"MISS|{m}|{why}")
try:
    import happybase
    print("OK|happybase|HBase 客户端")
except ImportError:
    print("MISS|happybase|HBase 客户端")
try:
    import pyspark
    print(f"OK|pyspark|Spark {pyspark.__version__}")
except ImportError:
    print("MISS|pyspark|Spark")
PY
  while IFS='|' read -r st mod why; do
    [ "$st" = "OK" ] && ok "python: $mod ($why)" || skip "python: $mod 未安装 ($why)"
  done < /tmp/_pycheck.txt

  # --- 关键数据文件 ---
  local need=(data/out/mr1_clean.tsv data/out/mr4c_topk.tsv data/out/mr3_rules.tsv data/out/tag_counts.tsv)
  for f in "${need[@]}"; do
    if [ -s "$f" ]; then
      ok "$f ($(wc -l < $f) 行)"
    else
      skip "$f 不存在（跑完 MR 后生成）"
    fi
  done
}

# =============================================================================
# 2. MapReduce
# =============================================================================
run_mr() {
  head2 "2 · MapReduce 作业"
  if [ ! -f data/raw/kg_games.jsonl ]; then
    bad "缺少 data/raw/kg_games.jsonl，先从 Windows 拷贝过来"
    return 1
  fi
  chmod +x hadoop/run_cluster.sh
  if bash hadoop/run_cluster.sh all; then
    ok "MapReduce 全流程完成"
  else
    bad "MapReduce 执行失败，查看上方报错"
    return 1
  fi

  # 导出 HDFS 产出到本地，供 Hive/HBase/后端使用
  if bash hadoop/run_cluster.sh export; then
    ok "已导出到 ./export/"
  else
    skip "导出失败，可稍后手动执行"
  fi
}

# =============================================================================
# 3. Hive 数仓
# =============================================================================
run_hive() {
  head2 "3 · Hive 数仓"
  if ! command -v hive >/dev/null 2>&1 && ! command -v beeline >/dev/null 2>&1; then
    skip "未找到 hive/beeline，跳过"
    return 0
  fi

  # 先确保 HDFS 上已有 MR 产出（Hive 外部表 LOCATION 指向它们）
  local missing=0
  for d in clean cooc tag_df rules postings tagsize sim topk; do
    hadoop fs -test -d /playmate/$d || { note "HDFS 缺少 /playmate/$d"; missing=1; }
  done
  [ $missing -eq 0 ] && ok "HDFS 产物齐全（8 个目录）" || bad "HDFS 产物不全，先跑 MR"

  # SQL 里用的是 ${hivevar:dt}（小写），必须用 --hivevar 传。
  # 若误用 -hiveconf DT=2026-10-26，Hive 找不到 hivevar:dt，
  # 分区会被挂成字面量 '${hivevar:dt}'，后续 WHERE dt='...' 全部查不到数据。
  local DT=${DT:-$(date +%Y-%m-%d)}
  note "分区日期 dt=$DT"

  echo "  --- 建表 ---"
  if hive --hivevar dt="$DT" -f hive/01_create_tables.sql 2>&1 | tail -25; then
    ok "01_create_tables.sql 执行完成"
  else
    bad "建表失败"
  fi

  echo "  --- 挂分区 + 统计 ---"
  if hive --hivevar dt="$DT" -f hive/02_load_and_stats.sql 2>&1 | tail -40; then
    ok "02_load_and_stats.sql 执行完成"
  else
    bad "统计脚本失败"
  fi

  echo "  --- 关键表行数 ---"
  hive --hivevar dt="$DT" -e "
    SELECT 'ods_games_clean' t, COUNT(*) n FROM ods_games_clean WHERE dt='$DT'
    UNION ALL SELECT 'dwd_game_tag',   COUNT(*) FROM dwd_game_tag WHERE dt='$DT'
    UNION ALL SELECT 'dwd_tag_rules',  COUNT(*) FROM dwd_tag_rules WHERE dt='$DT'
    UNION ALL SELECT 'dwd_game_similarity', COUNT(*) FROM dwd_game_similarity WHERE dt='$DT';
  " 2>/dev/null | grep -v '^WARN' || skip "无法查询行数"
}

# =============================================================================
# 4. HBase
# =============================================================================
run_hbase() {
  head2 "4 · HBase 图谱"
  if ! command -v hbase >/dev/null 2>&1; then
    skip "未找到 hbase 命令，跳过"
    return 0
  fi

  # Thrift 是 happybase 的连接入口，必须起来
  if (echo > /dev/tcp/127.0.0.1/9090) >/dev/null 2>&1; then
    ok "HBase Thrift (9090) 在监听"
  else
    note "启动 Thrift：hbase-daemon.sh start thrift -p 9090"
    hbase-daemon.sh start thrift -p 9090 >/dev/null 2>&1 && sleep 3
    if (echo > /dev/tcp/127.0.0.1/9090) >/dev/null 2>&1; then
      ok "Thrift 已启动"
    else
      bad "Thrift 启动失败（hbase/load_hbase.py 依赖它）"
      return 1
    fi
  fi

  echo "  --- 建表 ---"
  if hbase shell hbase/01_create_tables.hbase 2>&1 | tail -20; then
    ok "建表脚本执行完成"
  else
    bad "建表失败（表可能已存在，可忽略）"
  fi

  echo "  --- 导入数据 ---"
  if python3 hbase/load_hbase.py 2>&1 | tail -25; then
    ok "HBase 导入完成"
  else
    bad "导入失败（检查 happybase / Thrift / 数据文件）"
  fi
}

# =============================================================================
# 5. 后端服务
# =============================================================================
run_api() {
  head2 "5 · 后端服务"
  local mods_ok=1
  python3 -c "import fastapi, uvicorn" 2>/dev/null || mods_ok=0
  if [ $mods_ok -eq 0 ]; then
    note "安装依赖：pip3 install -r backend/requirements.txt"
    pip3 install -q -r backend/requirements.txt || { bad "依赖安装失败"; return 1; }
    ok "依赖安装完成"
  else
    ok "依赖已就绪"
  fi

  # 优先用 HBase 模式，失败自动回退 local（data_source.py 已实现）
  if (echo > /dev/tcp/127.0.0.1/9090) >/dev/null 2>&1; then
    export DATA_MODE=hbase
    note "DATA_MODE=hbase（Thrift 可用，走真实 HBase）"
  else
    export DATA_MODE=local
    note "DATA_MODE=local（Thrift 不可用，读本地 TSV）"
  fi

  local IP
  IP=$(hostname -I | awk '{print $1}')
  echo
  echo -e "  ${C_OK}访问地址${C_0}："
  echo "    本机      http://127.0.0.1:8000"
  echo "    Windows   http://$IP:8000    （需 NAT 端口转发 8000 或桥接网络）"
  echo
  note "按 Ctrl+C 停止"
  cd backend && python3 app.py
}

# =============================================================================
# 总流程
# =============================================================================
case "$STEP" in
  check) check_env ;;
  mr)    run_mr ;;
  hive)  run_hive ;;
  hbase) run_hbase ;;
  api)   run_api ;;
  all)
    check_env
    if [ $FAIL -gt 0 ]; then
      echo
      echo -e "${C_NO}环境有 $FAIL 项硬性缺失，请先修复再继续。${C_0}"
      echo "最常见：Hadoop 未启动 -> start-dfs.sh && start-yarn.sh"
    fi
    run_mr
    run_hive
    run_hbase
    echo
    hr
    echo -e " 结果：${C_OK}通过 $PASS${C_0}  ${C_NO}失败 $FAIL${C_0}  ${C_WARN}跳过 $SKIP${C_0}"
    hr
    echo
    echo "  最后一步（前台运行，Ctrl+C 停止）："
    echo "    bash bootstrap.sh api"
    ;;
  *)
    echo "用法: bash bootstrap.sh {check|mr|hive|hbase|api|all}"
    exit 1
    ;;
esac

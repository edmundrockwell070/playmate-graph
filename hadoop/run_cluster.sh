#!/usr/bin/env bash
# =============================================================================
#  run_cluster.sh —— 在 Hadoop 集群上运行全部 MapReduce 作业
#
#  用法：
#    ./run_cluster.sh env        # 环境检查（先跑这个）
#    ./run_cluster.sh upload     # 上传原始数据到 HDFS
#    ./run_cluster.sh all        # 跑全部作业
#    ./run_cluster.sh mr1|mr2|mr3|mr4a|mr4b|mr4c
#    ./run_cluster.sh java       # Java 原生 MR
#    ./run_cluster.sh export     # 导出到 data/out/
#    ./run_cluster.sh smoke      # 行数校验
# =============================================================================
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$HERE" || exit 1

HDFS_BASE=${HDFS_BASE:-/playmate}
PROJ_ROOT=$(cd "$HERE/.." && pwd)
LOCAL_DATA=${LOCAL_DATA:-$PROJ_ROOT/data/raw/kg_games.jsonl}
NUM_REDUCERS=${NUM_REDUCERS:-4}
TOPK=${TOPK:-15}
TOTAL_GAMES=${TOTAL_GAMES:-3758}
JAVA_BIN="${JAVA_HOME:-/usr/lib/jvm/java-8-openjdk-amd64}/bin/java"

log()  { echo -e "\n\033[1;36m[$(date +%H:%M:%S)] $*\033[0m"; }
warn() { echo -e "\033[1;33m[WARN] $*\033[0m"; }
die()  { echo -e "\033[1;31m[ERROR] $*\033[0m" >&2; exit 1; }

[ -x "$JAVA_BIN" ] || die "找不到 java：$JAVA_BIN（请设置 JAVA_HOME）"

# ---------------------------------------------------------------------------
# Streaming 作业启动器
#
# 必须绕开 `hadoop jar`：
#   当环境变量 HADOOP_CLASSPATH 含通配符（如 .../tools/lib/*）时，
#   hadoop 启动脚本会把它展开成一长串 jar 拼进 classpath，
#   导致 `hadoop jar streaming.jar -D ...` 解析主类错位，报
#   "ClassNotFoundException: -D"。
# 这里直接用 java + RunJar + 显式指定主类，行为完全确定。
# ---------------------------------------------------------------------------
run_streaming() {
  local jar=$1; shift
  # 用标准 `hadoop jar`：hadoop 脚本会自己剥离 -D 转成系统属性，
  # 再以 jar 的 Main-Class(HadoopStreaming) 启动。
  #
  # 前提：环境里不能有 HADOOP_CLASSPATH=.../* 这种通配符。
  # 否则 hadoop 会把通配符展开成上百个 jar 拼进 classpath，
  # 导致 -D 被当成主类，报 "ClassNotFoundException: -D"。
  # （/etc/profile.d/hadoop.sh 已移除该变量）
  hadoop jar "$jar" "$@"
}

find_streaming_jar() {
  local jar=""
  jar=$(find "${HADOOP_HOME:-/home/lab/hadoop-3.3.6}/share/hadoop/tools/lib" \
        -name 'hadoop-streaming-*.jar' \
        ! -name '*-sources.jar' ! -name '*-tests.jar' \
        2>/dev/null | head -1 || true)
  if [ -z "$jar" ]; then
    jar=$(hadoop classpath 2>/dev/null | tr ':' '\n' \
          | grep -i 'hadoop-streaming' | grep -v -- '-sources' \
          | grep '\.jar$' | head -1 || true)
  fi
  echo "$jar"
}

STREAM_JAR=""

# 构造 -files 参数值。
# 必须用绝对路径：hadoop jar 对逗号分隔的相对路径解析基准不稳定
#（实测会报 FileNotFoundException，即使 cwd 正确）。
# 传绝对路径后 Hadoop 仍按 basename 建符号链接，mapper 里写
# "python3 mapper.py" 依然可用。
files_arg() {
  local out="" f
  for f in "$@"; do
    # 支持 "streaming/xxx.py" 这种相对 $HERE 的写法
    case "$f" in
      /*) out="$out${out:+,}$f" ;;
      *)  out="$out${out:+,}$HERE/$f" ;;
    esac
  done
  echo "$out"
}

check_env() {
  command -v hadoop >/dev/null || die "hadoop 未安装或不在 PATH"
  command -v python3 >/dev/null || die "python3 未安装"
  STREAM_JAR=$(find_streaming_jar)
  [ -n "$STREAM_JAR" ] || die "未找到 hadoop-streaming 二进制 jar"
  echo "[env] hadoop      : $(hadoop version 2>/dev/null | head -1)"
  echo "[env] java        : $("$JAVA_BIN" -version 2>&1 | head -1)"
  echo "[env] python3     : $(python3 --version 2>&1)"
  echo "[env] streaming   : $STREAM_JAR"
  echo "[env] HDFS_BASE   : $HDFS_BASE"
  echo "[env] reducers    : $NUM_REDUCERS"
  hadoop fs -ls / >/dev/null 2>&1 || die "HDFS 不可用，先 start-dfs.sh"
  echo "[env] HDFS        : OK"
  # 必须加 timeout：RM 不可达时 yarn 客户端会重试 10 次+failover，
  # 单次能卡 60s 以上，脚本看起来像"卡死"
  if timeout 20 yarn node -list 2>/dev/null | grep -q RUNNING; then
    echo "[env] YARN        : OK"
  else
    die "YARN 未就绪：ResourceManager 不可达。执行 ./run_cluster.sh fix-yarn 或手动 start-yarn.sh"
  fi
}

count_of() {
  local d=$1
  if hadoop fs -test -d "$HDFS_BASE/$d" 2>/dev/null; then
    local n
    n=$(hadoop fs -cat "$HDFS_BASE/$d/part-*" 2>/dev/null | wc -l)
    printf "  [%-12s] %10s 行\n" "$d" "$n"
  fi
}

upload() {
  [ -f "$LOCAL_DATA" ] || die "找不到 $LOCAL_DATA"
  log "上传 $LOCAL_DATA -> $HDFS_BASE/raw/"
  hadoop fs -mkdir -p $HDFS_BASE/raw
  hadoop fs -put -f "$LOCAL_DATA" $HDFS_BASE/raw/
  local n
  n=$(hadoop fs -cat $HDFS_BASE/raw/kg_games.jsonl | wc -l)
  echo "[upload] HDFS 行数 = $n"
  [ "$n" -gt 0 ] || die "上传后行数为 0"
}

mr1() {
  log "MR1 清洗去重 -> $HDFS_BASE/clean"
  hadoop fs -rm -r -f $HDFS_BASE/clean >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR1-Clean \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr1_clean/mapper.py streaming/mr1_clean/reducer.py)" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input $HDFS_BASE/raw/kg_games.jsonl \
    -output $HDFS_BASE/clean || return 1
  count_of clean
}

mr2() {
  log "MR2 标签共现 -> $HDFS_BASE/cooc"
  hadoop fs -rm -r -f $HDFS_BASE/cooc >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR2-TagCooccur \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr2_tag_cooccur/mapper.py streaming/mr2_tag_cooccur/reducer.py)" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input $HDFS_BASE/clean \
    -output $HDFS_BASE/cooc || return 1
  count_of cooc
}

mr3a() {
  log "MR3a 标签 df -> $HDFS_BASE/tag_df"
  hadoop fs -rm -r -f $HDFS_BASE/tag_df >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR3a-TagDF \
    -D mapreduce.job.reduces=1 \
    -files "$(files_arg streaming/mr3_assoc/mapper_tagcount.py streaming/mr3_assoc/reducer_tagcount.py)" \
    -mapper "python3 mapper_tagcount.py" \
    -reducer "python3 reducer_tagcount.py" \
    -input $HDFS_BASE/clean \
    -output $HDFS_BASE/tag_df || return 1
  count_of tag_df
  hadoop fs -cat "$HDFS_BASE/tag_df/part-*" > tag_counts.tsv
  echo "[mr3a] 本地 tag_counts.tsv（$(wc -l < tag_counts.tsv) 行）"
}

mr3b() {
  [ -f tag_counts.tsv ] || die "缺少 tag_counts.tsv，先跑 mr3a"
  log "MR3b 关联规则 -> $HDFS_BASE/rules"
  hadoop fs -rm -r -f $HDFS_BASE/rules >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR3b-AssocRules \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr3_assoc/mapper_rules.py streaming/identity.py tag_counts.tsv)" \
    -mapper "python3 mapper_rules.py" \
    -reducer "python3 identity.py" \
    -input $HDFS_BASE/cooc \
    -output $HDFS_BASE/rules \
    -cmdenv TOTAL_GAMES="$TOTAL_GAMES" || return 1
  count_of rules
}

mr4a() {
  [ -f tag_counts.tsv ] || die "缺少 tag_counts.tsv，先跑 mr3a"
  log "MR4a 倒排索引 -> $HDFS_BASE/postings"
  hadoop fs -rm -r -f $HDFS_BASE/postings >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR4a-InvertedIndex \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr4a_inverted/mapper.py streaming/mr4a_inverted/reducer.py tag_counts.tsv)" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input $HDFS_BASE/clean \
    -output $HDFS_BASE/postings \
    -cmdenv MAX_DF="${MAX_DF:-800}" || return 1
  count_of postings

  log "MR4a2 标签规模 -> $HDFS_BASE/tagsize"
  hadoop fs -rm -r -f $HDFS_BASE/tagsize >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR4a2-TagSize \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr4a_inverted/tagsize_mapper.py streaming/mr3_assoc/reducer_tagcount.py)" \
    -mapper "python3 tagsize_mapper.py" \
    -reducer "python3 reducer_tagcount.py" \
    -input $HDFS_BASE/postings \
    -output $HDFS_BASE/tagsize || return 1
  count_of tagsize
  # reducer 里查找的文件名就是 game_tagsize.tsv，必须同名分发
  hadoop fs -cat "$HDFS_BASE/tagsize/part-*" > game_tagsize.tsv
  echo "[mr4a] 本地 game_tagsize.tsv（$(wc -l < game_tagsize.tsv) 行）"
}

mr4b() {
  [ -f game_tagsize.tsv ] || die "缺少 game_tagsize.tsv，先跑 mr4a"
  log "MR4b 相似度 -> $HDFS_BASE/sim"
  hadoop fs -rm -r -f $HDFS_BASE/sim >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR4b-Similarity \
    -D mapreduce.job.reduces=$((NUM_REDUCERS * 2)) \
    -files "$(files_arg streaming/mr4b_similarity/mapper.py streaming/mr4b_similarity/reducer.py game_tagsize.tsv)" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input $HDFS_BASE/postings \
    -output $HDFS_BASE/sim || return 1
  count_of sim
}

mr4c() {
  log "MR4c Top-K -> $HDFS_BASE/topk"
  hadoop fs -rm -r -f $HDFS_BASE/topk >/dev/null 2>&1 || true
  run_streaming "$STREAM_JAR" \
    -D mapreduce.job.name=MR4c-TopK \
    -D mapreduce.job.reduces=$NUM_REDUCERS \
    -files "$(files_arg streaming/mr4c_topk/mapper.py streaming/mr4c_topk/reducer.py)" \
    -mapper "python3 mapper.py" \
    -reducer "python3 reducer.py" \
    -input $HDFS_BASE/sim \
    -output $HDFS_BASE/topk \
    -cmdenv TOPK="$TOPK" || return 1
  count_of topk
}

export_all() {
  local DEST="$PROJ_ROOT/data/out"
  log "导出 HDFS 产出 -> $DEST"
  mkdir -p "$DEST"
  local d n
  for d in clean cooc tag_df rules postings tagsize sim topk; do
    if hadoop fs -test -d "$HDFS_BASE/$d" 2>/dev/null; then
      hadoop fs -cat "$HDFS_BASE/$d/part-*" > "$DEST/$d.tsv"
      n=$(wc -l < "$DEST/$d.tsv")
      printf "  %-12s %10s 行  -> data/out/%s.tsv\n" "$d" "$n" "$d"
    fi
  done
  local pair src dst
  for pair in "clean:mr1_clean" "cooc:mr2_tag_cooccur" "tag_df:tag_counts" \
              "rules:mr3_rules" "postings:mr4a_postings" \
              "sim:mr4b_similarity" "tagsize:game_tagsize" "topk:mr4c_topk"; do
    src=${pair%%:*}; dst=${pair##*:}
    [ -f "$DEST/$src.tsv" ] && cp "$DEST/$src.tsv" "$DEST/$dst.tsv"
  done
  echo "[export] 完成，后端可直接 DATA_MODE=local 启动"
}

smoke() {
  log "行数校验（对照本地基线）"
  local fail=0
  check() {
    local dir=$1 expect=$2 name=$3 n
    n=$(hadoop fs -cat "$HDFS_BASE/$dir/part-*" 2>/dev/null | wc -l)
    if [ "$n" -eq "$expect" ]; then
      printf "  \033[1;32m✓\033[0m %-16s %8s\n" "$name" "$n"
    else
      printf "  \033[1;31m✗\033[0m %-16s %8s (期望 %s)\n" "$name" "$n" "$expect"
      fail=$((fail+1))
    fi
  }
  check clean    3758  "MR1 清洗"
  check cooc     25455 "MR2 共现"
  check tag_df   426   "MR3a 标签df"
  check rules    11883 "MR3b 规则"
  check postings 409   "MR4a 倒排"
  check tagsize  3722  "MR4a2 规模"
  check sim      16050 "MR4b 相似对"
  check topk     20815 "MR4c TopK边"
  if [ $fail -eq 0 ]; then
    echo -e "\n\033[1;32m全部一致 —— 集群结果与本地基线完全相同\033[0m"
  else
    echo -e "\n\033[1;33m有 $fail 项不一致\033[0m"
  fi
  return $fail
}

summary() {
  log "HDFS 产出汇总"
  local d
  for d in clean cooc tag_df rules postings tagsize sim topk; do count_of "$d"; done
}

# =============================================================================
#  Java 原生 MapReduce（课程硬性要求）
#  与 Streaming 版共用同一份 HDFS 输入，产出各自独立的输出目录，
#  便于逐阶段比对行数，证明"算法实现与框架无关"。
# =============================================================================
JAVA_JAR() { echo "$HERE/java/target/playmate-mr.jar"; }

java_run_job() {
  local cls=$1; shift
  local jar; jar=$(JAVA_JAR)
  [ -f "$jar" ] || die "缺少 $jar，先执行: cd java && bash build.sh --no-maven"
  hadoop jar "$jar" "$cls" "$@"
}

java_mr() {
  local jar; jar=$(JAVA_JAR)
  [ -f "$jar" ] || die "缺少 $jar。执行: cd $HERE/java && bash build.sh --no-maven"
  echo "[java] jar = $jar ($(du -h "$jar" | cut -f1))"

  # ---------- J1 清洗 ----------
  log "J1 清洗去重 -> $HDFS_BASE/j_clean"
  hadoop fs -rm -r -f $HDFS_BASE/j_clean >/dev/null 2>&1 || true
  java_run_job playmate.Job1Clean \
    $HDFS_BASE/raw/kg_games.jsonl $HDFS_BASE/j_clean || return 1
  count_of j_clean

  # ---------- J2 共现 + 规则 ----------
  hadoop fs -put -f "$HERE/tag_counts.tsv" $HDFS_BASE/tag_df.tsv
  log "J2 标签共现 -> $HDFS_BASE/j_cooc"
  hadoop fs -rm -r -f $HDFS_BASE/j_cooc >/dev/null 2>&1 || true
  java_run_job playmate.Job2TagCooccur \
    $HDFS_BASE/j_clean $HDFS_BASE/j_cooc $HDFS_BASE/tag_df.tsv || return 1
  count_of j_cooc

  # ---------- J3 倒排索引（IDF 过滤）----------
  log "J3 倒排索引 MAX_DF=${MAX_DF:-800} -> $HDFS_BASE/j_postings"
  hadoop fs -rm -r -f $HDFS_BASE/j_postings >/dev/null 2>&1 || true
  java_run_job playmate.Job3InvertedIndex \
    $HDFS_BASE/j_clean $HDFS_BASE/j_postings $HDFS_BASE/tag_df.tsv ${MAX_DF:-800} || return 1
  count_of j_postings

  # ---------- J4 相似度 + TopK ----------
  log "J4 相似度+TopK K=${TOPK:-15} -> $HDFS_BASE/j_sim / j_topk"
  hadoop fs -put -f "$HERE/game_tagsize.tsv" $HDFS_BASE/game_tagsize.tsv
  hadoop fs -rm -r -f $HDFS_BASE/j_sim $HDFS_BASE/j_topk >/dev/null 2>&1 || true
  java_run_job playmate.Job4Similarity \
    $HDFS_BASE/j_postings $HDFS_BASE/j_sim $HDFS_BASE/j_topk \
    $HDFS_BASE/game_tagsize.tsv ${TOPK:-15} || return 1
  count_of j_sim
  count_of j_topk
}

fix_yarn() {
  log "修复 YARN（清理僵死进程后重启 RM/NM）"
  local pat
  # stop-yarn.sh 在某些状态下会永久等待 NM 退出，成为僵尸进程并连带杀掉 RM
  for pat in 'stop-yarn.sh' 'stop-dfs.sh' 'NodeCLI' 'ApplicationCLI'; do
    if pgrep -f "$pat" >/dev/null 2>&1; then
      pkill -9 -f "$pat" 2>/dev/null && echo "  killed: $pat"
    fi
  done
  sleep 1

  local SB="${HADOOP_HOME:-/home/lab/hadoop-3.3.6}/sbin"
  ( cd "$SB" && ./yarn-daemon.sh start resourcemanager >/dev/null 2>&1 ) || true
  sleep 6
  ( cd "$SB" && ./yarn-daemon.sh start nodemanager >/dev/null 2>&1 ) || true
  sleep 8

  local i out
  for i in $(seq 1 15); do
    out=$(timeout 8 yarn node -list 2>/dev/null || true)
    if echo "$out" | grep -q RUNNING; then
      echo "$out" | tail -2
      echo "  YARN OK"
      return 0
    fi
    sleep 3
  done
  echo "  YARN 仍未就绪，查看 ${HADOOP_HOME:-/home/lab/hadoop-3.3.6}/logs/hadoop-lab-resourcemanager-*.log"
  return 1
}

main() {
  case "${1:-all}" in
    env)     check_env ;;
    fix-yarn) fix_yarn ;;
    upload)  check_env; upload ;;
    mr1)     check_env; mr1 ;;
    mr2)     check_env; mr2 ;;
    mr3)     check_env; mr3a; mr3b ;;
    mr3a)    check_env; mr3a ;;
    mr3b)    check_env; mr3b ;;
    mr4a)    check_env; mr4a ;;
    mr4b)    check_env; mr4b ;;
    mr4c)    check_env; mr4c ;;
    export)  export_all ;;
    smoke)   smoke ;;
    java)    check_env; java_mr ;;
    summary) summary ;;
    all)
      check_env
      upload
      mr1 && mr2 && mr3a && mr3b && mr4a && mr4b && mr4c
      summary
      smoke
      ;;
    *)
      echo "用法: $0 {env|upload|mr1|mr2|mr3|mr4a|mr4b|mr4c|java|export|smoke|summary|all}"
      exit 1
      ;;
  esac
}

main "$@"

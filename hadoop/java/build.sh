#!/usr/bin/env bash
# =============================================================================
#  build.sh —— 编译并打包 Java 原生 MapReduce 作业
#
#  课程硬性要求"必须写真正的 Java MapReduce"，所以这个 jar 是必交产物。
#  本机 Windows 没有 Maven，所以打包在 Ubuntu 虚拟机上完成。
#
#  用法：
#    bash build.sh              # 用系统 mvn（推荐）
#    bash build.sh --offline    # 离线模式（依赖已在本地仓库）
#    bash build.sh --no-maven   # 没有 Maven 时用 javac + jar 手工打包
#
#  产物：target/playmate-mr.jar
# =============================================================================
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$HERE"

MODE=${1:-}

log()  { echo -e "\n\033[1;36m$*\033[0m"; }
die()  { echo -e "\033[1;31m[ERROR] $*\033[0m" >&2; exit 1; }

log "[1/3] 环境检查"
JAVA_OK=$(command -v java >/dev/null && echo yes || echo no)
[ "$JAVA_OK" = yes ] || die "未找到 java，请先安装 JDK（sudo apt install openjdk-8-jdk）"
echo "  java : $(java -version 2>&1 | head -1)"
command -v javac >/dev/null || die "未找到 javac，需要 JDK 而非 JRE"

if [ "$MODE" = "--no-maven" ]; then
  # ---------------------------------------------------------------------
  # 无 Maven 路线：直接用 hadoop classpath + gson jar 手工编译
  # ---------------------------------------------------------------------
  log "[2/3] 手工打包（javac + jar）"
  command -v hadoop >/dev/null || die "需要 hadoop 命令来定位 classpath"

  HADOOP_CP=$(hadoop classpath)
  [ -n "$HADOOP_CP" ] || die "hadoop classpath 为空"

  # 找 gson（Hadoop 自带的通常够用；找不到就要求手动提供）
  GSON_JAR=$(find "${HADOOP_HOME:-/usr/local/hadoop}" -name 'gson-*.jar' 2>/dev/null | head -1 || true)
  if [ -z "$GSON_JAR" ]; then
    echo "  [warn] 未在 HADOOP_HOME 找到 gson，尝试 $HERE/lib/gson.jar"
    GSON_JAR="$HERE/lib/gson.jar"
    [ -f "$GSON_JAR" ] || die "缺少 gson。下载：wget -O lib/gson.jar https://repo1.maven.org/maven2/com/google/code/gson/gson/2.10.1/gson-2.10.1.jar"
  fi
  echo "  gson : $GSON_JAR"

  rm -rf build/classes
  mkdir -p build/classes
  find src/main/java -name '*.java' > build/sources.txt
  echo "  编译 $(wc -l < build/sources.txt) 个源文件"
  javac -encoding UTF-8 -source 8 -target 8 \
    -cp "$HADOOP_CP:$GSON_JAR" -d build/classes @build/sources.txt 2>&1 | grep -v 'bootstrap class path' || true
  [ -d build/classes/playmate ] || die "编译失败：build/classes/playmate 不存在"

  # 把 gson 解包进 jar，得到自包含 fat jar
  rm -rf build/fatjar && mkdir -p build/fatjar
  cp -r build/classes/* build/fatjar/
  ( cd build/fatjar && jar xf "$GSON_JAR" && rm -rf META-INF/*.SF META-INF/*.DSA META-INF/*.RSA 2>/dev/null || true )

  mkdir -p target
  ( cd build/fatjar && jar cf "$HERE/target/playmate-mr.jar" . )
  echo "  [ok] 手工打包完成"

else
  # ---------------------------------------------------------------------
  # Maven 路线（推荐）
  # ---------------------------------------------------------------------
  log "[2/3] Maven 打包"
  if ! command -v mvn >/dev/null; then
    cat <<'TIP'
  未找到 mvn。三选一：
    A) sudo apt install maven
    B) bash build.sh --no-maven     （无 Maven 手工打包）
    C) 用 Hadoop 自带示例 jar 跳过 Java 作业（不推荐，课程要求原生 MR）
TIP
    exit 1
  fi
  echo "  mvn : $(mvn -v 2>/dev/null | head -1)"

  MVN_ARGS="clean package -DskipTests"
  [ "$MODE" = "--offline" ] && MVN_ARGS="$MVN_ARGS -o"

  # 国内网络建议配镜像；首次构建要下依赖
  mvn $MVN_ARGS || {
    echo
    echo "  构建失败。常见原因："
    echo "   1) 首次下载依赖慢/超时 -> 配阿里云镜像（见下方）"
    echo "   2) 离线且仓库无缓存 -> 去掉 --offline 联网构建"
    cat <<'TIP'
  阿里云镜像（写到 ~/.m2/settings.xml 的 <mirrors> 内）：
    <mirror>
      <id>aliyun</id>
      <mirrorOf>central</mirrorOf>
      <url>https://maven.aliyun.com/repository/public</url>
    </mirror>
TIP
    exit 1
  }
fi

log "[3/3] 校验产物"
JAR="$HERE/target/playmate-mr.jar"
[ -f "$JAR" ] || die "未生成 $JAR"
echo "  大小 : $(du -h "$JAR" | cut -f1)"
echo "  路径 : $JAR"
echo
echo "  包含的作业类："
unzip -l "$JAR" 2>/dev/null | grep -E 'playmate/Job.*\.class' | awk '{print "    " $4}'
echo
echo "  下一步："
echo "    cd .. && ./run_cluster.sh java"

package playmate;

import org.apache.hadoop.conf.Configuration;
import org.apache.hadoop.fs.Path;
import org.apache.hadoop.io.LongWritable;
import org.apache.hadoop.io.Text;
import org.apache.hadoop.mapreduce.Job;
import org.apache.hadoop.mapreduce.Mapper;
import org.apache.hadoop.mapreduce.Reducer;
import org.apache.hadoop.mapreduce.lib.input.FileInputFormat;
import org.apache.hadoop.mapreduce.lib.output.FileOutputFormat;

import java.io.BufferedReader;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.PriorityQueue;

/**
 * Job4Similarity —— 游戏相似度（Jaccard）+ 每游戏 Top-K 邻居（Java 原生 MapReduce）
 *
 * 这是整个图谱构建里计算量最大的一步，也是最能体现"为什么必须分布式"的一步。
 *
 * 三个阶段的职责：
 *   Stage 1 (PairMapper)：读倒排列表，同标签内两两配对并投票
 *   Stage 2 (SimReducer)：累加共同标签数，算 Jaccard = common / (na + nb - common)
 *   Stage 3 (TopK)：把无向边拆双向，按游戏分组用最小堆取 Top-K
 *
 * 本类把 Stage 1+2 放在一个 job，Stage 3 单独一个 job。
 * Top-K 之所以必须单独一个 job：
 *   reducer 只能看到"一个 key 的 value"，看不到"一款游戏的全部邻居"。
 *   拆双向后以游戏为 key 再 shuffle 一次，才能做 per-game Top-K。
 *
 * 内存安全：
 *   Top-K 用大小为 K 的小顶堆，内存 O(K) 而不是 O(degree)。
 *   共享热门标签的巨型节点（上千邻居）也不会把 reducer 撑爆。
 *
 * 运行：
 *   hadoop jar playmate-mr.jar playmate.Job4Similarity \
 *       /playmate/postings /playmate/sim /playmate/topk /playmate/tagsize.tsv 15
 */
public class Job4Similarity {

    private static final String SEP = "\u0001";
    private static final int MIN_COMMON = 8;
    private static final int MAX_POSTING = 900;

    // ==================== Stage 1 + 2：候选对 -> Jaccard ====================

    /** 读倒排列表，同标签内两两配对，输出 (a,b) -> 1 */
    public static class PairMapper extends Mapper<LongWritable, Text, Text, LongWritable> {

        private final Text outKey = new Text();
        private static final LongWritable ONE = new LongWritable(1);

        @Override
        protected void map(LongWritable key, Text value, Context ctx)
                throws IOException, InterruptedException {

            String line = value.toString();
            int tab = line.indexOf('\t');
            if (tab < 0) return;

            String[] items = line.substring(tab + 1).split(",");
            int n = Math.min(items.length, MAX_POSTING);
            if (n < 2) return;

            String[] ids = new String[n];
            for (int i = 0; i < n; i++) {
                int c = items[i].indexOf(':');
                ids[i] = c > 0 ? items[i].substring(0, c) : items[i];
            }

            for (int i = 0; i < n; i++) {
                for (int j = i + 1; j < n; j++) {
                    // 保证 (A,B) 与 (B,A) 同 key
                    String a = ids[i], b = ids[j];
                    outKey.set(a.compareTo(b) <= 0 ? a + SEP + b : b + SEP + a);
                    ctx.write(outKey, ONE);
                }
            }
        }
    }

    /** 累加共同标签数，算 Jaccard */
    public static class SimReducer extends Reducer<Text, LongWritable, Text, Text> {

        private final Text outVal = new Text();
        private final Map<String, Integer> sizes = new HashMap<>();

        @Override
        protected void setup(Context ctx) throws IOException {
            // 坑：getCacheFiles() 返回 HDFS URI，不能当本地路径打开。
            // 必须用 getLocalCacheFiles() 拿已落地的本地文件。
            org.apache.hadoop.fs.Path[] cacheFiles = ctx.getLocalCacheFiles();
            if (cacheFiles != null) {
              for (org.apache.hadoop.fs.Path cacheFile : cacheFiles) {
                BufferedReader br = new BufferedReader(
                        new InputStreamReader(
                                new FileInputStream(cacheFile.toUri().getPath()), "UTF-8"));
                String line;
                while ((line = br.readLine()) != null) {
                    String[] p = line.split("\t");
                    if (p.length == 2) {
                        try {
                            sizes.put(p[0], Integer.parseInt(p[1]));
                        } catch (NumberFormatException ignored) {
                        }
                    }
                }
                br.close();
              }
            }
        }

        @Override
        protected void reduce(Text key, Iterable<LongWritable> vals, Context ctx)
                throws IOException, InterruptedException {

            long common = 0;
            for (LongWritable v : vals) common += v.get();
            if (common < MIN_COMMON) return;

            String[] pair = key.toString().split(SEP, 2);
            if (pair.length != 2) return;

            Integer na = sizes.get(pair[0]);
            Integer nb = sizes.get(pair[1]);
            if (na == null || nb == null) return;

            int union = na + nb - (int) common;
            if (union <= 0) return;

            outVal.set(common + "\t" + String.format("%.4f", (double) common / union));
            ctx.write(key, outVal);
        }
    }

    // ==================== Stage 3：Top-K 邻居 ====================

    /** 拆双向：无向边 -> 两个有向记录，以游戏为 key */
    public static class TopKMapper extends Mapper<LongWritable, Text, Text, Text> {

        private final Text outKey = new Text();
        private final Text outVal = new Text();

        @Override
        protected void map(LongWritable key, Text value, Context ctx)
                throws IOException, InterruptedException {

            String[] p = value.toString().split("\t");
            // SimReducer 的输出是 3 列：key 是 "a\x01b"（复合 key，\x01 分隔），
            // 后接共同的标签数和 Jaccard 分。不能按 4 列解析。
            if (p.length != 3) return;
            String[] ab = p[0].split(SEP);
            if (ab.length != 2) return;
            String a = ab[0], b = ab[1], common = p[1], sim = p[2];

            outKey.set(a);
            outVal.set(b + ":" + common + ":" + sim);
            ctx.write(outKey, outVal);

            outKey.set(b);
            outVal.set(a + ":" + common + ":" + sim);
            ctx.write(outKey, outVal);
        }
    }

    /**
     * 每款游戏取 Top-K 邻居。
     * 用 PriorityQueue 维护大小为 K 的小顶堆：内存 O(K)，与节点度数无关。
     */
    public static class TopKReducer extends Reducer<Text, Text, Text, Text> {

        /** 邻居候选。用对象而不是并行数组，堆里只保留 K 个，内存严格 O(K) */
        private static final class Entry {
            final String id;
            final int common;
            final double sim;

            Entry(String id, int common, double sim) {
                this.id = id;
                this.common = common;
                this.sim = sim;
            }
        }

        private final Text outVal = new Text();
        private int topK = 15;

        @Override
        protected void setup(Context ctx) {
            topK = ctx.getConfiguration().getInt("playmate.topk", 15);
        }

        @Override
        protected void reduce(Text key, Iterable<Text> vals, Context ctx)
                throws IOException, InterruptedException {

            // 小顶堆：堆顶是当前 Top-K 里最差的
            PriorityQueue<Entry> heap = new PriorityQueue<>(
                    (x, y) -> Double.compare(x.sim, y.sim));

            for (Text v : vals) {
                String[] p = v.toString().split(":");
                if (p.length != 3) continue;
                double sim;
                int common;
                try {
                    sim = Double.parseDouble(p[2]);
                    common = Integer.parseInt(p[1]);
                } catch (NumberFormatException e) {
                    continue;
                }

                heap.offer(new Entry(p[0], common, sim));
                if (heap.size() > topK) {
                    heap.poll();          // 弹出最差的，保持 O(K)
                }
            }

            // 从好到差输出
            List<Entry> sorted = new ArrayList<>(heap);
            sorted.sort((x, y) -> Double.compare(y.sim, x.sim));

            for (Entry e : sorted) {
                outVal.set(e.id + "\t" + e.common + "\t"
                        + String.format("%.4f", e.sim));
                ctx.write(key, outVal);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            System.err.println("用法: Job4Similarity <postings> <simOut> <topkOut> [tagsize.tsv] [K]");
            System.exit(2);
        }

        Configuration conf = new Configuration();
        int topK = args.length >= 5 ? Integer.parseInt(args[4]) : 15;
        conf.setInt("playmate.topk", topK);

        // ---------- Job A：候选对 -> Jaccard ----------
        Job jobA = Job.getInstance(conf, "MR4A-JaccardSimilarity");
        jobA.setJarByClass(Job4Similarity.class);
        jobA.setMapperClass(PairMapper.class);
        jobA.setReducerClass(SimReducer.class);
        jobA.setOutputKeyClass(Text.class);
        jobA.setOutputValueClass(LongWritable.class);
        jobA.setNumReduceTasks(8);

        if (args.length >= 4) {
            jobA.addCacheFile(new Path(args[3]).toUri());
        }

        FileInputFormat.addInputPath(jobA, new Path(args[0]));
        FileOutputFormat.setOutputPath(jobA, new Path(args[1]));
        if (!jobA.waitForCompletion(true)) {
            System.exit(1);
        }

        // ---------- Job B：每游戏 Top-K ----------
        Job jobB = Job.getInstance(conf, "MR4B-PerGameTopK");
        jobB.setJarByClass(Job4Similarity.class);
        jobB.setMapperClass(TopKMapper.class);
        jobB.setReducerClass(TopKReducer.class);
        jobB.setOutputKeyClass(Text.class);
        jobB.setOutputValueClass(Text.class);
        jobB.setNumReduceTasks(4);

        FileInputFormat.addInputPath(jobB, new Path(args[1]));
        FileOutputFormat.setOutputPath(jobB, new Path(args[2]));
        System.exit(jobB.waitForCompletion(true) ? 0 : 1);
    }
}

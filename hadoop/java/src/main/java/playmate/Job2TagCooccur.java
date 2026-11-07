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

import java.io.IOException;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * Job2TagCooccur —— 标签共现统计 / 关联规则（Java 原生 MapReduce）
 *
 * 输入：Job1Clean 输出（TSV，第 7 列 = | 分隔标签）
 * 输出：tagA \t tagB \t cooc \t support \t conf_A2B \t conf_B2A \t lift
 *
 * 设计要点：
 *   1. Combiner：map 端本地预聚合，把同一标签对的多个 1 合并成计数，
 *      大幅减少 shuffle 数据量 —— 这是 Combiner 最典型的正确用法
 *      （求和满足结合律与交换律，所以安全）。
 *   2. 置信度需要每个标签的单独频次 df，通过 DistributedCache 分发
 *      tag_counts.tsv 到每个 reduce 容器。
 *   3. 输出用 3 个指标（支持度/置信度/提升度），而不是只数次数 ——
 *      这是"关联规则挖掘"与"WordCount"的分界线。
 *
 * 运行：
 *   hadoop jar playmate-mr.jar playmate.Job2TagCooccur \
 *       /playmate/clean /playmate/rules /playmate/tag_df.tsv
 */
public class Job2TagCooccur {

    private static final String SEP = "\u0001";     // Hadoop 惯用二级分隔符
    private static final int MAX_TAGS = 20;
    private static final int MIN_COOC = 3;

    /** Mapper：每款游戏发射所有标签对，key = tagA + \u0001 + tagB */
    public static class CooccurMapper extends Mapper<LongWritable, Text, Text, LongWritable> {

        private final Text outKey = new Text();
        private static final LongWritable ONE = new LongWritable(1);

        @Override
        protected void map(LongWritable key, Text value, Context ctx)
                throws IOException, InterruptedException {

            String line = value.toString();
            if (line.isEmpty()) return;

            String[] f = line.split("\t", -1);
            if (f.length < 7) return;

            String[] raw = f[6].split("\\|");
            Set<String> uniq = new HashSet<>(Arrays.asList(raw));
            uniq.remove("");
            String[] tags = uniq.toArray(new String[0]);
            Arrays.sort(tags);

            int n = Math.min(tags.length, MAX_TAGS);
            for (int i = 0; i < n; i++) {
                for (int j = i + 1; j < n; j++) {
                    outKey.set(tags[i] + SEP + tags[j]);
                    ctx.write(outKey, ONE);
                }
            }
        }
    }

    /** Combiner：本地先把相同标签对加起来，减少网络传输 */
    public static class CooccurCombiner
            extends Reducer<Text, LongWritable, Text, LongWritable> {

        private final LongWritable out = new LongWritable();

        @Override
        protected void reduce(Text key, Iterable<LongWritable> vals, Context ctx)
                throws IOException, InterruptedException {
            long sum = 0;
            for (LongWritable v : vals) sum += v.get();
            out.set(sum);
            ctx.write(key, out);
        }
    }

    /** Reducer：汇总共现次数，结合 df 算支持度/置信度/提升度 */
    public static class CooccurReducer extends Reducer<Text, LongWritable, Text, Text> {

        private final Text outVal = new Text();
        private java.util.Map<String, Long> df = new java.util.HashMap<>();
        private long totalGames = 3758L;

        @Override
        protected void setup(Context ctx) throws IOException {
            totalGames = ctx.getConfiguration().getLong("playmate.total.games", 3758L);

            // 从分布式缓存读标签频次。
            //
            // 坑：ctx.getCacheFiles() 返回的是 HDFS URI（如 hdfs://localhost:9000/...），
            // 直接用 new File(uri.getPath()) 会当成本地路径打开 → FileNotFoundException。
            // 正确做法是遍历本地缓存目录，Hadoop 已把文件落地并建好符号链接。
            org.apache.hadoop.fs.Path[] local = ctx.getLocalCacheFiles();
            if (local == null || local.length == 0) {
                java.io.File dir = new java.io.File("./");
                java.io.File[] fallback = dir.listFiles(new java.io.FilenameFilter() {
                    @Override
                    public boolean accept(java.io.File d, String name) {
                        return name.endsWith(".tsv");
                    }
                });
                if (fallback != null) {
                    local = new org.apache.hadoop.fs.Path[fallback.length];
                    for (int i = 0; i < fallback.length; i++) {
                        local[i] = new org.apache.hadoop.fs.Path(fallback[i].getAbsolutePath());
                    }
                }
            }
            if (local != null) {
              for (org.apache.hadoop.fs.Path f : local) {
                java.io.BufferedReader br = new java.io.BufferedReader(
                        new java.io.InputStreamReader(
                                new java.io.FileInputStream(f.toUri().getPath()),
                                "UTF-8"));
                String line;
                while ((line = br.readLine()) != null) {
                    String[] p = line.split("\t");
                    if (p.length == 2) {
                        try {
                            df.put(p[0], Long.parseLong(p[1]));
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

            long cooc = 0;
            for (LongWritable v : vals) cooc += v.get();
            if (cooc < MIN_COOC) return;

            String[] pair = key.toString().split(SEP, 2);
            if (pair.length != 2) return;
            String a = pair[0], b = pair[1];

            long da = df.getOrDefault(a, 0L);
            long db = df.getOrDefault(b, 0L);
            if (da == 0 || db == 0) return;

            double sa = (double) da / totalGames;
            double sb = (double) db / totalGames;
            double support = (double) cooc / totalGames;
            double confAB = (double) cooc / da;
            double confBA = (double) cooc / db;
            double lift = support / (sa * sb);

            outVal.set(String.format("%d\t%.4f\t%.4f\t%.4f\t%.3f",
                    cooc, support, confAB, confBA, lift));
            ctx.write(key, outVal);
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("用法: Job2TagCooccur <input> <output> [tag_df.tsv]");
            System.exit(2);
        }
        Configuration conf = new Configuration();
        if (args.length >= 3) {
            Job job0 = Job.getInstance(conf);
            job0.addCacheFile(new Path(args[2]).toUri());
            conf = job0.getConfiguration();
        }

        Job job = Job.getInstance(conf, "MR2-TagCooccurrence-AssocRules");
        job.setJarByClass(Job2TagCooccur.class);
        job.setMapperClass(CooccurMapper.class);
        job.setCombinerClass(CooccurCombiner.class);   // 关键：map 端预聚合
        job.setReducerClass(CooccurReducer.class);
        job.setOutputKeyClass(Text.class);
        job.setOutputValueClass(LongWritable.class);
        job.setNumReduceTasks(4);

        if (args.length >= 3) {
            job.addCacheFile(new Path(args[2]).toUri());
        }

        FileInputFormat.addInputPath(job, new Path(args[0]));
        FileOutputFormat.setOutputPath(job, new Path(args[1]));
        System.exit(job.waitForCompletion(true) ? 0 : 1);
    }
}

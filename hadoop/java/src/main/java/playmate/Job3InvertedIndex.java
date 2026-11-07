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
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Job3InvertedIndex —— 构建 "标签 -> 游戏" 倒排索引（Java 原生 MapReduce）
 *
 * 这是让相似度计算能从单机扩展到集群的关键一步。
 *
 *   朴素两两比较：N(N-1)/2 次集合交集
 *     N = 3,758  →        7,059,403 对（单机 Python 尚可）
 *     N = 50,000 →    1,249,975,000 对（单机必崩）
 *
 *   倒排索引剪枝：Σ C(|posting_t|, 2)
 *     只让"共享至少一个标签"的游戏对进入下一阶段，
 *     利用社交/兴趣图的稀疏性，把候选规模压到可接受范围。
 *
 * 同时做 IDF 过滤：
 *   Singleplayer / Action / Indie 这类标签几乎人人都有，
 *   参与 Jaccard 会让所有游戏都"看起来相似"，
 *   而且巨型标签的倒排列表必须截断，截断会导致投票丢失、共同标签数被少算。
 *   所以这里直接按 df 阈值过滤掉通用标签，
 *   在"过滤后的标签空间"里统一计算 |A|、|B|、|A∩B| —— 相似度才真实反映口味。
 *
 * 运行：
 *   hadoop jar playmate-mr.jar playmate.Job3InvertedIndex \
 *       /playmate/clean /playmate/postings /playmate/tag_df.tsv 800
 */
public class Job3InvertedIndex {

    private static final int MAX_DF_DEFAULT = 800;
    private static final int MIN_TAGS = 5;

    public static class IndexMapper extends Mapper<LongWritable, Text, Text, Text> {

        private final Text outKey = new Text();
        private final Text outVal = new Text();
        private final java.util.Map<String, Long> df = new java.util.HashMap<>();
        private int maxDf = MAX_DF_DEFAULT;

        @Override
        protected void setup(Context ctx) throws IOException {
            maxDf = ctx.getConfiguration().getInt("playmate.max.df", MAX_DF_DEFAULT);

            // 坑：getCacheFiles() 返回 HDFS URI，不能当本地路径打开。
            // 必须用 getLocalCacheFiles() 拿已落地的本地文件。
            org.apache.hadoop.fs.Path[] cacheFiles = ctx.getLocalCacheFiles();
            if (cacheFiles != null) {
              for (org.apache.hadoop.fs.Path cacheFile : cacheFiles) {
                java.io.BufferedReader br = new java.io.BufferedReader(
                        new java.io.InputStreamReader(
                                new java.io.FileInputStream(cacheFile.toUri().getPath()),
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
        protected void map(LongWritable key, Text value, Context ctx)
                throws IOException, InterruptedException {

            String line = value.toString();
            if (line.isEmpty()) return;
            String[] f = line.split("\t", -1);
            if (f.length < 7) return;

            String appid = f[0];
            Set<String> tags = new HashSet<>(Arrays.asList(f[6].split("\\|")));
            tags.remove("");

            List<String> kept = new ArrayList<>();
            for (String t : tags) {
                // IDF 过滤：丢掉过于通用的标签
                if (!df.isEmpty() && df.getOrDefault(t, 0L) > maxDf) continue;
                kept.add(t);
            }
            if (kept.size() < MIN_TAGS) {
                ctx.getCounter("MR3", "too_few_filtered_tags").increment(1);
                return;
            }

            outVal.set(appid + ":" + kept.size());
            for (String t : kept) {
                outKey.set(t);
                ctx.write(outKey, outVal);
            }
        }
    }

    /** Reducer：拼倒排列表。因已按 df 过滤，单标签长度天然有上界 */
    public static class IndexReducer extends Reducer<Text, Text, Text, Text> {

        private final Text outVal = new Text();
        private static final int MAX_POSTING = 900;

        @Override
        protected void reduce(Text key, Iterable<Text> vals, Context ctx)
                throws IOException, InterruptedException {

            StringBuilder sb = new StringBuilder();
            int n = 0;
            for (Text v : vals) {
                if (n >= MAX_POSTING) {
                    ctx.getCounter("MR3", "posting_truncated").increment(1);
                    break;
                }
                if (n > 0) sb.append(',');
                sb.append(v.toString());
                n++;
            }
            if (n == 0) return;
            outVal.set(sb.toString());
            ctx.write(key, outVal);
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("用法: Job3InvertedIndex <input> <output> [tag_df.tsv] [max_df]");
            System.exit(2);
        }
        Configuration conf = new Configuration();
        if (args.length >= 4) {
            conf.setInt("playmate.max.df", Integer.parseInt(args[3]));
        }

        Job job = Job.getInstance(conf, "MR3-InvertedIndex-IDF");
        job.setJarByClass(Job3InvertedIndex.class);
        job.setMapperClass(IndexMapper.class);
        job.setReducerClass(IndexReducer.class);
        job.setOutputKeyClass(Text.class);
        job.setOutputValueClass(Text.class);
        job.setNumReduceTasks(4);

        if (args.length >= 3) {
            job.addCacheFile(new Path(args[2]).toUri());
        }

        FileInputFormat.addInputPath(job, new Path(args[0]));
        FileOutputFormat.setOutputPath(job, new Path(args[1]));
        System.exit(job.waitForCompletion(true) ? 0 : 1);
    }
}

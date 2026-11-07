package playmate;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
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
import java.util.LinkedHashSet;
import java.util.List;

/**
 * Job1Clean —— 原始游戏 JSON 清洗与去重（Java 原生 MapReduce 版）
 *
 * 输入：HDFS 上的 kg_games.jsonl（一行一条原始 JSON）
 * 输出：<appid>\t<23 列 TSV>
 *
 * 与 Streaming 版 mapper.py / reducer.py 逻辑完全一致，
 * 用来满足课程"必须手写 Java MapReduce"的要求。
 *
 * 运行：
 *   hadoop jar playmate-mr.jar playmate.Job1Clean /playmate/raw /playmate/clean
 */
public class Job1Clean {

    public static final int EXPECTED_FIELDS = 23;

    /** Mapper：解析 JSON，规范化字段，过滤脏数据 */
    public static class CleanMapper extends Mapper<LongWritable, Text, Text, Text> {

        private final Text outKey = new Text();
        private final Text outVal = new Text();

        @Override
        protected void map(LongWritable key, Text value, Context ctx)
                throws IOException, InterruptedException {

            String line = value.toString().trim();
            if (line.isEmpty() || line.startsWith("#")) {
                return;
            }

            JsonObject o;
            try {
                JsonElement el = JsonParser.parseString(line);
                if (!el.isJsonObject()) {
                    ctx.getCounter("MR1", "bad_json").increment(1);
                    return;
                }
                o = el.getAsJsonObject();
            } catch (Exception e) {
                ctx.getCounter("MR1", "bad_json").increment(1);
                return;
            }

            String appid = str(o, "appid");
            if (appid.isEmpty() || !appid.chars().allMatch(Character::isDigit)) {
                ctx.getCounter("MR1", "bad_appid").increment(1);
                return;
            }

            String name = clean(str(o, "name"), 200);
            if (name.isEmpty()) {
                ctx.getCounter("MR1", "missing_name").increment(1);
                return;
            }

            String type = str(o, "type").toLowerCase();
            if (!type.isEmpty() && !"game".equals(type)) {
                ctx.getCounter("MR1", "non_game_type").increment(1);
                return;
            }

            List<String> tags = array(o, "tags", 60);
            tags = new ArrayList<>(new LinkedHashSet<>(tags));
            if (tags.size() > 20) {
                tags = tags.subList(0, 20);
            }
            if (tags.isEmpty()) {
                ctx.getCounter("MR1", "no_tags").increment(1);
                return;
            }

            List<String> devs = array(o, "developers", 80);
            List<String> pubs = array(o, "publishers", 80);
            List<String> genres = array(o, "genres", 40);
            List<String> cats = array(o, "categories", 60);

            boolean coop = false, mp = false;
            for (String c : cats) {
                String lc = c.toLowerCase();
                if (lc.contains("co-op") || lc.contains("coop")) coop = true;
                if (lc.contains("multi-player") || lc.contains("multiplayer")
                        || lc.contains("pvp")) mp = true;
            }

            long pos = lng(o, "positive");
            long neg = lng(o, "negative");
            long total = pos + neg;
            String rate = total > 0 ? String.format("%.4f", (double) pos / total) : "";

            long[] owners = parseOwners(str(o, "owners"));

            boolean isFree = bool(o, "is_free");
            String price = isFree ? "0.0" : parsePrice(str(o, "price"));

            JsonObject plats = o.has("platforms") && o.get("platforms").isJsonObject()
                    ? o.getAsJsonObject("platforms") : new JsonObject();

            StringBuilder sb = new StringBuilder();
            sb.append(name).append('\t')
              .append(String.join("|", devs)).append('\t')
              .append(String.join("|", pubs)).append('\t')
              .append(String.join("|", genres)).append('\t')
              .append(String.join("|", cats)).append('\t')
              .append(String.join("|", tags)).append('\t')
              .append(parseYear(str(o, "release"))).append('\t')
              .append(price).append('\t')
              .append(isFree ? 1 : 0).append('\t')
              .append(lng(o, "metacritic")).append('\t')
              .append(owners[0]).append('\t')
              .append(owners[1]).append('\t')
              .append(pos).append('\t')
              .append(neg).append('\t')
              .append(total).append('\t')
              .append(rate).append('\t')
              .append(lng(o, "ccu")).append('\t')
              .append(lng(o, "avg_forever")).append('\t')
              .append(lng(o, "dlc_count")).append('\t')
              .append(bool(plats, "windows") ? 1 : 0).append('\t')
              .append(bool(plats, "mac") ? 1 : 0).append('\t')
              .append(bool(plats, "linux") ? 1 : 0).append('\t')
              .append(coop ? 1 : 0).append('\t')
              .append(mp ? 1 : 0);

            outKey.set(appid);
            outVal.set(sb.toString());
            ctx.write(outKey, outVal);
        }
    }

    /** Reducer：按 appid 去重，保留标签最多（信息最全）的一条 */
    public static class CleanReducer extends Reducer<Text, Text, Text, Text> {

        private final Text outVal = new Text();

        @Override
        protected void reduce(Text key, Iterable<Text> values, Context ctx)
                throws IOException, InterruptedException {

            String best = null;
            int bestScore = -1;
            long bestPos = -1;

            for (Text v : values) {
                String s = v.toString();
                String[] f = s.split("\t", -1);
                if (f.length < EXPECTED_FIELDS) {
                    continue;
                }
                int tagCount = f[5].isEmpty() ? 0 : f[5].split("\\|").length;
                long pos = 0;
                try {
                    pos = Long.parseLong(f[12]);
                } catch (NumberFormatException ignored) {
                }
                if (tagCount > bestScore || (tagCount == bestScore && pos > bestPos)) {
                    best = s;
                    bestScore = tagCount;
                    bestPos = pos;
                }
            }

            if (best != null) {
                outVal.set(best);
                ctx.write(key, outVal);
            }
        }
    }

    // ---------- 工具方法 ----------

    private static String str(JsonObject o, String k) {
        if (o == null || !o.has(k) || o.get(k).isJsonNull()) return "";
        try {
            return o.get(k).getAsString();
        } catch (Exception e) {
            return o.get(k).toString();
        }
    }

    private static long lng(JsonObject o, String k) {
        if (o == null || !o.has(k) || o.get(k).isJsonNull()) return 0L;
        try {
            return o.get(k).getAsLong();
        } catch (Exception e) {
            return 0L;
        }
    }

    private static boolean bool(JsonObject o, String k) {
        if (o == null || !o.has(k) || o.get(k).isJsonNull()) return false;
        try {
            return o.get(k).getAsBoolean();
        } catch (Exception e) {
            return false;
        }
    }

    private static List<String> array(JsonObject o, String k, int maxLen) {
        List<String> out = new ArrayList<>();
        if (o == null || !o.has(k) || !o.get(k).isJsonArray()) return out;
        JsonArray arr = o.getAsJsonArray(k);
        for (JsonElement e : arr) {
            String s = clean(e.isJsonNull() ? "" : e.getAsString(), maxLen);
            if (!s.isEmpty()) out.add(s);
        }
        return out;
    }

    private static String clean(String s, int maxLen) {
        if (s == null) return "";
        s = s.replace("\t", " ").replace("\n", " ").replace("\r", " ").trim();
        return s.length() > maxLen ? s.substring(0, maxLen) : s;
    }

    private static String parseYear(String release) {
        if (release == null || release.isEmpty()) return "";
        java.util.regex.Matcher m =
                java.util.regex.Pattern.compile("(19|20)\\d{2}").matcher(release);
        return m.find() ? m.group() : "";
    }

    private static String parsePrice(String price) {
        if (price == null || price.isEmpty()) return "";
        java.util.regex.Matcher m =
                java.util.regex.Pattern.compile("([\\d.]+)").matcher(price.replace(",", ""));
        return m.find() ? m.group(1) : "";
    }

    private static long[] parseOwners(String owners) {
        if (owners == null || owners.isEmpty()) return new long[]{-1, -1};
        java.util.regex.Matcher m = java.util.regex.Pattern
                .compile("([\\d,]+)\\s*\\.\\.\\s*([\\d,]+)").matcher(owners);
        if (!m.find()) return new long[]{-1, -1};
        try {
            return new long[]{
                    Long.parseLong(m.group(1).replace(",", "")),
                    Long.parseLong(m.group(2).replace(",", ""))};
        } catch (NumberFormatException e) {
            return new long[]{-1, -1};
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("用法: Job1Clean <input> <output>");
            System.exit(2);
        }
        Configuration conf = new Configuration();
        Job job = Job.getInstance(conf, "MR1-Clean-Dedup");
        job.setJarByClass(Job1Clean.class);
        job.setMapperClass(CleanMapper.class);
        job.setReducerClass(CleanReducer.class);
        job.setOutputKeyClass(Text.class);
        job.setOutputValueClass(Text.class);
        job.setNumReduceTasks(4);
        FileInputFormat.addInputPath(job, new Path(args[0]));
        FileOutputFormat.setOutputPath(job, new Path(args[1]));
        System.exit(job.waitForCompletion(true) ? 0 : 1);
    }
}

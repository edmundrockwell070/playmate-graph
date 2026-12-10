# ABSA 与主题建模试点（2026-11-19）

2026-11-22 已扩展为 500 款游戏。采集样本每款 2,000 条，清洗去重后有 816,524 条实际进入分析。见 [样本清单](review-counts/2026-11-22/selection-500-2000.json) 和 [结果验收](review-counts/2026-11-22/nlp-verification.json)。下文保留初始五款试点的模型和抽样口径。

[Spark 评论批处理](Spark评论批处理.md) 另行处理同一批样本，生成 Parquet 明细和网站的方面候选统计。主题作业继续使用本文的 jieba 和 scikit-learn 代码，现已在 Spark 上全量复现并接入网页。网页的情感推理结果沿用原单机快照。

首批运行 CS2(730)、赛博朋克2077(1091500)、星露谷物语(413150)、Rust(252490)、文明VI(289070)。输入来自既有 expanded-2026-11-14 批次，各游戏最多1,000条，按ID和规范化文本去重、去除空文本后实际分析3,580条。原387款批量分析保留。

## 方面情感基线

六类方面：画面美术、剧情叙事、优化稳定性、服务器联机、付费性价比、玩法操作。

先以词典定位方面和明确评价线索、按分句切分，然后调用预训练中文二分类模型判断分句正负态度。Steam推荐标签不作为情感模型输入。同句包含多个方面、疑问、假设、过长分句或没有明确评价线索时暂不分类。没有提及不等于中性；二分类模型不输出中性。

模型：[uer/roberta-base-finetuned-jd-binary-chinese](https://huggingface.co/uer/roberta-base-finetuned-jd-binary-chinese)。源模型在中文购物评论上微调，本项目没有对游戏评论微调，不能称为已经验证的端到端游戏ABSA。权重下载固定到仓库revision并验证LFS SHA256，来源见 `models/jd-sentiment/source.json`。运行时仅加载本地模型，不上传评论。

模型分数低于0.8保留为待判断。每条评论在同一方面只计一次，正负并存计混合；存在不确定分句时采用保守计数。页面的横向对比条用明确正负评价计算占比，另列混合和待判断条数。某方面的明确评价不足5条时只保留条数，并标记样本不足。模型softmax分数未在游戏标注集上校准。

## 真正的 LDA 主题建模

每款游戏按Steam推荐/不推荐分组，分别分词和训练LDA。jieba中文分词，剔除通用停用词，使用二值词项矩阵减轻长篇评论重复用词的影响，每条评论最多使用前2,000个字符；min_df=2、max_df=0.8、最多2,500个词项。主题数随样本量设置为2–5，随机种子42、迭代8轮。

LDA本身为混合主题模型；页面采用最大主题权重>=0.45的主主题归组，每组至少3条，再显示关键词和代表评论。未归入和有效词汇不足的文本保留在统计口径中，不强行分组。每个标签少于20条合格评论时不训练。主题名称只是代表关键词，不是人工确认过的痛点；好评组也可能出现批评。

## 复现与输出

本机使用 `.nlp-env` 的独立Python，依赖存于 `.nlp-deps` 和 `.nlp-torch`，隔离全局损坏的CUDA版PyTorch；本轮是CPU单机推理，不是Spark分布式推理。可在全新的虚拟环境安装 `hadoop/nlp-requirements.txt`，不要覆盖网站运行环境。

工作区根目录命令：

```powershell
python -X utf8 -B playmate-graph/hadoop/download_sentiment_model.py
& playmate-graph/.nlp-env/Scripts/python.exe -X utf8 -B playmate-graph/hadoop/check_absa_model.py
& playmate-graph/.nlp-env/Scripts/python.exe -X utf8 -B playmate-graph/hadoop/review_nlp.py
```

`review_nlp.py --appids 730 1091500 --limit 1000` 可选择其他已有批次中的游戏。下载器使用本机现有7890代理，其他环境需调整该配置。

输出 `data/out/review_nlp/{appid}.json`，分句证据为 `{appid}.evidence.jsonl`。网站只读取小型结果快照，不需要加载模型：`GET /api/review-analysis/nlp/{appid}`，未运行的游戏返回404并显示基础分析仍可用。按需新抓300条评论目前不会自动触发本模型试点。

## 验证与范围

- 4项分析测试验证方面分离、证据偏移、疑问/假设/多方面弃权、Steam标签独立、混合态度去重、低样本雷达留空及主题标签隔离。
- 增强结果接口测试覆盖存在、缺失、非法AppID。
- `model-smoke.json` 中12条人工编写的基础句方向检查通过；这不是独立真实评论标注集，不可报告成100%游戏评论准确率。
- 下一阶段需要人工审核真实评论、补游戏领域标注与误差分析，再决定微调、语义聚类和Spark批量推理。当前不声称已经完成这些能力。

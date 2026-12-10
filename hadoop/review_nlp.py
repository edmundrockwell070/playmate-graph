"""Experimental aspect sentiment and separate positive/negative LDA topics.

Aspect detection is lexicon based. Sentiment is predicted on single-aspect
clauses by a Chinese review classifier, not by Steam's recommendation label.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT/'.nlp-deps', ROOT/'.nlp-torch'):
    if folder.exists(): sys.path.insert(0, str(folder))
from analyze_reviews import clean_text
from review_reasons import clauses, UNCERTAIN

ASPECTS = {
 'visual': ('画面 / 美术', r'画面|畫面|美术|美術|画质|畫質|建模|光影|视觉|視覺'),
 'story': ('剧情 / 叙事', r'剧情|劇情|叙事|敘事|故事|结局|結局|人物塑造'),
 'performance': ('优化 / 稳定性', r'优化|優化|帧率|幀率|帧数|幀數|掉帧|掉幀|卡顿|卡頓|闪退|閃退|崩溃|崩潰|加载|加載|bug'),
 'online': ('服务器 / 联机', r'服务器|服務器|联机|聯機|掉线|掉線|延迟|延遲|匹配|外挂|外掛|作弊|反作弊'),
 'value': ('付费 / 性价比', r'氪金|付费|付費|价格|價格|定价|定價|性价比|性價比|内购|內購|逼氪'),
 'gameplay': ('玩法 / 操作', r'玩法|游戏性|遊戲性|打击感|打擊感|操作|战斗|戰鬥|教程|引导|引導|难度|難度|解谜|解謎|探索|自由度|可玩性|手感'),
}
PATTERNS = {k:re.compile(v[1],re.I) for k,v in ASPECTS.items()}
OPINION = re.compile(r'好|差|棒|糟|烂|爛|垃圾|优秀|優秀|精彩|无聊|無聊|精美|漂亮|惊艳|驚艷|流畅|流暢|稳定|穩定|卡顿|卡頓|掉帧|掉幀|闪退|閃退|崩溃|崩潰|掉线|掉線|外挂|外掛|作弊|贵|貴|便宜|值得|合理|恶心|噁心|舒服|难受|難受|过高|過高|不高|太高|太低|复杂|複雜|简单|簡單|丰富|豐富|枯燥|自由|爽|沉浸|bug',re.I)
STOP = set('游戏 遊戲 一个 这个 这款 这部 那个 真的 感觉 觉得 就是 还是 不是 没有 可以 自己 什么 但是 如果 因为 所以 然后 已经 现在 非常 时候 还有 一些 一下 这样 那样 怎么 比较 只是 一直 不能 不会 不过 起来 这么 那么 虽然 以及 对于 这种 最后 之前 之后 里面 目前 进行 本作 玩了 小时 推荐 不推荐 好评 差评 好玩 不好玩 太好玩 垃圾 好的 喜欢 不错 steam game games the and for with this that you are http https com'.split())
STOP.update('一款 玩家 一次 时而 知道 看到 觉得 有点 一种 一点 很多 非常 特别 确实 其实 总体 总的 总体来说 来说 一个个 一起 可能 应该 不用 一样 游戏体验 体验 感受 个人 这游戏 玩游戏 玩过 玩玩 玩到 玩下去 没什么 什么样 多少 甚至 不管 不论 只要 只能 并且 以及 所有 大家 别人 有人 东西 事情 东西 时间 朋友 对面 的确 以及 in to of is it be on at not my me we they was cs csgo cs2 fps rust stardew cyberpunk civilization'.split())


def candidates(text):
    found=[]
    excluded=Counter()
    for offset,clause,ending in clauses(text):
        aspects=[key for key,pattern in PATTERNS.items() if pattern.search(clause)]
        if not aspects: continue
        if len(aspects)!=1:
            excluded['multi_aspect_clauses']+=1; continue
        if ending in ('?','？') or UNCERTAIN.search(clause) or len(clause)>160:
            excluded['uncertain_or_long_clauses']+=1; continue
        if not OPINION.search(clause):
            excluded['no_explicit_opinion_cue']+=1; continue
        found.append(dict(aspect=aspects[0],evidence=clause,start=offset,end=offset+len(clause)))
    return found,dict(excluded)


class Sentiment:
    def __init__(self, model_path):
        import torch
        from transformers import AutoTokenizer, AutoModelForSequenceClassification
        torch.set_num_threads(4)
        self.torch=torch
        self.tokenizer=AutoTokenizer.from_pretrained(model_path,local_files_only=True)
        self.model=AutoModelForSequenceClassification.from_pretrained(model_path,local_files_only=True).eval()
        self.labels={int(k):v for k,v in self.model.config.id2label.items()}
        self.positive=next(k for k,v in self.labels.items() if 'positive' in v.lower())
        self.negative=next(k for k,v in self.labels.items() if 'negative' in v.lower())

    def predict(self,texts):
        out=[]
        for start in range(0,len(texts),16):
            inputs=self.tokenizer(texts[start:start+16],return_tensors='pt',padding=True,truncation=True,max_length=192)
            with self.torch.inference_mode():
                probabilities=self.model(**inputs).logits.softmax(-1).tolist()
            for probs in probabilities:
                index=max(range(len(probs)),key=probs.__getitem__)
                out.append({'polarity':'positive' if index==self.positive else 'negative','model_score':probs[index]})
        return out


def aspect_analysis(rows,predictor,threshold=.8):
    entries=[]; excluded=Counter()
    for row in rows:
        items,skipped=candidates(row['text']); excluded.update(skipped)
        for item in items: entries.append({**item,'recommendationid':row['recommendationid']})
    outputs=predictor.predict([item['evidence'] for item in entries]) if entries else []
    if len(outputs)!=len(entries): raise ValueError('Prediction count mismatch')
    grouped={key:{} for key in ASPECTS}
    examples={key:[] for key in ASPECTS}
    for item,prediction in zip(entries,outputs):
        polarity=prediction['polarity'] if prediction['model_score']>=threshold else 'uncertain'
        item.update(prediction,polarity=polarity)
        grouped[item['aspect']].setdefault(item['recommendationid'],set()).add(polarity)
        if polarity!='uncertain' and len(examples[item['aspect']])<5: examples[item['aspect']].append(item)
    axes=[]
    for key,(name,_) in ASPECTS.items():
        count=Counter()
        for labels in grouped[key].values():
            if {'positive','negative'}<=labels: count['mixed']+=1
            elif 'uncertain' in labels: count['uncertain']+=1
            elif 'positive' in labels: count['positive']+=1
            elif 'negative' in labels: count['negative']+=1
        classified=count['positive']+count['negative']
        axes.append(dict(aspect=key,name=name,positive=count['positive'],negative=count['negative'],
                         mixed=count['mixed'],uncertain=count['uncertain'],mentioned_reviews=len(grouped[key]),
                         positive_share=count['positive']/classified if classified else None,
                         radar_share=count['positive']/classified if classified>=5 else None,
                         evidence=examples[key]))
    return dict(method='aspect-lexicon + Chinese RoBERTa clause sentiment',threshold=threshold,
                input_reviews=len(rows),candidate_clauses=len(entries),excluded=dict(excluded),axes=axes),entries


def topic_analysis(rows,label,*,topic_count_offset=0,assignments=None,segmenter=None):
    import jieba
    import numpy as np
    from sklearn.feature_extraction.text import CountVectorizer
    from sklearn.decomposition import LatentDirichletAllocation
    cache=ROOT/'.nlp-cache'; cache.mkdir(exist_ok=True)
    jieba.dt.tmp_dir=str(cache)
    segment=jieba.lcut if segmenter is None else segmenter
    selected=[row for row in rows if row['voted_up'] is label and len(row['text'])>=10]
    base=dict(label='recommended' if label else 'not_recommended',eligible_reviews=len(selected),topics=[])
    if len(selected)<20: return dict(base,state='insufficient',message='该标签下合格评论少于20条，暂不建模。')
    def tokenize(text):
        return [t for t in segment(text.lower()) if 2<=len(t)<=18 and t not in STOP and re.fullmatch(r'[\u4e00-\u9fffA-Za-z]+',t)]
    vectorizer=CountVectorizer(tokenizer=tokenize,token_pattern=None,min_df=2,max_df=.8,max_features=2500,binary=True)
    try: matrix=vectorizer.fit_transform([r['text'][:2000] for r in selected])
    except ValueError: return dict(base,state='insufficient',message='有效词汇不足，暂不建模。')
    valid=np.asarray(matrix.sum(axis=1)).ravel()>0
    documents=[r for r,keep in zip(selected,valid) if keep]
    matrix=matrix[valid]
    if len(documents)<20 or matrix.shape[1]<10: return dict(base,state='insufficient',message='有效文本或词汇不足，暂不建模。')
    base_k=min(5,max(2,len(documents)//80))
    k=min(max(2,base_k+topic_count_offset),matrix.shape[1],len(documents))
    model=LatentDirichletAllocation(n_components=k,max_iter=8,learning_method='batch',random_state=42,n_jobs=1)
    distribution=model.fit_transform(matrix)
    assignment=distribution.argmax(axis=1)
    strength=distribution.max(axis=1)
    vocabulary=vectorizer.get_feature_names_out()
    topics=[]; assigned=0
    for index in range(k):
        members=[i for i in range(len(documents)) if assignment[i]==index and strength[i]>=.45]
        if len(members)<3: continue
        keywords=[str(vocabulary[i]) for i in model.components_[index].argsort()[-7:][::-1]]
        examples=[]
        for i in sorted(members,key=lambda i:-strength[i])[:3]:
            examples.append(dict(recommendationid=documents[i]['recommendationid'],text=documents[i]['text'][:240],topic_weight=round(float(strength[i]),4)))
        assigned+=len(members)
        title=' / '.join(keywords[:3])
        if assignments is not None:
            assignments.update((documents[i]['recommendationid'],title) for i in members)
        topics.append(dict(topic_id=index,title=title,keywords=keywords,count=len(members),share=len(members)/len(selected),examples=examples))
    return dict(base,state='complete',method='LDA',seed=42,requested_topics=k,modeled_reviews=len(documents),
                assigned_reviews=assigned,unassigned_reviews=len(selected)-assigned,
                topics=sorted(topics,key=lambda t:-t['count']))


def prepare_rows(lines, limit, expected_appid=None):
    by_id={}
    input_rows=0
    for line in lines:
        if not line.strip(): continue
        input_rows+=1
        row=json.loads(line)
        if expected_appid is not None and str(row.get('appid')) != expected_appid:
            raise ValueError(f'Unexpected AppID on row {input_rows} of game {expected_appid}')
        if row.get('language') not in ('schinese','tchinese'): continue
        text=clean_text(row.get('review',''))
        if not text: continue
        row=dict(row,text=text,recommendationid=str(row['recommendationid']))
        by_id[row['recommendationid']]=row
    seen=set(); rows=[]
    for row in sorted(by_id.values(),key=lambda r:hashlib.sha256(r['recommendationid'].encode()).hexdigest()):
        normalized=re.sub(r'\W+','',row['text']).casefold()
        if not normalized or normalized in seen: continue
        seen.add(normalized); rows.append(row)
    audit=dict(raw_unique_ids=len(by_id),unique_nonempty_texts=len(rows),analyzed_reviews=min(limit,len(rows)))
    return rows[:limit],audit,input_rows


def load_rows(path,limit):
    with path.open(encoding='utf-8') as lines:
        rows,audit,_=prepare_rows(lines,limit)
    return rows,audit


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--appids',nargs='+',default=['730','1091500','413150','252490','289070'])
    parser.add_argument('--limit',type=int,default=1000)
    parser.add_argument('--selection',type=Path)
    parser.add_argument('--model',type=Path,default=ROOT/'models/jd-sentiment')
    args=parser.parse_args()
    if args.selection:
        args.appids=[str(g['appid']) for g in json.loads(args.selection.read_text(encoding='utf-8'))['results']]
    if not 20<=args.limit<=2000 or any(not x.isascii() or not x.isdigit() for x in args.appids): parser.error('Invalid appids or limit')
    predictor=Sentiment(args.model)
    source=json.loads((args.model/'source.json').read_text(encoding='utf-8'))
    out=ROOT/'data/out/review_nlp'; out.mkdir(parents=True,exist_ok=True)
    for appid in args.appids:
        rows,audit=load_rows(ROOT/f'data/reviews/expanded-2026-11-14/{appid}.jsonl',args.limit)
        absa,evidence=aspect_analysis(rows,predictor)
        report=dict(schema_version=1,appid=appid,generated_at=datetime.now(timezone.utc).isoformat(),
                    stage='experimental',audit=audit,absa=absa,
                    topics=[topic_analysis(rows,True),topic_analysis(rows,False)],
                    model=dict(name=source['model'],revision=source['revision'],domain='Chinese shopping reviews; not game-domain fine-tuned'),
                    limitations=['方面由词典定位，隐含方面可能漏检；多方面同分句暂不判断。','模型为跨领域二分类，低分不代表中性；模型分数未经游戏领域校准。','主题名称由关键词组成，需结合原文人工确认，不能直接当成好评或差评原因。','当前为单机试点，未运行分布式 Spark 推理。'])
        temp=out/(appid+'.json.tmp'); temp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8'); temp.replace(out/(appid+'.json'))
        (out/(appid+'.evidence.jsonl')).write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in evidence),encoding='utf-8')
        print(json.dumps({'appid':appid,'analyzed':len(rows),'clauses':len(evidence),'topic_counts':[len(g['topics']) for g in report['topics']]},ensure_ascii=False),flush=True)


if __name__=='__main__': main()

"""Small hand-written smoke set, not a game-domain accuracy benchmark."""
import json
import time
from review_nlp import ROOT, Sentiment, aspect_analysis

cases=[('画面精美','positive'),('画面太差','negative'),('剧情精彩感人','positive'),
       ('剧情拖沓无聊','negative'),('优化很好运行流畅','positive'),('没有卡顿','positive'),
       ('服务器经常掉线','negative'),('服务器很稳定','positive'),('价格太贵不值得','negative'),
       ('价格合理性价比很高','positive'),('战斗手感很好','positive'),('教程太差完全看不懂','negative')]
start=time.monotonic()
model=Sentiment(ROOT/'models/jd-sentiment')
predictions=model.predict([text for text,_ in cases])
results=[dict(text=text,expected=expected,**prediction) for (text,expected),prediction in zip(cases,predictions)]
out=ROOT/'data/out/review_nlp';out.mkdir(parents=True,exist_ok=True)
report={'kind':'hand-written smoke cases; not game-domain accuracy','seconds':time.monotonic()-start,
        'correct':sum(r['expected']==r['polarity'] for r in results),'total':len(results),'cases':results}
(out/'model-smoke.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False),flush=True)

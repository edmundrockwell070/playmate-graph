"""Conservative, evidence-backed aspect opinions. No inferred overall polarity."""
import re
from collections import Counter, defaultdict

VERSION = 'aspect-rules-1'
# Anchor, positive expression, negative expression, displayed positive/negative reasons.
RULES = [
 ('优化', r'优化|優化', r'不错|不差|很好|很棒|优秀|到位|给力|良好|非常好', r'不好|太差|很差|差劲|垃圾|糟糕|稀烂|烂|差', '优化表现好', '优化差'),
 ('剧情', r'剧情|劇情|故事', r'不错|精彩|优秀|感人|很好|很棒|好看|引人入胜|出色|丰富', r'不好|太差|很差|无聊|烂|拖沓|平淡|混乱|看不懂|不知所云', '剧情精彩或有感染力', '剧情乏味或难理解'),
 ('画面美术', r'画面|畫面|美术|美術|风景|風景', r'不错|精美|漂亮|惊艳|好看|很好|很棒|优秀|出色|震撼|美丽', r'不好|太差|很差|模糊|粗糙|垃圾|糟糕', '画面美术出色', '画面表现差'),
 ('音乐音效', r'音乐|音樂|配音|音效', r'不错|好听|优秀|很棒|出色|惊艳|很好', r'不好|难听|太差|很差|糟糕|出戏', '音乐配音出色', '音乐配音体验差'),
 ('玩法', r'玩法|战斗|戰鬥|操作|手感|游戏性|遊戲性', r'不错|有趣|好玩|爽快|很好|很棒|优秀|流畅|丰富|出色', r'不好|太差|很差|无聊|枯燥|重复|单调|僵硬|繁琐|糟糕', '玩法战斗有趣或流畅', '玩法枯燥或操作体验差'),
 ('联机连接', r'服务器|服務器|网络|網絡|联机|聯機', r'不错|稳定|流畅|很好|很棒', r'不稳定|太差|很差|垃圾|掉线|斷線|断线|卡顿|崩溃|连不上|连接失败', '联机连接稳定', '服务器或连接问题'),
 ('延迟', r'延迟|延遲', r'很低|低|不高', r'太高|很高|高|严重', '网络延迟低', '网络延迟高'),
 ('反作弊', r'外挂|外掛|作弊', r'没有|沒出現', r'太多|很多|多|泛滥|泛濫|满天|遍地|横行|一堆|猖獗', '较少遇到作弊', '外挂作弊影响体验'),
 ('价格', r'价格|價格|定价|定價', r'便宜|合理|亲民|不贵|不高', r'太贵|很贵|过高|太高|离谱|昂贵', '价格合理', '价格过高'),
 ('性价比', r'性价比|性價比', r'很高|高|不错', r'不高|很低|低|太低', '性价比高', '性价比低'),
 ('付费', r'氪金|付费|付費', r'不需要|不强制', r'严重|太多|逼氪|才能|强制|才能变强', '付费压力低', '付费压力影响体验'),
 ('沉浸体验', r'沉浸感|代入感', r'很强|超强|强|十足|很好|很棒', r'很差|太差|不足|没有', '沉浸感或代入感强', '沉浸体验不足'),
 ('耐玩程度', r'可玩性|耐玩性|重玩性', r'很高|高|很强|强|不错', r'很低|低|不足|不高', '耐玩或可重玩', '耐玩程度不足'),
]
ANCHORS = re.compile('|'.join('(?:'+r[1]+')' for r in RULES), re.I)
SPLIT = re.compile(r'[，,。.!！?？；;\n\r]+|但是|然而|不过|不過|可是|而且|但')
UNCERTAIN = re.compile(r'如果|假如|要是|希望|据说|據說|听说|聽說|别人说|別人說|难道|難道|反话|反話|才怪|呵呵|好好好|并非不|不是不|不是没有|不是沒有')
NEGATION = re.compile(r'(?:不是|不算|并非|並非|谈不上|談不上|不|没|沒|无|無|未)(?:太|很|怎么|怎麼|那么|那麼|特别|特別|再|遇到|出现|出現|发生|發生|有|觉得|覺得)*$')
EVENT_NEGATION = re.compile(r'没有|沒有|不会|不會|不再|没遇|沒遇|未出现|未出現|不觉得|不覺得|不算|并非|並非|不怎么|不怎麼')
EVENTS = [
 ('闪退', r'闪退|閃退|崩溃|崩潰', '闪退或崩溃'),
 ('卡顿', r'卡顿|卡頓|掉帧|掉幀|卡死', '卡顿掉帧'),
 ('程序错误', r'bug(?:太多|很多|多|频繁|頻繁|一堆)|(?:各种|各種|一堆|全是|都是)bug', '程序错误多'),
 ('游戏体验', r'无聊|無聊|枯燥|不好玩|没意思|沒意思|无趣|無趣', '体验乏味'),
]


def clauses(text):
    start = 0
    for match in SPLIT.finditer(text):
        if match.start() > start:
            yield start, text[start:match.start()], match.group()
        start = match.end()
    if start < len(text):
        yield start, text[start:], ''


def extract_reasons(text):
    findings = []
    for offset, clause, ending in clauses(text):
        # Questions, hearsay and hypothetical opinions require human review.
        if (ending in ('?', '？') or UNCERTAIN.search(clause) or len(clause) > 220
                or re.search(r'(?:没有|沒有).{0,12}(?:就|才)', clause)
                or re.search(r'不好玩.{0,12}(?:早上|凌晨|晚上).{0,8}(?:开始|玩)', clause)):
            continue
        def emit(aspect, polarity, reason, rule, start, end):
            findings.append(dict(aspect=aspect, polarity=polarity, reason=reason,
                                 rule_id=rule, evidence=text[offset:offset+len(clause)],
                                 start=offset, end=offset+len(clause),
                                 trigger=text[offset+start:offset+end]))
        anchors = list(ANCHORS.finditer(clause))
        for i, anchor in enumerate(anchors):
            boundary = anchors[i+1].start() if i+1 < len(anchors) else len(clause)
            tail = clause[anchor.end():boundary]
            for aspect, pattern, pos, neg, good, bad in RULES:
                if not re.fullmatch(pattern, anchor.group(), re.I):
                    continue
                matches = []
                for polarity, expr, reason in [('negative', neg, bad), ('positive', pos, good)]:
                    for m in re.finditer(expr, tail, re.I):
                        if m.start() > 7:
                            continue
                        before = tail[:m.start()]
                        if NEGATION.search(before) or re.search(r'不觉得|不覺得|不认为|不認為|没觉得|沒覺得', clause[:anchor.start()]):
                            continue
                        matches.append((m.start(), m.end(), polarity, reason))
                # Longest expression wins overlaps: 不好 cannot become 好; 不高 cannot become 高.
                used = []
                for begin, end, polarity, reason in sorted(matches, key=lambda m: (m[0], -(m[1]-m[0]))):
                    if any(begin < b and end > a for a,b in used):
                        continue
                    used.append((begin,end))
                    emit(aspect, polarity, reason, aspect+'-'+polarity, anchor.start(), anchor.end()+end)
        for aspect, pattern, reason in EVENTS:
            for m in re.finditer(pattern, clause, re.I):
                if m.group() in ('崩溃','崩潰') and re.search(r'破解|技能|招式', clause):
                    continue
                before = clause[:m.start()]
                if NEGATION.search(before) or EVENT_NEGATION.search(before) or re.search(r'修复了|修好了|解决了|解決了', clause):
                    continue
                emit(aspect, 'negative', reason, aspect+'-event', m.start(), m.end())
        # Explicit absence of common faults; never infer this from a positive overall label.
        for m in re.finditer(r'(?:没有|沒有|没遇到|沒遇到|不会|不會)(?:再)?(?:闪退|閃退|卡顿|卡頓|掉帧|掉幀|崩溃|崩潰)', clause):
            emit('运行稳定性', 'positive', '运行流畅稳定', 'fault-absent', m.start(), m.end())
        for m in re.finditer(r'(?:没有|沒有|没遇到|沒遇到)外挂', clause):
            emit('反作弊', 'positive', '较少遇到作弊', 'cheat-absent', m.start(), m.end())
        for m in re.finditer(r'(?:很|非常|特别|十分|超级)(?:解压|治愈|放松)', clause):
            if not NEGATION.search(clause[:m.start()]):
                emit('放松体验', 'positive', '放松解压或治愈', 'relaxation-positive', m.start(), m.end())
    unique = {}
    for item in findings:
        unique.setdefault((item['aspect'],item['polarity'],item['reason'],item['start']),item)
    return list(unique.values())


def summarize_reasons(rows):
    counts = Counter()
    buckets = {}
    for row in rows:
        if row['language'] not in ('schinese','tchinese') or row.get('duplicate_text') or not row['text'].strip():
            continue
        label = 'recommended' if row['voted_up'] is True else 'not_recommended' if row['voted_up'] is False else 'unknown'
        counts[label+'_eligible'] += 1
        items = row.get('reasons', [])
        if items:
            counts[label+'_identified'] += 1
        else:
            counts[label+'_unresolved'] += 1
        if {i['polarity'] for i in items} == {'positive','negative'}:
            counts['mixed_reviews'] += 1
        seen = set()
        for item in items:
            key = (label,item['aspect'],item['polarity'],item['reason'])
            if key in seen:
                continue
            seen.add(key)
            bucket = buckets.setdefault(key,dict(label=label,aspect=item['aspect'],polarity=item['polarity'],reason=item['reason'],count=0,examples=[]))
            bucket['count'] += 1
            if len(bucket['examples']) < 3:
                bucket['examples'].append(dict(recommendationid=row['recommendationid'],evidence=item['evidence'],start=item['start'],end=item['end'],rule_id=item['rule_id']))
    for bucket in buckets.values():
        bucket['share'] = bucket['count']/counts[bucket['label']+'_eligible']
    return dict(method=VERSION,coverage=dict(counts),items=sorted(buckets.values(),key=lambda b:(-b['count'],b['reason'],b['label'])))

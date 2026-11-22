"""Reproducible offline review baseline; only Python standard library required."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import html
import json
from pathlib import Path
import re
import unicodedata
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_reasons import extract_reasons, summarize_reasons

ROOT = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=8))
TOPICS = {
    '性能与稳定性': ['优化', '闪退', '卡顿', '掉帧', '崩溃', '帧数', 'bug'],
    '联机与环境': ['服务器', '延迟', '掉线', '外挂', '作弊', '匹配', '队友'],
    '玩法与体验': ['玩法', '操作', '难度', '战斗', '重复', '肝', '无聊'],
    '内容与表现': ['剧情', '画面', '音乐', '美术', '配音', '角色'],
    '价格与付费': ['价格', '打折', '性价比', '氪金', '付费', '退款', '值得'],
}


def clean_text(value):
    text = unicodedata.normalize('NFKC', html.unescape(value or ''))
    text = re.sub(r'\[/?(?:b|i|u|strike|spoiler|quote|code|h[1-6]|url|img|list|olist)(?:=[^\]]*)?\]', ' ', text, flags=re.I)
    text = re.sub(r'https?://\S+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def analyze(paths):
    audit = Counter()
    records = {}
    sources = []
    for path in sorted(paths):
        sources.append(str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path))
        for line in path.read_text(encoding='utf-8').split('\n'):
            if not line.strip():
                continue
            audit['input_rows'] += 1
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError('not an object')
                appid, rid = str(row.get('appid', '')), str(row.get('recommendationid', ''))
                if not appid.isdigit() or not rid.isdigit():
                    raise ValueError('missing ID')
                if not isinstance(row.get('review'), str):
                    raise ValueError('invalid text')
            except (ValueError, TypeError):
                audit['invalid_rows'] += 1
                continue
            key = (appid, rid)
            if key in records:
                audit['duplicate_ids'] += 1
                # Prefer the newest revision; later collected copy wins a tie.
                def revision(r):
                    return (r.get('timestamp_updated') or 0, r.get('collected_at') or '')
                if revision(row) < revision(records[key]):
                    continue
            records[key] = row
    groups = defaultdict(list)
    cleaned = []
    for (appid, rid), row in sorted(records.items()):
        text = clean_text(row['review'])
        meaningful = sum(c.isalnum() for c in text)
        flags = []
        if not text:
            flags.append('empty')
        if meaningful < 10:
            flags.append('short')
        if meaningful and len(set(c for c in text if c.isalnum())) < 4:
            flags.append('low_diversity')
        language = row.get('language')
        if language not in ('schinese', 'tchinese'):
            flags.append('other_language')
        try:
            day = datetime.fromtimestamp(row['timestamp_created'], TZ).date().isoformat()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            day = None
            flags.append('invalid_timestamp')
        item = dict(appid=appid, recommendationid=rid, text=text, language=language,
                    original_text=row['review'], reasons=extract_reasons(row['review']),
                    voted_up=row.get('voted_up') if type(row.get('voted_up')) is bool else None,
                    day=day, flags=flags, meaningful_chars=meaningful,
                    text_eligible=not any(f in flags for f in ('empty','short','low_diversity','other_language')))
        cleaned.append(item)
        groups[appid].append(item)
    games = []
    for appid, rows in groups.items():
        seen_text = set()
        topic_counts = {key: Counter() for key in TOPICS}
        days = defaultdict(Counter)
        labels = Counter()
        quality = Counter()
        for r in rows:
            quality.update(r['flags'])
            if r['language'] not in ('schinese', 'tchinese'):
                continue
            label = 'recommended' if r['voted_up'] is True else 'not_recommended' if r['voted_up'] is False else 'unknown'
            labels[label] += 1
            if r['day']:
                days[r['day']][label] += 1
            normalized = re.sub(r'\W+', '', r['text']).casefold()
            r['duplicate_text'] = bool(normalized and normalized in seen_text)
            if normalized:
                seen_text.add(normalized)
            if r['duplicate_text']:
                quality['duplicate_text'] += 1
            if r['text_eligible'] and not r['duplicate_text']:
                quality['unique_eligible_texts'] += 1
                for topic, terms in TOPICS.items():
                    if any(term in r['text'].casefold() for term in terms):
                        topic_counts[topic]['mentions'] += 1
                        topic_counts[topic][label] += 1
        valid = labels['recommended'] + labels['not_recommended']
        games.append(dict(appid=appid, sample_rows=len(rows), labels=dict(labels),
                          sample_recommendation_rate=labels['recommended']/valid if valid else None,
                          quality=dict(quality), daily=[dict(day=d, **v) for d,v in sorted(days.items())],
                          topics=[dict(topic=k, **v) for k,v in topic_counts.items()],
                          reasons=summarize_reasons(rows)))
    audit['unique_reviews'] = len(cleaned)
    return dict(schema_version=2, generated_at=datetime.now(TZ).isoformat(),
                reason_method='按分句和方面规则提取明确态度，附原文证据；推荐标签与方面态度独立。未识别不代表没有原因，结果是候选解释而非已验证的因果归因。',
                sampling='已有最近评论便利样本的合并；不是随机样本，不能代表全量口碑',
                topic_method='词典命中统计；非主题模型、非方面情感分类；同条评论可命中多个方面',
                text_policy='至少10个字母/数字/汉字且至少4种字符；文本去重仅用于主题统计，不改变推荐标签分母',
                sources=sources, languages=dict(Counter(r['language'] for r in cleaned)), audit=dict(audit), games=games), cleaned


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, action='append', help='JSONL file or directory; repeatable')
    parser.add_argument('--output', type=Path, default=ROOT/'data/out/review_analysis')
    args = parser.parse_args()
    inputs = args.input or [ROOT/'docs/review-probe', ROOT/'data/reviews']
    paths = set()
    for path in inputs:
        paths.update(path.rglob('*.jsonl') if path.is_dir() else [path])
    if not paths:
        parser.error('No JSONL inputs found')
    report, rows = analyze(paths)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output/'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (args.output/'cleaned.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in rows), encoding='utf-8')
    print(json.dumps(report['audit'], ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Summarize the latest count checkpoint, never treating missing queries as zero."""
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]


def main():
    path = sorted((ROOT / 'docs/review-counts').glob('*/counts.json'))[-1]
    report = json.loads(path.read_text(encoding='utf-8'))
    good = [r for r in report['results'] if r.get('ok')]
    bad = [r for r in report['results'] if not r.get('ok')]
    counts = [r['chinese_reviews'] for r in good]
    total = sum(counts)
    expected = report['expected_games']
    complete = len(good) == expected
    cap_totals = {str(cap): sum(min(cap, n) for n in counts) for cap in (100, 500, 1000, 2000)}
    summary = {'complete': complete, 'games_expected': expected, 'games_succeeded': len(good),
               'failed': len(bad), 'pending': expected-len(report['results']),
               'chinese_reviews': total, 'median_per_game': statistics.median(counts) if counts else None,
               'caps_on_successful_games': cap_totals,
               'languages': report['parameters']['languages'],
               'queried_from': min((r['queried_at'] for r in good), default=None),
               'queried_until': max((r['queried_at'] for r in good), default=None)}
    samples = list((ROOT / 'docs/review-probe').glob('*_sample.jsonl'))
    sample_rows = sum(len(p.read_text(encoding='utf-8').splitlines()) for p in samples)
    if sample_rows:
        avg_size = sum(p.stat().st_size for p in samples)/sample_rows
        summary['rough_uncompressed_GB'] = round(avg_size*total/1e9, 2)
        summary['estimate_note'] = 'Short-review pilot sample extrapolation only; not measured corpus storage.'
    (path.parent / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# 中文评论规模实测', '',
             f"查询范围：现有 MR1 快照中全语言评价数严格大于 50,000 的 {expected} 款游戏。",
             '中文口径：简体 schinese + 繁体 tchinese，全部购买来源、全部推荐倾向；沿用默认的跑题评价过滤。',
             '每款仅请求一条样本，累计数量取 API 的 total_matching。正文和作者信息未保存。', '',
             f"成功 {len(good)} 款，失败 {len(bad)} 款，未完成 {summary['pending']} 款。",
             f"{'完整总量' if complete else '已确认下限（非完整总量）'}：**{total:,} 条**。", '',
             '全语言门槛来自历史快照，中文计数为此次实时查询；二者不是同一时刻，不能据此计算精确语言占比。', '',
             '## 控制采样规模', '', '| 每款上限 | 已成功游戏可提供的总数 |', '|---|---:|']
    for cap, n in cap_totals.items():
        lines.append(f'| {cap} 条 | {n:,} 条 |')
    lines += ['', '以上取每款中文总数与上限的较小者；实际采集仍受分页、更新、限流及清洗影响。', '',
              '## 中文量最多的游戏', '', '| 游戏 | 中文评论数 |', '|---|---:|']
    for row in sorted(good, key=lambda r: -r['chinese_reviews'])[:20]:
        lines.append(f"| {row['name'].replace('|','/')} | {row['chinese_reviews']:,} |")
    if bad:
        lines += ['', '## 未成功项目', '']
        for row in bad:
            lines.append(f"- {row['appid']} / {row['name']}：{row.get('error')}")
    lines += ['', '明细：counts.json；汇总：summary.json。成功查询会按日缓存，失败项可重新运行统计脚本重试。',
              '官方接口：https://partner.steamgames.com/doc/webapi/IUserReviewsService?l=english', '']
    (path.parent / '统计报告.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=True))


if __name__ == '__main__':
    main()

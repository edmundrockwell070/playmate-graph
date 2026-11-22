import json
from pathlib import Path

from review_nlp import load_rows

project = Path(__file__).resolve().parents[1]
selection = json.loads((project / 'docs/review-counts/2026-11-22/selection-500-2000.json').read_text(encoding='utf-8'))
total = clauses = insufficient = 0
for game in selection['results']:
    appid = str(game['appid'])
    report = json.loads((project / f'data/out/review_nlp/{appid}.json').read_text(encoding='utf-8'))
    rows, audit = load_rows(project / f'data/reviews/expanded-2026-11-14/{appid}.jsonl', 2000)
    assert report['audit'] == audit
    texts = {r['recommendationid']: r['text'] for r in rows}
    assert len(report['absa']['axes']) == 6
    for axis in report['absa']['axes']:
        assert sum(axis[k] for k in ('positive','negative','mixed','uncertain')) == axis['mentioned_reviews']
        n = axis['positive'] + axis['negative']
        assert axis['radar_share'] == (axis['positive']/n if n >= 5 else None)
    evidence = [json.loads(line) for line in (project / f'data/out/review_nlp/{appid}.evidence.jsonl').read_text(encoding='utf-8').split('\n') if line.strip()]
    assert len(evidence) == report['absa']['candidate_clauses']
    for item in evidence:
        assert texts[item['recommendationid']][item['start']:item['end']] == item['evidence']
    for group in report['topics']:
        if group['state'] == 'complete':
            assert sum(t['count'] for t in group['topics']) == group['assigned_reviews']
            assert group['assigned_reviews'] + group['unassigned_reviews'] == group['eligible_reviews']
        else:
            insufficient += 1
    total += len(rows)
    clauses += len(evidence)
result = dict(games=len(selection['results']), analyzed_reviews=total, candidate_clauses=clauses, insufficient_topic_groups=insufficient, status='PASS')
print(json.dumps(result))

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('offline_review_analysis', Path(__file__).resolve().parents[1] / 'hadoop/analyze_reviews.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ReviewAnalysisTests(unittest.TestCase):
    def test_unicode_line_separator_is_review_content(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'input.jsonl'
            record = dict(appid=1,recommendationid=2,review='剧情很好\u2028但是优化差\u2029仍有闪退',voted_up=False,language='schinese',timestamp_created=1700000000)
            path.write_text(json.dumps(record,ensure_ascii=False)+'\n',encoding='utf-8')
            summary, rows = module.analyze([path])
        self.assertEqual(summary['audit']['input_rows'],1)
        self.assertEqual(summary['audit'].get('invalid_rows',0),0)
        self.assertEqual(rows[0]['original_text'],record['review'])

    def test_aspect_opinions_keep_mixed_review_separate(self):
        text = '剧情很好，但优化太差，所以不推荐。'
        items = module.extract_reasons(text)
        self.assertIn(('剧情','positive'), {(r['aspect'],r['polarity']) for r in items})
        self.assertIn(('优化','negative'), {(r['aspect'],r['polarity']) for r in items})
        self.assertNotIn(('剧情','negative'), {(r['aspect'],r['polarity']) for r in items})
        for r in items:
            self.assertEqual(text[r['start']:r['end']],r['evidence'])

    def test_negation_uncertainty_and_short_specific_reviews(self):
        for text in ['没有经常闪退或者卡死', '优化不算差', '优化不是很好',
                     '如果优化很好就买', '剧情很好吗？', '不是没有外挂', '听说闪退很多',
                     '卡顿已经修复了', '不觉得剧情很好', '希望修复闪退']:
            with self.subTest(text=text):
                self.assertEqual(module.extract_reasons(text), [])
        self.assertTrue(any(r['polarity']=='negative' for r in module.extract_reasons('优化差')))
        for text in ['没有闪退', '没遇到外挂']:
            self.assertEqual({r['polarity'] for r in module.extract_reasons(text)}, {'positive'})

    def test_no_attitude_leakage_between_aspects(self):
        items = module.extract_reasons('画面很好剧情很差')
        self.assertEqual({(r['aspect'],r['polarity']) for r in items}, {('画面美术','positive'),('剧情','negative')})

    def test_ambiguous_expressions_abstain(self):
        for text in ['要是没有外挂就有趣了', '战甲崩溃是这个技能的名字', '不好玩 凌晨三点才开始玩']:
            with self.subTest(text=text):
                self.assertEqual(module.extract_reasons(text), [])

    def test_reason_counts_once_and_keep_label_disagreement(self):
        base = dict(language='schinese', duplicate_text=False, text='优化差，优化太差，但剧情很好',
                    original_text='优化差，优化太差，但剧情很好',voted_up=True,recommendationid='1')
        base['reasons'] = module.extract_reasons(base['original_text'])
        result = module.summarize_reasons([base,dict(base,duplicate_text=True,recommendationid='2')])
        self.assertEqual(result['coverage']['recommended_eligible'],1)
        self.assertEqual(result['coverage']['mixed_reviews'],1)
        bad = next(i for i in result['items'] if i['aspect']=='优化')
        self.assertEqual((bad['count'],bad['share'],bad['label'],bad['polarity']),(1,1,'recommended','negative'))

    def test_revision_dedup_labels_and_topic_denominator(self):
        base = dict(appid=1, recommendationid='10', language='schinese', review='服务器延迟很高但是剧情画面很好', voted_up=False, timestamp_created=1700000000, timestamp_updated=1)
        rows = [base, dict(base, voted_up=True, timestamp_updated=2),
                dict(base, recommendationid='11', review='好', voted_up=False),
                dict(base, recommendationid='12', voted_up=None),
                dict(base, recommendationid='13', review='服务器延迟很高但是剧情画面很好', voted_up=True)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'input.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in rows)+'\ninvalid', encoding='utf-8')
            summary, cleaned = module.analyze([path])
        self.assertEqual(summary['audit']['duplicate_ids'], 1)
        self.assertEqual(summary['audit']['invalid_rows'], 1)
        game = summary['games'][0]
        self.assertAlmostEqual(game['sample_recommendation_rate'], 2/3)
        self.assertEqual(game['quality']['unique_eligible_texts'], 1)
        self.assertEqual(game['quality']['duplicate_text'], 2)
        topic = next(t for t in game['topics'] if t['topic'] == '联机与环境')
        self.assertEqual(topic['mentions'], 1)
        self.assertEqual(len(cleaned), 4)

    def test_markup_and_empty_text(self):
        self.assertEqual(module.clean_text('[b]好玩[/b] &amp; https://example.org/a'), '好玩 &')
        self.assertEqual(module.clean_text('  \n\t'), '')

    def test_unknown_labels_and_invalid_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'input.jsonl'
            path.write_text(json.dumps(dict(appid=1,recommendationid=2,review='',voted_up='false',language='schinese',timestamp_created=None)), encoding='utf-8')
            summary, cleaned = module.analyze([path])
        self.assertIsNone(summary['games'][0]['sample_recommendation_rate'])
        self.assertEqual(summary['games'][0]['daily'], [])
        self.assertIn('empty', cleaned[0]['flags'])


if __name__ == '__main__':
    unittest.main()

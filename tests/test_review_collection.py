"""No network requests: exercise resume and backoff with fake public API pages."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
try:
    import requests
except ImportError:
    raise unittest.SkipTest('Collector tests require hadoop/reviews-requirements.txt')

spec = importlib.util.spec_from_file_location('review_collector',Path(__file__).resolve().parents[1]/'hadoop/collect_review_pilot.py')
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class Response:
    def __init__(self, rows=None, cursor='next', status=200):
        self.status_code=status
        self.headers={'Retry-After':'120'}
        self.rows=rows or []
        self.cursor=cursor
    def raise_for_status(self):
        if self.status_code != 200:
            raise requests.HTTPError(response=self)
    def json(self):
        return {'response':{'reviews':self.rows,'cursor':self.cursor}}


class ReviewCollectionTests(unittest.TestCase):
    def run_collect(self, folder, responses, target):
        with patch.object(collector,'ROOT',Path(folder)), patch.object(collector,'GAMES',[(1,'test')]), \
             patch.object(collector.time,'sleep'), patch.object(collector.requests,'Session') as factory, \
             patch.object(sys,'argv',['collect','--date','2026-11-14','--per-game',str(target)]):
            factory.return_value.get.side_effect=responses
            collector.main()
            return factory.return_value.get.call_args_list

    def test_resume_uses_cursor_and_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            r=lambda i:dict(recommendationid=str(i),language='schinese',review='剧情很好\u2028但是优化差\u2029',voted_up=True)
            self.run_collect(folder,[Response([r(1)],'saved')],1)
            calls=self.run_collect(folder,[Response([r(2)],'next')],2)
            self.assertEqual(json.loads(calls[0].kwargs['params']['input_json'])['cursor'],'saved')
            data=Path(folder)/'data/reviews/pilot-2026-11-14'
            with (data/'1.jsonl').open(encoding='utf-8') as stream:
                self.assertEqual(len(list(stream)),2)
            self.assertEqual(json.loads((data/'manifest.json').read_text())['summary']['reached_target'],1)

    def test_rate_limit_stops_and_persists_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SystemExit):
                self.run_collect(folder,[Response(status=429)],100)
            state=json.loads((Path(folder)/'data/reviews/pilot-2026-11-14/manifest.json').read_text())
            self.assertTrue(state['halted'])
            self.assertIn('retry_not_before',state)
            self.assertEqual(len(state['requests']),1)
            with self.assertRaises(SystemExit):
                self.run_collect(folder,[],100)

    def test_repeated_page_stops_and_keeps_data(self):
        with tempfile.TemporaryDirectory() as folder:
            r=dict(recommendationid='1',language='schinese',review='好玩',voted_up=True)
            self.run_collect(folder,[Response([r],'same'),Response([r],'same')],3)
            state=json.loads((Path(folder)/'data/reviews/pilot-2026-11-14/manifest.json').read_text())
            self.assertEqual(state['games']['1']['count'],1)
            self.assertIn('Cursor stalled',state['games']['1']['last_error'])

    def test_mixed_and_foreign_only_pages_advance_without_saving_foreign_reviews(self):
        with tempfile.TemporaryDirectory() as folder:
            r=lambda i,lang:dict(recommendationid=str(i),language=lang,review='text',voted_up=True)
            calls=self.run_collect(folder,[Response([r(1,'schinese'),r(2,'japanese')],'a'),
                Response([r(3,'english')],'b'),Response([r(4,'schinese')],'c')],2)
            self.assertEqual([json.loads(c.kwargs['params']['input_json'])['cursor'] for c in calls],['*','a','b'])
            data=Path(folder)/'data/reviews/pilot-2026-11-14'
            rows=[json.loads(line) for line in (data/'1.jsonl').read_text().split('\n') if line]
            self.assertEqual([r['recommendationid'] for r in rows],['1','4'])
            state=json.loads((data/'manifest.json').read_text())
            self.assertEqual(state['requests'][0]['excluded_languages'],{'japanese':1})

    def test_confirmed_omitted_empty_list_marks_exhausted(self):
        with tempfile.TemporaryDirectory() as folder:
            response=Response()
            response.headers['X-eresult']='1'
            response.json=lambda:{'response':{'query_summary':{'num_reviews':0},'cursor':'end','total_matching':0}}
            self.run_collect(folder,[response],100)
            state=json.loads((Path(folder)/'data/reviews/pilot-2026-11-14/manifest.json').read_text())
            self.assertTrue(state['games']['1']['exhausted'])
            self.assertFalse(state['halted'])

    def test_missing_list_without_success_evidence_is_not_exhaustion(self):
        for body,headers in [({'response':{}},{'X-eresult':'1'}),
            ({'response':{'query_summary':{'num_reviews':0},'cursor':'end','total_matching':0}},{}),
            ({'response':{'reviews':[]}},{'X-eresult':'2'})]:
            with self.subTest(body=body,headers=headers),self.assertRaises(ValueError):
                collector.review_page(body,headers,['schinese'])

if __name__=='__main__':
    unittest.main()

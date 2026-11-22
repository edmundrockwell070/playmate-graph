import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from review_on_demand import ReviewJobs, SteamClient, Unavailable, atomic


class Queue:
    def __init__(self):
        self.calls = []
    def submit(self, *args):
        self.calls.append(args)
    def run(self):
        fn, *args = self.calls.pop(0)
        fn(*args)


class Client:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []
    def fetch(self, url, params):
        self.calls.append((url, params))
        result = self.pages.pop(0)
        if isinstance(result, Exception):
            raise result
        return result, {'X-eresult':'1'}


def page(rows, cursor='next'):
    return {'response':{'reviews':rows,'cursor':cursor}}


def review(i, language='schinese'):
    return dict(recommendationid=str(i), language=language, review='剧情很好，但是优化太差',
                voted_up=False, timestamp_created=1700000000,
                author={'steamid':'must-not-save', 'playtime_at_review':60})


CATALOG = {'1': {'appid':'1', 'name':'测试游戏'}}


class DemandTests(unittest.TestCase):
    def test_duplicate_submit_single_job_analysis_and_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = Queue()
            client = Client([page([review(1),review(2,'japanese')]), page([],'end')])
            jobs = ReviewJobs(folder, client, queue)
            jobs.submit('1', CATALOG)
            jobs.submit('1', CATALOG)
            self.assertEqual(len(queue.calls),1)
            queue.run()
            self.assertEqual(jobs.status('1')['state'],'complete')
            result = jobs.result('1')
            self.assertEqual(result['audit']['unique_reviews'],1)
            self.assertTrue(result['games'][0]['reasons']['items'])
            raw = (jobs.folder/'1/reviews.jsonl').read_text(encoding='utf-8')
            self.assertNotIn('must-not-save', raw)
            self.assertNotIn('japanese', raw)
            self.assertTrue(jobs.submit('1', CATALOG)['cached'])
            self.assertEqual(len(client.calls),2)
            self.assertEqual(len(queue.calls),0)

    def test_restart_resumes_from_saved_cursor_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue()
            jobs=ReviewJobs(folder,Client([page([review(1)],'saved'),Unavailable('offline',100)]),queue)
            jobs.submit('1',CATALOG); queue.run()
            self.assertEqual(jobs.status('1')['state'],'paused')
            # Simulate shutdown while a retry had been queued.
            jobs._save(jobs.jobs['1'],state='collecting')
            client=Client([page([review(1),review(2)],'last'), page([],'end')])
            restored=ReviewJobs(folder,client,queue)
            self.assertEqual(restored.status('1')['state'],'interrupted')
            restored.submit('1',CATALOG); queue.run()
            self.assertEqual(json.loads(client.calls[0][1]['input_json'])['cursor'],'saved')
            self.assertEqual(restored.result('1')['audit']['unique_reviews'],2)

    def test_empty_success_and_invalid_response_are_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue()
            empty={'response':{'query_summary':{'num_reviews':0},'cursor':'end','total_matching':0}}
            jobs=ReviewJobs(folder,Client([empty]),queue)
            jobs.submit('1',CATALOG); queue.run()
            self.assertEqual(jobs.status('1')['state'],'empty')
            self.assertIsNone(jobs.result('1'))
            jobs.submit('1',CATALOG)
            self.assertEqual(len(queue.calls),0)
        with tempfile.TemporaryDirectory() as folder:
            jobs=ReviewJobs(folder,Client([{'response':{}}]),queue)
            jobs.submit('1',CATALOG); queue.run()
            self.assertEqual(jobs.status('1')['state'],'failed')

    def test_unknown_identity_rejected_and_queue_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            jobs=ReviewJobs(folder,Client([]),Queue())
            with self.assertRaises(ValueError): jobs.submit('../1',CATALOG)
            with self.assertRaises(ValueError): jobs.submit('2',CATALOG)
            catalog={str(i):{'name':str(i)} for i in range(1,12)}
            for i in range(1,11): jobs.submit(str(i),catalog)
            with self.assertRaises(Unavailable): jobs.submit('11',catalog)

    def test_online_search_then_non_catalog_game_and_cached_search(self):
        with tempfile.TemporaryDirectory() as folder:
            queue=Queue()
            client=Client([{'items':[{'id':2,'name':'New Game'}]},
                {'2':{'success':True,'data':{'type':'game','name':'New Game'}}},page([review(1)]),page([])])
            jobs=ReviewJobs(folder,client,queue)
            self.assertEqual(jobs.search('New Game',[])['items'][0]['appid'],'2')
            jobs.search('New Game',[])
            self.assertEqual(len(client.calls),1)
            jobs.submit('2',{}); queue.run()
            self.assertEqual(jobs.status('2')['state'],'complete')
            restored=ReviewJobs(folder,Client([]),Queue())
            self.assertTrue(restored.search('New Game',[])['items'][0]['has_analysis'])

    def test_network_cooldown_survives_new_client(self):
        from urllib.error import HTTPError
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'network.json'
            client=SteamClient(path)
            with patch.object(client.opener,'open',side_effect=HTTPError('https://example.invalid',429,'limited',{'Retry-After':'120'},None)),patch('review_on_demand.time.sleep'):
                with self.assertRaises(Unavailable): client.fetch('https://example.invalid',{})
            fresh=SteamClient(path)
            with patch.object(fresh.opener,'open') as opening:
                with self.assertRaises(Unavailable): fresh.fetch('https://example.invalid',{})
                opening.assert_not_called()

    def test_windows_transport_preserves_rate_limit_cooldown(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder,patch.dict('os.environ',{'PLAYMATE_REVIEW_WINDOWS_PYTHON':'windows-python','PLAYMATE_REVIEW_PROXY':'http://127.0.0.1:7890'}):
            path=Path(folder)/'network.json'
            client=SteamClient(path)
            result=SimpleNamespace(stdout=json.dumps({'status':429,'headers':{'Retry-After':'180'}}))
            with patch('review_on_demand.subprocess.run',return_value=result) as run:
                with self.assertRaises(Unavailable): client.fetch('https://store.steampowered.com/api/appdetails',{'appids':1})
            self.assertEqual(json.loads(path.read_text())['status'],429)
            self.assertEqual(run.call_args.args[0][0],'windows-python')

    def test_windows_transport_returns_successful_response(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder,patch.dict('os.environ',{'PLAYMATE_REVIEW_WINDOWS_PYTHON':'windows-python'}):
            client=SteamClient(Path(folder)/'network.json')
            result=SimpleNamespace(stdout=json.dumps({'status':200,'headers':{'X-eresult':'1'},'body':page([])}))
            with patch('review_on_demand.subprocess.run',return_value=result):
                body,headers=client.fetch('https://store.steampowered.com/api/appdetails',{})
            self.assertEqual(body,page([]))
            self.assertEqual(headers['X-eresult'],'1')


if __name__ == '__main__': unittest.main()

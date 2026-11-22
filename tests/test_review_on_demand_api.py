import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except ImportError:
    raise unittest.SkipTest('API tests require FastAPI and httpx')

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import review_analysis
from review_on_demand import ReviewJobs, atomic


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.executor=Mock()
        self.jobs=ReviewJobs(self.temp.name,client=Mock(),executor=self.executor)
        app=FastAPI()
        app.include_router(review_analysis.router)
        self.client=TestClient(app)
        self.addCleanup(self.client.close)
        p=patch.object(review_analysis,'get_jobs',return_value=self.jobs)
        p.start(); self.addCleanup(p.stop)
        self.service=Mock(games={'1':{'appid':'1','name':'测试'}})
        self.service.search.return_value=[{'appid':'1','name':'测试'}]
        p=patch('service.get_service',return_value=self.service)
        p.start(); self.addCleanup(p.stop)

    def test_search_submit_poll_and_duplicate_share_one_job(self):
        result=self.client.get('/api/review-analysis/search',params={'q':'测试'})
        self.assertEqual(result.status_code,200)
        self.assertFalse(result.json()['data']['items'][0]['has_analysis'])
        for _ in range(2):
            result=self.client.post('/api/review-analysis/jobs',json={'appid':'1'})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['data']['state'],'queued')
        self.executor.submit.assert_called_once()
        self.assertEqual(self.client.get('/api/review-analysis/jobs/1').json()['data']['state'],'queued')
        self.assertEqual(self.client.get('/api/review-analysis/result/1').status_code,404)

    def test_existing_result_bypasses_worker_and_retains_game_name(self):
        atomic(self.jobs.outputs/'1.json',{'games':[{'appid':'1','name':'测试','sample_rows':3}]})
        response=self.client.post('/api/review-analysis/jobs',json={'appid':'1'})
        self.assertTrue(response.json()['data']['cached'])
        self.executor.submit.assert_not_called()
        self.assertEqual(self.client.get('/api/review-analysis/result/1').json()['data']['games'][0]['name'],'测试')

    def test_input_validation_and_cross_origin_rejection(self):
        self.assertEqual(self.client.post('/api/review-analysis/jobs',json={'appid':'../1'}).status_code,422)
        self.assertEqual(self.client.post('/api/review-analysis/jobs',json={'appid':'1'},headers={'Origin':'https://elsewhere.invalid'}).status_code,403)
        self.assertEqual(self.client.post('/api/review-analysis/jobs',json={'appid':'999'}).status_code,400)
        self.assertEqual(self.client.get('/api/review-analysis/jobs/999').status_code,404)

    def test_nlp_snapshot_present_missing_and_invalid(self):
        snapshot=Path(self.temp.name)/'data/out/review_analysis/summary.json'
        with patch.object(review_analysis,'SNAPSHOT',snapshot):
            self.assertEqual(self.client.get('/api/review-analysis/nlp/1').status_code,404)
            atomic(snapshot.parent.parent/'review_nlp/1.json',{'appid':'1','schema_version':1})
            self.assertEqual(self.client.get('/api/review-analysis/nlp/1').json()['data']['appid'],'1')
            self.assertEqual(self.client.get('/api/review-analysis/nlp/invalid').status_code,400)


if __name__=='__main__': unittest.main()

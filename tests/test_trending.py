import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

os.environ['DATA_MODE'] = 'local'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'spark'))

from fastapi.testclient import TestClient
from app import app
from trending import SimulatedTrendBoard, TICK_SECONDS, WINDOW_TICKS
from trending import simulated_counts
from trend_event_producer import write_tick


class TrendBoardTests(unittest.TestCase):
    def setUp(self):
        self.board = SimulatedTrendBoard({
            '10': {'name': 'Game A', 'ccu': '500', 'review_total': '1000'},
            '20': {'name': 'Game B', 'ccu': '50', 'review_total': '200'},
            '30': {'name': 'Game C', 'ccu': '0', 'review_total': '0'},
        })

    def test_stable_tick_and_sliding_window(self):
        first = self.board.snapshot(now=1000)
        self.assertEqual(first, self.board.snapshot(now=1001))
        self.assertTrue(first['simulation'])
        self.assertEqual(first['covered_games'], 3)
        self.assertEqual(first['window_seconds'], TICK_SECONDS * WINDOW_TICKS)
        self.assertEqual(len(self.board._buckets), WINDOW_TICKS)
        self.assertEqual([x['rank'] for x in first['items']], [1, 2, 3])
        for item in first['items']:
            self.assertEqual(item['heat'], item['simulated_views']
                             + 3 * item['simulated_wishlists'] + 5 * item['simulated_plays'])
            self.assertEqual(item['heat'], sum(item['trend']))
            self.assertEqual(len(item['trend']), WINDOW_TICKS)
        later = self.board.snapshot(now=1000 + TICK_SECONDS)
        self.assertNotEqual(first['as_of'], later['as_of'])
        self.assertEqual(len(self.board._buckets), WINDOW_TICKS)
        for item in later['items']:
            self.assertEqual(item['rank_change'], item['previous_rank'] - item['rank'])
            self.assertGreaterEqual(item['simulated_views'], 0)

    def test_long_idle_resets_to_bounded_window(self):
        self.board.snapshot(now=1000)
        result = self.board.snapshot(now=1000 + 600)
        self.assertEqual(len(self.board._buckets), WINDOW_TICKS)
        self.assertEqual(result['simulated_events'],
                         sum(sum(values) for values in self.board._totals.values()))
        self.assertTrue(all(sum(values) >= 0 for values in self.board._totals.values()))


class TrendApiTests(unittest.TestCase):
    def test_explicit_simulation_and_limit_validation(self):
        client = TestClient(app)
        response = client.get('/api/trending?limit=2')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        payload = response.json()
        self.assertEqual(payload['meta']['data_kind'], 'simulated')
        self.assertTrue(payload['data']['simulation'])
        self.assertEqual(len(payload['data']['items']), 2)
        for bad in (0, 51):
            self.assertEqual(client.get('/api/trending', params={'limit': bad}).status_code, 422)

    def test_spark_snapshot_is_optional_and_explicit(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'latest.json'
            with patch.dict(os.environ, {'TRENDING_SPARK_SNAPSHOT': str(path)}):
                self.assertEqual(client.get('/api/trending/spark').status_code, 503)
                snapshot = {
                    'simulation': True, 'engine': 'spark_structured_streaming',
                    'as_of': datetime.now(timezone.utc).isoformat(),
                    'items': [{'appid': '1'}, {'appid': '2'}],
                }
                path.write_text(json.dumps(snapshot), encoding='utf-8')
                response = client.get('/api/trending/spark?limit=1')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.assertEqual(response.json()['meta']['engine'], 'spark_structured_streaming')
                self.assertEqual(len(response.json()['data']['items']), 1)
                snapshot['as_of'] = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
                path.write_text(json.dumps(snapshot), encoding='utf-8')
                self.assertEqual(client.get('/api/trending/spark').status_code, 503)

    def test_spark_snapshot_rejects_unmarked_data(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'latest.json'
            path.write_text(json.dumps({'simulation': False, 'engine': 'spark_structured_streaming',
                                        'as_of': datetime.now(timezone.utc).isoformat(), 'items': []}),
                            encoding='utf-8')
            with patch.dict(os.environ, {'TRENDING_SPARK_SNAPSHOT': str(path)}):
                self.assertEqual(client.get('/api/trending/spark').status_code, 503)


class TrendProducerTests(unittest.TestCase):
    def test_atomic_tick_file_and_idempotent_restart(self):
        games = SimulatedTrendBoard({
            '10': {'name': 'Game A', 'ccu': '500', 'review_total': '1000'},
            '20': {'name': 'Game B', 'ccu': '50', 'review_total': '200'},
        }).games
        with tempfile.TemporaryDirectory() as folder:
            path, created = write_tick(games, 200, folder)
            self.assertTrue(created)
            rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['event_epoch'], 200 * TICK_SECONDS)
            self.assertEqual(tuple(rows[0][key] for key in (
                'simulated_views', 'simulated_wishlists', 'simulated_plays')),
                simulated_counts(games[0], 200))
            self.assertEqual(write_tick(games, 200, folder), (path, False))
            self.assertEqual(len(list(Path(folder).iterdir())), 1)


if __name__ == '__main__':
    unittest.main()

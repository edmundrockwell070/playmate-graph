"""Run: .venv/Scripts/python.exe -m unittest discover -s tests -v"""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

os.environ['DATA_MODE'] = 'local'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from service import RecommendService, get_service
from app import app
from fastapi.testclient import TestClient


class TeamRankingTests(unittest.TestCase):
    def setUp(self):
        self.svc = RecommendService.__new__(RecommendService)
        self.svc.games = {}
        def game(gid, tags, multiplayer=1):
            self.svc.games[gid] = {'appid': gid, 'name': gid,
                                   'tags_list': tags, 'multiplayer': multiplayer}
        game('specialist', ['a'])
        game('balanced', ['a', 'b', 'c'])
        game('solo', [], 0)
        libs = {}
        self.ids = ['synthetic-u00000', 'synthetic-u00001', 'synthetic-u00002']
        for i, uid in enumerate(self.ids):
            libs[uid] = {'specialist', 'balanced', 'solo'}
            for n in range(20):
                gid = f'extra-{i}-{n}'
                game(gid, ['a' if i < 2 else 'b'], multiplayer=0)
                libs[uid].add(gid)
        game('one-owner', ['a', 'd'])
        libs[self.ids[0]].add('one-owner')
        game('two-owners', ['b'])
        for uid in self.ids[:2]:
            libs[uid].add('two-owners')
        game('new-to-team', ['a', 'b'])
        game('unrelated', ['unrelated-tag'])
        game('unshared', ['a'])
        libs['synthetic-empty'] = {'unshared'}
        libs['synthetic-no-profile'] = set()
        libs['synthetic-no-profile-2'] = set()
        self.svc.src = SimpleNamespace(users=lambda: list(libs), user_games=libs)
        self.svc.tag_df = {}
        self.svc.n_games = len(self.svc.games)

    def test_catalog_search_includes_every_ownership_count(self):
        r = self.svc.recommend_for_team(self.ids, 'least_misery')
        self.assertEqual(r['common_games'], 3)
        by_game = {x['appid']: x for x in r['items']}
        self.assertEqual(
            {gid: by_game[gid]['owner_count'] for gid in ('new-to-team','one-owner','two-owners','balanced')},
            {'new-to-team':0,'one-owner':1,'two-owners':2,'balanced':3})
        self.assertEqual([m['user_id'] for m in by_game['two-owners']['members'] if m['owned']], self.ids[:2])
        self.assertEqual(r['items'][0]['appid'], 'new-to-team')
        self.assertEqual(set(by_game['new-to-team']['team_tags']), {'a', 'b'})
        self.assertNotIn('unrelated', by_game)
        self.assertNotIn('solo', by_game)
        self.assertFalse(any(gid.startswith('extra-') for gid in by_game))

    def test_ownership_filter_is_optional_and_exact(self):
        for scope, expected in [('partial', {1,2}), ('all_owned', {3}), ('none', {0})]:
            with self.subTest(scope=scope):
                r = self.svc.recommend_for_team(self.ids, ownership=scope)
                self.assertEqual({x['owner_count'] for x in r['items']}, expected)

    def test_strategies_change_ranking(self):
        average = self.svc.recommend_for_team(self.ids, 'average', ownership='all_owned')
        fair = self.svc.recommend_for_team(self.ids, 'least_misery', ownership='all_owned')
        self.assertEqual(average['items'][0]['appid'], 'specialist')
        self.assertEqual(fair['items'][0]['appid'], 'balanced')
        for item in fair['items']:
            self.assertEqual(item['score'], min(x['score'] for x in item['members']))

    def test_no_common_owned_games_can_still_produce_recommendations(self):
        r = self.svc.recommend_for_team([self.ids[0], 'synthetic-empty'])
        self.assertEqual(r['common_games'], 0)
        items = {x['appid']: x for x in r['items']}
        self.assertEqual(items['unshared']['owner_count'], 1)
        self.assertEqual(items['new-to-team']['owner_count'], 0)

    def test_unknown_preferences_do_not_count_as_dislike(self):
        r = self.svc.recommend_for_team([self.ids[0], 'synthetic-no-profile'], 'least_misery')
        self.assertEqual(r['profile_count'], 1)
        self.assertEqual(r['team_tags'], [])
        for item in r['items']:
            members = {member['user_id']: member for member in item['members']}
            self.assertIsNone(members['synthetic-no-profile']['score'])
            self.assertEqual(item['min_score'], members[self.ids[0]]['score'])
        empty = self.svc.recommend_for_team(['synthetic-no-profile', 'synthetic-no-profile-2'])
        self.assertEqual(empty['items'], [])

    def test_invalid_selection(self):
        for ids in [[], self.ids[:1], [self.ids[0]] * 2, self.ids * 2]:
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.svc.recommend_for_team(ids)
        with self.assertRaises(LookupError):
            self.svc.recommend_for_team([self.ids[0], 'synthetic-missing'])

    def test_order_invariance_and_topk(self):
        self.assertEqual(self.svc.recommend_for_team(self.ids),
                         self.svc.recommend_for_team(self.ids[::-1]))
        self.assertEqual(len(self.svc.recommend_for_team(self.ids, topk=1)['items']), 1)

    def test_missing_tags_and_callable_source(self):
        self.svc.games['balanced']['tags_list'] = []
        libs = self.svc.src.user_games
        self.svc.src.user_games = lambda uid: libs[uid]
        result = self.svc.recommend_for_team(self.ids)
        self.assertNotIn('balanced', [x['appid'] for x in result['items']])
        self.assertTrue(result['items'])


class TeamApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.players = cls.client.get('/api/team/players').json()['data']

    def test_player_profiles_and_examples(self):
        self.assertEqual(len(self.players['players']), 800)
        self.assertEqual(len(self.players['examples']), 3)
        for example in self.players['examples']:
            for strategy in ['average', 'least_misery']:
                r = self.client.get('/api/recommend/team', params={
                    'user_ids': ','.join(example['user_ids']), 'strategy': strategy})
                self.assertEqual(r.status_code, 200)
                d = r.json()['data']
                self.assertGreater(d['candidate_count'], 0)
                svc = get_service()
                for item in d['items']:
                    self.assertTrue(item['coop'] or item['multiplayer'])
                    self.assertEqual(len(item['members']), len(example['user_ids']))
                    for member in item['members']:
                        self.assertEqual(member['owned'], item['appid'] in svc._user_library(member['user_id']))
                    self.assertEqual(item['owner_count'], sum(member['owned'] for member in item['members']))

    def test_search_catalog_for_titles_nobody_owns(self):
        ids = ','.join(self.players['examples'][1]['user_ids'])
        r = self.client.get('/api/recommend/team', params={'user_ids': ids, 'ownership': 'none'})
        self.assertEqual(r.status_code, 200)
        data = r.json()['data']
        self.assertTrue(data['team_tags'])
        self.assertTrue(data['items'])
        self.assertTrue(all(item['owner_count'] == 0 for item in data['items']))

    def test_api_validation(self):
        ids = ','.join(self.players['examples'][0]['user_ids'])
        cases = [({}, 422), ({'user_ids': 'synthetic-u00000'}, 400),
                 ({'user_ids': 'synthetic-u00000,synthetic-u00000'}, 400),
                 ({'user_ids': 'synthetic-u00000,synthetic-missing'}, 404),
                 ({'user_ids': ids, 'strategy': 'wrong'}, 422),
                 ({'user_ids': ids, 'ownership': 'wrong'}, 422),
                 ({'user_ids': ids, 'topk': 51}, 422),
                 ({'user_ids': ids + ','}, 404)]
        for params, code in cases:
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/api/recommend/team', params=params).status_code, code)

    def test_existing_routes_and_page(self):
        for path in ['/', '/api/health', '/api/overview', '/api/users',
                     '/api/recommend/game/252490', '/api/graph/252490',
                     '/api/match/synthetic-u00000']:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.assertIn('id="v-team"', self.client.get('/').text)


if __name__ == '__main__':
    unittest.main()

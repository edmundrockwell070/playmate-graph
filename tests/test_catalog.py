import unittest
from test_team import app, TestClient
from catalog import GameCatalog, price_of


class CatalogTests(unittest.TestCase):
    def setUp(self):
        games = {}
        for gid, price, free, genres in [('a', 0, 0, ['Action','RPG']), ('b', 10, 0, ['Action']),
                                        ('c', 30, 0, ['RPG']), ('d', None, 0, ['Action']),
                                        ('e', None, 1, ['RPG']), ('f', -1, 0, ['Action'])]:
            games[gid] = dict(appid=gid, name=gid, price_usd=price, is_free=free,
                              genres_list=genres, tags_list=[], coop=int(gid=='b'),
                              multiplayer=0, review_total=10, positive_rate=None)
        self.catalog = GameCatalog(games)

    def test_price_normalization(self):
        self.assertIsNone(price_of({'price_usd': float('nan')}))
        self.assertIsNone(price_of({'price_usd': -1}))
        self.assertEqual(price_of({'is_free':'1','price_usd':None}),0)
        free = self.catalog.search(price_mode='free')
        self.assertEqual({g['appid'] for g in free['items']},{'a','e'})

    def test_combined_filters_and_inclusive_boundaries(self):
        result = self.catalog.search(genre='Action', min_price=10, max_price=10, only_coop=True)
        self.assertEqual([g['appid'] for g in result['items']],['b'])
        self.assertEqual(self.catalog.search(genre='RPG', max_price=0)['total'],2)
        self.assertEqual(self.catalog.search(q='missing')['total'],0)

    def test_stats_not_limited_to_page(self):
        result = self.catalog.search(page_size=2)
        self.assertEqual(len(result['items']),2)
        self.assertEqual(result['total'],6)
        self.assertEqual(sum(b['count'] for b in result['stats']['price_bands']),6)
        self.assertEqual(result['stats']['average_price'],10)
        self.assertEqual(result['stats']['unknown_prices'],2)
        p2 = self.catalog.search(page=2,page_size=2)
        self.assertFalse({g['appid'] for g in result['items']} & {g['appid'] for g in p2['items']})

    def test_sort_unknown_last(self):
        for sort, prices in [('price_asc',[0,0,10,30,None,None]),('price_desc',[30,10,0,0,None,None])]:
            self.assertEqual([g['price_usd'] for g in self.catalog.search(sort=sort)['items']],prices)

    def test_invalid_range(self):
        for kwargs in [dict(min_price=20,max_price=10), dict(min_price=-1),
                       dict(price_mode='unknown',max_price=50)]:
            with self.assertRaises(ValueError):
                self.catalog.search(**kwargs)

    def test_api(self):
        c=TestClient(app)
        self.assertEqual(c.get('/api/catalog/facets').status_code,200)
        r=c.get('/api/catalog/search',params={'genre':'Action','max_price':20,'only_coop':True})
        self.assertEqual(r.status_code,200)
        for g in r.json()['data']['items']:
            self.assertIn('Action',g['genres'])
            self.assertLessEqual(g['price_usd'],20)
            self.assertTrue(g['coop'] or g['multiplayer'])
        for params, status in [({'min_price':30,'max_price':10},400),({'min_price':-1},422),
                               ({'page':0},422),({'sort':'invalid'},422),({'max_price':'nan'},422)]:
            self.assertEqual(c.get('/api/catalog/search',params=params).status_code,status)


if __name__ == '__main__':
    unittest.main()

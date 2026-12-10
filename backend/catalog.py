"""在 MR1 清洗结果上构建类型倒排、价格有序索引和筛选聚合。"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import math

from search_terms import chinese_name, match_rank, normalize_text, search_keys


def price_of(game):
    if str(game.get('is_free', 0)).lower() in ('1', 'true'):
        return 0.0
    try:
        price = float(game.get('price_usd'))
        return price if math.isfinite(price) and price >= 0 else None
    except (TypeError, ValueError):
        return None


def price_band(price):
    if price is None:
        return '价格未知'
    if price == 0:
        return '免费'
    if price <= 10:
        return '0–10 USD（不含 0）'
    if price <= 30:
        return '10–30 USD'
    if price <= 60:
        return '30–60 USD'
    return '60 USD 以上'


class GameCatalog:
    def __init__(self, games):
        self.games = games
        self.genres = defaultdict(set)
        self.prices = {gid: price_of(g) for gid, g in games.items()}
        self.coop = set()
        for gid, game in games.items():
            for genre in set(game['genres_list']):
                self.genres[genre].add(gid)
            if game.get('coop') or game.get('multiplayer'):
                self.coop.add(gid)
        self.price_index = sorted((p, gid) for gid, p in self.prices.items() if p is not None)
        self.price_values = [p for p, _ in self.price_index]

    def facets(self):
        return {'genres': [{'name': name, 'count': len(ids)}
                           for name, ids in sorted(self.genres.items())],
                'total': len(self.games), 'currency': 'USD'}

    def search(self, q='', genre='', min_price=None, max_price=None,
               price_mode='all', only_coop=False, sort='popular', page=1, page_size=12):
        for value in (min_price, max_price):
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError('价格必须是大于或等于 0 的有限数字')
        if min_price is not None and max_price is not None and min_price > max_price:
            raise ValueError('最低价格不能高于最高价格')
        if price_mode not in ('all', 'free', 'paid', 'unknown'):
            raise ValueError('无效价格类型')
        if price_mode == 'unknown' and (min_price is not None or max_price is not None):
            raise ValueError('查询未知价格时不能设置价格区间')
        if sort not in ('popular', 'price_asc', 'price_desc', 'rating'):
            raise ValueError('无效排序方式')
        if page < 1 or not 1 <= page_size <= 50:
            raise ValueError('无效分页参数')
        ids = set(self.genres.get(genre, set())) if genre else set(self.games)
        if only_coop:
            ids &= self.coop
        if min_price is not None or max_price is not None:
            left = bisect_left(self.price_values, min_price if min_price is not None else 0)
            right = bisect_right(self.price_values, max_price if max_price is not None else math.inf)
            ids &= {gid for _, gid in self.price_index[left:right]}
        if price_mode != 'all':
            ids = {gid for gid in ids if (
                (price_mode == 'free' and self.prices[gid] == 0) or
                (price_mode == 'paid' and self.prices[gid] is not None and self.prices[gid] > 0) or
                (price_mode == 'unknown' and self.prices[gid] is None))}
        words = normalize_text(q).split()
        if words:
            ids = {gid for gid in ids
                   if match_rank(words, search_keys(gid, self.games[gid]['name'])) is not None}
        rows = [self.games[gid] for gid in ids]
        if sort.startswith('price_'):
            rows.sort(key=lambda g: (self.prices[g['appid']] is None,
                                    (self.prices[g['appid']] or 0) * (-1 if sort == 'price_desc' else 1), g['appid']))
        elif sort == 'rating':
            rows.sort(key=lambda g: (g.get('positive_rate') is None, -(g.get('positive_rate') or 0),
                                    -g.get('review_total', 0), g['appid']))
        else:
            rows.sort(key=lambda g: (-g.get('review_total', 0), g['appid']))
        stats = self.aggregate(rows)
        items = []
        for game in rows[(page-1)*page_size:page*page_size]:
            item = {k: game.get(k) for k in ('appid', 'name', 'positive_rate', 'review_total', 'coop', 'multiplayer')}
            item.update(name_zh=chinese_name(game['appid']), price_usd=self.prices[game['appid']],
                        genres=game['genres_list'], tags=game['tags_list'][:6])
            items.append(item)
        return {'items': items, 'total': len(rows), 'page': page,
                'pages': math.ceil(len(rows)/page_size), 'page_size': page_size,
                'stats': stats, 'currency': 'USD'}

    def aggregate(self, rows):
        prices = [self.prices[g['appid']] for g in rows if self.prices[g['appid']] is not None]
        bands = Counter(price_band(self.prices[g['appid']]) for g in rows)
        genres = Counter(t for g in rows for t in set(g['genres_list']))
        return {'known_prices': len(prices), 'unknown_prices': len(rows)-len(prices),
                'average_price': round(sum(prices)/len(prices), 2) if prices else None,
                'coop_games': sum(g['appid'] in self.coop for g in rows),
                'price_bands': [{'name': price_band(p), 'count': bands[price_band(p)]}
                                for p in (0, 10, 30, 60, 61, None)],
                'genres': [{'name': name, 'count': n} for name, n in sorted(genres.items(), key=lambda x: (-x[1], x[0]))]}

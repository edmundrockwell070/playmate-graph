"""MR1 完成后运行，导出类型×价格段应用统计，不修改原始数据。"""
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from data_source import LocalSource
from catalog import GameCatalog, price_band


def main():
    source = ROOT / 'data/out/mr1_clean.tsv'
    catalog = GameCatalog(LocalSource().games)
    rows = []
    for genre, ids in sorted(catalog.genres.items()):
        for band in [price_band(p) for p in (0, 10, 30, 60, 61, None)]:
            games = [catalog.games[gid] for gid in sorted(ids) if price_band(catalog.prices[gid]) == band]
            if not games:
                continue
            stats = catalog.aggregate(games)
            rows.append({'genre': genre, 'price_band': band, 'game_count': len(games),
                         'known_prices': stats['known_prices'], 'average_price': stats['average_price'],
                         'coop_games': stats['coop_games']})
    output = ROOT / 'data/out/catalog_genre_price.csv'
    with output.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['genre','price_band','game_count','known_prices','average_price','coop_games'])
        writer.writeheader()
        writer.writerows(rows)
    payload = {'source': source.name, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
               'currency': 'USD', 'total_games': len(catalog.games),
               'summary': catalog.aggregate(list(catalog.games.values())), 'genre_price': rows}
    (output.parent / 'catalog_stats.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Exported {len(catalog.games)} games, {len(rows)} genre/price groups -> {output.name}')


if __name__ == '__main__':
    main()

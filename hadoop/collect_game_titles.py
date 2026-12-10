"""Refresh Chinese titles from Wikidata (CC0). Build dependency: opencc-python-reimplemented."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from opencc import OpenCC


ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = ("zh-cn", "zh-hans", "zh", "zh-tw", "zh-hant", "zh-hk")
SIMPLIFIED = OpenCC("t2s")
TRADITIONAL = OpenCC("s2t")

# Preferred local names and player nicknames supplement Wikidata's title variants.
COMMON_NAMES = {
    "10": ("反恐精英",),
    "730": ("反恐精英2", "CS2"),
    "570": ("刀塔2", "刀塔", "DOTA2"),
    "440": ("军团要塞2",),
    "550": ("求生之路2", "生存之旅2"),
    "620": ("传送门2",),
    "252490": ("腐蚀", "腐蚀生存"),
    "413150": ("星露谷物语", "星露谷物語"),
    "578080": ("绝地求生", "吃鸡"),
    "105600": ("泰拉瑞亚",),
    "359550": ("彩虹六号围攻", "彩六", "R6"),
    "1172470": ("Apex英雄", "Apex英雄大逃杀"),
    "2358720": ("黑神话：悟空", "黑猴"),
    "1245620": ("艾尔登法环", "老头环"),
    "553850": ("绝地潜兵2", "地狱潜者2"),
    "227300": ("欧洲卡车模拟2", "欧卡2"),
    "1091500": ("赛博朋克2077",),
    "292030": ("巫师3：狂猎", "巫师三", "巫师3"),
    "381210": ("黎明杀机",),
    "739630": ("恐鬼症",),
    "1086940": ("博德之门3", "博德之门三"),
    "1174180": ("荒野大镖客：救赎2", "荒野大镖客2", "大表哥2"),
    "346110": ("方舟：生存进化",),
    "322330": ("饥荒联机版", "联机饥荒"),
    "582010": ("怪物猎人：世界", "怪猎世界"),
    "367520": ("空洞骑士",),
    "1030300": ("空洞骑士：丝之歌",),
    "374320": ("黑暗之魂3", "黑魂3"),
    "1623730": ("幻兽帕鲁",),
    "108600": ("僵尸毁灭工程",),
    "289070": ("文明6", "文明六"),
    "1203220": ("永劫无间",),
    "814380": ("只狼：影逝二度",),
    "632360": ("雨中冒险2",),
    "990080": ("霍格沃茨之遗",),
    "892970": ("英灵神殿",),
    "1966720": ("致命公司",),
    "1145360": ("哈迪斯", "黑帝斯"),
    "255710": ("都市：天际线", "城市天际线"),
    "391540": ("传说之下",),
    "1426210": ("双人成行",),
    "728880": ("胡闹厨房2", "分手厨房2", "煮糊了2"),
    "1243830": ("胡闹厨房：全都好吃", "分手厨房全都好吃"),
    "2379780": ("小丑牌",),
    "646570": ("杀戮尖塔",),
    "2868840": ("杀戮尖塔2",),
    "945360": ("在我们之中", "太空狼人杀"),
    "548430": ("深岩银河",),
    "427520": ("异星工厂",),
    "294100": ("环世界", "边缘世界"),
    "1938090": ("使命召唤", "COD"),
    "230410": ("星际战甲", "战争框架"),
    "291550": ("英灵乱战",),
    "489830": ("上古卷轴5：天际特别版", "上古卷轴五", "老滚5"),
    "284160": ("车祸模拟器",),
    "2767030": ("漫威争锋",),
    "1118200": ("人类游乐场",),
    "518790": ("猎人：荒野的呼唤",),
    "1229490": ("究极神杀",),
    "2694490": ("流放之路2", "流亡黯道2"),
    "444200": ("坦克世界闪击战",),
    "2881650": ("内容警告",),
    "552500": ("战锤：末世鼠疫2",),
    "1145350": ("哈迪斯2", "黑帝斯2"),
    "219740": ("饥荒",),
    "2357570": ("守望先锋",),
    "3240220": ("侠盗猎车手5增强版", "给他爱5", "GTA5", "GTAV"),
}


def fetch_titles(appids):
    values = " ".join(f'"{appid}"' for appid in appids)
    langs = ", ".join(f'"{lang}"' for lang in LANGUAGES)
    query = f"""
        SELECT DISTINCT ?id ?name WHERE {{
          VALUES ?id {{ {values} }}
          ?game wdt:P1733 ?id; rdfs:label ?name.
          FILTER(LANG(?name) IN ({langs}))
        }}
    """
    url = "https://query.wikidata.org/sparql?" + urlencode({"query": query, "format": "json"})
    request = Request(url, headers={"User-Agent": "PlayMateGraph/1.0 (Steam game title index)"})
    for attempt in range(4):
        try:
            with urlopen(request, timeout=75) as response:
                rows = json.load(response)["results"]["bindings"]
            break
        except HTTPError as error:
            if error.code not in (429, 502, 503, 504) or attempt == 3:
                raise
            retry = error.headers.get("Retry-After", "")
            time.sleep(max(60, int(retry) if retry.isdigit() else 0))
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    titles = {}
    for row in sorted(rows, key=lambda r: (LANGUAGES.index(r["name"]["xml:lang"]), r["name"]["value"])):
        name = " ".join(row["name"]["value"].split())
        names = titles.setdefault(row["id"]["value"], [])
        if re.search(r"[\u3400-\u9fff]", name) and name not in names:
            names.append(name)
    return titles


def write_titles(stream, appids, titles):
    for appid in appids:
        variants = {}
        for title in (*COMMON_NAMES.get(appid, ()), *titles.get(appid, ())):
            for variant in (SIMPLIFIED.convert(title), title, TRADITIONAL.convert(title)):
                variants[variant] = None
        if variants:
            stream.write("\t".join([appid, *variants]) + "\n")


def main():
    catalog = ROOT / "data/out/mr1_clean.tsv"
    with catalog.open(encoding="utf-8") as stream:
        ids = sorted({line.split("\t", 1)[0] for line in stream}, key=int)
    output = ROOT / "backend/game_titles_zh.tsv"
    with TemporaryDirectory(dir=output.parent, prefix=".titles-") as staging:
        temporary = Path(staging) / output.name
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            for start in range(0, len(ids), 180):
                batch = ids[start:start + 180]
                titles = fetch_titles(batch)
                write_titles(stream, batch, titles)
                print(f"Read {start + len(batch)}/{len(ids)} games", flush=True)
                if start + len(batch) < len(ids):
                    time.sleep(3)
        temporary.replace(output)


if __name__ == "__main__":
    main()

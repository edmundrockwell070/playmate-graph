#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
service.py —— 推荐业务逻辑（三路信号融合 + 可解释路径）

核心设计：

  游戏推荐 = α·标签内容相似  +  β·图谱多跳相似  +  γ·热度/质量先验

  三路信号各自的角色：
    α 内容相似  —— 解决"新游戏没人玩过"的冷启动（纯内容，不需要交互数据）
    β 图谱相似  —— 利用 MR4 算好的 Top-K 邻居，速度快、可解释
    γ 质量先验  —— 压制"标签像但口碑烂"的游戏，避免推荐噪声

  可解释性：
    每条推荐都返回共享标签列表和一条图谱路径。
    这是纯 ALS 给不出的东西 —— 也是本项目相对官方案例的差异化价值。

  组队匹配：
    组队分 = 偏好相似 + 共同可联机游戏数 + 活跃度接近度
    硬过滤：交集游戏必须支持 Co-op / Multiplayer，
            否则"推荐了搭子但没游戏可一起玩"就是无效推荐。
"""
import math
from collections import Counter, defaultdict

from data_source import get_source
from catalog import GameCatalog
from ranking_artifacts import RankingArtifacts
from graph_communities import GraphCommunities
from search_terms import chinese_name, match_rank, normalize_text, search_keys

# 融合权重（由 spark/eval_ablation.py 的网格搜索定标，见 data/out/ablation.json）
#
# 网格搜索结论（80 用户 × 5,951 留出样本）：
#   α=0.65 β=0.35 γ=0.00 -> P@10=0.1212  NDCG@10=0.1668  ← 最优
#   α=0.45 β=0.40 γ=0.15 -> P@10=0.1162  NDCG@10=0.1613  ← 默认值
#
# γ 归零的原因：质量先验（好评率 + 评价数）本质是热门度代理，
# 它会系统性地把推荐往"大家都知道的好游戏"推，牺牲个性化命中率。
# 这是量化结论，不是拍脑袋 —— γ=0.6 时 NDCG 只有 0.1319。
ALPHA_CONTENT = 0.65
BETA_GRAPH = 0.35
GAMMA_QUALITY = 0.00

# 个性化融合为新功能的演示权重，尚未用真实用户反馈校准。
PERSONAL_WEIGHTS = {"als": 0.40, "content": 0.35,
                    "graph": 0.20, "pagerank": 0.05}
STEAM_LIBRARY_WEIGHTS = {"content": 0.52, "graph": 0.28, "popularity": 0.20}


def _review_popularity(review_total):
    """Log-scale catalog review counts, saturating at 50,000 reviews."""
    return min(1.0, math.log1p(max(0, review_total or 0)) / math.log1p(50000))

# 组队权重
W_PREF = 0.40
W_SHARED = 0.45
W_ACTIVE = 0.15


class RecommendService:
    def __init__(self):
        self.src = get_source()
        self.games = {g["appid"]: g for g in self.src.all_games()}
        self.tag_df = getattr(self.src, "tag_df", {}) or {}
        if callable(self.tag_df):
            self.tag_df = self.tag_df()
        self.n_games = max(1, len(self.games))
        self.catalog = GameCatalog(self.games)
        self.ranking = RankingArtifacts()
        self.communities = GraphCommunities(
            self.games, self.src.similar, self.ranking.pagerank)

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    def _idf(self, tag):
        """IDF 权重：越通用的标签权重越低，避免 'Action' 主导相似度"""
        df = self.tag_df.get(tag, 1)
        return math.log((self.n_games + 1) / (df + 1)) + 1.0

    def _weighted_jaccard(self, tags_a, tags_b):
        """
        加权 Jaccard（IDF 加权）：
            分子 = 共享标签的 IDF 权重和
            分母 = 全部标签的 IDF 权重并集
        比朴素 Jaccard 更能反映"小众口味一致"。
        """
        A, B = set(tags_a), set(tags_b)
        if not A or not B:
            return 0.0, []
        inter = A & B
        union = A | B
        num = sum(self._idf(t) for t in inter)
        den = sum(self._idf(t) for t in union)
        shared = sorted(inter, key=lambda t: -self._idf(t))
        return (num / den if den else 0.0), shared

    def _quality(self, g):
        """
        质量先验 0~1：
          好评率占 60%，评价数量（置信度）占 40%。
          评价数为 0 的新游戏给中性分 0.5，而不是 0 分 ——
          否则新游戏永远推不出来。
        """
        rate = g.get("positive_rate")
        n = g.get("review_total") or 0
        if rate is None:
            rate_score = 0.5
        else:
            rate_score = float(rate)
        # 用 log 平滑，避免评价数上万的 3A 完全碾压小众佳作
        conf = _review_popularity(n)
        return 0.6 * rate_score + 0.4 * conf

    # ------------------------------------------------------------------
    # 游戏推荐
    # ------------------------------------------------------------------
    def recommend_by_game(self, appid, topk=10):
        """
        以一款游戏为种子做推荐。
        三路信号：内容相似 + 图谱邻居 + 质量先验。
        """
        appid = str(appid)
        seed = self.games.get(appid)
        if not seed:
            return None

        seed_tags = seed["tags_list"]
        score = defaultdict(float)
        evidence = {}

        # --- α 内容相似：遍历同标签游戏（限制规模，避免全表） ---
        cand = Counter()
        for t in seed_tags:
            for cid in self.src.by_tag(t, limit=400):
                cand[cid["appid"]] += 1
        # 只看重叠度最高的候选，控制计算量
        top_cand = [cid for cid, _ in cand.most_common(300)]

        for cid in top_cand:
            if cid == appid:
                continue
            g = self.games.get(cid)
            if not g:
                continue
            sim, shared = self._weighted_jaccard(seed_tags, g["tags_list"])
            if sim <= 0:
                continue
            score[cid] += ALPHA_CONTENT * sim
            evidence[cid] = {"content": sim, "shared": shared[:6]}

        # --- β 图谱相似：直接取 MR4 预先算好的 Top-K 邻居 ---
        graph_hit = set()
        for g, common, jac in self.src.neighbors(appid, limit=15):
            cid = g["appid"]
            graph_hit.add(cid)
            score[cid] += BETA_GRAPH * jac
            ev = evidence.setdefault(cid, {"content": 0.0, "shared": []})
            ev["graph"] = jac
            ev["common"] = common

        # --- γ 质量先验 ---
        results = []
        for cid, s in score.items():
            g = self.games.get(cid)
            if not g:
                continue
            q = self._quality(g)
            total = s + GAMMA_QUALITY * q
            ev = evidence.get(cid, {})
            results.append({
                "appid": cid,
                "name": g["name"],
                "score": round(total, 4),
                "tags": g["tags_list"][:8],
                "shared_tags": ev.get("shared", [])[:6],
                "jaccard": round(ev.get("content", 0), 4),
                "graph_sim": round(ev.get("graph", 0), 4),
                "common_tags": ev.get("common", 0),
                "positive_rate": g.get("positive_rate"),
                "price_usd": g.get("price_usd"),
                "release_year": g.get("release_year"),
                "coop": g.get("coop", 0),
                "multiplayer": g.get("multiplayer", 0),
                "in_graph": cid in graph_hit,
                "reason": self._build_reason(seed, g, ev),
            })

        results.sort(key=lambda r: -r["score"])
        return {
            "seed": {
                "appid": appid,
                "name": seed["name"],
                "tags": seed_tags[:10],
                "genres": seed["genres_list"],
                "coop": seed.get("coop", 0),
            },
            "items": results[:topk],
            "explain": {
                "weights": {"content": ALPHA_CONTENT, "graph": BETA_GRAPH,
                            "quality": GAMMA_QUALITY},
                "path": self._graph_path(seed, results[:topk]),
            },
        }

    def recommend_for_user(self, user_id, topk=10):
        """Fuse Spark ALS candidates with preference, graph and PageRank signals."""
        user_id = str(user_id)
        library = self._user_library(user_id)
        if not library:
            return None

        als_rows = self.ranking.als.get(user_id, [])
        if not als_rows or not self.ranking.pagerank:
            raise RuntimeError("Spark ALS 或 GraphFrames 排序结果尚未生成")

        raw_als = {appid: score for _, appid, score in als_rows
                   if appid in self.games}
        if not raw_als:
            raise RuntimeError("Spark ALS 候选游戏与当前游戏目录不匹配")
        low, high = min(raw_als.values()), max(raw_als.values())
        span = high - low
        als_score = {appid: (score - low) / span if span > 0 else 1.0
                     for appid, score in raw_als.items()}

        result = self._rank_library(dict.fromkeys(library, 1), library, raw_als,
                                    als_score, PERSONAL_WEIGHTS, topk)
        result.update(user_id=user_id, owned_games=len(library))
        result["explain"].update(als_users=len(self.ranking.als),
                                 pagerank_vertices=len(self.ranking.pagerank),
                                 note="演示权重，尚未用真实用户反馈校准")
        return result

    def recommend_for_steam(self, steam_id, library, topk=10):
        matched = {aid: minutes for aid, minutes in library.items() if aid in self.games}
        if not matched:
            raise ValueError("你的游戏库与本站游戏目录暂无重合，暂时无法生成历史推荐。")
        seeds = {aid: math.log1p(minutes) for aid, minutes in matched.items() if minutes}
        use_playtime = bool(seeds)
        if not use_playtime:
            seeds = dict.fromkeys(matched, 1)
        result = self._rank_library(seeds, library, {}, {}, STEAM_LIBRARY_WEIGHTS, topk)
        result.update(user_id=steam_id, owned_games=len(library), matched_games=len(matched),
                      seed_games=len(seeds), use_playtime=use_playtime)
        return result

    def _rank_library(self, seeds, library, raw_als, als_score, weights, topk):
        tag_counts = Counter()
        for appid, weight in seeds.items():
            tag_counts.update(dict.fromkeys(set(self.games[appid]["tags_list"]), weight))
        preference = {tag: count * self._idf(tag)
                      for tag, count in tag_counts.items()}
        pref_norm = math.sqrt(sum(weight * weight
                                  for weight in preference.values()))

        graph_hits = {}
        for played_id in seeds:
            for appid, common, similarity in self.src.similar.get(played_id, []):
                if appid in library or appid not in self.games:
                    continue
                if similarity > graph_hits.get(appid, (0, "", 0))[0]:
                    graph_hits[appid] = (similarity, played_id, common)

        results = []
        candidates = raw_als.keys() | graph_hits.keys()
        if "als" not in weights:
            candidates.update(aid for aid, game in self.games.items()
                              if any(t in preference for t in game["tags_list"]))
        for appid in candidates.difference(library):
            game = self.games.get(appid)
            if not game:
                continue
            tags = set(game["tags_list"])
            tag_norm = math.sqrt(sum(self._idf(tag) ** 2 for tag in tags))
            content = (sum(preference.get(tag, 0.0) * self._idf(tag)
                           for tag in tags) / (pref_norm * tag_norm)
                       if pref_norm and tag_norm else 0.0)
            content = min(1.0, max(0.0, content))
            graph, via_id, common = graph_hits.get(appid, (0.0, "", 0))
            graph = min(1.0, max(0.0, graph))
            signals = {"content": content, "graph": graph}
            if "popularity" in weights:
                signals["popularity"] = _review_popularity(game.get("review_total"))
            if "als" in weights:
                signals.update(als=als_score.get(appid, 0.0),
                               pagerank=self.ranking.pagerank_score(appid))
            total = sum(weights[name] * value for name, value in signals.items())
            shared = sorted(tags & preference.keys(),
                            key=lambda tag: -preference[tag])[:5]
            reasons = []
            if appid in raw_als:
                reasons.append("Spark ALS 候选")
            if shared:
                reasons.append("偏好标签 " + "、".join(shared[:3]))
            if via_id:
                reasons.append("与你库中的《" + self.games[via_id]["name"] + "》相似")
            if signals.get("pagerank", 0) > 0.5:
                reasons.append("图谱核心度较高")
            results.append({
                "appid": appid,
                "name": game["name"],
                "score": round(total, 4),
                "signals": {name: round(value, 4)
                            for name, value in signals.items()},
                "als_raw": round(raw_als[appid], 4) if appid in raw_als else None,
                "pagerank_raw": round(self.ranking.pagerank.get(appid, 0.0), 4),
                "graph_via": via_id or None,
                "common_tags": common,
                "tags": game["tags_list"][:8],
                "shared_tags": shared,
                "review_total": game.get("review_total"),
                "positive_rate": game.get("positive_rate"),
                "price_usd": game.get("price_usd"),
                "release_year": game.get("release_year"),
                "coop": game.get("coop", 0),
                "multiplayer": game.get("multiplayer", 0),
                "reason": "；".join(reasons),
            })

        results.sort(key=lambda item: (-item["score"], item["appid"]))
        profile_tags = [tag for tag, _ in tag_counts.most_common(8)]
        return {
            "profile_tags": profile_tags,
            "candidate_count": len(results),
            "items": results[:topk],
            "explain": {"weights": weights},
        }

    def _build_reason(self, seed, g, ev):
        """生成人类可读的推荐理由（可解释性）"""
        parts = []
        shared = ev.get("shared", [])
        if shared:
            parts.append("共享标签 " + "、".join(shared[:3]))
        if ev.get("graph"):
            parts.append(f"图谱相似度 {ev['graph']:.2f}")
        if seed.get("coop") and g.get("coop"):
            parts.append("都支持合作游玩")
        if not parts:
            parts.append("标签相近")
        return "；".join(parts)

    def _graph_path(self, seed, items):
        """构造"种子 -> 共享标签 -> 推荐"的路径，用于前端图谱可视化"""
        nodes = [{"id": f"game:{seed['appid']}", "label": seed["name"],
                  "type": "seed", "size": 40}]
        edges = []
        seen_tags = set()
        for it in items[:8]:
            tag_key = None
            for t in it["shared_tags"][:2]:
                if t not in seen_tags:
                    seen_tags.add(t)
                    tag_key = t
                    break
            if tag_key:
                tid = f"tag:{tag_key}"
                nodes.append({"id": tid, "label": tag_key, "type": "tag", "size": 24})
                edges.append({"source": f"game:{seed['appid']}", "target": tid,
                              "label": "has_tag"})
                edges.append({"source": tid, "target": f"game:{it['appid']}",
                              "label": "has_tag"})
            else:
                edges.append({"source": f"game:{seed['appid']}",
                              "target": f"game:{it['appid']}", "label": "similar_to"})
            nodes.append({"id": f"game:{it['appid']}", "label": it["name"],
                          "type": "game", "size": 32, "score": it["score"]})
        return {"nodes": nodes, "edges": edges}

    def recommend_by_tags(self, tags, topk=10, only_coop=False):
        """
        按偏好标签推荐（冷启动场景：新用户没有游戏历史）。
        这就是"纯内容推荐"路径，不依赖任何交互数据。
        """
        tags = [t for t in tags if t]
        if not tags:
            return {"items": [], "tags": []}

        cand = Counter()
        for t in tags:
            for g in self.src.by_tag(t, limit=500):
                cand[g["appid"]] += 1

        results = []
        for cid, overlap in cand.items():
            g = self.games.get(cid)
            if not g:
                continue
            if only_coop and not (g.get("coop") or g.get("multiplayer")):
                continue

            sim, shared = self._weighted_jaccard(tags, g["tags_list"])
            q = self._quality(g)
            total = ALPHA_CONTENT * sim + GAMMA_QUALITY * q
            results.append({
                "appid": cid,
                "name": g["name"],
                "score": round(total, 4),
                "overlap": overlap,
                "shared_tags": shared[:6],
                "tags": g["tags_list"][:8],
                "positive_rate": g.get("positive_rate"),
                "price_usd": g.get("price_usd"),
                "release_year": g.get("release_year"),
                "coop": g.get("coop", 0),
                "multiplayer": g.get("multiplayer", 0),
            })

        results.sort(key=lambda r: (-r["score"], -r["overlap"]))
        return {"items": results[:topk], "tags": tags}

    # ------------------------------------------------------------------
    # 组队匹配
    # ------------------------------------------------------------------
    def _coop_ids(self, gids):
        return {gid for gid in gids
                if gid in self.games
                and (self.games[gid].get("coop") or self.games[gid].get("multiplayer"))}

    def _user_library(self, uid):
        libraries = getattr(self.src, "user_games", {})
        ids = libraries(uid) if callable(libraries) else libraries.get(uid, set())
        return set(ids) & self.games.keys()

    def _team_profile(self, uid):
        counts = Counter()
        library = self._user_library(uid)
        for gid in sorted(library):
            counts.update(set(self.games[gid]["tags_list"]))
        # IDF 降低通用标签的影响，频次代表游戏库中的偏好强度。
        vector = {tag: count * self._idf(tag) for tag, count in counts.items()}
        return library, vector

    @staticmethod
    def _player_name(uid):
        suffix = uid.removeprefix("synthetic-u")
        return f"虚拟玩家 {int(suffix) + 1:03d}" if suffix.isdigit() else uid

    def team_players(self):
        """复用现有合成用户，不修改交互数据；返回画像及可直接演示的队伍。"""
        users = sorted(u for u in self.src.users() if u.startswith("synthetic-"))
        players, owners, libraries = [], defaultdict(list), {}
        for uid in users:
            library, vector = self._team_profile(uid)
            coop = self._coop_ids(library)
            libraries[uid] = coop
            players.append({
                "user_id": uid, "name": self._player_name(uid),
                "source": "synthetic", "game_count": len(library),
                "coop_count": len(coop),
                "top_tags": sorted(vector, key=lambda t: (-vector[t], t))[:5],
            })
            for gid in sorted(coop):
                owners[gid].append(uid)
        examples, used = [], set()
        for gid in sorted(owners, key=lambda g: (-len(owners[g]), g)):
            if len(owners[gid]) < 4:
                continue
            # 从共同游戏出发，逐个挑选交集最多的队友，便于演示排序差异。
            team = [owners[gid][0]]
            shared = libraries[team[0]]
            while len(team) < len(examples) + 2:
                uid = min((u for u in owners[gid] if u not in team),
                          key=lambda u: (-len(shared & libraries[u]), u))
                team.append(uid)
                shared = shared & libraries[uid]
            if tuple(team) in used:
                continue
            used.add(tuple(team))
            examples.append({"name": self.games[gid]["name"] + " 同好队",
                             "user_ids": team})
            if len(examples) == 3:
                break
        return {"players": players, "examples": examples}

    def recommend_for_team(self, user_ids, strategy="average", topk=10, ownership="any"):
        """按团队偏好从目录推荐联机游戏，同时标注成员拥有情况。"""
        if not 2 <= len(user_ids) <= 4 or len(set(user_ids)) != len(user_ids):
            raise ValueError("请选择 2–4 名不同的虚拟玩家")
        if strategy not in ("average", "least_misery"):
            raise ValueError("不支持的排序策略")
        if not 1 <= topk <= 50:
            raise ValueError("推荐数量应为 1–50")
        if ownership not in ("any", "partial", "all_owned", "none"):
            raise ValueError("不支持的拥有情况筛选")
        known = set(self.src.users())
        if any(uid not in known or not uid.startswith("synthetic-") for uid in user_ids):
            raise LookupError("所选虚拟玩家不存在，请刷新玩家列表")

        profiles = {uid: self._team_profile(uid) for uid in sorted(user_ids)}
        common = set.intersection(*(library for library, _ in profiles.values()))
        # 对每位玩家先归一化，使游戏库较大的玩家不会主导共同标签。
        tag_strengths = defaultdict(list)
        for _, vector in profiles.values():
            if vector:
                norm = math.sqrt(sum(weight ** 2 for weight in vector.values()))
                for tag, weight in vector.items():
                    tag_strengths[tag].append(weight / norm)
        shared_tags = sorted(
            ((tag, len(weights), sum(weights)) for tag, weights in tag_strengths.items()
             if len(weights) >= 2),
            key=lambda entry: (-entry[1], -entry[2], entry[0]),
        )
        results = []
        for gid in self._coop_ids(self.games):
            g = self.games[gid]
            game_tags = set(g["tags_list"])
            if not game_tags.intersection(tag_strengths):
                continue
            owners = {uid for uid, (library, _) in profiles.items() if gid in library}
            owner_count = len(owners)
            if (ownership == "partial" and not 0 < owner_count < len(user_ids)
                    or ownership == "all_owned" and owner_count != len(user_ids)
                    or ownership == "none" and owner_count):
                continue
            game_vector = {tag: self._idf(tag) for tag in game_tags}
            members, scores = [], []
            for uid, (_, vector) in profiles.items():
                score = self._cosine_counter(vector, game_vector) if vector else None
                shared = sorted(set(vector) & game_vector.keys(),
                                key=lambda t: (-vector[t] * game_vector[t], t))[:3]
                if score is not None:
                    scores.append(score)
                members.append({"user_id": uid, "name": self._player_name(uid),
                                "score": None if score is None else round(score, 4),
                                "shared_tags": shared, "owned": uid in owners})
            average, minimum = sum(scores) / len(scores), min(scores)
            score = average if strategy == "average" else minimum
            matched = sum(value > 0 for value in scores)
            game_team_tags = [tag for tag, _, _ in shared_tags if tag in game_tags][:3]
            results.append({
                "appid": gid, "name": g["name"], "name_zh": g.get("name_zh"), "score": score,
                "average_score": average, "min_score": minimum,
                "members": members, "tags": g["tags_list"][:8],
                "coop": g.get("coop", 0), "multiplayer": g.get("multiplayer", 0),
                "positive_rate": g.get("positive_rate"),
                "owner_count": owner_count,
                "matched_member_count": matched,
                "team_tags": game_team_tags,
                "reason": ("共同偏好：" + " / ".join(game_team_tags) if game_team_tags
                           else f"游戏标签与 {matched} 名成员的偏好有关"),
            })
        results.sort(key=lambda x: (-x["score"], -x["average_score"], -x["owner_count"], x["appid"]))
        items = results[:topk]
        for item in items:
            for key in ("score", "average_score", "min_score"):
                item[key] = round(item[key], 4)
        return {
            "user_ids": sorted(user_ids), "strategy": strategy, "ownership": ownership,
            "common_games": len(common), "candidate_count": len(results),
            "profile_count": sum(bool(vector) for _, vector in profiles.values()),
            "team_tags": [{"tag": tag, "member_count": count} for tag, count, _ in shared_tags[:6]],
            "items": items, "source": "synthetic",
            "notice": "联机标志不包含人数上限、跨平台或在线/本地联机限制，请在游玩前确认。",
        }

    def recommend_for_room_members(
        self,
        members,
        *,
        strategy="average",
        topk=10,
        ownership="any",
        max_price_usd=None,
        target_tags=None,
    ):
        """为站内真实组队房间成员推荐联机游戏，支持标签冷启动画像与屏蔽/预算过滤。"""
        if not members:
            raise ValueError("房间内暂无成员")
        if strategy not in ("average", "least_misery"):
            raise ValueError("不支持的排序策略")
        if not 1 <= topk <= 50:
            raise ValueError("推荐数量应为 1–50")
        if ownership not in ("any", "partial", "all_owned", "none"):
            raise ValueError("不支持的拥有情况筛选")

        profiles = {}
        ignored_union = set()
        for m in members:
            uid = m["user_id"]
            owned_map = m.get("owned_map") or {}
            owned_in_cat = {aid for aid in owned_map if aid in self.games}
            ignored_union.update(m.get("ignored_set") or ())

            counts = Counter()
            for gid in owned_in_cat:
                minutes = owned_map.get(gid) or 0
                w = max(1.0, math.log1p(minutes)) if minutes > 0 else 1.0
                for tag in set(self.games[gid]["tags_list"]):
                    counts[tag] += w
            for tag in m.get("liked_tags") or []:
                if tag:
                    counts[tag] += 2.0
            vector = {tag: weight * self._idf(tag) for tag, weight in counts.items()}
            profiles[uid] = (m.get("nickname") or m.get("username") or str(uid), owned_in_cat, vector)

        owned_sets = [lib for _, lib, _ in profiles.values()]
        common = set.intersection(*owned_sets) if owned_sets else set()

        tag_strengths = defaultdict(list)
        for _, _, vector in profiles.values():
            if vector:
                norm = math.sqrt(sum(weight ** 2 for weight in vector.values()))
                if norm > 0:
                    for tag, weight in vector.items():
                        tag_strengths[tag].append(weight / norm)

        room_tag_set = {t.strip() for t in (target_tags or []) if t and t.strip()}
        if not tag_strengths and room_tag_set:
            for tag in room_tag_set:
                tag_strengths[tag].append(1.0)

        shared_tags = sorted(
            (
                (tag, len(weights), sum(weights))
                for tag, weights in tag_strengths.items()
                if len(weights) >= (2 if len(members) >= 2 else 1)
            ),
            key=lambda entry: (-entry[1], -entry[2], entry[0]),
        )

        results = []
        for gid in self._coop_ids(self.games):
            if gid in ignored_union:
                continue
            g = self.games[gid]
            if max_price_usd is not None:
                p = g.get("price_usd")
                if not g.get("is_free") and (p is None or p > float(max_price_usd)):
                    continue

            game_tags = set(g["tags_list"])
            if tag_strengths and not game_tags.intersection(tag_strengths):
                continue

            owners = {uid for uid, (_, lib, _) in profiles.items() if gid in lib}
            owner_count = len(owners)
            if (
                ownership == "partial" and not 0 < owner_count < len(members)
                or ownership == "all_owned" and owner_count != len(members)
                or ownership == "none" and owner_count
            ):
                continue

            game_vector = {tag: self._idf(tag) for tag in game_tags}
            member_rows = []
            scores = []
            for uid, (name, _, vector) in profiles.items():
                score = self._cosine_counter(vector, game_vector) if vector else None
                shared = sorted(
                    set(vector) & game_vector.keys(),
                    key=lambda t: (-vector[t] * game_vector[t], t),
                )[:3]
                if score is not None:
                    scores.append(score)
                member_rows.append(
                    {
                        "user_id": uid,
                        "name": name,
                        "score": None if score is None else round(score, 4),
                        "shared_tags": shared,
                        "owned": gid in profiles[uid][1],
                    }
                )

            if scores:
                average = sum(scores) / len(scores)
                minimum = min(scores)
            elif room_tag_set:
                hit_ratio = len(game_tags & room_tag_set) / max(1, len(room_tag_set))
                average = minimum = hit_ratio
            else:
                continue

            base_score = average if strategy == "average" else minimum
            tag_bonus = 0.05 * (len(game_tags & room_tag_set) / max(1, len(room_tag_set))) if room_tag_set else 0.0
            final_score = min(1.0, base_score + tag_bonus)
            matched = sum(value > 0 for value in scores)
            game_team_tags = [tag for tag, _, _ in shared_tags if tag in game_tags][:3]
            results.append(
                {
                    "appid": gid,
                    "name": g["name"],
                    "name_zh": g.get("name_zh"),
                    "score": final_score,
                    "average_score": average,
                    "min_score": minimum,
                    "price_usd": g.get("price_usd"),
                    "is_free": g.get("is_free", 0),
                    "members": member_rows,
                    "tags": g["tags_list"][:8],
                    "coop": g.get("coop", 0),
                    "multiplayer": g.get("multiplayer", 0),
                    "positive_rate": g.get("positive_rate"),
                    "review_total": g.get("review_total"),
                    "owner_count": owner_count,
                    "matched_member_count": matched,
                    "team_tags": game_team_tags,
                    "reason": (
                        "共同偏好：" + " / ".join(game_team_tags)
                        if game_team_tags
                        else (
                            f"符合房间目标标签 {' / '.join(sorted(game_tags & room_tag_set)[:3])}"
                            if game_tags & room_tag_set
                            else f"游戏标签与 {matched} 名成员偏好契合"
                        )
                    ),
                }
            )

        results.sort(key=lambda x: (-x["score"], -x["average_score"], -x["owner_count"], x["appid"]))
        items = results[:topk]
        for item in items:
            for key in ("score", "average_score", "min_score"):
                item[key] = round(item[key], 4)

        return {
            "member_ids": [m["user_id"] for m in members],
            "strategy": strategy,
            "ownership": ownership,
            "max_price_usd": max_price_usd,
            "common_games": len(common),
            "candidate_count": len(results),
            "profile_count": sum(bool(vector) for _, _, vector in profiles.values()),
            "team_tags": [{"tag": tag, "member_count": count} for tag, count, _ in shared_tags[:6]],
            "items": items,
            "notice": (
                "房间成员暂未导入游戏库或偏好标签，建议先勾选偏好标签或克隆演示画像。"
                if not tag_strengths and not room_tag_set
                else "联机标志不包含人数上限、跨平台或在线/本地联机限制，请在游玩前确认。"
            ),
        }

    def match_candidates_for_room(
        self,
        room_members,
        candidate_users,
        *,
        schedule_slot="evening",
        target_tags=None,
        topk=8,
    ):
        """从站内其他注册用户中为房间匹配合适搭子。"""
        team_vec = Counter()
        team_coop = set()
        for m in room_members:
            owned_in_cat = {aid for aid in (m.get("owned_map") or {}) if aid in self.games}
            team_coop.update(self._coop_ids(owned_in_cat))
            for gid in owned_in_cat:
                for tag in set(self.games[gid]["tags_list"]):
                    team_vec[tag] += self._idf(tag)
            for tag in m.get("liked_tags") or []:
                if tag:
                    team_vec[tag] += 2.0 * self._idf(tag)
        for tag in target_tags or []:
            if tag:
                team_vec[tag] += 1.5 * self._idf(tag)

        results = []
        for u in candidate_users:
            owned_in_cat = {aid for aid in (u.get("owned_map") or {}) if aid in self.games}
            their_coop = self._coop_ids(owned_in_cat)
            their_vec = Counter()
            for gid in owned_in_cat:
                for tag in set(self.games[gid]["tags_list"]):
                    their_vec[tag] += self._idf(tag)
            for tag in u.get("liked_tags") or []:
                if tag:
                    their_vec[tag] += 2.0 * self._idf(tag)
            if not their_vec:
                continue

            pref_sim = self._cosine_counter(team_vec, their_vec) if team_vec else 0.0
            shared_coop = team_coop & their_coop
            shared_score = min(1.0, len(shared_coop) / 5.0)
            their_slot = u.get("active_slot") or "evening"
            slot_score = 1.0 if (their_slot == schedule_slot or their_slot == "flexible" or schedule_slot == "flexible") else 0.35
            total = 0.45 * pref_sim + 0.40 * shared_score + 0.15 * slot_score

            shared_names = [self.games[gid]["name"] for gid in sorted(shared_coop)[:4] if gid in self.games]
            shared_tags = sorted(set(team_vec) & set(their_vec), key=lambda t: -team_vec[t] * their_vec[t])[:3]
            reasons = []
            if shared_coop:
                reasons.append(f"{len(shared_coop)} 款共同可联机游戏（如 {shared_names[0]}）")
            if shared_tags:
                reasons.append("共同偏好：" + "、".join(shared_tags))
            if slot_score == 1.0:
                reasons.append("在线时段契合")

            results.append(
                {
                    "user_id": u["user_id"],
                    "username": u["username"],
                    "nickname": u["nickname"],
                    "active_slot": their_slot,
                    "is_demo": bool(u.get("is_demo")),
                    "owned_count": len(owned_in_cat),
                    "score": round(total, 4),
                    "pref_sim": round(pref_sim, 4),
                    "shared_coop_count": len(shared_coop),
                    "shared_games": shared_names,
                    "shared_tags": shared_tags,
                    "reason": "；".join(reasons) if reasons else "基础画像可用",
                }
            )

        results.sort(key=lambda x: (-x["score"], -x["shared_coop_count"], x["user_id"]))
        return results[:topk]

    def match_playmates(self, uid, topk=8):
        """
        给指定用户找组队搭子。

        契合度 = w1·口味相似 + w2·共同可联机游戏 + w3·活跃度接近

        关键约束：共同游戏必须是可联机的，否则"有交集但玩不到一起"。
        """
        src_users = self.src.users() if callable(getattr(self.src, "users", None)) else []
        if not src_users:
            return {"error": "当前数据模式下没有用户交互数据"}

        def games_of(u):
            if hasattr(self.src, "user_games") and isinstance(
                    getattr(self.src, "user_games"), dict):
                return self.src.user_games.get(u, set())
            return self.src.user_games(u)

        me = games_of(uid)
        if not me:
            return {"error": f"用户 {uid} 没有交互记录"}

        my_coop = self._coop_ids(me)
        my_tags = Counter()
        for gid in me:
            g = self.games.get(gid)
            if g:
                my_tags.update(g["tags_list"])

        results = []
        for other in src_users:
            if other == uid:
                continue
            theirs = games_of(other)
            if not theirs:
                continue

            shared = me & theirs
            shared_coop = self._coop_ids(shared)
            if not shared_coop:
                continue        # 没有可一起玩的游戏，直接跳过

            # w1 口味相似
            their_tags = Counter()
            for gid in theirs:
                g = self.games.get(gid)
                if g:
                    their_tags.update(g["tags_list"])
            pref_sim = self._cosine_counter(my_tags, their_tags)

            # w2 共同可联机游戏（归一化：5 个以上算满分）
            shared_score = min(1.0, len(shared_coop) / 5.0)

            # w3 活跃度接近（交集占比越接近越合拍）
            active = len(my_coop & theirs) / max(1, len(my_coop | theirs))

            total = W_PREF * pref_sim + W_SHARED * shared_score + W_ACTIVE * active

            shared_names = [self.games[g]["name"] for g in list(shared_coop)[:5]
                            if g in self.games]
            results.append({
                "user_id": other,
                "score": round(total, 4),
                "pref_sim": round(pref_sim, 4),
                "shared_coop": len(shared_coop),
                "shared_games": shared_names,
                "reason": f"{len(shared_coop)} 款可联机游戏重合"
                          + (f"（如 {shared_names[0]}）" if shared_names else ""),
            })

        results.sort(key=lambda r: -r["score"])
        return {
            "user_id": uid,
            "my_games": len(me),
            "my_coop_games": len(my_coop),
            "weights": {"pref": W_PREF, "shared": W_SHARED, "active": W_ACTIVE},
            "items": results[:topk],
        }

    @staticmethod
    def _cosine_counter(a, b):
        if not a or not b:
            return 0.0
        common = set(a) & set(b)
        num = sum(a[t] * b[t] for t in common)
        da = math.sqrt(sum(v * v for v in a.values()))
        db = math.sqrt(sum(v * v for v in b.values()))
        return num / (da * db) if da and db else 0.0

    # ------------------------------------------------------------------
    # 图谱查询 / 概览
    # ------------------------------------------------------------------
    def subgraph(self, appid, depth=2, limit=40):
        """BFS 展开一个游戏周围的子图，二跳上限 limit 个节点"""
        appid = str(appid)
        seed = self.games.get(appid)
        if not seed:
            return None

        nodes = {f"game:{appid}": {"id": f"game:{appid}", "label": seed["name"],
                                   "type": "seed", "size": 40}}
        edges = []
        frontier = [appid]

        for d in range(depth):
            nxt = []
            for cur in frontier:
                for nb, common, jac in self.src.neighbors(cur, limit=6):
                    nid = f"game:{nb['appid']}"
                    if nid not in nodes:
                        if len(nodes) >= limit:
                            continue
                        nodes[nid] = {"id": nid, "label": nb["name"],
                                      "type": "game", "size": 30 - d * 6,
                                      "jaccard": round(jac, 3)}
                        nxt.append(nb["appid"])
                    edges.append({"source": f"game:{cur}", "target": nid,
                                  "label": f"similar({jac:.2f})"})
            frontier = nxt
            if not frontier:
                break

        # 去重边
        uniq = {(e["source"], e["target"]): e for e in edges}
        return {"nodes": list(nodes.values()), "edges": list(uniq.values())}

    def overview(self):
        n_sim = sum(len(v) for v in self.src.similar.values()) if hasattr(
            self.src, "similar") else 0
        coop = sum(1 for g in self.games.values()
                   if g.get("coop") or g.get("multiplayer"))
        rules = len(getattr(self.src, "rules", []) or [])
        return {
            "games": len(self.games),
            "tags": len(self.tag_df),
            "similar_edges": n_sim,
            "rules": rules,
            "coop_games": coop,
            "coop_ratio": round(coop / max(1, len(self.games)), 4),
        }

    def search(self, q, limit=20):
        """按中英文名称、译名或简称搜索。"""
        words = normalize_text(q).split()
        if not words:
            return []
        hits = []
        for g in self.games.values():
            rank = match_rank(words, search_keys(g["appid"], g["name"]))
            if rank is not None:
                hits.append((rank, -g.get("review_total", 0), g["appid"], g))
        hits.sort(key=lambda hit: hit[:3])
        out = [{
            "appid": g["appid"], "name": g["name"], "name_zh": chinese_name(g["appid"]),
            "tags": g["tags_list"][:5],
            "release_year": g.get("release_year"),
            "positive_rate": g.get("positive_rate"),
            "coop": g.get("coop", 0),
        } for _, _, _, g in hits[:limit]]
        return out


_service = None


def get_service():
    global _service
    if _service is None:
        _service = RecommendService()
    return _service

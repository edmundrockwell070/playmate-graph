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
from search_terms import game_query, normalize_text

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
        conf = math.log1p(n) / math.log1p(50000)
        conf = min(1.0, conf)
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

        tag_counts = Counter()
        for appid in library:
            tag_counts.update(set(self.games[appid]["tags_list"]))
        preference = {tag: count * self._idf(tag)
                      for tag, count in tag_counts.items()}
        pref_norm = math.sqrt(sum(weight * weight
                                  for weight in preference.values()))

        graph_hits = {}
        for played_id in library:
            for appid, common, similarity in self.src.similar.get(played_id, []):
                if appid in library or appid not in self.games:
                    continue
                if similarity > graph_hits.get(appid, (0, "", 0))[0]:
                    graph_hits[appid] = (similarity, played_id, common)

        results = []
        for appid in (raw_als.keys() | graph_hits.keys()) - library:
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
            signals = {
                "als": als_score.get(appid, 0.0),
                "content": content,
                "graph": graph,
                "pagerank": self.ranking.pagerank_score(appid),
            }
            total = sum(PERSONAL_WEIGHTS[name] * value
                        for name, value in signals.items())
            shared = sorted(tags & preference.keys(),
                            key=lambda tag: -preference[tag])[:5]
            reasons = []
            if appid in raw_als:
                reasons.append("Spark ALS 候选")
            if shared:
                reasons.append("偏好标签 " + "、".join(shared[:3]))
            if via_id:
                reasons.append("与你玩过的《" + self.games[via_id]["name"] + "》相似")
            if signals["pagerank"] > 0.5:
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
            "user_id": user_id,
            "owned_games": len(library),
            "profile_tags": profile_tags,
            "candidate_count": len(results),
            "items": results[:topk],
            "explain": {
                "weights": PERSONAL_WEIGHTS,
                "als_users": len(self.ranking.als),
                "pagerank_vertices": len(self.ranking.pagerank),
                "note": "演示权重，尚未用真实用户反馈校准",
            },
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

    def recommend_for_team(self, user_ids, strategy="average", topk=10):
        """交集内联机候选 + IDF 标签余弦；均值或最低个人分排序。"""
        if not 2 <= len(user_ids) <= 4 or len(set(user_ids)) != len(user_ids):
            raise ValueError("请选择 2–4 名不同的虚拟玩家")
        if strategy not in ("average", "least_misery"):
            raise ValueError("不支持的排序策略")
        if not 1 <= topk <= 50:
            raise ValueError("推荐数量应为 1–50")
        known = set(self.src.users())
        if any(uid not in known or not uid.startswith("synthetic-") for uid in user_ids):
            raise LookupError("所选虚拟玩家不存在，请刷新玩家列表")

        profiles = {uid: self._team_profile(uid) for uid in sorted(user_ids)}
        common = set.intersection(*(library for library, _ in profiles.values()))
        candidates = self._coop_ids(common)
        results = []
        for gid in sorted(candidates):
            g = self.games[gid]
            game_vector = {t: self._idf(t) for t in set(g["tags_list"])}
            members, scores = [], []
            for uid, (_, vector) in profiles.items():
                score = self._cosine_counter(vector, game_vector)
                shared = sorted(set(vector) & game_vector.keys(),
                                key=lambda t: (-vector[t] * game_vector[t], t))[:3]
                scores.append(score)
                members.append({"user_id": uid, "name": self._player_name(uid),
                                "score": round(score, 4), "shared_tags": shared})
            average, minimum = sum(scores) / len(scores), min(scores)
            score = average if strategy == "average" else minimum
            results.append({
                "appid": gid, "name": g["name"], "score": score,
                "average_score": average, "min_score": minimum,
                "members": members, "tags": g["tags_list"][:8],
                "coop": g.get("coop", 0), "multiplayer": g.get("multiplayer", 0),
                "positive_rate": g.get("positive_rate"),
                "reason": f"{len(user_ids)} 人的模拟游戏库中都有这款游戏；"
                          + ("商店标记支持合作" if g.get("coop") else "商店标记支持多人"),
            })
        results.sort(key=lambda x: (-x["score"], -x["average_score"], x["appid"]))
        for item in results:
            for key in ("score", "average_score", "min_score"):
                item[key] = round(item[key], 4)
        return {
            "user_ids": sorted(user_ids), "strategy": strategy,
            "common_games": len(common), "candidate_count": len(candidates),
            "items": results[:topk], "source": "synthetic",
            "notice": "联机标志不包含人数上限、跨平台或在线/本地联机限制，请在游玩前确认。",
        }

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
        """按名称/标签模糊搜索"""
        q = game_query(q)
        if not q:
            return []
        hits = []
        for g in self.games.values():
            name = normalize_text(g["name"])
            if q in name:
                # 前缀匹配优先
                hits.append((0 if name.startswith(q) else 1, -len(name), g))
        hits.sort(key=lambda x: (x[0], x[1]))
        out = [{
            "appid": g["appid"], "name": g["name"],
            "tags": g["tags_list"][:5],
            "release_year": g.get("release_year"),
            "positive_rate": g.get("positive_rate"),
            "coop": g.get("coop", 0),
        } for _, _, g in hits[:limit]]
        return out


_service = None


def get_service():
    global _service
    if _service is None:
        _service = RecommendService()
    return _service

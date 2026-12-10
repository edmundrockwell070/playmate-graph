"""Serve GraphFrames label-propagation communities with catalog context."""

import csv
from collections import Counter, defaultdict
from pathlib import Path
from search_terms import chinese_name, search_keys


OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "out" / "graph_analysis"


def _rows(directory):
    for path in sorted(directory.glob("part-*.csv")):
        with path.open(encoding="utf-8", newline="") as stream:
            yield from csv.DictReader(stream)


class GraphCommunities:
    def __init__(self, games, similar, pagerank, out_dir=OUT_DIR):
        self.games = games
        self.pagerank = pagerank
        self.labels = {}
        self.members = defaultdict(list)
        for row in _rows(Path(out_dir) / "communities"):
            appid, label = row.get("id"), row.get("label")
            if appid in games and label is not None:
                self.labels[appid] = label
                self.members[label].append(appid)

        component_counts = Counter(row["component"] for row in
                                   _rows(Path(out_dir) / "components"))
        self.component_count = len(component_counts)
        self.largest_component = max(component_counts.values(), default=0)
        self.degree = {}
        for row in _rows(Path(out_dir) / "degree"):
            try:
                self.degree[row["id"]] = int(row["degree"])
            except (KeyError, TypeError, ValueError):
                continue

        # MR4 Top-K edges are directed. Count each game pair once for the
        # undirected community view and retain its strongest Jaccard weight.
        self.edges = {}
        self.adj = defaultdict(list)
        for source, neighbors in similar.items():
            if source not in self.labels:
                continue
            for target, _, weight in neighbors:
                if target not in self.labels or source == target:
                    continue
                pair = tuple(sorted((source, target)))
                self.edges[pair] = max(self.edges.get(pair, 0.0), weight)
        for (source, target), weight in self.edges.items():
            self.adj[source].append((target, weight))
            self.adj[target].append((source, weight))

        self.internal = Counter()
        self.boundary = Counter()
        for source, target in self.edges:
            first, second = self.labels[source], self.labels[target]
            if first == second:
                self.internal[first] += 1
            else:
                self.boundary[first] += 1
                self.boundary[second] += 1

        self._summaries = []
        for label, ids in self.members.items():
            ids.sort(key=self._rank_key)
            tags = Counter(tag for appid in ids
                           for tag in set(games[appid]["tags_list"]))
            self._summaries.append({
                "id": label,
                "size": len(ids),
                "internal_edges": self.internal[label],
                "boundary_edges": self.boundary[label],
                "top_tags": [tag for tag, _ in sorted(
                    tags.items(), key=lambda item: (-item[1], item[0]))[:4]],
                "top_games": [self._game_info(appid) for appid in ids[:5]],
                "search_games": [{"appid": appid, "name": games[appid]["name"],
                                  "name_zh": chinese_name(appid),
                                  "keys": search_keys(appid, games[appid]["name"])}
                                 for appid in ids],
            })
        self._summaries.sort(key=lambda row: (-row["size"], -row["internal_edges"], row["id"]))
        for rank, row in enumerate(self._summaries, 1):
            row["rank"] = rank
        self.by_label = {row["id"]: row for row in self._summaries}

    def _rank_key(self, appid):
        return (-self.pagerank.get(appid, 0.0), -self.degree.get(appid, 0), appid)

    def _game_info(self, appid):
        game = self.games[appid]
        return {
            "appid": appid,
            "name": game["name"],
            "pagerank": round(self.pagerank.get(appid, 0.0), 4),
            "degree": self.degree.get(appid, 0),
            "tags": game["tags_list"][:5],
            "coop": game.get("coop", 0),
        }

    def overview(self, limit=30, min_size=2):
        if not self.members:
            raise RuntimeError("GraphFrames 社区结果尚未生成")
        shown = [row for row in self._summaries if row["size"] >= min_size]
        return {
            "method": "GraphFrames Label Propagation（5 轮，无向相似图）",
            "vertices": len(self.labels),
            "undirected_edges": len(self.edges),
            "community_count": len(self.members),
            "connected_components": self.component_count,
            "largest_component": self.largest_component,
            "shown_count": len(shown),
            "communities": shown[:limit],
            "note": "社区是标签传播的近似结果；连通分量只表示节点之间是否存在路径。",
        }

    def detail(self, label, graph_limit=32):
        summary = self.by_label.get(str(label))
        if summary is None:
            return None
        members = self.members[str(label)]
        selected = []
        seen = set()
        queue = [members[0]]
        while queue and len(selected) < graph_limit:
            appid = queue.pop(0)
            if appid in seen:
                continue
            seen.add(appid)
            selected.append(appid)
            neighbors = sorted(
                ((other, weight) for other, weight in self.adj[appid]
                 if self.labels.get(other) == str(label) and other not in seen),
                key=lambda item: (-item[1], self._rank_key(item[0])))
            queue.extend(other for other, _ in neighbors if other not in queue)
        for appid in members:
            if len(selected) >= graph_limit:
                break
            if appid not in seen:
                selected.append(appid)
                seen.add(appid)

        selected_set = set(selected)
        nodes = [{"id": f"game:{appid}", "appid": appid,
                  "label": self.games[appid]["name"],
                  "type": "seed" if appid == members[0] else "game",
                  "pagerank": round(self.pagerank.get(appid, 0.0), 4)}
                 for appid in selected]
        edges = [{"source": f"game:{source}", "target": f"game:{target}",
                  "label": f"相似度 {weight:.3f}", "weight": round(weight, 4)}
                 for (source, target), weight in self.edges.items()
                 if source in selected_set and target in selected_set]
        return {
            **summary,
            "graph": {"nodes": nodes, "edges": edges},
            "graph_sampled": len(selected) < len(members),
            "sample_size": len(selected),
            "games": [self._game_info(appid) for appid in members[:20]],
        }

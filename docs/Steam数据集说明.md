# Steam 知识图谱数据集说明

> 最后更新：2026-10-24
> 数据规模：**3,758 款游戏 / 9,334 节点 / 165,650 边**

---

## 一、总体规模

| 指标 | 数值 |
|---|---|
| 游戏数 | **3,758** |
| 图谱节点 | **9,334** |
| 图谱边 | **165,650** |
| 品类覆盖 | **22 个 Genre** |
| 标签覆盖 | **426 个 Tag** |
| 数据采集耗时 | 约 4 小时（含限速） |

## 二、节点构成

| 类型 | 数量 | 说明 |
|---|---|---|
| Game | 3,758 | 游戏 |
| Developer | 2,973 | 开发商 |
| Publisher | 2,144 | 发行商 |
| Tag | 426 | 社区标签（核心语义维度） |
| Genre | 22 | 官方类型 |
| Category | 8 | 联机能力（Single-player / Co-op / PvP…） |
| Platform | 3 | Windows / macOS / Linux |

## 三、关系构成

| 关系 | 数量 | 语义 |
|---|---|---|
| `has_tag` | 72,072 | 游戏 → 社区标签 |
| `similar_to` | 54,406 | 游戏相似（Top-15 KNN，共享标签 ≥8） |
| `has_genre` | 11,148 | 游戏 → 官方类型 |
| `has_category` | 9,832 | 游戏 → 联机能力 |
| `on_platform` | 5,459 | 支持平台 |
| `developed_by` | 4,329 | 开发商 |
| `published_by` | 4,270 | 发行商 |
| `co_occurs_with` | 4,134 | 标签共现 |

## 四、数据质量

**字段填充率**

| 字段 | 填充率 |
|---|---|
| 社区标签 | **100%** |
| 持有量 / 好评数 / 在线人数 | **100%** |
| 开发商 | **100%** |
| 发售日期 | 100.0% |
| 简介 | 100.0% |
| 发行商 | 99.8% |
| 价格 | 87.6% |
| 媒体评分 | 25.0%（Steam 本身只有部分游戏有 Metacritic） |

**标签密度**：平均 **19.2 个/游戏**，最多 20 个，426 个唯一标签

**图结构**：平均度 35.5，密度 0.0038（稀疏图，适合社区检测/Node2Vec）

## 五、品类分布（Top）

| 品类 | 游戏数 |
|---|---|
| Indie | 1,853 |
| Action | 1,730 |
| Adventure | 1,535 |
| Simulation | 1,192 |
| RPG | 1,114 |
| Strategy | 997 |
| Casual | 920 |
| Early Access | 452 |
| Free To Play | 438 |
| Massively Multiplayer | 300 |
| **Sports** | **291** |
| **Racing** | **270** |

> Racing / Sports 已在本次扩充中补齐（此前缺口）。

## 六、联机能力（组队推荐依据）

| Category | 游戏数 |
|---|---|
| Multi-player | 1,742 |
| Co-op | 1,133 |
| PvP | 986 |

**可联机游戏 1,742 / 3,758 = 46.4%**，组队候选池充足。

## 七、热门标签 Top20

| 标签 | 游戏数 | 占比 |
|---|---|---|
| Singleplayer | 2,852 | 75.9% |
| Action | 1,835 | 48.8% |
| Adventure | 1,692 | 45.0% |
| Multiplayer | 1,605 | 42.7% |
| Indie | 1,302 | 34.6% |
| Simulation | 1,244 | 33.1% |
| RPG | 1,189 | 31.6% |
| Story Rich | 1,154 | 30.7% |
| Atmospheric | 1,139 | 30.3% |
| Casual | 1,085 | 28.9% |
| Strategy | 1,082 | 28.8% |
| 2D | 1,044 | 27.8% |
| 3D | 991 | 26.4% |
| Co-op | 939 | 25.0% |
| Exploration | 861 | 22.9% |
| Open World | 859 | 22.9% |
| First-Person | 846 | 22.5% |
| Fantasy | 782 | 20.8% |
| Online Co-Op | 741 | 19.7% |
| Third Person | 720 | 19.2% |

## 八、真实用户验证

用真实 Steam 账号（7 款游戏）测试命中率：

| 版本 | 命中率 |
|---|---|
| 扩充前（167 款） | 4/7 = 57% |
| **扩充后（3,758 款）** | **6/7 = 86%** |

唯一未命中的 **Forza Horizon 4 已从 Steam 下架**（商店页显示 "no longer available"），非采集缺陷。

## 九、文件说明

| 文件 | 内容 | 规模 |
|---|---|---|
| `data/raw/kg_games.csv` | 游戏宽表（17 字段） | 3,758 行 |
| `data/raw/kg_nodes.csv` | 图谱节点 | 9,334 行 |
| `data/raw/kg_edges.csv` | 图谱边 | 165,650 行 |
| `data/raw/kg_games_raw.json` | 原始明细（含 categories/spy 字段） | 3,758 条 |
| `data/raw/kg_stats.json` | 统计汇总 | — |
| `data/raw/steam_tags.json` | 全站 429 个标签字典 | — |
| `hadoop/steam_kg_expand.py` | 扩充采集脚本（断点续传） | — |

## 十、数据来源

| 来源 | 内容 |
|---|---|
| `store.steampowered.com/api/appdetails` | 游戏元数据 |
| `store.steampowered.com/search/results?tags=` | 按品类枚举 |
| 商店页 HTML `a.app_tag` | 社区标签 |
| `steamspy.com/api.php` | 持有量/好评/差评/CCU/平均时长 |
| `store.steampowered.com/tagdata/populartags` | 标签字典 |

## 十一、复现方式

```bash
# 断点续传，中断后可重跑
python hadoop/steam_kg_expand.py --per-tag=400
```

脚本内置：
- `data/raw/.steam-expand-state.json` 记录进度
- `kg_games_raw.json` 增量保存
- 自动跳过已采集项

"""
观察池 / 推荐池 - 通用机制
不同策略都可以调用，历史记录按策略分开

规则：
  观察池（重复出现）最多 3 只
  推荐池（全新）= 6 - 观察池数量
  两者加起来最多 6 只
"""
from core import signal_history as sh


# 同类关键词（名称里含这些词的，视为同一类，只保留一个）
# 相似板块关键词表（用于 dedup_similar 去重）
# 维护约定（2026-11-25 修 Q-11）：
#   1. 同一板块的多种叫法要**并列写全**，否则会漏判（如"证券"/"券商"、"医疗"/"医药"）
#   2. 不要重复项（原表"光伏"写了两遍）
#   3. 不要混入英文（原表有 "food"，ETF 名称里是"食品"）
SIMILAR_KEYWORDS = [
    "纳指", "标普", "恒生科技", "恒生互联网", "港股通互联网",
    "中概互联", "科创50", "科创100", "科创芯片", "科创半导体",
    "半导体", "芯片", "通信", "人工智能", "机器人", "医疗", "医药",
    "创新药", "白酒", "消费", "银行", "证券", "券商", "保险",
    "有色", "煤炭", "钢铁", "石油", "油气", "军工", "新能源",
    "光伏", "锂电", "黄金", "原油", "豆粕", "化工",
    "沪深300", "中证500", "中证1000", "中证2000", "A500", "A50",
    "创业板", "创业板50", "上证50", "红利", "价值", "成长",
    "电力", "环保", "传媒", "计算机", "电子", "家电", "地产",
    "房地产", "农业", "养殖", "食品", "游戏", "影视",
]


def _get_name_keyword(name):
    """从名称里提取同类关键词"""
    if not name:
        return None
    for kw in SIMILAR_KEYWORDS:
        if kw in name:
            return kw
    return None


def dedup_similar(results, name_getter):
    """
    同类去重：名称里含相同关键词的，只保留排名最高的一个
    results 已按评分排序，遍历时保留第一个，后续同类的跳过
    """
    seen_keywords = set()
    deduped = []
    for r in results:
        name = name_getter(r["code"])
        kw = _get_name_keyword(name)
        if kw is not None:
            if kw in seen_keywords:
                continue
            seen_keywords.add(kw)
        deduped.append(r)
    return deduped


def split_pools(results, strategy_name, recent_days=5,
                max_watch=3, total_max=6, exclude_codes=None):
    """
    把一个策略的排名结果，拆成观察池和推荐池

    参数:
        results: 策略输出的排名列表（每个元素是 dict，含 code 字段）
        strategy_name: 策略名（用于区分历史记录）
        recent_days: 追溯几天内的历史
        max_watch: 观察池上限（默认3）
        total_max: 两个池子总数上限（默认6）
        exclude_codes: 排除的代码

    返回:
        (watch_pool, rec_pool)
    """
    if exclude_codes is None:
        exclude_codes = set()

    recent_codes = sh.get_recent_codes(strategy_name, days=recent_days)

    watch = []
    rec = []
    used = set()

    # ===== 第一步：先找观察池（重复出现的票，最多3只）=====
    for r in results:
        if len(watch) >= max_watch:
            break
        code = r["code"]
        if code in used or code in exclude_codes:
            continue
        if code in recent_codes:
            watch.append(r)
            used.add(code)

    # ===== 第二步：推荐池 = total_max - 观察池数量 =====
    rec_target = total_max - len(watch)
    for r in results:
        if len(rec) >= rec_target:
            break
        code = r["code"]
        if code in used or code in exclude_codes:
            continue
        rec.append(r)
        used.add(code)

    # 记录今天的推荐（观察池 + 推荐池）
    today_codes = [r["code"] for r in watch] + [r["code"] for r in rec]
    sh.record_today(strategy_name, today_codes)

    return watch, rec

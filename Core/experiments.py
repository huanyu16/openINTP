"""Bounded, reproducible queue experiments. Only synthetic observations enter this module.

A tick starts with a snapshot, then all arrivals choose in a fixed order, then each
window serves up to its capacity FIFO. No departures or switching before service.
The person joining behind q customers waits q // capacity ticks, even if service
falls outside the measurement horizon. Batch refreshes change information only,
never arrival or service times. Arms share the *whole* stream of arrivals and draws.
"""
from dataclasses import asdict, dataclass
from random import Random
from statistics import mean

RUNS, WARMUP, TICKS = 20, 32, 160
SEED = 417203
LOAD = 0.75
EQUAL = (1,) * 8
MIXED = (1, 3) * 4
MIN_CHANGE = 0.10
AGREEMENT = 0.8
BASE = "随机选队"
ONE = "同一推荐"
SPLIT = "并列分流"
LIVE = "逐人刷新"


@dataclass(frozen=True)
class Policy:
    name: str
    uptake: float = 1.0
    split: bool = False
    refresh: int = 0   # 0 = one snapshot per tick
    lag: int = 0
    by_wait: bool = False


RANDOM = Policy(BASE, 0)
SHARED = Policy(ONE)
DIVIDED = Policy(SPLIT, split=True)
UPDATED = Policy(LIVE, refresh=1)


def _stream(seed, capacity):
    """Independent draws per person for opting in and for individual tie-breaking.
    A fresh common draw per possible subgroup avoids a fixed preference for desk 1.
    """
    rng = Random(seed)
    rows = []
    for _ in range(WARMUP + TICKS):
        n = sum(rng.random() < LOAD / 2 for _ in range(2 * sum(capacity)))
        rows.append([(rng.random(), rng.random(), rng.random()) for _ in range(n)])
    return rows


def _wait(rows, capacity, policy, warmup=WARMUP):
    """Return the sum of waits for measured arrivals, with no end censoring."""
    size = len(capacity)
    queues = [0] * size
    past = []
    total = 0
    for t, row in enumerate(rows):
        past.append(queues.copy())
        for i, (opt, individual, common) in enumerate(row):
            if i == 0 or (policy.refresh and i % policy.refresh == 0):
                if policy.lag:
                    snapshot = past[max(0, t - policy.lag)]
                else:
                    snapshot = queues
                costs = ([q // c for q, c in zip(snapshot, capacity)]
                         if policy.by_wait else snapshot)
                best = min(costs)
                shortest = [j for j, cost in enumerate(costs) if cost == best]
                recommended = shortest[int(common * len(shortest))]
            if opt >= policy.uptake:
                desk = int(individual * size)
            elif policy.split:
                desk = shortest[int(individual * len(shortest))]
            else:
                desk = recommended
            if t >= warmup:
                total += queues[desk] // capacity[desk]
            queues[desk] += 1
        queues = [max(0, q - c) for q, c in zip(queues, capacity)]
    return total


def _compare(waits, counts, a, b):
    """A positive sign means b waits longer. A descriptive filter, not a p-value."""
    paired = [(y - x) / n for x, y, n in zip(waits[a], waits[b], counts)]
    delta = mean(paired)
    direction = (delta > 0) - (delta < 0)
    agree = sum(value * direction > 0 for value in paired)
    return dict(a=a, b=b, delta=delta, agree=agree,
                sign=direction if abs(delta) >= MIN_CHANGE and agree >= len(counts) * AGREEMENT else 0)


def _run(seed, policies, reference=BASE, capacity=EQUAL):
    waits = {p.name: [] for p in policies}
    counts = []
    for offset in range(RUNS):
        rows = _stream(seed + offset, capacity)
        counts.append(sum(map(len, rows[WARMUP:])))
        for policy in policies:
            waits[policy.name].append(_wait(rows, capacity, policy))
    means = {name: mean(w / n for w, n in zip(values, counts)) for name, values in waits.items()}
    effects = {name: _compare(waits, counts, reference, name) for name in waits if name != reference}
    return dict(simulation=True, seed_start=seed, runs=RUNS, warmup=WARMUP, ticks=TICKS,
                capacity=list(capacity), load=LOAD, arrival_trials=2 * sum(capacity),
                arrival_probability=LOAD / 2, arms=[asdict(p) for p in policies],
                counts=counts, wait_totals=waits, means=means, effects=effects,
                rule=dict(min_ticks=MIN_CHANGE, min_agreement=AGREEMENT))


def _contrast(data, a, b):
    return _compare(data["wait_totals"], data["counts"], a, b)


def _line(effect):
    delta = effect["delta"]
    if not delta:
        return f'{effect["b"]}和{effect["a"]}的平均等待相同。'
    word = "多等" if delta > 0 else "少等"
    return (f'{effect["b"]}比{effect["a"]}{word} {abs(delta):.3f} 拍，'
            f'{effect["agree"]}/{RUNS} 组同向。')


def _bracket(data):
    """Narrowest adjacent pair of *clear* opposing effects. No monotonicity assumed."""
    marks = [(p["uptake"], data["effects"][p["name"]]["sign"])
             for p in data["arms"] if p["uptake"] and data["effects"][p["name"]]["sign"]]
    spans = [(a, b) for (a, x), (b, y) in zip(marks, marks[1:]) if x != y]
    return min(spans, key=lambda pair: pair[1] - pair[0], default=None)


def _range_text(bounds):
    return " 和 ".join(f"{x * 100:g}%" for x in bounds)


def _plan(history):
    """Pick one new control or challenge from the observed signs, then stop."""
    if not history:
        return "shared", "准确的最短队提示，会让大家等得更久吗？"
    last = history[-1]["key"]
    records = {r["key"]: r["data"] for r in history}
    recent = history[-1]["data"]
    if last in ("shared", "retry"):
        if not recent["effects"][ONE]["sign"]:
            if last == "shared":
                return "retry", "第一批差异不清楚，换一批到达序列还能看出方向吗？"
            return None
        return "ties", "信息一样准，只让每个人在并列最短队中各自抽签，会怎样？"
    if last == "ties":
        common, split = (recent["effects"][name]["sign"] for name in (ONE, SPLIT))
        if common and common == -split:
            return "uptake", "如果只有一部分人跟同一条提示走，方向还会反过来吗？"
        if not _contrast(recent, ONE, SPLIT)["sign"] and not common:
            return None
    if last == "uptake":
        bounds = _bracket(recent)
        if bounds:
            return "zoom", f"在 {_range_text(bounds)} 之间增加取点，两端的差异还能复现吗？"
    if last in ("ties", "uptake", "zoom"):
        return "refresh", "不改变到达时间，只在同批人中间刷新推荐，等待会改变吗？"
    if last == "refresh" and records["ties"]["effects"][SPLIT]["sign"] < 0:
        return "delay", "并列分流曾缩短等待，晚一拍或两拍的提示会抵消它吗？"
    if last in ("refresh", "delay") and records["refresh"]["effects"][LIVE]["sign"] < 0:
        return "speed", "逐人刷新有效时，窗口快慢不同还该只看人数吗？"
    if last != "verify":
        return "verify", "换一批未参与选题的到达序列，最初的方向还能复现吗？"
    return None


def _setup(key, history):
    records = {r["key"]: r["data"] for r in history}
    if key in ("shared", "retry"):
        return [RANDOM, SHARED], BASE, EQUAL, "随机选队对照全员看同一条即时推荐，并列时全批共抽一个最短窗口"
    if key in ("ties", "verify"):
        return [RANDOM, SHARED, DIVIDED], BASE, EQUAL, "全员看同一即时快照，并列最短时比较共抽一个和各自独立抽签，另设随机对照"
    if key in ("uptake", "zoom"):
        lo, hi = (0, 1) if key == "uptake" else _bracket(records["uptake"])
        rates = [lo + i * (hi - lo) / 4 for i in range(5)]
        arms = [Policy(f"{p * 100:g}%", p) for p in rates if p]
        return [RANDOM] + arms, BASE, EQUAL, "改变每人跟随同一条即时推荐的概率，其余人随机选队"
    if key == "refresh":
        arms = [SHARED, Policy("每3人刷新", refresh=3), UPDATED]
        return arms, ONE, EQUAL, "全员听推荐，每批一次、每3人或每人重读队长，服务时点不变"
    if key == "delay":
        arms = [RANDOM, DIVIDED] + [Policy(f"晚{n}拍", split=True, lag=n) for n in (1, 2)]
        return arms, BASE, EQUAL, "全员在并列最短中独立抽签，分别用当前、前1拍和前2拍的队长"
    if key == "speed":
        arms = [Policy("按人数", refresh=1), Policy("按等待", refresh=1, by_wait=True)]
        return arms, "按人数", MIXED, "逐人刷新，比较选人数最少与预计等待最短，并列时随机"
    raise ValueError("未知仿真方案")


def _interpret(key, data, history):
    effects = data["effects"]
    if key in ("shared", "retry"):
        return effects[ONE], "同一快照对整批人只推一个窗口，尚未区分信息准确性和集中行动。"
    if key in ("ties", "verify"):
        pair = _contrast(data, ONE, SPLIT)
        data["tie_effect"] = pair
        if key == "verify":
            prior = next(r["data"] for r in history if r["key"] == "ties")
            active = [name for name in (ONE, SPLIT) if prior["effects"][name]["sign"]]
            same = sum(effects[name]["sign"] == prior["effects"][name]["sign"] for name in active)
            data["replication"] = dict(checked=len(active), matched=same)
            data["detail"] = f"先前方向清楚的 {len(active)} 项中，{same} 项在新样本达到同向标准。"
        elif effects[ONE]["sign"] and effects[ONE]["sign"] == -effects[SPLIT]["sign"]:
            data["detail"] = "两种提示相对随机选队的方向相反。"
        return pair, "分流只在多个窗口并列最短时生效，独立抽签仍会撞到一起。"
    if key in ("uptake", "zoom"):
        bounds = _bracket(data)
        data["bracket"] = list(bounds) if bounds else None
        if bounds:
            data["detail"] = f"在 {_range_text(bounds)} 两点，相对随机的方向相反。"
        else:
            data["detail"] = "这批取点未找到方向清楚且相反的两点。"
        return None, "概率是设定值。离散取点无法确定唯一转折点，也不能外推到其他负载。"
    if key == "delay":
        reversals = [k for k, v in effects.items() if v["sign"] and v["sign"] == -effects[SPLIT]["sign"]]
        if reversals:
            data["detail"] = f"{reversals[0]}时，相对随机的方向已和即时分流相反。"
        return effects[reversals[0] if reversals else "晚2拍"], "延迟组的消息已过时，只能检验时效，不能当作即时提示的反例。"
    if key == "speed":
        return effects["按等待"], "假设每个窗口每拍的服务能力固定且已知，未模拟随机服务时长。"
    return effects[LIVE], "只改变读取顺序，假设更新没有额外耗时，未让顾客在队外等。"


def next_experiment(previous):
    """Append the returned JSON-compatible dict to this study's history. None ends it."""
    plan = _plan(previous)
    if not plan:
        return None
    key, title = plan
    policies, reference, capacity, conditions = _setup(key, previous)
    # Disjoint seeds by stage. The final block is held out even if earlier stages skip.
    stages = ("shared", "retry", "ties", "uptake", "zoom", "refresh", "delay", "speed", "verify")
    seed = SEED + stages.index(key) * 1000
    data = _run(seed, policies, reference, capacity)
    effect, limit = _interpret(key, data, previous)
    speed = "4窗每拍各处理1人，另4窗各3人" if capacity == MIXED else "8窗每拍各处理1人"
    design = (f"模拟 · {speed}，预期负载 {LOAD:.0%}。{conditions}。"
              f"{RUNS} 组配对，每组热身 {WARMUP} 拍后记录 {TICKS} 拍，比较人均等待。")
    values = "，".join(f"{name} {value:.3f}" for name, value in data["means"].items())
    finding = (_line(effect) if effect else "") + data.get("detail", "")
    result = f"模拟中，{values}（人均等待拍数）。{finding}"
    meaningful = bool(effect["sign"]) if effect else bool(data["bracket"])
    # Avoid notifying on minor refinements and unsurprising replications.
    if key == "zoom" and meaningful:
        lo, hi = _bracket(previous[-1]["data"])
        left, right = data["bracket"]
        meaningful = right - left <= (hi - lo) / 2
    if key == "verify":
        replication = data["replication"]
        meaningful = replication["matched"] < replication["checked"]
    row = dict(key=key, title=title, design=design, result=result, meaningful=meaningful,
               limit="仅限本次模拟。" + limit, data=data)
    follow = _plan([*previous, row])
    row["next"] = follow[1] if follow else "真实场景中，有多少人同时看到了同一条推荐，又有多少人跟随？"
    return row

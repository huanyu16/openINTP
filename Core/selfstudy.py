"""Bounded retrospective experiments on the first run. Never invoke a model or change routing."""
import json
from pathlib import Path
from typing import NamedTuple


BASE = Path(__file__).resolve().parent / 'evaluation'
TITLES = {
    'stages': '值得追查的联系，最早丢在哪一步？',
    'ablate': '去掉带机制提示的那一票，能救回排错的题吗？',
    'second': '每次多看一名，就够了吗？',
    'dissent': '名额相同时，保留不同意见比顺着排名选更好吗？',
    'review': '省掉最后的复核，能多找回几条，又会多错几条？',
}


class Row(NamedTuple):
    event: int
    gold: int
    order: list
    plain: int
    votes: list
    admit: bool
    final: int


def _read():
    def read(name):
        return json.loads((BASE / name).read_text(encoding='utf-8'))

    events, gold = read('events.json'), read('gold.json')
    n = len(read('questions.json'))
    rows = []
    for i, line in enumerate((BASE / 'first/runs.jsonl').read_text(encoding='utf-8').splitlines()):
        item = json.loads(line)
        route, match = item['route'], item['match']
        scores = [route[k] for k in ('raw', 'raw_back', 'enriched')]
        if item['event'] != i or any(len(s) != n for s in scores) or not -1 <= gold[i] < n:
            raise ValueError('首轮日志、问题与标签没有对齐')
        # raw_back is already aligned to the original IDs in router.py.
        total = [.4*a + .4*b + .2*c for a, b, c in zip(*scores)]
        order = sorted(range(n), key=total.__getitem__, reverse=True)
        if order[0] != route['index']:
            raise ValueError('重算的首选与首轮日志不一致')
        plain = max(range(n), key=lambda j: scores[0][j] + scores[1][j])
        votes = [max(range(n), key=s.__getitem__) for s in scores]
        final = order[0] if match.get('related') and match['quote'] in events[i] else -1
        rows.append(Row(i, gold[i], order, plain, votes, route['admit'], final))
    if not len(events) == len(gold) == len(rows):
        raise ValueError('首轮材料、标签与日志数量不符')
    return rows


def _ids(values):
    return '（' + '、'.join(f'E{i:02d}' for i in values) + '）' if values else ''


def _stages(rows):
    valid = [r for r in rows if r.gold >= 0]
    wrong = [r.event for r in valid if r.order[0] != r.gold]
    gate = [r.event for r in valid if r.order[0] == r.gold and not r.admit]
    rejected = [r.event for r in valid if r.order[0] == r.gold and r.admit and r.final < 0]
    extra = [r.event for r in rows if r.gold < 0 and r.final >= 0]
    lost = len(wrong) + len(gate) + len(rejected)
    return (
        '按首轮参考标签，从前往后检查综合排名、初筛和最后复核。每条有效材料只计第一次失误，干扰另计。E 编号对应 events.json 的从零开始的序号。',
        f'{len(valid)} 条有效材料中有 {lost} 条没连对。首选排错 {len(wrong)} 条{_ids(wrong)}，'
        f'初筛拦下 {len(gate)} 条{_ids(gate)}，复核丢掉 {len(rejected)} 条{_ids(rejected)}。'
        f'另有 {len(extra)} 条干扰被误连{_ids(extra)}。',
        '只定位第一次失误。排错的材料换成正确候选后能否通过复核，日志里没有答案。',
        lost + len(extra) >= 2,
        dict(total=len(rows), valid=len(valid), wrong=wrong, gate=gate, rejected=rejected, extra=extra),
    )


def _ablate(rows):
    valid = [r for r in rows if r.gold >= 0]
    recovered = [r.event for r in valid if r.plain == r.gold != r.order[0]]
    lost = [r.event for r in valid if r.plain != r.gold == r.order[0]]
    before = sum(r.order[0] == r.gold for r in valid)
    after = sum(r.plain == r.gold for r in valid)
    return (
        '只看有目标的材料。把原问题正序、原问题逆序、带提示逆序三票的权重从 40%、40%、20% 改为 50%、50%、0%，重算第一名。同分取原编号较小者。',
        f'去掉这一票，首选命中从 {before}/{len(valid)} 变为 {after}/{len(valid)}。'
        f'救回 {len(recovered)} 条{_ids(recovered)}，损失 {len(lost)} 条{_ids(lost)}。',
        '这一票同时改了问法、加入了线索。无法单独归因给机制提示，也没重跑复核。',
        len(recovered) + len(lost) >= 2,
        dict(weights=[.4,.4,.2], control=[.5,.5,0], before=before, after=after,
             recovered=recovered, lost=lost),
    )


def _second(rows):
    ranks = [[r.event, r.order.index(r.gold)+1] for r in rows if r.gold >= 0 and r.gold != r.order[0]]
    saved = [i for i, rank in ranks if rank == 2]
    missed = [i for i, rank in ranks if rank > 2]
    extra = sum(len(r.order) >= 2 for r in rows)
    return (
        '保持首轮综合分不变，所有材料从只取第一扩到前二。逐条查首选排错时参考目标的名次，统计新增候选数。',
        f'多看 {extra} 个候选，{len(ranks)} 条排错的材料中能多覆盖 {len(saved)} 条{_ids(saved)}。'
        + '、'.join(f'E{i:02d} 的目标排第 {rank}' for i, rank in ranks) + '。',
        '按每条都取候选估算，尚未初筛。多一个候选不等于多一次有效提醒。',
        len(ranks) >= 2,
        dict(k=2, extra=extra, ranks=ranks, saved=saved, missed=missed),
    )


def _dissent(rows):
    # Set budgets before looking at labels. Both sides pay the same per-event cost.
    pairs = []
    for r in rows:
        different = sorted({r.order[0], *r.votes})
        pairs.append(dict(event=r.event, different=different, ranked=r.order[:len(different)]))
    def hits(key):
        return {r.event for r, p in zip(rows, pairs) if r.gold in p[key]}
    a, b = hits('different'), hits('ranked')
    won, lost = sorted(a-b), sorted(b-a)
    budget = sum(len(p['different']) for p in pairs)
    n = sum(r.gold >= 0 for r in rows)
    return (
        '每条材料保留综合首选及三票各自的首选，去重后得到 K 个。对照组按综合分取前 K 名。两组逐条名额相同，比较参考目标是否入选。',
        f'两组各看 {budget} 个候选。保留分歧覆盖 {len(a)}/{n}，按排名覆盖 {len(b)}/{n}。'
        f'仅保留分歧能找到 {len(won)} 条{_ids(won)}，仅按排名能找到 {len(lost)} 条{_ids(lost)}。',
        '候选数相同，实际耗时未知。日志缺少其他候选的复核结论，无法推断最终误报率。',
        len(won) + len(lost) >= 2,
        dict(budget=budget, different_hits=len(a), ranked_hits=len(b), won=won, lost=lost, pairs=pairs),
    )


def _review(rows):
    added = [r for r in rows if r.admit and r.final < 0]
    recovered = [r.event for r in added if r.gold == r.order[0]]
    wrong = [r.event for r in added if r.gold >= 0 and r.gold != r.order[0]]
    extra = [r.event for r in added if r.gold < 0]
    return (
        '保留综合首选和初筛，假设初筛放行后一律连到首选。只统计相对于首轮最终输出新增的联系，区分连对、连错目标和误连干扰。',
        f'省掉复核会新增 {len(added)} 条联系，找回 {len(recovered)} 条{_ids(recovered)}，'
        f'连错目标 {len(wrong)} 条{_ids(wrong)}，误连干扰 {len(extra)} 条{_ids(extra)}。',
        '这个对照一并取消了关系判断和引文检查，不能分辨是哪项检查挡住了有效材料。',
        len(added) >= 2,
        dict(recovered=recovered, wrong=wrong, extra=extra),
    )


TESTS = dict(stages=_stages, ablate=_ablate, second=_second, dissent=_dissent, review=_review)


def _choose(history):
    done = {s['key']: s['data'] for s in history}
    if 'stages' not in done:
        return 'stages'
    first = done['stages']
    # Investigate the larger source of missed links first. Follow unresolved errors only.
    review = 'review' not in done and (first['rejected'] or first['extra'])
    if review and len(first['rejected']) >= len(first['wrong']):
        return 'review'
    if first['wrong'] and 'ablate' not in done:
        return 'ablate'
    if 'ablate' in done and 'second' not in done and set(first['wrong']) - set(done['ablate']['recovered']):
        return 'second'
    if 'second' in done and done['second']['missed'] and 'dissent' not in done:
        return 'dissent'
    if review:
        return 'review'
    return None


def next_study(previous):
    """Return one JSON-safe study, or None when no remaining control applies.

    'meaningful' is an attention filter, never a significance claim. Single-case
    differences stay in the log. For the second-place probe, repeated failures
    to recover a target also count as evidence against that specific shortcut.
    """
    key = _choose(previous)
    if key is None:
        return None
    design, result, limit, meaningful, data = TESTS[key](_read())
    study = dict(key=key, title=TITLES[key], design=design, result=result,
                 limit='已知题复盘，不能证明新题效果。' + limit,
                 meaningful=meaningful, data=data)
    follow = _choose([*previous, study])
    study['next'] = TITLES.get(follow, '换一批未见过的材料，这次观察到的规律还成立吗？')
    return study

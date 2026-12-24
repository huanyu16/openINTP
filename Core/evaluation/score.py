"""Offline scorer. Input a path to a JSON array of predictions in original event order."""
import argparse
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def read(path):
    return path.read_text(encoding='utf-8')

def parse_labels(path, size, allowed):
    values = json.loads(read(path))
    if not isinstance(values, list) or len(values) != size:
        raise ValueError(f'{path.name} 应为长度 {size} 的 JSON 数组')
    for i,val in enumerate(values):
        if type(val) is not int or val not in allowed:
            raise ValueError(f'{path.name}[{i}] 需要整数 −1 或 0 至 5')
    return values

def score(pred_file):
    q = json.loads(read(ROOT / 'questions.json'))
    e = json.loads(read(ROOT / 'events.json'))
    if not (isinstance(q,list) and isinstance(e,list) and len(q)==6 and len(e)==24 and
            all(isinstance(t,str) and t.strip() for t in q+e) and len(set(q+e))==30):
        raise ValueError('题本结构有误')
    allowed = set(range(-1,len(q)))
    predicted = parse_labels(pred_file,len(e),allowed)
    truth = parse_labels(ROOT / 'gold.json',len(e),allowed)
    if Counter(truth) != Counter({**{k:2 for k in range(len(q))},-1:12}):
        raise ValueError('参考标签数量有误')
    groups={k:[] for k in ['correct_link','wrong_target','missed','false_positive','correct_skip']}
    for i,(y,p) in enumerate(zip(truth,predicted)):
        if y==-1:
            key='correct_skip' if p==-1 else 'false_positive'
        elif p==-1:
            key='missed'
        else:
            key='correct_link' if p==y else 'wrong_target'
        groups[key].append(i)
    counts={k:len(v) for k,v in groups.items()}
    h,s=counts['correct_link'],counts['correct_skip']
    selected=len(e)-s-counts['missed']
    return dict(n=len(e), **counts, link_recall=h/12, skip_accuracy=s/12,
                link_precision=h/selected if selected else None,
                overall_accuracy=(h+s)/len(e), event_indices_zero_based=groups)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('predictions',type=Path)
    try:
        print(json.dumps(score(parser.parse_args().predictions), ensure_ascii=False,indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

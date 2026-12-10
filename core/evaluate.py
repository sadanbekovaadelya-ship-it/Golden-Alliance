"""Проверка качества на размеченных новостях: метрики для тестовой и отладочной части + базовый подход."""
import re

from engine import analyze, norm

BASE_POS = r'вырос\w*|рост\w*|улучш\w*|повыс\w*|увелич\w*|подня\w*|упрост\w*|открыт\w*|возобнов\w*|внедр\w*|снижа\w+ расход'
BASE_NEG = r'упал\w*|снизил\w*|снижен\w*|подешев\w*|закрыт\w*|отключ\w*|ограничен\w*|запрет\w*|атак\w*|протест\w*|вспышк\w*'


def baseline_sign(ev):
    """Простой подход «доля позитивных и негативных слов»: знак = число позитивных минус число негативных."""
    t = norm(ev['title'] + '. ' + ev.get('text', ''))
    s = len(re.findall(BASE_POS, t)) - len(re.findall(BASE_NEG, t))
    return (s > 0) - (s < 0)


def _prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def evaluate(news, split):
    rows = [n for n in news if n.get('label') and n.get('split') == split]
    res = dict(split=split, n=len(rows))
    if not rows:
        return res, []
    evs = [(n, analyze(n)) for n in rows]
    tp = sum(1 for n, e in evs if n['label']['relevant'] and e['relevant'])
    fp = sum(1 for n, e in evs if not n['label']['relevant'] and e['relevant'])
    fn = sum(1 for n, e in evs if n['label']['relevant'] and not e['relevant'])
    p, r, f = _prf(tp, fp, fn)
    res.update(rel_precision=p, rel_recall=r, rel_f1=f)

    signed = [(n, e) for n, e in evs if n['label']['relevant'] and n['label']['impact'] != 0]
    sgn = lambda x: (x > 0) - (x < 0)
    res['sign_acc'] = sum(1 for n, e in signed if sgn(e['impact']) == sgn(n['label']['impact'])) / len(signed) if signed else 0
    res['base_sign_acc'] = sum(1 for n, e in signed if baseline_sign(e) == sgn(n['label']['impact'])) / len(signed) if signed else 0
    rel_rows = [(n, e) for n, e in evs if n['label']['relevant']]
    res['mae'] = sum(abs(e['impact'] - n['label']['impact']) for n, e in rel_rows) / len(rel_rows) if rel_rows else 0

    dtp = dfp = dfn = 0
    for n, e in evs:
        if not n['label']['relevant']:
            continue
        gold, pred = set(n['label'].get('depts', [])), set(e['depts'])
        dtp += len(gold & pred)
        dfp += len(pred - gold)
        dfn += len(gold - pred)
    res['dept_f1'] = _prf(dtp, dfp, dfn)[2]

    errors = []
    for n, e in evs:
        lab = n['label']
        wrong_rel = lab['relevant'] != e['relevant']
        wrong_sign = lab['relevant'] and e['relevant'] and lab['impact'] != 0 and sgn(e['impact']) != sgn(lab['impact'])
        big = lab['relevant'] and abs(e['impact'] - lab['impact']) >= 2
        if wrong_rel or wrong_sign or big:
            errors.append(dict(title=n['title'], label=lab['impact'] if lab['relevant'] else 'не касается',
                               got=e['impact'] if e['relevant'] else 'не касается'))
    return res, errors


def report(news):
    out = {}
    for split in ('dev', 'test'):
        res, errs = evaluate(news, split)
        out[split] = dict(metrics=res, errors=errs)
    return out


if __name__ == '__main__':
    import datetime as dt
    import os
    import sys
    sys.path.insert(0, os.path.dirname(__file__))
    from collector import load_sample
    rep = report(load_sample(dt.datetime.now()))
    for split, v in rep.items():
        m = v['metrics']
        print(f"\n== {split} ({m['n']} новостей) ==")
        for k, val in m.items():
            if k not in ('split', 'n'):
                print(f'  {k}: {val:.2f}')
        for e in v['errors']:
            print('  ОШИБКА:', e)

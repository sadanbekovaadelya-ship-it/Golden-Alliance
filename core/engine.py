"""Оценка новости и расчёт индекса. Только стандартная библиотека, без внешних сервисов."""
import bisect
import math
import re
import datetime as dt

from rules import (CATEGORIES, CAT_WEIGHT, CAT_HALFLIFE, Z, REL_THRESHOLD, SUBJECT_REL, SUBJECT_REL_BY_ID, DIRECT,
                   INDUSTRY, MACRO, OFFTOPIC, OFFTOPIC_FACTOR, UP, DOWN, AMPLIFY, HEDGE, NEGATE, SUBJECTS,
                   INDICATORS, IND_SHARE, POS_K, IMPACT_POWER, SAME_SUBJECT_DECAY, CORE_SUBJECTS, LOCAL_ONLY, KG_MARK,
                   FOREIGN, COMPANY_NAMED, NATURE_NONEVENT)

# Подписи сайтов, которые GDELT приклеивает к заголовкам («» Gazeta. kg новости Кыргызстана и Бишкека сегодня»)
_SUFFIX = re.compile(r'(?i)\s*[»"]?\s*(?:gazeta\.\s*kg.*|tazabek.*|[–-]\s*новости из кыргызстана.*|билим акипресс.*|'
                     r'новости кыргызстана и бишкека.*)$')
_PREFIX = re.compile(r'(?i)^(?:turmush:\s*)')
_POST_NEG = re.compile(r'^\W{0,3}(?:\w+\s+){0,2}не\s+(?:будет|будут|планиру|предусмотр|ожида)')


def clean_title(title):
    return _SUFFIX.sub('', _PREFIX.sub('', title)).strip()


def norm(text):
    return re.sub(r'\s+', ' ', text.lower().replace('ё', 'е'))


def relevance(text, matched):
    """Признаки комбинируются как независимые: R = 1 - произведение (1 - вес) по всем найденным маркерам."""
    weights = [SUBJECT_REL_BY_ID.get(x['id'], SUBJECT_REL) for x in matched]
    for table in (DIRECT, INDUSTRY, MACRO):
        weights += [w for pat, w in table if re.search(pat, text)]
    miss = 1.0
    for w in weights:
        miss *= 1 - min(w, 0.95)
    r = 1 - miss
    if re.search(OFFTOPIC, text):
        r *= OFFTOPIC_FACTOR
    return r


def _hits(text, subj):
    """Слова, задающие знак: (знак, слово, было_отрицание)."""
    out = []

    def add(pat, sign):
        for m in re.finditer(pat, text):
            negated = bool(re.search(NEGATE, text[max(0, m.start() - 22):m.start()])
                           or _POST_NEG.search(text[m.end():m.end() + 40]))      # «отключений не будет»
            out.append((-sign if negated else sign, m.group(0), negated))

    if subj.get('pos'):
        add(subj['pos'], +1)
    if subj.get('neg'):
        add(subj['neg'], -1)
    if subj['up_sign']:
        add(UP, subj['up_sign'])
        add(DOWN, -subj['up_sign'])
    return out


def _magnitude(text, base, extra_cues=0):
    m = float(base)
    amps = sorted(set(re.findall(AMPLIFY, text)))
    if amps:
        m += 1
    m += min(1.0, 0.5 * extra_cues)     # несколько разных слов-сигналов усиливают оценку
    pcts = [float(x.replace(',', '.')) for x in re.findall(r'(\d+(?:[.,]\d+)?)\s?%', text)]
    if pcts:
        p = max(pcts)
        m += 1.5 if p >= 8 else 1 if p >= 3 else 0.5 if p >= 1 else 0
    hedge = bool(re.search(HEDGE, text))
    if hedge:
        m *= 0.6
    return max(1.0, min(5.0, m)), amps, pcts, hedge


def _fmt(x):
    return f'{x:+.1f}'.replace('.', ',').replace('-', '−')


def analyze(news):
    """news: dict(title, text, source, date). Возвращает событие с оценками."""
    news = dict(news, title=clean_title(news['title']))
    text = norm(news['title'] + '. ' + news.get('text', ''))
    matched = [s for s in SUBJECTS if re.search(s['match'], text)]
    if re.search(FOREIGN, text) and not re.search(KG_MARK, text):        # событие за границей
        matched = [s for s in matched if s['id'] not in LOCAL_ONLY]
    if re.search(NATURE_NONEVENT, text):                                 # профилактика, а не событие
        matched = [s for s in matched if s['id'] != 'nature']
    R = relevance(text, matched)
    ev = dict(news)
    ev.update(relevant=R >= REL_THRESHOLD, R=round(R, 2), impact=0.0, tone='нейтральная',
              cats={c: 0 for c in CATEGORIES}, depts=[], main_cat=None, explanation='', subjects=[])
    if not ev['relevant']:
        ev['explanation'] = f'Не касается компании (релевантность {R:.2f} ниже порога {REL_THRESHOLD}).'
        return ev

    per = []
    for s in matched:
        hits = _hits(text, s)
        total = sum(h[0] for h in hits)
        sign = (total > 0) - (total < 0)
        same = {h[1] for h in hits if h[0] == sign} if sign else set()
        M, amps, pcts, hedge = _magnitude(text, s['base_m'], max(0, len(same) - 1))
        k = s['k'] * (POS_K.get(s['id'], 1.0) if sign > 0 else 1.0)   # хорошие новости этих типов слабее плохих
        val = sign * min(5.0, M * R * k)
        per.append(dict(subj=s, sign=sign, M=M, value=val, hits=hits, amps=amps, pcts=pcts, hedge=hedge))

    per.sort(key=lambda x: -abs(x['value']))
    impact = per[0]['value'] + 0.25 * sum(x['value'] for x in per[1:]) if per else 0.0
    impact = max(-5.0, min(5.0, impact))

    # фильтр «нужных» новостей (см. rules.py): нужна связь с компанией или ключевой предмет со знаком влияния
    linked = any(re.search(p, text) for p, _ in INDUSTRY + DIRECT)
    named = bool(re.search(COMPANY_NAMED, text))
    core_signal = any(x['sign'] != 0 and x['subj']['id'] in CORE_SUBJECTS for x in per)
    if not ((linked and (impact != 0 or named)) or core_signal):
        ev.update(relevant=False, explanation='Не касается компании: нет связи с её деятельностью или заметного влияния.')
        return ev

    cats = {c: 0 for c in CATEGORIES}
    for x in per:
        for c, strength in x['subj']['cats'].items():
            v = strength * (0.4 + 0.15 * x['M']) * (0.5 + 0.5 * R)
            cats[c] = max(cats[c], max(1, min(5, round(v))))
    depts = []
    for x in per:
        for d in x['subj']['depts']:
            if d not in depts:
                depts.append(d)

    main_cat = max(CATEGORIES, key=lambda c: (cats[c], CAT_WEIGHT[c]))
    tone = 'положительная' if impact > 0.5 else 'отрицательная' if impact < -0.5 else 'нейтральная'

    parts = []
    for x in per:
        words = [h[1] for h in x['hits']][:2]
        cue = ', '.join(f'«{w}»' for w in words)
        extra = []
        if x['pcts']:
            extra.append(f'{str(max(x["pcts"])).replace(".", ",")}%')
        if x['amps']:
            extra.append('усилитель: ' + ', '.join(x['amps'][:2]))
        if x['hedge']:
            extra.append('смягчение: прогноз или намерение (×0,6)')
        if any(h[2] for h in x['hits']):
            extra.append('учтено отрицание')
        bits = '; '.join(([cue] if cue else ['направление не определено']) + extra)
        parts.append(f"{x['subj']['name']} ({_fmt(x['value'])}): {bits}")
    ev.update(impact=round(impact, 2), tone=tone, cats=cats, depts=depts, main_cat=main_cat,
              subjects=[x['subj']['id'] for x in per], explanation=' | '.join(parts))
    return ev


# ---------------------------- индекс ----------------------------

def _indicator_state(series, now):
    """series: список (date, value) по возрастанию. Отклонение последнего значения от 30-дневной нормы, %."""
    i = bisect.bisect_right(series, now, key=lambda x: x[0])      # сколько значений не позже now
    if i < 5:
        return None
    last = series[i - 1][1]
    base = [v for _, v in series[max(0, i - 31):i - 1]]
    mean = sum(base) / len(base)
    return last, (last - mean) / mean * 100.0


def index_at(events, indicators, now):
    """Возвращает (индекс, вклады). Вклад = W_cat * I·|I|^(p-1)/5^(p-1) * 2^(-возраст / T_cat) * d^k,
    где k — номер события среди событий того же предмета по убыванию силы."""
    contribs, ev_items = [], []
    for e in events:
        if not e['relevant'] or e['impact'] == 0 or e['date'] > now:
            continue
        age = (now - e['date']).total_seconds() / 86400
        c = e['main_cat']
        eff = math.copysign(abs(e['impact']) ** IMPACT_POWER / 5 ** (IMPACT_POWER - 1), e['impact'])
        raw = CAT_WEIGHT[c] * eff * 2 ** (-age / CAT_HALFLIFE[c])
        subj = e['subjects'][0] if e.get('subjects') else e['id']
        ev_items.append((subj, dict(kind='event', id=e['id'], title=e['title'], cat=c, raw=raw)))
    seen = {}
    for subj, item in sorted(ev_items, key=lambda x: -abs(x[1]['raw'])):
        k = seen.get(subj, 0)
        item['raw'] *= SAME_SUBJECT_DECAY ** k
        seen[subj] = k + 1
        contribs.append(item)
    for ind in INDICATORS:
        st = _indicator_state(indicators.get(ind['id'], []), now)
        if not st:
            continue
        last, dev = st
        i_val = max(-5.0, min(5.0, ind['sign'] * dev * ind['scale']))
        raw = CAT_WEIGHT[ind['cat']] * IND_SHARE * i_val
        contribs.append(dict(kind='indicator', id=ind['id'],
                             title=f"{ind['name']}: {last:,.1f} ({dev:+.1f}% к норме 30 дней)".replace(',', ' ').replace('.', ','),
                             cat=ind['cat'], raw=raw))
    total = sum(c['raw'] for c in contribs)
    return 5 * math.tanh(total / Z), contribs


def build_timeline(events, indicators, now, days=30):
    series = []
    for k in range(days - 1, -1, -1):
        day_end = (now - dt.timedelta(days=k)).replace(hour=23, minute=59) if k else now
        val, _ = index_at(events, indicators, min(day_end, now))
        series.append(dict(date=day_end.strftime('%Y-%m-%d'), value=round(val, 2)))
    return series


WINDOW_DAYS = 150   # события старше этого вклада не дают (2^-10 от самого долгого периода полураспада)


def _active(events):
    """События, которые вообще двигают индекс, по возрастанию даты."""
    act = sorted((e for e in events if e['relevant'] and e['impact'] != 0), key=lambda e: e['date'])
    return act, [e['date'] for e in act]


def _window(act, dates, now):
    lo = bisect.bisect_left(dates, now - dt.timedelta(days=WINDOW_DAYS))
    hi = bisect.bisect_right(dates, now)
    return act[lo:hi]


def _day_end(day, limit):
    return min(dt.datetime.combine(day, dt.time(23, 59)), limit)


def daily_history(events, indicators, start, end):
    """Индекс на конец каждого дня от start до end (даты). Возвращает [(дата 'YYYY-MM-DD', значение)]."""
    act, dates = _active(events)
    limit = dt.datetime.combine(end, dt.time(23, 59))
    out, day = [], start
    while day <= end:
        now = _day_end(day, limit)
        value, _ = index_at(_window(act, dates, now), indicators, now)
        out.append((day.isoformat(), round(value, 2)))
        day += dt.timedelta(days=1)
    return out


def explain_range(events, indicators, d0, d1, samples=60):
    """Что именно двигало индекс на отрезке [d0, d1]: средний вклад каждого события и показателя в баллах индекса
    и средние оценки категорий. Для длинных отрезков берётся до `samples` равноотстоящих дней."""
    act, dates = _active(events)
    by_id = {e['id']: e for e in act}
    days = [d0 + dt.timedelta(days=k) for k in range((d1 - d0).days + 1)]
    if len(days) > samples:
        step = (len(days) - 1) / (samples - 1)
        days = [days[round(i * step)] for i in range(samples)]
    limit = dt.datetime.combine(d1, dt.time(23, 59))
    acc, cat_scores, vals = {}, {c: 0.0 for c in CATEGORIES}, []
    for day in days:
        now = _day_end(day, limit)
        value, contribs = index_at(_window(act, dates, now), indicators, now)
        vals.append(value)
        cat_raw = {c: 0.0 for c in CATEGORIES}
        for c in contribs:
            key = (c['kind'], c['id'])
            if key not in acc:
                acc[key] = dict(c, raw=0.0)
            acc[key]['raw'] += c['raw']
            cat_raw[c['cat']] += c['raw']
        for c in CATEGORIES:
            cat_scores[c] += 5 * math.tanh(cat_raw[c] / Z)
    n = len(days)
    items = []
    names = {i['id']: i['name'] for i in INDICATORS}
    for (kind, ident), c in acc.items():
        title = f"{names.get(ident, ident)}: отклонение от нормы 30 дней" if kind == 'indicator' else c['title']
        item = dict(kind=kind, id=ident, title=title, cat=c['cat'], points=round(c['raw'] / n / Z * 5, 2))
        e = by_id.get(ident) if kind == 'event' else None
        if e:
            item.update(date=e['date'].isoformat(timespec='minutes'), impact=e['impact'], source=e['source'],
                        link=e.get('link', ''))
        items.append(item)
    items.sort(key=lambda c: -abs(c['points']))
    return dict(mean=round(sum(vals) / n, 2), min=round(min(vals), 2), max=round(max(vals), 2),
                contribs=items[:12], categories=[dict(name=c, value=round(cat_scores[c] / n, 2)) for c in CATEGORIES],
                days=(d1 - d0).days + 1, sampled=n)


def summarize(events, indicators, now):
    value, contribs = index_at(events, indicators, now)
    for c in contribs:
        c['points'] = round(c['raw'] / Z * 5, 2)   # линейная оценка вклада в баллах индекса
    contribs.sort(key=lambda c: -abs(c['points']))
    cat_raw = {c: 0.0 for c in CATEGORIES}
    for c in contribs:
        cat_raw[c['cat']] += c['raw']
    cat_scores = {c: round(5 * math.tanh(v / Z), 2) for c, v in cat_raw.items()}
    return value, contribs, cat_scores

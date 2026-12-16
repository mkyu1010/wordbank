"""Daily learning plan: review first, weak words next, then new words in bundles.

Heuristic, not validated. It only decides how many items fit in the user's
chosen daily minutes using recent self-rated success rate and median valid
response time. It is kept separate from FSRS memory scheduling.
"""
from statistics import median

BUNDLE_SIZE = 5


def _median_pace(history):
    valid = [r['seconds'] for r in history if .3 <= (r['seconds'] or 0) <= 60]
    return median(valid) if valid else 12.0


def build_plan(rows, minutes, level, history, now, bundle_size=BUNDLE_SIZE, weak_limit=5):
    """rows: dicts with id, due, level, category, failures. history: recent logs (g, seconds)."""
    due = [r for r in rows if r['due'] is not None and r['due'] <= now]
    due.sort(key=lambda r: (r['due'], r['category'], r['id']))
    new = [r for r in rows if r['due'] is None]
    new.sort(key=lambda r: (abs((r['level'] or 3) - level), r['category'], r['id']))
    weak = [r for r in rows if r['due'] is not None and r['due'] > now and (r['failures'] or 0) >= 2]
    weak.sort(key=lambda r: (-(r['failures'] or 0), r['due']))

    acc = (sum(1 for r in history if r['g'] >= 3) / len(history)) if history else .75
    pace = _median_pace(history)
    budget = max(600, int(minutes) * 60)
    cap = max(1, int(budget / (pace + 12)))
    due = due[:cap]
    left = budget - len(due) * (pace + 12)
    n_new = max(0, min(25, int(left / (pace + 35) * (.5 + .5 * acc))))
    weak = weak[:weak_limit]

    items = [{'id': r['id'], 'type': '복습'} for r in due]
    items += [{'id': r['id'], 'type': '재학습'} for r in weak]
    for i, r in enumerate(new[:n_new]):
        items.append({'id': r['id'], 'type': '신규', 'bundle': i // bundle_size + 1})
    return {'items': items, 'previewed': []}

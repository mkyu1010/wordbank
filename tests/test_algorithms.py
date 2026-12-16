import unittest

from algorithms.plan import build_plan
from algorithms.review import latency_factor, review
from algorithms.similarity import similarity


def row(i, due, level=3, failures=0, category='행동'):
    return {'id': i, 'due': due, 'level': level, 'failures': failures, 'category': category}


class PlanTests(unittest.TestCase):
    def test_review_first_then_new_in_bundles(self):
        now = 1_000_000.0
        rows = [row(i, None) for i in range(1, 21)] + [row(i, now - i) for i in range(30, 36)]
        plan = build_plan(rows, 30, 3, [], now)
        items = plan['items']
        types = [i['type'] for i in items]
        self.assertEqual(types[:6], ['복습'] * 6)  # every due card comes first
        self.assertTrue(all(t == '신규' for t in types[6:]))
        new = [i for i in items if i['type'] == '신규']
        self.assertTrue(new)
        bundles = {}
        for n in new:
            bundles.setdefault(n['bundle'], []).append(n)
        self.assertEqual([len(v) for v in bundles.values()], [5] * (len(new) // 5) + ([len(new) % 5] if len(new) % 5 else []))
        self.assertEqual(len({i['id'] for i in items}), len(items))
        self.assertEqual(plan['previewed'], [])

    def test_load_scales_with_minutes_and_accuracy(self):
        now = 1_000_000.0
        rows = [row(i, None) for i in range(1, 200)]
        low = build_plan(rows, 10, 3, [], now)
        high = build_plan(rows, 60, 3, [], now)
        self.assertLessEqual(len([i for i in low['items'] if i['type'] == '신규']), 25)
        self.assertGreater(len([i for i in high['items'] if i['type'] == '신규']), len([i for i in low['items'] if i['type'] == '신규']))
        acc = [{'g': 4, 'seconds': 4} for _ in range(30)]
        fast = build_plan(rows, 30, 3, acc, now)
        slow = build_plan(rows, 30, 3, [{'g': 1, 'seconds': 50} for _ in range(30)], now)
        self.assertGreater(len([i for i in fast['items'] if i['type'] == '신규']), 0)
        self.assertLessEqual(len([i for i in slow['items'] if i['type'] == '신규']), len([i for i in fast['items'] if i['type'] == '신규']))

    def test_weak_words_inserted_after_review(self):
        now = 1_000_000.0
        rows = [row(1, now - 5), row(2, now + 99999, failures=3), row(3, None)]
        items = build_plan(rows, 30, 3, [], now)['items']
        self.assertEqual([(i['id'], i['type']) for i in items[:3]], [(1, '복습'), (2, '재학습'), (3, '신규')])


class LatencyTests(unittest.TestCase):
    def test_range_and_rules(self):
        hist = [2.0] * 10
        self.assertEqual(latency_factor(2, hist, 3), 1.0)
        self.assertAlmostEqual(latency_factor(0.4, hist, 3), 1.075)
        self.assertAlmostEqual(latency_factor(60, hist, 3), 0.9)
        for secs in (0, 0.1, 0.3, 1, 2, 5, 30, 60, 61, 1000):
            f = latency_factor(secs, hist, 3)
            self.assertGreaterEqual(f, 0.9)
            self.assertLessEqual(f, 1.1)
        self.assertEqual(latency_factor(1, [2.0] * 4, 3), 1.0)  # fewer than 5 valid history entries
        self.assertEqual(latency_factor(1, hist, 1), 1.0)  # failure is never corrected
        self.assertEqual(latency_factor(0.1, hist, 3), 1.0)  # invalid time excluded

    def test_adaptive_off(self):
        _, _, base, k, iv = review(None, None, 0, 3, 0.5, [2.0] * 10, False)
        self.assertEqual(k, 1.0)
        _, _, _, k2, _ = review(None, None, 0, 3, 0.5, [2.0] * 10, True)
        self.assertAlmostEqual(k2, 1.06875)
        self.assertGreater(iv, 0)


class SimilarityTests(unittest.TestCase):
    def test_basic(self):
        self.assertAlmostEqual(similarity('affect', 'effect'), 5 / 6)
        self.assertEqual(similarity('read', 'read'), 1.0)


if __name__ == '__main__':
    unittest.main()

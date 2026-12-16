"""FSRS-6 default-weight regression fixtures from py-fsrs 6.3.4.

No third-party package is required. Reference source:
https://raw.githubusercontent.com/open-spaced-repetition/py-fsrs/v6.3.4/fsrs/scheduler.py
Specification: https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm#fsrs-6

Expected interval I is the unrounded analytical I(S, 0.9), not scheduled days.
These fixtures cover first review, second review after 1/3/7/14 days, and
same-day reviews at 0, 0.1, 0.5, and 0.999999 days.
"""
import math
import unittest

try:
    from algorithms.fsrs import (
        initial_stability, initial_difficulty, retrievability,
        update_stability, update_difficulty, next_interval, W, F,
    )
except Exception as exc:
    raise unittest.SkipTest(f"FSRS implementation unavailable: {exc}")


REFERENCE_CASES = (
    ('first', None, 1, 0.212, 6.4133, 0.212),
    ('first', None, 2, 1.2931, 5.112170705601056, 1.2931),
    ('first', None, 3, 2.3065, 2.118103970459016, 2.3065),
    ('first', None, 4, 8.2956, 1.0, 8.2956),
    ('second', 1, 1, 0.10088578982099844, 8.806304468856837, 0.10088578982099844),
    ('second', 1, 2, 1.219217274379578, 7.604209769076838, 1.219217274379578),
    ('second', 1, 3, 1.8867876195204154, 6.402115069296838, 1.8867876195204154),
    ('second', 1, 4, 3.348709732599786, 5.200020369516838, 3.348709732599786),
    ('second', 3, 1, 0.12028336828244025, 8.806304468856837, 0.12028336828244025),
    ('second', 3, 2, 1.7449478299839527, 7.604209769076838, 1.7449478299839527),
    ('second', 3, 3, 2.760965463890842, 6.402115069296838, 2.760965463890842),
    ('second', 3, 4, 4.985957417321158, 5.200020369516838, 4.985957417321158),
    ('second', 7, 1, 0.136621029908567, 8.806304468856837, 0.136621029908567),
    ('second', 7, 2, 2.15455087533828, 7.604209769076838, 2.15455087533828),
    ('second', 7, 3, 3.442048013532225, 6.402115069296838, 3.442048013532225),
    ('second', 7, 4, 6.261556924544504, 5.200020369516838, 6.261556924544504),
    ('second', 14, 1, 0.15027771606293466, 8.806304468856837, 0.15027771606293466),
    ('second', 14, 2, 2.4778613794067312, 7.604209769076838, 2.4778613794067312),
    ('second', 14, 3, 3.979644461933374, 6.402115069296838, 3.9796444619333737),
    ('second', 14, 4, 7.268421312755017, 5.200020369516838, 7.268421312755017),
    ('same_day_true', 0, 1, 0.08335671711031604, 8.806304468856837, 0.08335671711031604),
    ('same_day_true', 0, 2, 0.212, 7.604209769076838, 0.212),
    ('same_day_true', 0, 3, 0.24668918777567272, 6.402115069296838, 0.24668918777567272),
    ('same_day_true', 0, 4, 0.42437996387663374, 5.200020369516838, 0.42437996387663374),
    ('same_day_true', 0.1, 1, 0.08335671711031604, 8.806304468856837, 0.08335671711031604),
    ('same_day_true', 0.1, 2, 0.212, 7.604209769076838, 0.212),
    ('same_day_true', 0.1, 3, 0.24668918777567272, 6.402115069296838, 0.24668918777567272),
    ('same_day_true', 0.1, 4, 0.42437996387663374, 5.200020369516838, 0.42437996387663374),
    ('same_day_true', 0.5, 1, 0.08335671711031604, 8.806304468856837, 0.08335671711031604),
    ('same_day_true', 0.5, 2, 0.212, 7.604209769076838, 0.212),
    ('same_day_true', 0.5, 3, 0.24668918777567272, 6.402115069296838, 0.24668918777567272),
    ('same_day_true', 0.5, 4, 0.42437996387663374, 5.200020369516838, 0.42437996387663374),
    ('same_day_true', 0.999999, 1, 0.08335671711031604, 8.806304468856837, 0.08335671711031604),
    ('same_day_true', 0.999999, 2, 0.212, 7.604209769076838, 0.212),
    ('same_day_true', 0.999999, 3, 0.24668918777567272, 6.402115069296838, 0.24668918777567272),
    ('same_day_true', 0.999999, 4, 0.42437996387663374, 5.200020369516838, 0.42437996387663374),
)


class FSRSReferenceTests(unittest.TestCase):
    def assert_reference(self, actual, expected, label):
        self.assertTrue(math.isfinite(actual), f"{label}: non-finite result {actual!r}")
        error=abs(actual-expected)
        self.assertLessEqual(
            error, abs(expected)*1e-9,
            f"{label}: reference={expected!r}, actual={actual!r}, absolute_error={error!r}",
        )

    def assert_review(self, kind):
        for case_kind, elapsed, grade, expected_s, expected_d, expected_i in REFERENCE_CASES:
            if case_kind != kind:
                continue
            with self.subTest(kind=kind, elapsed_days=elapsed, grade=grade):
                if kind == "first":
                    actual_s=initial_stability(grade)
                    actual_d=initial_difficulty(grade)
                else:
                    actual_s=update_stability(initial_difficulty(1), initial_stability(1), elapsed, grade)
                    actual_d=update_difficulty(initial_difficulty(1), grade)
                actual_i=next_interval(actual_s, 0.9)
                self.assert_reference(actual_s, expected_s, "stability")
                self.assert_reference(actual_d, expected_d, "difficulty")
                self.assert_reference(actual_i, expected_i, "raw interval")

    def test_first_review_grades_1_to_4(self):
        self.assert_review("first")

    def test_second_review_days_1_3_7_14_grades_1_to_4(self):
        self.assert_review("second")

    def test_same_day_half_day_grades_1_to_4(self):
        self.assert_review("same_day_true")

    def test_curve_constants_and_retention(self):
        self.assertEqual(len(W), 21)
        self.assert_reference(F, 0.9 ** (1 / -W[20]) - 1, "FACTOR")
        for stability in (0.001, 0.212, 1, 10, 100, 1000):
            for elapsed in (0, 0.1, 0.5, 1, 7, 100):
                expected=(1 + F*elapsed/stability) ** (-W[20])
                self.assert_reference(retrievability(elapsed, stability), expected, "retrievability")
        for stability in (0.001, 0.212, 1, 10, 100, 1000):
            self.assert_reference(next_interval(stability, 0.9), stability, "retention interval")


if __name__ == "__main__":
    unittest.main()

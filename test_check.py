import unittest
from collections import Counter

from check import problems


class ProblemsTest(unittest.TestCase):
    def test_steady_polling_is_healthy(self):
        polls = {t: 2000 for t in range(0, 3600, 120)}
        self.assertEqual(problems(polls, Counter(), 0, 3540, free_gb=20), [])

    def test_flags_each_kind_of_failure(self):
        polls = {t: 2000 for t in range(0, 3600, 120)}
        for t in range(1200, 2400, 120):  # a 20-minute outage
            del polls[t]
        polls[3480] = 10  # a truncated feed
        found = problems(polls, Counter({3480: 10}), 0, 3480 + 3600, free_gb=0.5)
        for expected in ("stopped", "1 gap(s)", "under half", "missing an id", "disk left"):
            self.assertTrue(any(expected in p for p in found), expected)

    def test_no_data_at_all(self):
        self.assertEqual(problems({}, Counter(), 0, 100, free_gb=20), ["no polls in the last 24 hours"])


if __name__ == "__main__":
    unittest.main()

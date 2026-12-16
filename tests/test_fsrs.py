import unittest,math
from algorithms.fsrs import *
from algorithms.review import latency_factor
from algorithms.similarity import similarity
class Tests(unittest.TestCase):
    def test_curve(self):
        self.assertEqual(retrievability(0,10),1); self.assertAlmostEqual(retrievability(10,10),.9); self.assertAlmostEqual(next_interval(10),10)
    def test_state(self):
        self.assertAlmostEqual(initial_difficulty(1),6.4133); self.assertEqual(initial_difficulty(4),1); self.assertEqual(initial_stability(4),8.2956)
        self.assertLess(update_stability(5,10,10,1),10); self.assertGreater(update_stability(5,10,10,3),10); self.assertGreaterEqual(update_stability(5,10,0,3),10)
        self.assertGreater(update_difficulty(5,1),5); self.assertLess(update_difficulty(5,4),5)
    def test_latency(self):
        self.assertEqual(latency_factor(2,[2]*5,3),1); self.assertLess(latency_factor(10,[2]*5,3),1); self.assertEqual(latency_factor(10,[2]*5,1),1)
    def test_similarity(self): self.assertAlmostEqual(similarity('affect','effect'),5/6)
if __name__=='__main__': unittest.main()

import statistics
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import humanizer
from src.char.BaseChar import BaseChar


class TestHumanizer(unittest.TestCase):
    def test_randomize_box_point_distribution(self):
        xs = []
        ys = []
        for _ in range(1000):
            rx, ry = humanizer.randomize_box_point(100, 200, 300, 100, shrink_margin=0.2)
            self.assertGreaterEqual(rx, 160)
            self.assertLessEqual(rx, 340)
            self.assertGreaterEqual(ry, 220)
            self.assertLessEqual(ry, 280)
            xs.append(rx)
            ys.append(ry)
        self.assertGreater(statistics.stdev(xs), 5.0)
        self.assertGreater(statistics.stdev(ys), 5.0)

    def test_jitter_sleep_time_combo_safe(self):
        for _ in range(500):
            val = humanizer.jitter_sleep_time(0.10, in_combat_combo=True)
            self.assertGreaterEqual(val, 0.102)
            self.assertLessEqual(val, 0.110)

    def test_jitter_sleep_time_normal(self):
        vals = []
        for _ in range(500):
            val = humanizer.jitter_sleep_time(1.0, in_combat_combo=False)
            self.assertGreaterEqual(val, 1.02)
            self.assertLessEqual(val, 1.25)
            vals.append(val)
        self.assertGreater(statistics.stdev(vals), 0.01)

    def test_generate_human_trajectory(self):
        pts = humanizer.generate_human_trajectory(960, 540, (100, 100))
        self.assertGreaterEqual(len(pts), 4)
        self.assertLessEqual(len(pts), 10)
        self.assertEqual(pts[-1][:2], (960, 540))

    def test_base_char_perform_sets_combo_context(self):
        task = Mock()
        task._in_combat_combo = False
        char = BaseChar(task, 0, char_name="TestChar")

        observed_in_do_perform = []

        def fake_do_perform():
            observed_in_do_perform.append(task._in_combat_combo)

        char.do_perform = fake_do_perform
        char.perform()

        self.assertEqual(observed_in_do_perform, [True])
        self.assertFalse(task._in_combat_combo)


if __name__ == "__main__":
    unittest.main()

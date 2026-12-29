"""T04 · 프로그램 할당 한도와 디스크 여유를 각각 검사한다."""

import unittest
from concurrent.futures import ThreadPoolExecutor

from backend.market_data import DriveBudget


GB = 10**9


class DriveBudgetTests(unittest.TestCase):
    def test_other_files_do_not_count_against_the_program_limit(self):
        drive = DriveBudget("local", 500 * GB, 100 * GB, 220 * GB)
        self.assertEqual(drive.limit_bytes, 250 * GB)
        self.assertEqual(drive.available_bytes, 150 * GB)
        self.assertEqual(drive.status, "available")
        drive.measure(500 * GB, 100 * GB, 10 * GB)
        self.assertFalse(drive.reserve("large", 11 * GB))
        self.assertTrue(drive.reserve("small", 10 * GB))
        drive.commit("small", 10 * GB)
        self.assertEqual(drive.status, "disk_space")

    def test_exact_bytes_after_safety_margin_and_prior_reservations(self):
        drive = DriveBudget("local", 500 * GB, 240 * GB, 160 * GB, safety_bytes=2 * GB)
        self.assertTrue(drive.reserve("pending", 4 * GB))
        self.assertFalse(drive.reserve("pending", 1))
        self.assertEqual(drive.available_bytes, 4 * GB)
        self.assertFalse(drive.reserve("copy", 4 * GB + 1))
        self.assertTrue(drive.reserve("copy", 4 * GB))
        self.assertEqual(drive.status, "reserved")
        drive.release("pending")
        self.assertEqual(drive.available_bytes, 4 * GB)

    def test_fractional_limit_is_rounded_down_and_full_or_exceeded_blocks_growth(self):
        drive = DriveBudget("local", 100001, 49999, 100)
        self.assertEqual(drive.available_bytes, 1)
        self.assertTrue(drive.reserve("last", 1))
        drive.commit("last", 1)
        for used in (50000, 50001):
            drive.measure(100001, used, 100)
            self.assertEqual(drive.status, "program_limit")
            self.assertEqual(drive.available_bytes, 0)
            self.assertFalse(drive.reserve("extra", 1))

    def test_peak_includes_temporary_copy_and_cannot_borrow_from_another_drive(self):
        drive = DriveBudget("first", 100, 30, 40)
        other = DriveBudget("second", 500, 0, 500)
        self.assertFalse(drive.reserve("copy", 10, temporary_bytes=11))
        self.assertTrue(drive.reserve("copy", 10, temporary_bytes=10))
        self.assertFalse(drive.reserve("write", 1))
        self.assertTrue(other.reserve("write", 1))
        with self.assertRaises(ValueError):
            drive.commit("copy", 11)
        self.assertEqual(drive.available_bytes, 0)
        drive.commit("copy", 8)
        self.assertEqual(drive.available_bytes, 12)
        self.assertEqual(other.available_bytes, 249)
        with self.assertRaises(ValueError):
            drive.commit("copy", 8)
        with self.assertRaises(ValueError):
            drive.release("copy")

    def test_deteriorating_or_unknown_measurement_blocks_even_reserved_write(self):
        drive = DriveBudget("local", 100, 20, 30)
        self.assertTrue(drive.reserve("backup", 20))
        for values in ((None, 20, 30), (100, None, 30), (100, 20, None), (100, 20, 19)):
            drive.measure(*values)
            if None in values:
                self.assertEqual(drive.status, "unknown")
                self.assertIsNone(drive.available_bytes)
            self.assertFalse(drive.reserve("next", 1))
            with self.assertRaises(ValueError):
                drive.commit("backup", 20)
        drive.measure(100, 20, 25)
        self.assertEqual(drive.available_bytes, 5)
        drive.commit("backup", 20)
        self.assertEqual(drive.available_bytes, 5)

    def test_invalid_input_cannot_reuse_last_good_measurement(self):
        drive = DriveBudget("local", 100, 10, 20)
        for value in (True, -1, 1.5):
            with self.assertRaises(ValueError):
                drive.reserve("copy", 1, temporary_bytes=value)
        for values in ((100, 90, 11), (100, -1, 20), (True, 0, 0)):
            with self.assertRaises(ValueError):
                drive.measure(*values)
            self.assertFalse(drive.reserve("copy", 1))

    def test_parallel_requests_share_one_available_budget(self):
        drive = DriveBudget("local", 100, 30, 40)
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted = list(pool.map(lambda i: drive.reserve(str(i), 3, temporary_bytes=1),
                                     range(40)))
        self.assertEqual(sum(accepted), 5)
        self.assertEqual(drive.available_bytes, 0)

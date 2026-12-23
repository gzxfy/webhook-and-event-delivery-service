import unittest
from delivery import is_retryable, backoff_seconds

class RetryPolicyTests(unittest.TestCase):
    def test_retryable_status_codes(self):
        for code in [None, 408, 429, 500, 502, 503, 504]:
            with self.subTest(status_code=code):
                self.assertTrue(is_retryable(code))

    def test_non_retryable_status_codes(self):
        for code in [400, 401, 403, 404, 405, 422]:
            with self.subTest(status_code=code):
                self.assertFalse(is_retryable(code))

    def test_retry_backoff_seconds(self):
        # Test the backoff_seconds function for various attempt numbers
        expected_backoffs = {
            1: 5,
            2: 10,
            3: 20,
            4: 40,
            5: 80,
            6: 160,
            7: 320,
            8: 640,
            9: 1280,
            10: 2560,
            11: 3600  # Should cap at 3600 seconds
        }
        # Full jitter: the delay is random between 0 and the exponential ceiling,
        # so check the range many times instead of one exact value.
        for attempt_number, ceiling in expected_backoffs.items():
            with self.subTest(attempt_number=attempt_number):
                for _ in range(100):
                    delay = backoff_seconds(attempt_number)
                    self.assertGreaterEqual(delay, 0)
                    self.assertLessEqual(delay, ceiling)


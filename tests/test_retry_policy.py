import unittest
from delivery import is_retryable

class RetryPolicyTests(unittest.TestCase):
    def test_retryable_status_codes(self):
        for code in [None, 408, 429, 500, 502, 503, 504]:
            with self.subTest(status_code=code):
                self.assertTrue(is_retryable(code))

    def test_non_retryable_status_codes(self):
        for code in [400, 401, 403, 404, 405, 422]:
            with self.subTest(status_code=code):
                self.assertFalse(is_retryable(code))
"""Local pairing CLI exit-status contract."""

import unittest

from scripts.pair_device import exit_code_for_response


class PairDeviceExitCodeTests(unittest.TestCase):
    def test_success_replies_return_zero(self):
        self.assertEqual(exit_code_for_response("OK"), 0)
        self.assertEqual(exit_code_for_response('OK {"open": true}'), 0)
        self.assertEqual(
            exit_code_for_response('OK {"open": false, "pairable": false, "pairable_stable": true}'),
            0,
        )

    def test_errors_and_empty_replies_are_nonzero(self):
        self.assertEqual(exit_code_for_response(""), 1)
        self.assertEqual(exit_code_for_response("ERR unknown command"), 1)
        self.assertEqual(exit_code_for_response("OK not-json"), 1)

    def test_closed_window_with_pairable_or_unknown_adapter_is_nonzero(self):
        self.assertEqual(exit_code_for_response('OK {"open": false, "pairable": true}'), 1)
        self.assertEqual(exit_code_for_response('OK {"open": false, "pairable": null}'), 1)
        self.assertEqual(exit_code_for_response('OK {"open": false}'), 1)
        self.assertEqual(
            exit_code_for_response('OK {"open": false, "pairable": false, "pairable_stable": false}'),
            1,
        )


if __name__ == "__main__":
    unittest.main()

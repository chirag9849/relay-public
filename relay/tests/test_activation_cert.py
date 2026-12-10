"""Activation on a fresh Windows: a missing root certificate is fetched once, then one more try (2026-12-10).
Fakes only: no network, no PowerShell."""
import ssl
import subprocess
import unittest
import urllib.error
from unittest import mock

import activation as A


def cert_error():
    return urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate"))


class Reply:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        return b'{"ok": true}'


URL = "https://relay-invite.example.workers.dev/v1/activate"


class CertRetry(unittest.TestCase):
    def run_post(self, effects, platform="win32", fetched=True):
        with mock.patch.object(A.urllib.request, "urlopen", side_effect=effects) as opened, \
                mock.patch.object(A.sys, "platform", platform), \
                mock.patch.object(A, "_fetch_root", return_value=fetched) as fetch:
            try:
                out = A._post(URL, {"pin": "x"}, 5)
            except Exception as err:      # noqa: BLE001 - the test looks at what came out
                out = err
        return out, opened.call_count, fetch.call_count

    def test_windows_fetches_then_retries(self):
        out, calls, fetches = self.run_post([cert_error(), Reply()])
        self.assertEqual((out, calls, fetches), (b'{"ok": true}', 2, 1))

    def test_second_failure_raised(self):
        out, calls, _ = self.run_post([cert_error(), cert_error()])
        self.assertIsInstance(out, urllib.error.URLError)
        self.assertEqual(calls, 2)

    def test_mac_untouched(self):
        out, calls, fetches = self.run_post([cert_error(), Reply()], platform="darwin")
        self.assertIsInstance(out, urllib.error.URLError)
        self.assertEqual((calls, fetches), (1, 0))

    def test_other_errors_untouched(self):
        out, calls, fetches = self.run_post([urllib.error.URLError(TimeoutError("timed out")), Reply()])
        self.assertIsInstance(out, urllib.error.URLError)
        self.assertEqual((calls, fetches), (1, 0))

    def test_fetch_failed_no_retry(self):
        out, calls, _ = self.run_post([cert_error(), Reply()], fetched=False)
        self.assertIsInstance(out, urllib.error.URLError)
        self.assertEqual(calls, 1)

    def test_fetch_root_passes_origin_only(self):
        seen = []

        def run(argv, **kw):
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0, "ok\n", "")
        self.assertTrue(A._fetch_root(URL, run=run))
        self.assertIn("'https://relay-invite.example.workers.dev/'", seen[0][-1])
        self.assertNotIn("/v1/activate", seen[0][-1])
        self.assertFalse(A._fetch_root("http://a.dev/", run=run))
        self.assertEqual(len(seen), 1)

    def test_origin(self):
        self.assertEqual(A.https_origin("https://a.dev:8443/x"), "https://a.dev:8443/")
        for bad in ("http://a.dev/", "https://a'b.dev/", "file:///c", "x"):
            self.assertIsNone(A.https_origin(bad), bad)


if __name__ == "__main__":
    unittest.main()

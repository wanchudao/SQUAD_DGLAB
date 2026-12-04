import unittest
from squad_v2.logging_utils import redact

class PairCodeRedaction(unittest.TestCase):
    def test_pairing_credentials_never_reach_logs(self):
        for text in ('pair_code=PRIVATE_EXAMPLE', 'pairing_code=PRIVATE_EXAMPLE', '{"pair_code":"PRIVATE_EXAMPLE"}', "{'pairing_code': 'PRIVATE_EXAMPLE'}", 'Bearer PRIVATE_EXAMPLE', 'token=PRIVATE_EXAMPLE'):
            with self.subTest(text=text):
                result=redact(text)
                self.assertNotIn('PRIVATE_EXAMPLE',result)
                self.assertIn('[REDACTED]',result)

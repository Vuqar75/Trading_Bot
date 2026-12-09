import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from research.eth_micro_scalp import SEC
from research.gpt_scalp_blind import lookup, sha, verify_decisions


class GptScalpBlindTest(unittest.TestCase):
    def test_chronological_lookup_ignores_future_quote(self):
        t = np.array([0, SEC, 2*SEC])
        quotes = t, np.array([100., 101., 1000.]), np.array([102.,103.,1002.]), np.ones(3), np.ones(3)
        usable, mid, _, _ = lookup(quotes,np.array([SEC+1]))
        self.assertTrue(usable[0])
        self.assertEqual(mid[0], 102)

    def test_packet_rejects_duplicate_or_unrecognized_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            packet = Path(folder)/'packet.json'
            packet.write_text(json.dumps({'cases':[{'id':'S01'}]}))
            digest = sha(packet)
            private = {'packet_sha256':digest,'mapping':{'S01':{}}}
            row = {'id':'S01','action':'LONG'}
            self.assertEqual(verify_decisions(packet,{'packet_sha256':digest,'decisions':[row]},private), {'S01':'LONG'})
            with self.assertRaisesRegex(ValueError,'decision_coverage'):
                verify_decisions(packet,{'packet_sha256':digest,'decisions':[row,row]},private)
            with self.assertRaisesRegex(ValueError,'decision_action'):
                verify_decisions(packet,{'packet_sha256':digest,'decisions':[dict(row,action='BUY')]},private)

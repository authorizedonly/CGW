import json
import os
import tempfile
import unittest
from unittest.mock import patch

import requests
import bot
import sources


class SourcesTests(unittest.TestCase):
    def test_estimate_and_invalid_rows(self):
        data = sources.estimate('BTC', 'Test', [(100., 'C', 2., .01, 100.),
                                                (100., 'P', 1., .01, 100.),
                                                (200., 'P', float('nan'), .01, 100.)])
        self.assertAlmostEqual(data['metrics']['netGamma'], 1.)
        self.assertEqual(data['metrics']['putCallRatio'], .5)
        self.assertEqual(len(data['profile']), 1)
        with self.assertRaises(ValueError):
            sources.estimate('BTC', 'Test', [])

    @patch('sources.get_json')
    def test_bybit(self, get):
        get.return_value = {'retCode': 0, 'result': {'list': [
            {'symbol': 'BTC-30DEC30-100-C', 'indexPrice': '100', 'gamma': '.01', 'openInterest': '2'}]}}
        self.assertEqual(sources.bybit('BTC')['metrics']['netGamma'], 2.)
        get.return_value = {'retCode': 10001, 'retMsg': 'bad'}
        with self.assertRaises(ValueError):
            sources.bybit('BTC')

    @patch('sources.get_json')
    def test_deribit(self, get):
        get.return_value = {'result': [{'instrument_name': 'BTC-30DEC30-100-C', 'underlying_price': 100,
                                        'open_interest': 2, 'mark_iv': 50}]}
        self.assertGreater(sources.deribit('BTC')['metrics']['netGamma'], 0)

    @patch('bot.sources.bybit')
    @patch('bot.sources.deribit')
    @patch('bot.get_cryptogamma')
    @patch('bot.API_TOKEN', 'token')
    def test_fallback(self, cg, deribit, bybit):
        cg.side_effect = requests.HTTPError('401')
        deribit.side_effect = ValueError('no data')
        bybit.return_value = {'source': 'Bybit'}
        self.assertEqual(bot.get_gamma_data('BTC')['source'], 'Bybit')

    def test_chart_and_message(self):
        data = sources.estimate('BTC', 'Bybit', [(100., 'C', 2., .01, 100.)])
        with tempfile.TemporaryDirectory() as d:
            path = bot.create_chart('BTC', data, os.path.join(d, 'chart.png'))
            with open(path, 'rb') as image:
                self.assertEqual(image.read(8), b'\x89PNG\r\n\x1a\n')
        self.assertIn('Posisi dealer aktual tidak diketahui', bot.build_message('BTC', data))
        self.assertIn('Bybit', bot.build_message('BTC', data))

    def test_partial_failure_preserves_old_and_saves_new(self):
        data = sources.estimate('BTC', 'Bybit', [(100., 'C', 2., .01, 100.)])
        with tempfile.TemporaryDirectory() as d, patch.object(bot, 'MESSAGE_FILE', os.path.join(d, 'ids.json')), \
             patch.object(bot, 'DISCORD_WEBHOOK_URL', 'https://example.com/webhook'), \
             patch.object(bot, 'get_gamma_data', side_effect=[data, RuntimeError('failure')]), \
             patch.object(bot, 'send_discord', return_value='newbtc'), \
             patch.object(bot, 'delete_message', return_value=False):
            bot.save_message_ids({'BTC': 'oldbtc', 'ETH': 'oldeth'})
            with self.assertRaises(SystemExit):
                bot.main()
            state = bot.load_old_messages()
            self.assertEqual(state['BTC'], 'newbtc')
            self.assertEqual(state['ETH'], 'oldeth')
            self.assertEqual(state['pending'], ['oldbtc'])

    @patch('bot.requests.post')
    @patch.object(bot, 'DISCORD_WEBHOOK_URL', 'https://example.com/webhook?thread_id=123')
    def test_webhook_query(self, post):
        post.return_value.json.return_value = {'id': '1'}
        with tempfile.NamedTemporaryFile() as f:
            bot.send_discord('BTC', 'hello', f.name)
        url = post.call_args.args[0]
        self.assertIn('thread_id=123', url)
        self.assertIn('wait=true', url)

if __name__ == '__main__':
    unittest.main()

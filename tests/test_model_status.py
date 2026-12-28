import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from model_status import status
from assist import ollama_metrics

class ModelStatus(unittest.TestCase):
    def test_metrics_reject_invalid_optional_counters(self):
        for value in (True,-1,float('nan'),float('inf'),'fast'):
            result=ollama_metrics({'eval_count':value,'eval_duration':value,'load_duration':value},20)
            self.assertIsNone(result['decode_tokens_per_second'])
            self.assertIsNone(result['load_ms'])
        self.assertIsNone(ollama_metrics({'eval_count':10,'eval_duration':0},20)['decode_tokens_per_second'])
    @patch.dict(os.environ, {'OLLAMA_URL':'http://127.0.0.1:11434','OLLAMA_MODEL':'test'})
    def test_installed_is_not_loaded_and_no_generation(self):
        opener=Mock()
        opener.open.side_effect=[io.BytesIO(json.dumps({'models':[{'name':'test'}]}).encode()),io.BytesIO(b'{"models":[]}')]
        with patch('urllib.request.build_opener',return_value=opener):
            result=status()
        self.assertEqual(result['state'],'installed')
        self.assertFalse(result['generation_tested'])
        self.assertEqual([c.args[0].rsplit('/',1)[-1] for c in opener.open.call_args_list],['tags','ps'])
    @patch.dict(os.environ, {'OLLAMA_URL':'http://user:password@host'})
    def test_credentials_not_used(self):
        with patch('urllib.request.build_opener') as opener:
            self.assertEqual(status()['state'],'invalid_configuration')
            opener.assert_not_called()

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from model_status import status

class ModelStatus(unittest.TestCase):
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

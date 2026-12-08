import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import backend

class Tests(unittest.TestCase):
    def test_remove_only_stopped_registration_and_keep_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
            root=Path(tmp)/'.orbit';root.mkdir()
            log=root/'experiment.log';log.write_text('evidence')
            service={'id':'test','name':'test','kind':'training-monitor','folder':str(root)}
            other={'id':'other'};backend.write(root/'services.json',[service,other])
            with patch.object(backend,'processes',return_value=[]):backend.delete_monitor(service)
            self.assertEqual(backend.registry(),[other]);self.assertEqual(log.read_text(),'evidence')
            archive=next((root/'archives/test').glob('*/archive.json'))
            self.assertEqual(json.loads(archive.read_text(encoding='utf-8'))['reason'],'user_requested_removal')
    def test_running_and_changed_registration_refused(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
            root=Path(tmp)/'.orbit';root.mkdir()
            s={'id':'test','name':'test','kind':'training-monitor'}
            backend.write(root/'services.json',[s]);before=(root/'services.json').read_bytes()
            with patch.object(backend,'processes',return_value=[object()]):
                with self.assertRaises(RuntimeError):backend.delete_monitor(s)
            with self.assertRaises(RuntimeError):backend.delete_monitor(dict(s,name='old'))
            self.assertEqual((root/'services.json').read_bytes(),before)
            with self.assertRaises(ValueError):backend.delete_monitor(dict(s,kind='message-bridge'))

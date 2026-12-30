import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from core import backend as b

class Tests(unittest.TestCase):
    def test_completion_not_failure(self):
        with tempfile.TemporaryDirectory() as d,patch.object(b,'BASE',Path(d)):
            s=dict(id='test',scripts=[],terminal='stop.json')
            for reason,expected in [('verified_complete_notification_sent',True),('24h_monitor_limit_requires_review',False),('failed',False),('manual_stop',False)]:
                b.write(Path(d)/'stop.json',dict(reason=reason));self.assertEqual(b.finished(s),expected)
            b.write(Path(d)/'stop.json',dict(reason='verified_complete_notification_sent'))
            with patch.object(b,'processes',return_value=[]):self.assertTrue(b.snapshot(s)['hidden'])
            with self.assertRaises(RuntimeError):b.start(s)
    def test_scheduled_frontier_uses_publish_receipt_not_process_presence(self):
        import datetime
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            report=root/'week.md';report.write_text('# Weekly report',encoding='utf-8')
            today=datetime.date.today().isoformat()
            health=root/'health.json';config=root/'config.json';receipt=root/'latest_report.json'
            b.write(health,dict(status='collected',time=datetime.datetime.now().isoformat(),eligible=12))
            b.write(config,dict(report_dir=str(root)))
            b.write(receipt,dict(status='published',report=str(report),date=today,count=2))
            service=dict(id='frontier',kind='frontier-tracker',scripts=[],folder=folder,health=str(health),config=str(config))
            state=b.snapshot(service,[])
            self.assertEqual(state['status'],'今日已发布')
            self.assertEqual(state['frontier']['count'],2)
            self.assertEqual(state['frontier']['eligible'],12)
            self.assertFalse(state['hidden'])
            b.write(health,dict(status='failed',time=datetime.datetime.now().isoformat()))
            self.assertEqual(b.snapshot(service,[])['status'],'最近采集失败')
    def test_process_match(self):
        import subprocess,sys
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/'worker.py'
            script.write_text('import time; time.sleep(30)')
            proc=subprocess.Popen([sys.executable,str(script)])
            try:
                self.assertIn(proc.pid,[p.pid for p in b.processes(dict(scripts=[str(script)]))])
                self.assertNotIn(proc.pid,[p.pid for p in b.processes(dict(scripts=[str(Path(folder)/'other'/'worker.py')]))])
            finally:
                proc.terminate();proc.wait(timeout=5)

if __name__=='__main__':unittest.main()

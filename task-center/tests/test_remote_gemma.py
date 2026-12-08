import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]/'services/remote-gemma'


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe = load('remote_probe')
manager = load('manager')


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(run_id='old', token='private', status='stopped')
        self.suite = Mock()
        self.suite.STATE.read_text.side_effect=lambda:json.dumps(self.state)
        self.suite.tagged.return_value=[]
        self.suite.alive.return_value=False
        self.suite.inventory.return_value=[dict(index=0,idle=True)]
        self.req=dict(hostname='node',uid=1001,root='/srv/example/gemma',action='status')
        p=patch.object(probe,'missing_runtime',return_value=[])
        self.missing=p.start();self.addCleanup(p.stop)
        for target,value in [('socket.gethostname','node'),('os.getuid',1001)]:
            p=patch.object(getattr(probe,target.split('.')[0]),target.split('.')[1],return_value=value,create=True)
            p.start();self.addCleanup(p.stop)
        p=patch.object(probe.importlib.util,'module_from_spec',return_value=self.suite)
        p.start();self.addCleanup(p.stop)
        p=patch.object(probe.importlib.util,'spec_from_file_location',return_value=Mock())
        p.start();self.addCleanup(p.stop)
        self.run=patch.object(probe.subprocess,'run').start()
        self.addCleanup(patch.stopall)
        self.run.return_value=SimpleNamespace(returncode=0,stdout='submitted',stderr='')

    def test_read_only_status_no_secrets(self):
        value=probe.execute(self.req)
        self.assertNotIn('token',value);self.run.assert_not_called()

    def test_wrong_node_refused(self):
        with self.assertRaises(RuntimeError):probe.execute(dict(self.req,hostname='other',action='stop'))
        self.run.assert_not_called()

    def test_active_start_refused(self):
        self.suite.alive.return_value=True
        with self.assertRaises(RuntimeError):probe.execute(dict(self.req,action='start',gpu_ids=[0]))
        self.run.assert_not_called()

    def test_busy_selection_refused(self):
        self.suite.choose.side_effect=ValueError('busy')
        with self.assertRaises(ValueError):probe.execute(dict(self.req,action='start',gpu_ids=[0]))
        self.run.assert_not_called()

    def test_selection_forwarded_exactly(self):
        probe.execute(dict(self.req,action='start',gpu_ids=[2,3]))
        self.assertEqual(self.run.call_args.args[0],['bash',str(Path('/srv/example/gemma/start_gemma_eval.sh')),'--gpu-ids','2,3'])

    def test_missing_query_script_refused_before_start(self):
        self.missing.return_value=['/srv/example/gemma/simuhome_qt1_feasible_eval.py']
        with self.assertRaisesRegex(RuntimeError,'未启动模型'):
            probe.execute(dict(self.req,action='start',gpu_ids=[0]))
        self.run.assert_not_called()

    def test_stop_changed_run_refused(self):
        with self.assertRaises(RuntimeError):probe.execute(dict(self.req,action='stop',run_id='new'))
        self.run.assert_not_called()

    def test_stop_uses_owned_launcher(self):
        probe.execute(dict(self.req,action='stop',run_id='old'))
        self.assertEqual(self.run.call_args.args[0],['bash',str(Path('/srv/example/gemma/stop_gemma_eval.sh'))])

    def test_failed_command_propagates(self):
        self.run.return_value=SimpleNamespace(returncode=1,stdout='',stderr='failure')
        with self.assertRaisesRegex(RuntimeError,'failure'):probe.execute(dict(self.req,action='stop',run_id='old'))

    def test_invalid_gpu_list(self):
        for ids in [[],[1,1],['0; reboot'],[-1]]:
            with self.assertRaises(ValueError):probe.execute(dict(self.req,action='start',gpu_ids=ids))
        self.run.assert_not_called()

    def test_alias_injection_refused(self):
        with self.assertRaises(ValueError):manager.validate(dict(gateway='example-gateway',node='-oProxyCommand=bad'))


class TransportTests(unittest.TestCase):
    def test_direct_and_jump_transport(self):
        import tempfile
        for direct in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'config.json'
                path.write_text(json.dumps(dict(gateway='example-gateway',node='example-node',direct=direct,hostname='host',uid=0,root='/srv/example/gemma')))
                with patch.object(manager.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='{"ok":true,"result":{}}',stderr='')) as run:
                    manager.invoke(path)
                command=run.call_args.args[0]
                self.assertEqual(command[-2],'example-gateway')
                self.assertEqual(command[-1].startswith('python3 - '),direct)
                self.assertEqual('example-node' in command[-1],not direct)

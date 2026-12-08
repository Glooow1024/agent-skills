import unittest
from unittest.mock import patch
from adapters import gemma


class ManualStatusTests(unittest.TestCase):
    def setUp(self):
        self.service=dict(id='test-manual',config='unused',health='unused')
        gemma.cache.pop(self.service['id'],None)

    def tearDown(self):
        gemma.cache.pop(self.service['id'],None)

    def test_open_and_poll_never_connect(self):
        with patch.object(gemma.manager,'invoke') as invoke:
            for _ in range(20):
                self.assertEqual(gemma.snapshot(self.service)['status'],'未获取状态')
            invoke.assert_not_called()

    def test_old_snapshot_never_refreshes(self):
        gemma.cache[self.service['id']]=dict(received_at=1,status='running',active=True)
        with patch.object(gemma.manager,'invoke') as invoke:
            for _ in range(20):
                self.assertEqual(gemma.snapshot(self.service)['status'],'运行中（上次获取）')
            invoke.assert_not_called()

    def test_manual_fetch_connects_once(self):
        with patch.object(gemma.manager,'invoke',return_value=dict(active=True,status='running')) as invoke, patch.object(gemma.backend,'write'):
            gemma.refresh(self.service)
            for _ in range(20):gemma.snapshot(self.service)
            invoke.assert_called_once_with('unused')

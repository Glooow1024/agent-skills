import unittest
from unittest.mock import Mock
from ui.app import App,completed

class Tests(unittest.TestCase):
    def test_periodic_update_keeps_widgets(self):
        app=App.__new__(App);app.page='home';app.draw=Mock();app.updates=[Mock(),Mock()]
        for _ in range(5):app.update_values()
        app.draw.assert_not_called()
        self.assertEqual(app.updates[0].call_count,5)
    def test_history_only_rebuilds_on_membership_change(self):
        app=App.__new__(App);app.page='history';app.row_ids=('done',);app.draw=Mock();app.updates=[Mock()]
        app.cache={'done':dict(id='done',group='训练监测',hidden=True)}
        app.update_values();app.draw.assert_not_called()
        app.cache={};app.update_values();app.draw.assert_called_once()
    def test_completion_time(self):
        self.assertEqual(completed(0),'1970-01-01  08:00:00  北京时间')
        self.assertEqual(completed(None),'未记录完成时间')
    def test_training_category_uses_kind_not_group_label(self):
        app=App.__new__(App)
        app.cache={
            'multiview':dict(id='multiview',kind='training-monitor',group='训练监控',hidden=False),
            'evaluation':dict(id='evaluation',kind='training-monitor',group='评测监测',hidden=False),
            'gemma':dict(id='gemma',kind='remote-gemma',group='推理服务',hidden=False),
            'frontier':dict(id='frontier',kind='frontier-tracker',group='研究辅助',hidden=False),
            'finished':dict(id='finished',kind='training-monitor',group='训练监控',hidden=True),
        }
        app.page='monitors'
        self.assertEqual([r['id'] for r in app.visible_rows()],['multiview','evaluation'])
        app.page='services'
        self.assertEqual([r['id'] for r in app.visible_rows()],['gemma'])
        app.page='frontier'
        self.assertEqual([r['id'] for r in app.visible_rows()],['frontier'])
        app.page='history'
        self.assertEqual([r['id'] for r in app.visible_rows()],['finished'])
if __name__=='__main__':unittest.main()

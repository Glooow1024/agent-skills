import copy
import unittest
from eta import estimate

class Tests(unittest.TestCase):
    def setUp(self):
        self.mapping={'total':'counts.target','series':'series'}
        self.probe={'time':1000,'status':'training','counts':{'target':100},'signals':[],
                    'ranks':[{'step':20,'time':999,'status':'training'},{'step':19,'time':999,'status':'training'}],
                    'series':[{'step':i,'seconds':10,'source_count':1} for i in range(1,21)]}
    def test_slowest_rank_and_robust_speed(self):
        self.probe['series'][5]['seconds']=9000
        e=estimate(self.probe,self.mapping,1001)
        self.assertEqual(e['remaining_seconds'],810);self.assertEqual(e['finish_at'],1810)
    def test_pause_stale_failure_and_evaluation(self):
        for status in ('user_paused','failed','evaluating','needs_quality_review'):
            d=copy.deepcopy(self.probe);d['status']=status
            self.assertFalse(estimate(d,self.mapping,1001)['available'])
        self.assertFalse(estimate(self.probe,self.mapping,2000)['available'])
        self.probe['ranks'][0]['time']=0
        self.assertFalse(estimate(self.probe,self.mapping,1001)['available'])
    def test_stage_change_requires_new_samples(self):
        self.probe['series'][-2]['training_revision']='old-recipe'
        self.assertFalse(estimate(self.probe,self.mapping,1001)['available'])
    def test_target_is_current_authorized_stage(self):
        self.probe['protocol']={'total_steps':20000}
        self.assertEqual(estimate(self.probe,self.mapping,1001)['total'],100)
        self.probe['counts']['target']=19
        self.assertFalse(estimate(self.probe,self.mapping,1001)['available'])
    def test_missing_or_invalid_speed(self):
        for row in self.probe['series']:row['seconds']=float('nan')
        self.assertFalse(estimate(self.probe,self.mapping,1001)['available'])
    def test_probe_with_anomaly_does_not_predict(self):
        self.probe['signals']=['no_progress']
        self.assertFalse(estimate(self.probe,self.mapping,1001)['available'])

import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from service import Bridge, accepted, rejection_reason, save

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=dict(enabled=True,owner_id='ou_owner',bot_id='ou_bot',chat_id='oc_group',thread_id='training',profile='test')
        self.e=dict(type='im.message.receive_v1',sender_type='user',sender_id='ou_owner',chat_type='group',chat_id='oc_group',
            message_type='text',message_id='om_one',mentions=[dict(id='ou_bot')],content='@助手 查询状态',create_time=str(int(time.time()*1000)))
    def test_filters(self):
        self.assertTrue(accepted(self.e,self.c))
        for k,v in dict(sender_type='bot',sender_id='ou_other',chat_id='oc_other',chat_type='p2p',mentions=[],message_type='post',create_time='0').items():
            e=copy.deepcopy(self.e);e[k]=v;self.assertFalse(accepted(e,self.c),k)
        c=dict(self.c,enabled=False);self.assertFalse(accepted(self.e,c))
        for mentions in (None, [None], 'ou_bot'):
            self.assertEqual(rejection_reason(dict(self.e,mentions=mentions),self.c),'missing_bot_mention')
        self.assertEqual(rejection_reason([],self.c),'invalid_event')

    def test_control_reply_precedes_end_to_end_plain_text_dispatch(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            b=Bridge(self.c,Path(d))
            try:
                e=dict(self.e, mentions=[dict(id='ou_bot', name='助手', key='@_user_1')])
                plain=dict(e,content='看看最新进度 @助手')
                self.assertTrue(b.receive(plain))
                self.assertTrue(b.receive(dict(e,message_id='om_list',content='\u200b@助手\u200b／任务')))
                self.assertFalse(b.receive(dict(e,message_id='om_no_mention',mentions=[])))
                calls=[]
                def reply(job,key,text):
                    calls.append((key,text))
                    return True
                def dispatch(args,**kwargs):
                    request=json.loads(Path(args[-1]).read_text(encoding='utf-8'))
                    calls.append(('dispatch',request['message']))
                    return SimpleNamespace(stdout='{"state":"started","submission_id":"s1"}')
                with patch.object(b,'reply',side_effect=reply),patch('service.subprocess.run',side_effect=dispatch):
                    b.tick()
                self.assertEqual([k for k,_ in calls],['control','received','dispatch'])
                self.assertIn('任务列表',calls[0][1])
                self.assertIn('看看最新进度\n',calls[-1][1])
                self.assertNotIn('@助手',calls[-1][1])
                health=json.loads((Path(d)/'health.json').read_text(encoding='utf-8'))
                self.assertEqual(health['events']['missing_bot_mention'],1)
            finally:
                b.db.close()
    def test_new_message_and_serial_dispatch(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            b=Bridge(self.c,Path(d));b.receive(self.e)
            self.assertFalse(b.receive(dict(self.e,event_id='redelivery')))
            self.assertTrue(b.receive(dict(self.e,message_id='om_two')))
            with patch.object(b,'reply',return_value=True), patch('service.subprocess.run',return_value=SimpleNamespace(stdout='{"state":"started","submission_id":"s1"}')) as wake:
                b.tick();self.assertEqual(wake.call_count,1)
                first=json.loads(b.db.execute('SELECT data FROM jobs WHERE id=?',('om_one',)).fetchone()[0])
                save(Path(d)/'acks'/f"{first['token']}.json",dict(request_id=first['token'],status='completed',text='完成'))
                first['next_try']=0;b.put(first)
                b.tick();self.assertEqual(wake.call_count,2)
            b.db.close()

    def test_unsupported_content_replies_only_to_authorized_mentions(self):
        with tempfile.TemporaryDirectory() as d:
            b=Bridge(self.c,Path(d))
            self.addCleanup(b.db.close)
            bad_messages = (
                dict(message_type='post',content='rich text'),
                dict(content=''),
                dict(content='{"text": []}'),
                dict(content='x'*12001),
            )
            for i,change in enumerate(bad_messages):
                event=dict(self.e,**change)
                event['message_id']=f'om_bad_{i}'
                self.assertTrue(b.receive(event))
                self.assertFalse(b.receive(event))
                for filters in (dict(mentions=[]),dict(sender_id='other'),dict(chat_id='other'),dict(create_time='0')):
                    self.assertFalse(b.receive(dict(event,**filters) | {'message_id':'om_ignored'}))
            with patch.object(b,'reply',return_value=True) as replies,patch('service.subprocess.run') as wake:
                b.tick()
                b.tick()
                wake.assert_not_called()
                self.assertEqual(replies.call_count,len(bad_messages))
                self.assertTrue(all(call.args[1]=='control' and '纯文本' in call.args[2] for call in replies.call_args_list))
            b.db.close()

    def test_status_for_blocked_unavailable_and_invalid_result(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            b=Bridge(self.c,Path(d))
            self.addCleanup(b.db.close)
            for ident in ('om_active','om_blocked','om_unavailable'):
                b.receive(dict(self.e,message_id=ident))
            jobs=[json.loads(row[0]) for row in b.db.execute('SELECT data FROM jobs')]
            for i,job in enumerate(jobs):
                job.update(created=time.time()-1900+i,received_sent=True)
            active,blocked,unavailable=jobs
            active['state']='started'
            unavailable['state']='unavailable'
            unavailable['route']['thread_id']='separate'
            for job in jobs:b.put(job)
            ack=Path(d)/'acks'/f"{active['token']}.json"
            ack.parent.mkdir()
            ack.write_text('{invalid',encoding='utf-8')
            with patch.object(b,'reply',return_value=True) as replies,patch('service.subprocess.run',return_value=SimpleNamespace(stdout='{"state":"unavailable"}')) as wake:
                b.tick()
                b.tick()
                wake.assert_called_once()
                self.assertEqual([call.args[1] for call in replies.call_args_list],['delay','queue_notice','queue_notice'])
                for call,expected in zip(replies.call_args_list,('内容无法确认','上一条指令','暂未确认')):
                    self.assertIn(expected,call.args[2])
            save(ack,dict(request_id=active['token'],status='completed',text='完成'))
            with patch.object(b,'reply',return_value=True) as replies,patch('service.subprocess.run',return_value=SimpleNamespace(stdout='{"state":"started"}')):
                b.tick()
                self.assertTrue(any(call.args[1]=='result0' for call in replies.call_args_list))
            b.db.close()
    def test_restart_dedup_and_result_retry(self):
        with tempfile.TemporaryDirectory() as d:
            b=Bridge(self.c,Path(d));self.assertTrue(b.receive(self.e));b.db.close()
            b=Bridge(self.c,Path(d));self.assertFalse(b.receive(self.e))
            j=json.loads(b.db.execute('SELECT data FROM jobs').fetchone()[0]);j.update(state='started',received_sent=True);b.put(j)
            save(Path(d)/'acks'/f"{j['token']}.json",dict(request_id='wrong',status='completed',text='错误回执'))
            with patch.object(b,'reply') as r: b.tick();r.assert_not_called()
            save(Path(d)/'acks'/f"{j['token']}.json",dict(request_id=j['token'],status='needs_user',text='请选择恢复点'))
            with patch.object(b,'reply',return_value=False): b.tick()
            j=json.loads(b.db.execute('SELECT data FROM jobs').fetchone()[0]);self.assertNotEqual(j['state'],'done');j['next_try']=0;b.put(j)
            with patch.object(b,'reply',return_value=True) as r: b.tick();self.assertEqual(r.call_count,1)
            with patch.object(b,'reply') as r: b.tick();r.assert_not_called()
            self.assertEqual(json.loads(b.db.execute('SELECT data FROM jobs').fetchone()[0])['state'],'done');b.db.close()

if __name__=='__main__': unittest.main()

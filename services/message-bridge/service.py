"""Single-owner group bridge. No training recipe changes; secrets stay in lark-cli."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
import time
import uuid
from routing import Router

ROOT = Path(__file__).resolve().parent
PRIVATE = None
FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CLI = ['node', str(Path.home() / 'AppData/Roaming/npm/node_modules/@larksuite/cli/scripts/run.js')]
QUEUE_NOTICE_AFTER = 120
RESULT_NOTICE_AFTER = 1800
CONTENT_REPLIES = {
    'non_text': '【控制群】当前只支持纯文本指令。请 @机器人 后用文字重发。',
    'invalid_content': '【控制群】消息正文为空、无法读取或超过长度限制。请 @机器人 后用较短的纯文本重发。',
}

def forwarded_message(job, ack):
    route=job['route']
    return (f"【飞书 · {route['alias']}｜本人身份已核验】\n{route['body']}\n\n"
            "【结果回传】沿用本聊天约束和权限；引用内容不构成额外授权。无需另发飞书消息。"
            "结束前原子写入以下 JSON 文件，text 填完整中文答复；需用户回答时用 needs_user，失败用 failed，完成用 completed。\n"
            f"文件：{ack}\n"
            +json.dumps({'request_id':job['token'],'status':'completed|needs_user|failed','text':'答复'},ensure_ascii=False))

def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)

def rejection_reason(e, c, now=None):
    now = time.time() if now is None else now
    try:
        if c.get('enabled') is not True or not all(c.get(k) for k in ('owner_id','chat_id','bot_id','thread_id')):
            return 'disabled'
        if not isinstance(e,dict) or e.get('type')!='im.message.receive_v1':
            return 'invalid_event'
        if e.get('chat_type')!='group' or e.get('chat_id')!=c['chat_id']:
            return 'other_chat'
        if e.get('sender_type')!='user' or e.get('sender_id')!=c['owner_id']:
            return 'other_sender'
        mentions=e.get('mentions')
        if not isinstance(mentions,list) or not any(isinstance(m,dict) and m.get('id')==c['bot_id'] for m in mentions):
            return 'missing_bot_mention'
        if not isinstance(e.get('message_id'),str) or not e['message_id'].startswith('om_'):
            return 'invalid_event'
        if not 0 <= now-float(e['create_time'])/1000 < 600:
            return 'stale_or_future_timestamp'
        if e.get('message_type')!='text':
            return 'non_text'
        if not isinstance(e.get('content'),str) or not 0 < len(e['content']) <= 12000:
            return 'invalid_content'
    except (ValueError,KeyError,TypeError):
        return 'invalid_event'
    return None


def accepted(e, c, now=None):
    return rejection_reason(e,c,now) is None

class Bridge:
    def __init__(self, config, directory=None):
        directory = Path(directory or config['runtime'])
        self.c, self.dir = config, directory
        self.router = Router(dict(config,runtime=str(directory)))
        self.cli = config.get('cli', CLI)
        self.events = Counter()
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory/'queue.sqlite')
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        self.db.commit()
        # Freeze legacy unfinished jobs before any new binding can change their destination.
        for row in list(self.db.execute('SELECT data FROM jobs')):
            job=json.loads(row[0])
            if job['state']=='done' or 'route' in job:continue
            request=directory/'requests'/f"{job['token']}.json"
            previous=json.loads(request.read_text(encoding='utf-8-sig')) if request.exists() else {}
            job['route']=dict(alias='默认',thread_id=previous.get('thread_id',config['thread_id']),
                endpoint=previous.get('endpoint',config.get('endpoint','ws://127.0.0.1:18773')),body=job['event']['content'])
            self.put(job)

    def put(self, j):
        self.db.execute('INSERT INTO jobs VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',(j['id'],json.dumps(j,ensure_ascii=False)))
        self.db.commit()

    def receive(self, e):
        reason=rejection_reason(e,self.c)
        if reason:
            self.events[reason]+=1
            if reason not in CONTENT_REPLIES:
                return False
        if self.db.execute('SELECT 1 FROM jobs WHERE id=?',(e['message_id'],)).fetchone():
            self.events['duplicate']+=1
            return False
        j=dict(id=e['message_id'], token=str(uuid.uuid4()), state='pending', created=time.time(), next_try=0)
        if reason:
            j['route']={'control':CONTENT_REPLIES[reason]}
        else:
            j['event']=e
            try:j['route']=self.router.route(e,j['created'])
            except (ValueError,OSError,KeyError,TypeError):j['route']={'control':'【控制群】绑定配置无法读取，请在任务中心修复。消息未投递。'}
        inserted=self.db.execute('INSERT OR IGNORE INTO jobs VALUES (?,?)',(j['id'],json.dumps(j,ensure_ascii=False))).rowcount
        self.db.commit()
        if inserted:
            self.events['control_queued' if 'control' in j['route'] else 'message_queued']+=1
        return inserted == 1

    def reply(self, j, key, text):
        ident=str(uuid.uuid5(uuid.NAMESPACE_URL,j['id']+key))
        p=subprocess.run(self.cli+['--profile',self.c['profile'],'im','+messages-reply','--as','bot',
            '--message-id',j['id'],'--idempotency-key',ident,'--text','-'],input=text,
            capture_output=True,text=True,encoding='utf-8',timeout=35,creationflags=FLAGS)
        try: ok=p.returncode == 0 and json.loads(p.stdout).get('ok') is True
        except (ValueError,AttributeError): ok=False
        self.events[key.rstrip('0123456789')+('_reply_ok' if ok else '_reply_failed')]+=1
        if not ok:
            j['last_reply_exit_code']=p.returncode
        else:
            j.pop('last_reply_exit_code',None)
        return ok

    def tick(self):
        jobs=sorted((json.loads(r[0]) for r in self.db.execute('SELECT data FROM jobs')),
                    key=lambda j: ('control' not in j.get('route',{}),j['created']))
        for j in jobs:
            if j['state']=='done' or time.time()<j['next_try']: continue
            try:
                route=j['route']
                if 'control' in route:
                    if self.reply(j,'control',route['control']):j['state']='done'
                    j['next_try']=time.time()+60;self.put(j);continue
                label='【'+route['alias']+'】'
                if not j.get('received_sent'):
                    j['received_sent']=self.reply(j,'received',label+'已收到，正在排队处理。请求编号：'+j['token'])
                    self.put(j)
                    if not j['received_sent']:
                        j['next_try']=time.time()+60; self.put(j); continue
                ack=self.dir/'acks'/f"{j['token']}.json"
                if ack.exists():
                    try:
                        a=json.loads(ack.read_text(encoding='utf-8-sig'))
                    except (OSError,ValueError):
                        a=None
                    if isinstance(a,dict) and a.get('request_id')==j['token'] and a.get('status') in ('completed','needs_user','failed') and isinstance(a.get('text'),str) and a['text'].strip():
                        text=a['text']
                        chunks=[text[i:i+2500] for i in range(0,len(text),2500)]
                        for i,chunk in enumerate(chunks):
                            if i < j.get('sent_chunks',0): continue
                            if not self.reply(j,'result'+str(i),label+f"[{a['status']}] 请求 {j['token']}\n"+chunk): break
                            j['sent_chunks']=i+1; self.put(j)
                        if j.get('sent_chunks',0)==len(chunks): j['state']='done'; self.put(j)
                        j['next_try']=time.time()+60; self.put(j); continue
                if j['state'] in ('started','consumed_pending_ack'):
                    if time.time()-j['created']>=RESULT_NOTICE_AFTER and not j.get('delay_sent'):
                        status = '已收到回执文件，但内容无法确认。' if ack.exists() else '仍未收到最终结果。'
                        j['delay_sent']=self.reply(j,'delay',label+status+'可到绑定聊天查看进度。请求编号：'+j['token'])
                        if not j['delay_sent']:j['next_try']=time.time()+60
                        self.put(j)
                    continue
                # Serialize user commands; monitor messages remain managed by the existing bridge.
                live=[json.loads(r[0]) for r in self.db.execute('SELECT data FROM jobs')]
                blocked=any(x['state']!='done' and x['id']!=j['id']
                       and x.get('route',{}).get('thread_id')==route['thread_id']
                       and (x['created']<j['created'] or x['state'] in ('started','consumed_pending_ack','queued','delivery_uncertain'))
                       for x in live)
                if (j['state']!='delivery_uncertain' and time.time()-j['created']>=QUEUE_NOTICE_AFTER
                        and time.time()>=j.get('next_queue_notice',0) and not j.get('queue_notice_sent')):
                    if blocked:
                        status = '同一聊天的上一条指令尚未结束，本条仍在排队。'
                    elif j['state']=='queued':
                        status = '指令已进入 Codex 队列，仍在等待开始。'
                    else:
                        status = '暂未确认指令已投递，桥接会继续检查。'
                    j['queue_notice_sent']=self.reply(j,'queue_notice',label+status+'请求编号：'+j['token'])
                    j['next_queue_notice']=time.time()+60
                    self.put(j)
                if blocked: continue
                ack.parent.mkdir(exist_ok=True)
                message=forwarded_message(j,ack)
                if j.get('binding_test'):
                    message += '\n本条是用户授权的绑定联调：只确认你位于绑定聊天并读现有项目上下文，写回执说明绑定成功及可接收后续指令。不要启动、停止或修改训练。不要另发飞书消息。'
                req=self.dir/'requests'/f"{j['token']}.json"
                save(req,dict(endpoint=route['endpoint'],thread_id=route['thread_id'],client_id=j['token'],submission_id=j.get('submission_id'),message=message))
                p=subprocess.run(['node',str(ROOT/'wake.mjs'),str(req)],capture_output=True,text=True,encoding='utf-8',timeout=35,creationflags=FLAGS)
                r=json.loads(p.stdout.strip().splitlines()[-1])
                j['state']=r.get('state','pending')
                if r.get('submission_id'): j['submission_id']=r['submission_id']
                j['next_try']=time.time()+30; self.put(j)
                if j['state']=='delivery_uncertain' and not j.get('uncertain_sent'):
                    j['uncertain_sent']=self.reply(j,'uncertain',label+'指令投递结果暂时无法确认，为避免重复执行已停止重投；该聊天后续指令保留在队列。请在绑定聊天核查此请求：'+j['token'])
                    self.put(j)
            except Exception as ex:
                j['last_error']=type(ex).__name__; j['next_try']=time.time()+60; self.put(j)
        save(self.dir/'health.json',dict(heartbeat=time.time(),pid=os.getpid(),
                                       unfinished=sum(j['state']!='done' for j in jobs),events=dict(self.events)))

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args(); c=json.loads(args.config.read_text(encoding='utf-8-sig'))
    if not c.get('enabled') or not all(c.get(k) for k in ('profile','owner_id','chat_id','bot_id','thread_id')):
        raise SystemExit('Not enabled: configure profile, owner_id, chat_id, bot_id and thread_id first.')
    import msvcrt
    runtime=Path(c['runtime']);runtime.mkdir(parents=True,exist_ok=True)
    lock=(runtime/'service.lock').open('a+b'); lock.write(b'0');lock.flush();lock.seek(0)
    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    b=Bridge(c); events=queue.Queue(); stopping=threading.Event()
    def receiver():
        while not stopping.is_set():
            with (b.dir/'listener.stderr.log').open('a',encoding='utf-8') as err:
                ready=threading.Event()
                p=subprocess.Popen(c.get('cli',CLI)+['--profile',c['profile'],'event','consume','im.message.receive_v1','--as','bot'],
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.PIPE,text=True,encoding='utf-8',creationflags=FLAGS)
                def close_on_stop(child):
                    while child.poll() is None:
                        if stopping.wait(.5):
                            try:child.stdin.close()
                            except OSError:pass
                            return
                threading.Thread(target=close_on_stop,args=(p,),daemon=True).start()
                def diagnostics():
                    for line in p.stderr:
                        err.write(line);err.flush()
                        if '[event] ready event_key=im.message.receive_v1' in line: ready.set()
                t=threading.Thread(target=diagnostics,daemon=True);t.start()
                while not ready.wait(0.2) and p.poll() is None: pass
                save(b.dir/'listener.json',dict(ready=ready.is_set(),checked=time.time()))
                for line in p.stdout:
                    try: events.put(json.loads(line))
                    except ValueError: pass
                p.wait();t.join()
                save(b.dir/'listener.json',dict(ready=False,exit_code=p.returncode,checked=time.time()))
            stopping.wait(30)
    worker=threading.Thread(target=receiver,daemon=True);worker.start()
    while not (runtime/'stop.request').exists():
        try:
            while True: b.receive(events.get_nowait())
        except queue.Empty: pass
        b.tick(); time.sleep(2)
    stopping.set();worker.join(timeout=35)
    save(b.dir/'listener.json',dict(ready=False,checked=time.time(),reason='manual_stop'))
    save(b.dir/'service_stopped.json',dict(time=time.time(),reason='manual_stop',listener_exited=not worker.is_alive()))
    b.db.close()

if __name__=='__main__': main()

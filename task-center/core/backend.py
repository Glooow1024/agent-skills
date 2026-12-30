"""Allowlisted local services only. Never launches remote training commands."""
import json, os, subprocess, sys, time, tempfile, datetime
from pathlib import Path
import psutil
from adapters import training_eta

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT
DATA=ROOT/'runtime'; DATA.mkdir(exist_ok=True)
PYTHON=Path(sys.executable).with_name('pythonw.exe')

def read(p,default=None):
    try:return json.loads(Path(p).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {} if default is None else default

def write(p,o):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=p.parent,suffix='.tmp');t=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out:json.dump(o,out,ensure_ascii=False,indent=2)
        for attempt in range(6):
            try:t.replace(p);break
            except PermissionError:
                if attempt==5:raise
                time.sleep(.05*(attempt+1))
    finally:t.unlink(missing_ok=True)

def registry():
    return read(Path.home()/'.orbit/services.json',[])

def normalized(p):return os.path.normcase(os.path.abspath(p))

def inventory():
    result=[]
    for p in psutil.process_iter(['pid','name']):
        try:
            if (p.info['name'] or '').lower() not in ('python.exe','pythonw.exe'):continue
            args=p.cmdline()
            paths=[]
            for arg in args[1:]:
                if arg.startswith('-') or not arg.lower().endswith('.py'):continue
                paths.append(normalized(arg if os.path.isabs(arg) else os.path.join(p.cwd(),arg)))
            result.append((p,paths))
        except (psutil.Error,OSError):pass
    return result

def processes(s,items=None):
    paths={normalized(BASE/x) for x in s['scripts']}
    result=[]
    for p,args in (inventory() if items is None else items):
        if not paths.intersection(args):continue
        try:
            required=s.get('match_config')
            if required and normalized(required) not in {normalized(a) for a in p.cmdline()[1:] if a.lower().endswith('.json')}:
                continue
            result.append(p)
        except psutil.Error:pass
    return result

def finished(s):
    marker=read(BASE/s.get('terminal','__absent__'))
    # Failure, expiration and manual stopping must remain visible.
    return marker.get('reason') in ('verified_complete_notification_sent','verified_complete')

def snapshot(s,items=None):
    if s.get('kind')=='remote-gemma':
        from adapters import gemma
        return gemma.snapshot(s)
    procs=processes(s,items);h=read(BASE/s['health']) if s.get('health') else {}
    stamp=h.get('heartbeat',h.get('time',0))
    age=max(0,time.time()-stamp) if isinstance(stamp,(int,float)) and stamp else None
    if s.get('kind')=='frontier-tracker':
        try:age=max(0,time.time()-datetime.datetime.fromisoformat(stamp).timestamp()) if isinstance(stamp,str) else age
        except ValueError:pass
        cfg=read(s.get('config',''))
        receipt=read(Path(s['folder'])/'latest_report.json')
        report=receipt.get('report')
        valid_report=receipt.get('status')=='published' and bool(report and Path(report).is_file())
        job=read(Path(s['folder'])/'job_health.json')
        if procs:status='正在智能筛选' if job.get('status')=='reviewing' else '正在采集候选'
        elif job.get('date')==datetime.date.today().isoformat() and job.get('status')=='failed':status='今日执行失败'
        elif job.get('date')==datetime.date.today().isoformat() and job.get('status') in ('collecting','reviewing'):status='上次运行未完成'
        elif h.get('status')=='failed':status='最近采集失败'
        elif valid_report and receipt.get('date')==datetime.date.today().isoformat():status='今日已发布'
        elif h.get('status')=='collected':status='候选已更新，等待发布'
        else:status='等待每日更新'
        return dict(**s,status=status,pids=[p.pid for p in procs],age=age,done=False,hidden=False,
            frontier=dict(report=report if valid_report else None,report_date=receipt.get('date') if valid_report else None,
                count=receipt.get('count') if valid_report else None,eligible=h.get('eligible'),
                report_dir=cfg.get('report_dir'),collection_time=h.get('time')))
    done=finished(s)
    status='已完成，等待进程退出' if done and procs else '已完成' if done else '运行中' if procs else '已停止'
    if procs and (age is None or age>s.get('stale',660)):status='进程在运行，心跳待检查'
    if s.get('listener') and procs and not read(s['listener']).get('ready'):status='运行中，消息连接待恢复'
    if s.get('kind')=='knowledge-sync':
        cfg=read(s['config']);is_paused=read(Path(cfg['runtime'])/'pause.json').get('paused',False)
        status='已暂停' if is_paused else '正在同步' if procs else {'ok':'已同步','attention':'需要处理','waiting':'等待编辑结束','ready':'已检查'}.get(h.get('status'),'等待计划执行')
    terminal=read(BASE/s.get('terminal','__absent__'))
    eta=training_eta.summary(s,bool(procs),done) if s.get('kind')=='training-monitor' else None
    return dict(**s,status=status,pids=[p.pid for p in procs],age=age,done=done,hidden=done and not procs,
        completed_at=terminal.get('time') if done else None,eta=eta)

def paused(s):return DATA/(s['id']+'.paused')

def delete_monitor(s):
    """Explicit user removal of a stopped monitor; retain all experiment artifacts."""
    import re
    if s.get('kind')!='training-monitor':raise ValueError('只能删除训练监测登记。')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',s.get('id','')):raise ValueError('无效任务 ID。')
    target=Path.home()/'.orbit/services.json'
    original=target.read_bytes();rows=json.loads(original.decode('utf-8-sig'))
    current=next((row for row in rows if row['id']==s['id']),None)
    if current!=s:raise RuntimeError('任务登记已变化，请刷新后重试。')
    if processes(current):raise RuntimeError('监测仍在运行，请先停止本地监测，再删除。')
    archive=Path.home()/'.orbit/archives'/s['id']/str(time.time_ns())
    archive.mkdir(parents=True,exist_ok=False)
    (archive/'services-before.json').write_bytes(original)
    write(archive/'archive.json',dict(id=s['id'],name=s['name'],archived_at=time.time(),
        reason='user_requested_removal',service=current,remaining_local_pids=[]))
    if target.read_bytes()!=original or processes(current):raise RuntimeError('登记或运行状态已变化，未删除，请刷新后重试。')
    write(target,[row for row in rows if row['id']!=s['id']])
    return '已删除监测入口；配置、日志、训练文件和原完成回执均保留。'

def start(s):
    if s.get('kind')=='remote-gemma':raise RuntimeError('请在 Gemma 详情页选择 GPU 后启动。')
    if finished(s):raise RuntimeError('该任务已完成，请为新实验注册独立入口。')
    if processes(s):return '已在运行，无需重复启动。'
    paused(s).unlink(missing_ok=True)
    if s.get('stop_request'):Path(s['stop_request']).unlink(missing_ok=True)
    if s.get('manual_flag'):(BASE/s['manual_flag']).unlink(missing_ok=True)
    log=(DATA/(s['id']+'.log')).open('ab')
    try:
        p=subprocess.Popen([str(PYTHON),str(BASE/s['entry'])]+s.get('args',[]),cwd=s.get('cwd',str(BASE)),stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    finally:log.close()
    write(DATA/(s['id']+'.launch.json'),dict(pid=p.pid,time=time.time()))
    return '已发出启动请求；请以随后显示的进程和心跳为准。'

def stop(s):
    if s.get('kind')=='remote-gemma':raise RuntimeError('请通过 Gemma 详情页停止指定节点。')
    paused(s).write_text(str(time.time()))
    if s.get('manual_flag'):(BASE/s['manual_flag']).write_text('manual stop from local console')
    if s.get('stop_request'):
        Path(s['stop_request']).write_text('manual stop')
        deadline=time.time()+40
        while processes(s) and time.time()<deadline:time.sleep(.3)
        if processes(s):raise RuntimeError('已请求停止，进程尚未退出，请检查日志。')
    else:
        # Stop supervisors first so workers cannot be respawned. Match full script paths.
        for script in s['scripts']:
            selected=dict(s,scripts=[script])
            for p in processes(selected):
                try:
                    created=p.create_time()
                    p.suspend()
                    children=p.children(recursive=True)
                    if p.create_time()!=created:raise RuntimeError('进程身份发生变化')
                    for child in reversed(children):
                        try:child.terminate()
                        except psutil.NoSuchProcess:pass
                    p.terminate();psutil.wait_procs(children+[p],timeout=5)
                except psutil.NoSuchProcess:pass
    write(DATA/(s['id']+'.manual_stop.json'),dict(time=time.time(),remaining=[p.pid for p in processes(s)]))
    return '本地服务已停止。' if not processes(s) else '停止尚未完成，请检查进程。'

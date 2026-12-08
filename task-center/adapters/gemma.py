"""Manually fetched remote state. Reading the UI cache never opens SSH."""
import importlib.util
from pathlib import Path
import threading
import time
from core import backend

path = Path(__file__).resolve().parents[2]/'services/remote-gemma/manager.py'
spec = importlib.util.spec_from_file_location('orbit_remote_gemma', path)
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)
lock = threading.Lock()
cache = {}


def refresh(service):
    ident = service['id']
    try:
        result = manager.invoke(service['config'])
        result['received_at'] = time.time()
        backend.write(service['health'], result)
    except Exception as exc:
        result = dict(received_at=time.time(), connection_error=str(exc))
    with lock:
        cache[ident] = result
    return '获取失败：'+result['connection_error'] if result.get('connection_error') else '已获取此节点状态；后续不自动刷新。'


def snapshot(service):
    with lock:
        value = dict(cache.get(service['id'], {}))
    error = value.get('connection_error')
    state = value.get('status')
    status = '连接失败（状态未知）' if error else '未获取状态' if not value else (
        {'starting':'正在加载模型', 'running':'运行中', 'stopping':'正在停止'}.get(state, '有残留进程，请检查')
        if value.get('active') else '已停止（上次异常退出）' if state == 'failed' else '已停止')
    if value and not error:status += '（上次获取）'
    return dict(**service, status=status, remote=value, pids=[], age=None, done=False,
                hidden=False, completed_at=None, eta=None)


def action(service, operation, ids=None, run_id=None):
    ident = service['id']
    try:
        response = manager.invoke(service['config'], operation, ids, run_id)
        receipt = dict(time=time.time(), node=ident, action=operation, gpu_ids=ids, result=response)
        backend.write(Path(service['folder'])/(time.strftime('%Y%m%d_%H%M%S')+'_'+operation+'.json'), receipt)
        return ('启动请求已提交；模型加载完成后才会显示运行中。' if operation == 'start'
                else '此节点 Gemma 停止脚本已完成。')
    except Exception as exc:
        backend.write(Path(service['folder'])/(time.strftime('%Y%m%d_%H%M%S')+'_'+operation+'_error.json'),
                      dict(time=time.time(), node=ident, action=operation, error=str(exc)))
        raise
    finally:
        refresh(service)

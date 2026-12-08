"""Sent through SSH stdin; uses the node's existing, ownership-aware suite."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


def missing_runtime(root):
    required=['.venv/bin/python','gemma_suite.py','start_gemma_eval.sh',
              'stop_gemma_eval.sh','simuhome_qt1_feasible_eval.py']
    return [str(root/name) for name in required if not (root/name).is_file()]


def execute(request):
    if socket.gethostname() != request['hostname'] or os.getuid() != request['uid']:
        raise RuntimeError('节点或用户身份不符，拒绝操作')
    root = Path(request['root'])
    spec = importlib.util.spec_from_file_location('gemma_suite', root/'gemma_suite.py')
    suite = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(suite)
    state = json.loads(suite.STATE.read_text()) if suite.STATE.exists() else {}
    owned = suite.tagged(state['token']) if state.get('token') else []
    active = suite.alive(state.get('controller')) or bool(owned)
    action = request['action']
    if action == 'status':
        progress = []
        for index, replica in enumerate(state.get('replicas', [])):
            log = Path(state.get('logs', ''))/f'server_{index}.log'
            tail = ''
            if log.is_file():
                with log.open('rb') as handle:
                    handle.seek(max(0, log.stat().st_size-16000))
                    tail = handle.read().decode('utf-8', errors='replace')
            stage = '初始化'
            for marker, label in [('Loading safetensors', '加载权重'), ('Model loading took', '编译与预热'), ('Capturing CUDA graphs', '捕获 CUDA 图'), ('Application startup complete', '接口就绪')]:
                if marker in tail:stage = label
            progress.append(dict(port=replica['port'], stage=stage))
        return dict(time=time.time(), hostname=socket.gethostname(), active=active,
                    startup_progress=progress,
                    status=state.get('status', 'stopped'), run_id=state.get('run_id'),
                    controller_alive=suite.alive(state.get('controller')),
                    remaining_owned_pids=[p['pid'] for p in owned],
                    gpus=suite.inventory(), replicas=state.get('replicas', []),
                    logdir=str(state.get('logs', '')), error=state.get('error', ''),
                    missing_runtime=missing_runtime(root))
    if action == 'start':
        if active:
            raise RuntimeError('该节点的 Gemma 已在运行；换卡请先停止此节点的 Gemma')
        ids = request['gpu_ids']
        if not ids or any(type(i) is not int or i < 0 for i in ids) or len(set(ids)) != len(ids):
            raise ValueError('必须选择不重复的 GPU 编号')
        # The launcher repeats this check under its own instance lock.
        suite.choose(suite.inventory(), ids=','.join(map(str, ids)))
        missing=missing_runtime(root)
        if missing:
            raise RuntimeError('Gemma运行文件缺失，未启动模型：'+', '.join(missing))
        cmd = ['bash', str(root/'start_gemma_eval.sh'), '--gpu-ids', ','.join(map(str, ids))]
    elif action == 'stop':
        if state.get('run_id') != request.get('run_id'):
            raise RuntimeError('运行批次已变化，请刷新后重新操作')
        cmd = ['bash', str(root/'stop_gemma_eval.sh')]
    else:
        raise ValueError('未知操作')
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=100)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-4000:])
    return dict(message=result.stdout[-4000:], action=action, time=time.time())


if __name__ == '__main__':
    try:
        result = execute(json.loads(sys.argv[1]))
        print(json.dumps(dict(ok=True, result=result), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(ok=False, error=str(exc)), ensure_ascii=False))
        sys.exit(1)

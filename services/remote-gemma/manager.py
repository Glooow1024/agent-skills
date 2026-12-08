"""Explicit remote Gemma actions; no daemon, autostart, or credentials copied."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time

ROOT = Path(__file__).resolve().parent


def validate(config):
    for key in (('gateway',) if config.get('direct') is True else ('gateway', 'node')):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', config[key]):
            raise ValueError('Invalid SSH alias')
    if not config['root'].startswith('/') or not config.get('hostname') or type(config.get('uid')) is not int:
        raise ValueError('Missing remote identity')
    return config


def invoke(config_path, action='status', gpu_ids=None, run_id=None):
    config = validate(json.loads(Path(config_path).read_text(encoding='utf-8-sig')))
    if action not in ('status', 'start', 'stop'):
        raise ValueError('Unsupported action')
    request = {k: config[k] for k in ('root', 'hostname', 'uid')}
    request.update(action=action, gpu_ids=gpu_ids, run_id=run_id)
    options = ['-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=2']
    remote = shlex.join(['python3', '-', json.dumps(request)])
    jump = remote if config.get('direct') is True else shlex.join(['ssh', *options, config['node'], remote])
    result = subprocess.run(['ssh', *options, config['gateway'], jump],
                            input=(ROOT/'remote_probe.py').read_text(encoding='utf-8'),
                            text=True, encoding='utf-8', capture_output=True,
                            timeout=30 if action == 'status' else 125,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        response = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError('SSH 未返回有效状态：'+(result.stderr or result.stdout)[-1500:])
    if result.returncode or not response.get('ok'):
        raise RuntimeError(response.get('error', result.stderr[-1500:]))
    return response['result']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('action', choices=['status', 'start', 'stop'])
    parser.add_argument('--gpu-ids')
    parser.add_argument('--run-id')
    args = parser.parse_args()
    print(json.dumps(invoke(args.config, args.action,
                           [int(x) for x in args.gpu_ids.split(',')] if args.gpu_ids else None,
                           args.run_id), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

import datetime
import functools
import importlib.util
import json
import time
from pathlib import Path

source=Path(__file__).resolve().parents[2]/'services/training-monitor/eta.py'
spec=importlib.util.spec_from_file_location('orbit_training_eta',source)
engine=importlib.util.module_from_spec(spec);spec.loader.exec_module(engine)

@functools.lru_cache(maxsize=12)
def read_probe(path,modified):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def summary(service,active,done,now=None):
    unknown=lambda reason:dict(label='暂无法估算',detail=reason)
    if done:return dict(label='已完成',detail='以原完成核验回执为准')
    mapping=service.get('training_eta')
    if not mapping:return unknown('尚未接入训练进度 / 速度数据')
    if not active:return unknown('本地巡检未运行，无法确认最新训练进度')
    try:
        path=Path(mapping['probe']);probe=read_probe(str(path),path.stat().st_mtime_ns)
        result=engine.estimate(probe,mapping,time.time() if now is None else now,service.get('stale',660))
        if not result['available']:return unknown(result['reason'])
        remaining=max(0,result['finish_at']-(time.time() if now is None else now))
        hours=remaining/3600
        duration=f'{hours:.1f} 小时' if hours<48 else f'{hours/24:.1f} 天'
        finish=datetime.datetime.fromtimestamp(result['finish_at'],datetime.timezone(datetime.timedelta(hours=8))).strftime('%m-%d %H:%M')
        result.update(label=f'约 {finish}（北京时间） · 剩余约 {duration}',
                      detail=f"{result['step']:,} / {result['total']:,} 步 · 近 {result['samples']} 步中位耗时 {result['seconds_per_step']:.1f} 秒/步\n{result['scope']}")
        return result
    except (OSError,ValueError,KeyError,TypeError,OverflowError):return unknown('无法读取有效训练进度，等待巡检更新')

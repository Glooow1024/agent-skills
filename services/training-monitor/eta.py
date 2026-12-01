"""Read-only training ETA from explicitly mapped probe fields; never a completion signal."""
import math
import statistics

def get(data,path,default=None):
    for key in path.split('.'):
        if not isinstance(data,dict) or key not in data:return default
        data=data[key]
    return data

def number(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)

def estimate(probe,mapping,now,stale=660):
    unavailable=lambda reason:dict(available=False,reason=reason)
    stamp=get(probe,mapping.get('time','time'))
    status=get(probe,mapping.get('status','status'))
    if status in ('paused','user_paused','failed','error','stopped','needs_quality_review'):
        return unavailable('训练暂停、异常或等待检查，暂无法估算')
    if not number(stamp) or not 0<=now-stamp<=stale:return unavailable('训练数据已过期，等待巡检更新')
    if get(probe,'signals',[]):return unavailable('巡检有异常信号，暂无法估算')
    if status not in ('training','running'):return unavailable('当前不在训练阶段，暂无法估算')
    total=get(probe,mapping['total'])
    ranks=get(probe,mapping.get('ranks','ranks'),[])
    if not isinstance(ranks,list) or not ranks:return unavailable('缺少各卡训练进度')
    if any(not number(r.get('step')) or not number(r.get('time')) or not 0<=now-r['time']<=stale or r.get('status')!='training' for r in ranks):
        return unavailable('各卡进度未更新或正在评测 / 切换阶段')
    step=min(r['step'] for r in ranks)
    if not number(total) or total<=0:return unavailable('缺少明确目标步数')
    if step>=total:return unavailable('已到目标步数，等待评测与完成核验')
    series=get(probe,mapping['series'],[])
    if not isinstance(series,list):return unavailable('缺少训练速度样本')
    # Do not mix previous recipes/batches. Source count may vary per sampled step.
    samples=[r for r in series if isinstance(r,dict) and number(r.get('step')) and r['step']<=step]
    if not samples:return unavailable('缺少训练速度样本')
    latest=samples[-1];signature=tuple(latest.get(k) for k in ('training_revision','effective_batch'))
    durations=[];seen=set()
    for row in reversed(samples):
        if tuple(row.get(k) for k in ('training_revision','effective_batch'))!=signature:break
        if row['step'] in seen:continue
        seen.add(row['step'])
        if number(row.get('seconds')) and row['seconds']>0:durations.append(row['seconds'])
        if len(durations)>=100:break
    if len(durations)<10:return unavailable('当前训练阶段不足10步，等待速度稳定')
    if step-latest['step']>10:return unavailable('速度记录落后于当前进度')
    seconds=statistics.median(durations);remaining=(total-step)*seconds
    return dict(available=True,step=step,total=total,seconds_per_step=seconds,samples=len(durations),
                observed_at=stamp,remaining_seconds=remaining,finish_at=stamp+remaining,
                scope='按当前阶段速度估算；不含后续评测、保存和暂停耗时')

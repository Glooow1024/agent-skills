"""Per-node GPU selection; regular refresh updates existing widgets only."""
import time
import tkinter as tk
from tkinter import messagebox
from adapters import gemma
from core.backend import read
from ui.app import text, button, BG, MUTED, TEAL


def detail(app, service):
    cfg = read(service['config'])
    app.heading(service['name'], ('直连 '+cfg['gateway'] if cfg.get('direct') else '经 '+cfg['gateway']+' 连接 '+cfg['node'])+' · 操作仅作用于此节点的 Gemma')
    card = app.card(); card.pack(fill='x')
    def current():
        return app.cache.get(service['id'], {}).get('remote', {})
    def has_snapshot():
        data = current()
        return bool(data.get('gpus')) and not data.get('connection_error')
    app.dynamic(card, lambda:app.cache.get(service['id'], {}).get('status', '未获取状态'), 20, TEAL, True).pack(anchor='w')
    app.dynamic(card, lambda:('上次获取：'+time.strftime('%m-%d %H:%M:%S', time.localtime(current()['received_at']))) if current().get('received_at') else '点击“获取状态”查询此节点，不会自动连接。', 10, MUTED).pack(anchor='w', pady=5)
    app.dynamic(card, lambda:current().get('connection_error') or current().get('error') or '批次：'+str(current().get('run_id') or '暂无'), 10, MUTED, wraplength=740, justify='left').pack(anchor='w')
    text(card, '选择空闲 GPU（无计算进程、显存 ≤512 MiB、利用率 ≤5%）', 11).pack(anchor='w', pady=(15,6))
    selections = {}
    for index in range(cfg['gpu_count']):
        var = tk.BooleanVar(value=False); selections[index] = var
        row = tk.Checkbutton(card, variable=var, bg=card.cget('bg'), anchor='w')
        row.pack(fill='x', pady=2)
        def update(index=index, var=var, row=row):
            gpu = next((g for g in current().get('gpus', []) if g['index']==index), None)
            available = has_snapshot() and gpu and gpu['idle'] and not current().get('active') and not app.busy
            if not available:var.set(False)
            label = f'GPU {index}  ·  状态未知' if not gpu else f"GPU {index}  ·  {'空闲' if gpu['idle'] else '占用'}  ·  {gpu['used']:,}/{gpu['total']:,} MiB  ·  利用率 {gpu['utilization']}%"
            row.config(text=label, state='normal' if available else 'disabled')
        app.updates.append(update); update()
    text(card, '双卡成组：64K 上下文；奇数张时最后一张单卡：8K。\n启动后会持续运行模拟问答；换卡请先停止本节点 Gemma，再选择空闲卡。', 10, MUTED, justify='left').pack(anchor='w', pady=10)
    app.dynamic(card, lambda:'远端日志：'+current().get('logdir',''), 10, MUTED, wraplength=740).pack(anchor='w')
    app.dynamic(card, lambda:'；'.join(str(r['port'])+'：'+r['stage'] for r in current().get('startup_progress', [])), 10, MUTED, wraplength=740).pack(anchor='w')
    text(card, '首次启动需加载权重、编译及预热，可能需要数分钟；点击“获取状态”查看最新进展，无需重复启动。', 10, MUTED, wraplength=740).pack(anchor='w')
    actions = tk.Frame(app.main, bg=BG); actions.pack(fill='x', pady=18)
    def select_idle():
        for index, var in selections.items():
            var.set(has_snapshot() and not current().get('active') and any(g['index']==index and g['idle'] for g in current().get('gpus', [])))
    def start():
        ids = [i for i,v in selections.items() if v.get()]
        if not has_snapshot() or not ids:
            app.notice='请先获取状态并选择空闲 GPU。';app.update_values();return
        app.action(lambda:gemma.action(service, 'start', ids))
    def stop():
        run_id=current().get('run_id')
        if not has_snapshot():return
        if messagebox.askyesno('停止 Gemma', f"停止 {cfg['node']} 当前批次 {run_id} 的 Gemma 服务及模拟问答？", parent=app.root):
            app.action(lambda:gemma.action(service, 'stop', run_id=run_id))
    button(actions,'选择全部空闲卡',select_idle).pack(side='left')
    launch=button(actions,'启动所选 GPU',start,True);launch.pack(side='left',padx=10)
    halt=button(actions,'停止此节点 Gemma',stop);halt.pack(side='left')
    app.updates.append(lambda:launch.config(state='normal' if has_snapshot() and not current().get('active') and not app.busy else 'disabled'))
    app.updates.append(lambda:halt.config(state='normal' if has_snapshot() and current().get('active') and not app.busy else 'disabled'))
    fetch=button(actions,'获取状态',lambda:app.action(lambda:gemma.refresh(service)));fetch.pack(side='right')
    app.updates.append(lambda:fetch.config(state='disabled' if app.busy else 'normal'))
    text(app.main,'状态为手动获取的快照。启停时再次核查，操作后查询一次；不会持续连接。',10,MUTED).pack(anchor='w')

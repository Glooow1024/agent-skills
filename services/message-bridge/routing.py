"""Explicit owner-only routing; bindings are separate from credentials and queues."""
import json
import os
import re
import tempfile
from urllib.parse import urlsplit
from pathlib import Path

HELP = ('【控制群帮助】所有消息都需要本人 @机器人。\n'
        '/任务：列出绑定任务和当前选择\n'
        '/发 <任务别名> <指令>：仅本条发到指定聊天\n'
        '/切换 <任务别名>：选择任务，保留到下次切换或清除\n'
        '/清除：取消当前选择，恢复默认任务\n'
        '/help 或 /帮助：显示帮助\n'
        '普通文本：@机器人后直接写指令。发给当前选择；没有选择时发给默认任务。\n'
        '绑定管理：Orbit → 消息桥接 → 服务详情 → 管理任务绑定。')

def path(config):
    return Path(config.get('bindings_file') or Path(config['runtime'])/'bindings.json')

def validate(value):
    if not isinstance(value, dict) or not isinstance(value.get('tasks'), dict):
        raise ValueError('绑定必须包含 tasks 对象')
    tasks=value['tasks']
    if not tasks or len(tasks)>100:
        raise ValueError('请保留1至100个任务')
    for alias, target in tasks.items():
        if not isinstance(alias,str) or not re.fullmatch(r'[^\s/]{1,40}',alias):
            raise ValueError('任务别名须为1至40字，不能含空格或斜杠')
        if not isinstance(target,dict) or not isinstance(target.get('thread_id'),str) or not target['thread_id'].strip():
            raise ValueError('每个任务都需要聊天 ID')
        if any(ch.isspace() for ch in target['thread_id']):
            raise ValueError('聊天 ID 不能含空白')
        if 'endpoint' in target:
            if not isinstance(target['endpoint'],str) or urlsplit(target['endpoint']).scheme not in ('ws','wss') or not urlsplit(target['endpoint']).hostname:
                raise ValueError('endpoint 必须是有效的 ws:// 或 wss:// 地址')
    if value.get('default') not in tasks:
        raise ValueError('默认任务必须存在于任务列表')
    return value

def load(config):
    source=path(config)
    if source.exists():
        return validate(json.loads(source.read_text(encoding='utf-8-sig')))
    return validate({'default':'默认','tasks':{'默认':{'thread_id':config['thread_id']}}})

def content(event, bot_id):
    value=event['content']
    try:
        parsed=json.loads(value)
        if isinstance(parsed,dict):
            value=parsed.get('text')
            if not isinstance(value,str):
                return None
    except ValueError:pass
    # Feishu may render the verified mention as a display name or a platform key.
    def trim(text):
        return text.strip().strip('\ufeff\u200b\u200e\u200f').strip()

    value=trim(value)
    for mention in event.get('mentions',[]):
        if not isinstance(mention,dict) or mention.get('id')!=bot_id:
            continue
        name=mention.get('name')
        for token in (mention.get('key'), '@'+name if isinstance(name,str) and name else None):
            if not isinstance(token,str) or not token:
                continue
            if value.startswith(token):
                value=trim(value[len(token):])
            if value.endswith(token):
                value=trim(value[:-len(token)])
    return value

class Router:
    def __init__(self,config):
        self.config=config
        self.marker=Path(config['runtime'])/'selection-used.json'

    def current(self, bindings):
        try:
            saved=json.loads(self.marker.read_text(encoding='utf-8'))
            alias=saved['alias']
            if isinstance(alias,str) and bindings['tasks'].get(alias)==saved['target'] and alias in bindings['tasks']:
                return alias
        except FileNotFoundError:
            return bindings['default']
        except (ValueError,KeyError,TypeError,AttributeError):
            pass
        return None

    def select(self, alias, target):
        self.marker.parent.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(dir=self.marker.parent,suffix='.tmp')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as out:
                json.dump(dict(alias=alias,target=target),out,ensure_ascii=False)
            Path(name).replace(self.marker)
        finally:
            Path(name).unlink(missing_ok=True)

    def route(self,event,now):
        raw=content(event,self.config['bot_id'])
        if raw is None:
            return {'control':'【控制群】无法读取消息正文。请 @机器人 后重新发送纯文本指令。'}
        if not raw:
            return {'control':'【控制群】请在 @机器人 后输入指令，或发送 /help。'}
        parts=raw.split(maxsplit=2);command=parts[0] if parts else ''
        if command.startswith('／'):
            command='/'+command[1:]
        if command in ('/help','/帮助'):return {'control':HELP}
        bindings=load(self.config);tasks=bindings['tasks']
        if command=='/任务':
            current=self.current(bindings) or '待重新选择'
            return {'control':'【任务列表】\n'+'\n'.join('• '+a+('（默认）' if a==bindings['default'] else '') for a in tasks)+'\n当前：'+current}
        if command=='/清除':
            self.marker.unlink(missing_ok=True)
            return {'control':'【控制群】已取消当前选择；默认任务：'+bindings['default']}
        if command=='/切换':
            if len(parts)!=2 or parts[1] not in tasks:return {'control':'【控制群】请使用 /切换 <已绑定别名>；/任务 查看列表。'}
            alias=parts[1]
            self.select(alias,tasks[alias])
            return {'control':f'【{alias}】已切换。/发 不改变此选择。'}
        if command=='/发':
            if len(parts)!=3 or parts[1] not in tasks:return {'control':'【控制群】请使用 /发 <已绑定别名> <指令>；/任务 查看列表。'}
            alias=parts[1];body=parts[2]
        elif command.startswith('/'):
            return {'control':'【控制群】未知命令，请发送 /help。'}
        else:
            alias=self.current(bindings);body=raw
            if alias is None:
                return {'control':'【控制群】已保存的任务选择不可用。请 /切换 <任务>、/发 <任务> <指令> 或 /清除 恢复默认。'}
        return {'alias':alias,'thread_id':tasks[alias]['thread_id'],
                'endpoint':tasks[alias].get('endpoint',self.config.get('endpoint','ws://127.0.0.1:18773')),'body':body}

"""Validate one entire streamed tool turn before permitting any dispatch."""
import json
import time
from collections import defaultdict

class Interrupted(Exception):
    def __init__(self,reason,at=0):
        super().__init__(reason)
        self.reason=reason
        self.at=at

class ArgumentMonitor:
    """Scan bytes in fixed windows so the decision is independent of SSE framing."""
    def __init__(self, policy='combined'):
        self.buf=bytearray()
        self.policy=policy
        self.next=1536

    def add(self,kind,fragment):
        self.buf.extend(fragment.encode('utf-8'))
        while self.next<=len(self.buf) and (self.policy=='repeat' or self.next<=12288):
            if kind in ('bash','test') and self.policy!='cap':
                block=bytes(self.buf[self.next-1536:self.next])
                unique=len({block[i:i+32] for i in range(1505)})
                if unique/1505<0.30:
                    raise Interrupted('repetition',self.next)
            self.next+=256
        if len(self.buf)>12288 and self.policy!='repeat':
            raise Interrupted('oversize',12289)

def validate(lines, model, allowed, deadline):
    packets=[]
    calls={}
    monitors=defaultdict(ArgumentMonitor)
    usage=finish=None
    wire=0
    for line in lines:
        if time.monotonic()>deadline:
            raise Interrupted('expired')
        wire+=len(line)
        if wire>2000000:raise Interrupted('wire_limit',wire)
        if not line.startswith(b'data:'):continue
        raw=line[5:].strip()
        if raw==b'[DONE]':break
        try: chunk=json.loads(raw)
        except (ValueError,UnicodeError):raise Interrupted('malformed_chunk')
        if chunk.get('model') and chunk['model']!=model:raise Interrupted('model_mismatch')
        packets.append(line)
        if chunk.get('usage'):usage=chunk['usage']
        for choice in chunk.get('choices',[]):
            if choice.get('index',0)!=0:raise Interrupted('multiple_choices')
            finish=choice.get('finish_reason') or finish
            for part in (choice.get('delta') or {}).get('tool_calls',[]):
                i=part.get('index',0)
                if not isinstance(i,int) or i<0 or i>=16:raise Interrupted('bad_index')
                call=calls.setdefault(i,dict(id='',name='',args=''))
                call['id']=part.get('id') or call['id']
                fn=part.get('function') or {}
                call['name']+=fn.get('name') or ''
                arg=fn.get('arguments') or ''
                monitors[i].add(call['name'],arg)
                call['args']+=arg
    if finish not in ('tool_calls','stop') or (finish=='tool_calls' and not calls):
        raise Interrupted('incomplete')
    if not usage or any(type(usage.get(k))!=int or usage[k]<0 for k in ('prompt_tokens','completion_tokens')):
        raise Interrupted('missing_usage')
    ids=set()
    for call in calls.values():
        if not call['id'] or call['id'] in ids or call['name'] not in allowed:
            raise Interrupted('invalid_tool')
        ids.add(call['id'])
        try: args=json.loads(call['args'])
        except ValueError: raise Interrupted('bad_json')
        if not isinstance(args,dict): raise Interrupted('bad_args')
    return packets,list(calls.values()),usage

def feedback(reason):
    return ('The previous model response was discarded before any of its tools ran ('+reason+
            '). Send one concise, complete action. Avoid repeated commands. Use a loop for repetitive checks. '
            'If you already know the fix, edit the source now.')

def recover(fetch, messages, *, on_abort,can_retry):
    """No downstream bytes are released until fetch returns a fully validated response."""
    for attempt in range(2):
        try:return fetch(messages)
        except Interrupted as exc:
            on_abort(exc)
            if attempt or exc.reason=='model_mismatch' or not can_retry():raise
            messages=messages+[dict(role='user',content=feedback(exc.reason))]

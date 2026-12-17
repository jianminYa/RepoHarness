"""Portable RepoHarness functions extracted from the experiment runner.

Checkpoint persistence and dispatch, versioned rendering, tool schema validation
and response assembly retain their original implementations. The offline demo
provides its own tool registry and fixture backend.
"""
import hashlib
import json
import os
import tempfile
import time

from repo_tools import SCHEMA

LOCAL = {'read','outline','imports','enclosing','syntax'}
GLOBAL = {'diff','test','search','definitions','references'}


def sha(data):
    return hashlib.sha256(data.encode()).hexdigest()


def atomic(path, text):
    with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as t:
        t.write(text)
        t.flush()
        os.fsync(t.fileno())
    os.replace(t.name,path)
    directory=os.open(path.parent,os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def save(session, state, path):
    positions={id(m):i for i,m in enumerate(session.history)}
    files={p:{'old':sha(old),'text':session.source(p).read_text()} for p,old in session.original.items()}
    body=dict(state=state,files=files,history=session.history,seen=sorted(session.seen),
              observations=[(positions[id(m)],kind,p) for m,kind,p in session.observations],
              patch_hash=sha(session.patch()))
    raw=json.dumps(body,ensure_ascii=False)
    atomic(path,json.dumps({'checksum':sha(raw),'content':raw},ensure_ascii=False))


def restore(session, path, identity):
    envelope=json.loads(path.read_text())
    if sha(envelope['content'])!=envelope['checksum']:
        raise ValueError('damaged checkpoint')
    data=json.loads(envelope['content'])
    if data['state']['identity']!=identity:
        raise ValueError('task/model/config changed')
    for p,record in data['files'].items():
        if sha(session.source(p).read_text())!=record['old']:
            raise ValueError('base file changed')
    for p,record in data['files'].items():
        f=session.source(p)
        session.original[p]=f.read_text()
        f.write_text(record['text'])
        session.changed.add(p)
        session.src[p]=record['text'].splitlines()
    session.history=data['history']
    session.observations=[(session.history[i],kind,p) for i,kind,p in data['observations']]
    session.seen=set(map(tuple,data['seen']))
    if sha(session.patch())!=data['patch_hash']:
        raise ValueError('patch mismatch')
    return data['state']


def dispatch(session,calls,deadline):
    kinds=[c['function']['name'] for c in calls]
    blocked=len(calls)>1 and not set(kinds)<={'search','read'}
    results=[]
    for j,c in enumerate(calls):
        args={}
        try:
            if blocked: raise ValueError('send mutations, tests and finish individually')
            if j>=8: raise ValueError('at most eight read-only calls per batch')
            args=json.loads(c['function']['arguments'])
            if not isinstance(args,dict):raise ValueError('expected object')
            if deadline<=time.monotonic():raise ValueError('deadline reached')
            if kinds[j]=='finish' and not session.patch():raise ValueError('no source changes yet')
            result=session.execute(kinds[j],args,deadline-time.monotonic())
        except (TypeError,ValueError,KeyError,AttributeError) as exc:
            result='Invalid action: '+str(exc)[:180]
        m=dict(role='tool',content=result,tool_call_id=c['id'])
        session.history.append(m)
        session.observations.append((m,kinds[j],args.get('path') if isinstance(args,dict) else None))
        results.append(result)
    return results


def stale_indices(session):
    """An edit invalidates workspace-wide observations and only the reads of that file."""
    changed = set()
    overrides = {}
    for m, kind, path in reversed(session.observations):
        if kind == 'edit' and m['content'].startswith('Edited '):
            changed.add(path)
        elif changed and (kind in GLOBAL or (kind in LOCAL and path in changed)):
            if not m['content'].startswith(('Invalid action:', 'Repeat skipped:')):
                overrides[id(m)] = 'Stale after edit. Refresh if needed.'
    return overrides


def render(session, versioned):
    stale = stale_indices(session) if versioned else {}
    return [dict(m,content=stale[id(m)]) if id(m) in stale else m for m in session.history]


def check(name, args):
    props = SCHEMA[name]
    if set(args)!=set(props) or any(type(args[k])!={'integer':int,'string':str}[p['type']] for k,p in props.items()):
        raise ValueError('Expected exact fields '+str(props))


def assemble(packets,calls):
    """Build one assistant message. Complete invalid tool arguments get explicit tool feedback."""
    chunks=[json.loads(p[5:]) for p in packets]
    text=''.join((c.get('delta') or {}).get('content') or '' for chunk in chunks for c in chunk.get('choices',[]))
    tools=[]
    for c in calls:
        tools.append(dict(id=c['id'],type='function',function=dict(name=c['name'],arguments=c['args'])))
    msg=dict(role='assistant',content=text or None)
    if tools:msg['tool_calls']=tools
    return msg

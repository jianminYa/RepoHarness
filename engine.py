"""Offline observability. All tokens are reported counts, never estimated."""
from statistics import median
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BATCHES = {
    'expanded': ('系统对照', 'plain cosil guard repo'),
    'prospective': ('定位与验证反馈', 'base ast diff both dsh'),
    'adaptive': ('工具与版本视图', 'full_raw full_versioned dynamic_raw dynamic_versioned'),
    'delivery': ('增量上下文', 'base refresh guided'),
    'search': ('搜索与预算', 'base pace evidence'),
    'guard': ('恢复与外部对照', 'evidence guard follow plain cosil'),
    'transfer': ('跨仓库提交', 'original compat'),
    'contract': ('提交接口', 'empty summary'),
    'cross': ('Sphinx 系统对照', 'evidence cosil plain'),
}
LABELS = {
    'no_patch':'未留下补丁', 'failed_patch':'补丁未过测', 'bad_submit':'错误提交',
    'left':'过测未交', 'search_repeat':'重复搜索', 'test_repeat':'重复自测',
    'edit_invalid':'编辑被拒', 'noop':'无变化编辑', 'inspection':'仅查看源码',
    'dummy':'提交占位参数', 'missing':'用量缺失', 'over':'单次输出超限',
    'budget':'累计超限', 'inner_failure':'零退出含失败摘要',
}
RULESET = 'outcome-v1'
BUDGET = dict(requests=12, elapsed=185, input=100000, output=6000)


def load(name):
    return json.loads((HERE/'data'/name).read_text(encoding='utf-8'))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def annotate(steps):
    """Tool-only detector. No outcome labels are available to it."""
    seen = {}
    hits = []

    def record(rule, evidence):
        hits.append(dict(rule=rule, step=e['step'], evidence=evidence))

    for e in steps:
        u = e.get('usage', False)
        if u is None:
            record('missing', e.get('abort','请求未回传用量'))
        elif u and 'cap' in e and u[1] > e['cap']:
            record('over', f"回报 {u[1]}，请求上限 {e['cap']}")
        for op in e['ops']:
            action, status = op['tool'], op['result']
            if status == 'unknown':
                continue
            if status == 'edit':
                seen.clear()
            if action in ('test','search') and 'signature' in op:
                sig = (action,op['signature'])
                if status == 'repeat':
                    prev = seen.get(sig)
                    proof = f'与第 {prev} 轮同参数，工具跳过执行' if prev else '工具返回重复标记'
                    record(action+'_repeat', proof)
                elif status != 'invalid':
                    seen[sig] = e['step']
            if action == 'edit' and status == 'invalid':
                record('edit_invalid','编辑工具返回 invalid')
                if op.get('identical'):
                    record('noop','去掉末尾换行后替换前后相同')
            if action == 'finish' and status == 'invalid' and op.get('dummy'):
                record('dummy','finish 含唯一字段 _placeholder，校验拒绝')
            if action == 'test' and status == 'zero_exit' and op.get('inner_failure'):
                record('inner_failure','外层进程退出零，输出同时含 FAILED 节点和非零失败数')
            if action == 'test' and status == 'zero_exit' and op.get('inspection'):
                record('inspection','AST 命中只读命令模式，进程退出零')
    return hits


def score(r):
    steps = r['steps']
    require([s['step'] for s in steps] == list(range(1,len(steps)+1)), 'step order')
    require(not r['passed'] or r['nonempty'], 'empty patch accepted')
    require(len({s['id'] for s in steps}) == len(steps), 'duplicate physical request')
    known = [s['usage'] for s in steps if s['usage'] is not None]
    require(all(len(u)==2 and all(type(n) is int and n>=0 for n in u) for u in known),'usage')
    limits = dict(requests=len(steps), elapsed=r['elapsed'], input=sum(u[0] for u in known),
                  output=sum(u[1] for u in known))
    exceeded = [k for k,maxval in BUDGET.items() if limits[k]>maxval]
    missing = len(steps)-len(known)
    auto = r['passed'] and r['stop']=='finish'
    strict = auto and not exceeded and not missing
    require(strict==r['strict'], 'historical strict score mismatch')
    hits = annotate(steps)

    def terminal(rule, evidence):
        hits.append(dict(rule=rule,step=len(steps),evidence=evidence))

    if exceeded:
        terminal('budget','、'.join(f'{k} {limits[k]} > {BUDGET[k]}' for k in exceeded))
    if r['passed'] and not auto:
        terminal('left','最终补丁验收通过，停止状态为 '+r['stop'])
    if not r['passed']:
        if not r['nonempty']:
            terminal('no_patch','终止时差异为空')
        else:
            terminal('failed_patch','非空补丁未通过独立验收')
        if r['stop']=='finish':
            terminal('bad_submit','主动结束，独立验收未通过')
    return dict(r, auto=auto, hits=hits, rules=sorted({h['rule'] for h in hits}),
                unknown=missing, tokens=limits['input']+limits['output'], **limits)


def metrics(rows):
    unique={}
    for r in rows:
        for s in r['steps']:
            require(unique.setdefault(s['id'],s)==s,'inconsistent shared request')
    resolved=sum(r['passed'] for r in rows)
    tokens=sum(r['tokens'] for r in rows)
    return dict(traces=len(rows),tasks=len({r['task'] for r in rows}),repos=len({r['repo'] for r in rows}),
                resolved=resolved, autonomous=sum(r['auto'] for r in rows),
                strict=sum(r['strict'] for r in rows),wrong=sum('bad_submit' in r['rules'] for r in rows),
                median_seconds=median(r['elapsed'] for r in rows) if rows else None,
                complete=sum(not r['unknown'] for r in rows),logical_calls=sum(len(r['steps']) for r in rows),
                logical_missing=sum(r['unknown'] for r in rows),logical_tokens=tokens,
                per_resolved=tokens/resolved if resolved else None,
                requests=len(unique),unknown=sum(s['usage'] is None for s in unique.values()),
                tokens=sum(sum(s['usage'] or []) for s in unique.values()))


def change(a,b):
    return dict(id=a['task'],resolved=int(b['passed'])-int(a['passed']),
                autonomous=int(b['auto'])-int(a['auto']),
                new_wrong='bad_submit' in b['rules'] and 'bad_submit' not in a['rules'])


def gate(changes):
    """A pass admits a candidate to a larger evaluation, never a production rollout."""
    if any(x['new_wrong'] or x['resolved']<0 for x in changes):
        return 'reject'
    if sum(x['autonomous'] for x in changes)<0:
        return 'reject'
    if len(changes)<5 or sum(x['resolved'] for x in changes)<2:
        return 'hold'
    return 'pass'


def compare(rows,batch,left,right):
    require(left!=right,'identical version keys')
    def index(arm):
        subset=[r for r in rows if r['batch']==batch and r['arm']==arm]
        table={r['task']:r for r in subset}
        require(table and len(table)==len(subset),'missing or duplicate policy')
        return table
    a,b=index(left),index(right)
    require(a.keys()==b.keys(),'unpaired task pool')
    pairs=[]
    for k in sorted(a):
        x,y=a[k],b[k]
        shared=0
        for first,second in zip(x['steps'],y['steps']):
            if first['id']!=second['id']:
                break
            shared+=1
        same=shared==len(x['steps'])==len(y['steps'])
        pairs.append(dict(**change(x,y),shared=shared,same=same,
                          complete=not (x['unknown'] or y['unknown'])))
    changed=[p for p in pairs if not p['same']]
    external=any(r['external'] for r in [*a.values(), *b.values()])
    require(all(not p['same'] or not (p['resolved'] or p['autonomous'] or p['new_wrong'])
                for p in pairs),'divergent outcomes on identical requests')
    return dict(batch=batch,left=left,right=right,pairs=pairs,
                outcome='comparison' if external else gate(changed),
                gained=[p['id'] for p in pairs if p['resolved']>0],
                lost=[p['id'] for p in pairs if p['resolved']<0],
                new_wrong=[p['id'] for p in pairs if p['new_wrong']],
                auto_delta=sum(p['autonomous'] for p in pairs),
                changed=len(changed),common=sum(p['complete'] for p in pairs),
                left_stats=metrics(list(a.values())),right_stats=metrics(list(b.values())))


def build():
    rows=[score(r) for r in load('traces.json')]
    require(len({(r['batch'],r['task'],r['arm']) for r in rows})==len(rows),'duplicate trajectory')
    sources=load('sources.json')
    groups=[]
    comparisons=[]
    for batch,(label,arms) in BATCHES.items():
        subset=[r for r in rows if r['batch']==batch]
        require({r['arm'] for r in subset}==set(arms.split()),'strategy manifest')
        summary=metrics(subset)
        require(all(sources[batch][k]==summary[k] for k in ('requests','tokens','unknown')),'physical ledger mismatch')
        require(sources[batch]['paths']==summary['traces'],'logical ledger mismatch')
        for r in subset:
            r['policy']=batch+'/'+r['arm']+'@'+sources[batch]['freeze'][:10]
            r['coverage']=dict(tool_results=not r['external'],
                               cap_logged=sum('cap' in s for s in r['steps']))
        for arm in arms.split():
            groups.append(dict(batch=batch,arm=arm,**metrics([r for r in subset if r['arm']==arm])))
            if arm!=arms.split()[0]:
                comparisons.append(compare(rows,batch,arms.split()[0],arm))
    comparisons.append(compare(rows,'cross','plain','cosil'))
    require(set(sources)==set(BATCHES)=={r['batch'] for r in rows},'unregistered batch')
    from checkpoints import summarize
    examples=load('examples.json')
    examples['ground']=summarize(load('ground.json'),gate)
    examples['inspection_hits']=annotate(examples['inspection'])
    return dict(version=RULESET,rows=rows,totals=metrics(rows),groups=groups,
                comparisons=comparisons,examples=examples,sources=sources,
                batches={b:label for b,(label,_) in BATCHES.items()},rules=LABELS)

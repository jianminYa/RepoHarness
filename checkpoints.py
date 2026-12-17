"""Check the two disjoint cohorts without counting reused requests twice."""


def summarize(data, decide):
    def check(condition):
        if not condition:raise ValueError('inconsistent branch ledger')
    tasks=set()
    reports={}
    for group in ('dev','fresh'):
        src=data[group]
        cases=src['cases']
        bills=[]
        changes=[]
        complete=[]
        for c in cases:
            k=c['task']
            check(k not in tasks)
            tasks.add(k)
            check(set(c['rows'])==({'preview','control'} if c['split'] else {'shared'}))
            check(group=='fresh' or c['split'])
            bills.append(c['prefix_bill'])
            check(c['prefix_bill']['requests']==(0 if group=='dev' else c['prefix']))
            for a,r in c['rows'].items():
                bills.append(r['suffix'])
                check(r['attempts']==c['prefix']+r['suffix']['requests']<=12)
                check(r['unknown']==r['suffix']['unknown']+c['prefix_bill']['unknown'])
                check(len(r['steps'])+r['unknown']==r['attempts'])
                if group=='fresh':
                    check(r['tokens']==c['prefix_bill']['tokens']+r['suffix']['tokens'])
                check(r['auto']==(r['passed'] and r['end']=='finish'))
                check(r['wrong']==(not r['passed'] and r['end']=='finish'))
                check(not r['passed'] or r['changed'])
                check(r['checkpoints'][-1]['passed']==r['passed'])
                check(not r['preview_at'] or a=='preview')
                check(all(i>c['prefix'] and (not r['first_edit'] or i<=r['first_edit']) for i in r['preview_at']))
            if c['split']:
                x,y=c['rows']['control'],c['rows']['preview']
                check([e for e in x['steps'] if e['step']<=c['prefix']]==[e for e in y['steps'] if e['step']<=c['prefix']])
                check(x['tokens']-x['suffix']['tokens']==y['tokens']-y['suffix']['tokens'])
                changes.append(dict(id=k,resolved=int(y['passed'])-int(x['passed']),
                                    autonomous=int(y['auto'])-int(x['auto']),new_wrong=y['wrong'] and not x['wrong']))
                if not x['unknown'] and not y['unknown']:complete.append(k)
        check(all(sum(b[q] for b in bills)==src['physical'][q] for q in ('requests','tokens','unknown')))
        stats={}
        for arm in ('control','preview'):
            rows=[c['rows'][arm if c['split'] else 'shared'] for c in cases]
            stats[arm]={k:sum(r[k] for r in rows) for k in src['summary'][arm]}
            check(stats[arm]==src['summary'][arm])
            stats[arm]['complete_passed']=sum(c['rows'][arm]['passed'] for c in cases if c['task'] in complete)
        reports[group]=dict(cases=cases,stats=stats,physical=src['physical'],split=len(changes),
                            decision='development' if group=='dev' else decide(changes),complete=complete,changes=changes)
    return reports

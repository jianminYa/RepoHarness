"""Fixed regression witnesses. Repeated step numbers represent multiple tool calls."""
from engine import load, require


def check(data):
    spec=load('regressions.json')
    require(spec['version']==data['version'],'unrecognized fixture version')
    comparisons={(c['batch'],c['left'],c['right']):c for c in data['comparisons']}
    indexed={(r['batch'],r['arm'],r['task']):r['hits'] for r in data['rows']}
    indexed[('drill','pace','sympy__sympy-12489')]=data['examples']['inspection_hits']
    results=[]
    for key,rule,expected in spec['cases']:
        ref=tuple(key.split('/'))
        if rule=='comparison':
            c=comparisons[ref]
            actual=[c['changed'],c['outcome']]
        else:
            require(rule in data['rules'],'unknown rule')
            actual=[h['step'] for h in indexed[ref] if h['rule']==rule]
        results.append(dict(source=key,rule=rule,expected=expected,actual=actual,passed=actual==expected))
    require(bool(results),'empty regression set')
    return results

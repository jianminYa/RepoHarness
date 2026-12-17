"""Rebuild the static viewer and machine-readable report without a server."""
import json
from engine import HERE, build, require
from regression import check


def render():
    data=build()
    data['regressions']=check(data)
    errors=[r for r in data['regressions'] if not r['passed']]
    require(not errors,'regressions failed '+str(errors))
    payload=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    template=(HERE/'template.html').read_text(encoding='utf-8')
    require(template.count('__PAYLOAD__')==1,'invalid template')
    return payload+'\n',template.replace('__PAYLOAD__',payload.replace('<',r'\u003c'))


if __name__=='__main__':
    report,html=render()
    for name,value in [('report.json',report),('index.html',html)]:
        (HERE/name).write_bytes(value.encode())
    print(json.loads(report)['totals'])

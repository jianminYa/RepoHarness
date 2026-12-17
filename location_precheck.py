"""Validate cached hints against the checkout, without seeing any issue labels."""
from pathlib import PurePosixPath
import re


def normalize(regions, files):
    """Only infer exact module/package aliases. Downgrade their stale line spans to file-level hints."""
    proposals=[]
    rejected=[]
    seen=set()
    for i,r in enumerate(regions):
        p=r['path']
        path=PurePosixPath(p)
        if path.is_absolute() or str(path)!=p or '..' in path.parts or not re.fullmatch(r'[\w./-]+\.py',p):
            rejected.append((i,'unsafe'))
            continue
        dest=p
        if p not in files:
            dest=p[:-len('/__init__.py')]+'.py' if p.endswith('/__init__.py') else p[:-3]+'/__init__.py'
            if dest not in files:
                rejected.append((i,'missing'))
                continue
        begin,end=(r['start'],r['end']) if dest==p else (1,-1)
        if (dest,begin,end) in seen:
            rejected.append((i,'duplicate'))
            continue
        seen.add((dest,begin,end))
        proposals.append(dict(path=dest,start=begin,end=end))
    return proposals,rejected

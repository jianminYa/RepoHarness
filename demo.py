"""Offline, deterministic model double driving real RepoHarness tools and checkpoints."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from edit_recovery import recovery_view
from repo_tools import BASE, PATH, SCHEMA, Session, check_cases, create
from runtime_core import assemble, dispatch, render, restore, save, sha
from turn_guard import validate

MODEL = 'offline-fixture'
ISSUE = 'Orders of at least 5000 cents ship free. Below this threshold shipping costs 600 cents.'
IDENTITY = sha(json.dumps([MODEL, ISSUE, SCHEMA, BASE], sort_keys=True))


def scripted_model(step, messages):
    """Only the model is simulated. Produce fragmented SSE data, including two no-op edits."""
    def call(name, **args):
        return name, args

    if step == 1:
        action = call('search', query='shipping_cents', path='')
    elif step == 2:
        if PATH not in messages[-1]['content']:
            raise RuntimeError('expected a search hit')
        action = call('read', path=PATH, start=1, end=3)
    elif step in (3, 7):
        action = call('test', case='threshold')
    elif step in (4, 5, 6):
        if step == 4 and not messages[-1]['content'].startswith('test exit=1'):
            raise RuntimeError('expected the original defect')
        if step == 6 and '2 edits rejected' not in messages[-1]['content']:
            raise RuntimeError('missing recovery feedback')
        action = call('edit', path=PATH, old='> 5000', new='>= 5000' if step == 6 else '> 5000')
    elif step == 8 and messages[-1]['content'].startswith('test exit=0'):
        action = call('finish')
    else:
        raise RuntimeError('fixture deviated from its expected path')
    name, args = action
    raw = json.dumps(args)
    cut = len(raw) // 2
    for i, fragment in enumerate((raw[:cut], raw[cut:])):
        part = dict(index=0, function=dict(name=name if not i else '', arguments=fragment))
        if not i:
            part['id'] = f'fixture-{step}'
        choice = dict(index=0, delta=dict(tool_calls=[part]), finish_reason='tool_calls' if i else None)
        packet = dict(model=MODEL, choices=[choice])
        if i:
            packet['usage'] = dict(prompt_tokens=0, completion_tokens=0)
        yield b'data: ' + json.dumps(packet).encode()
    yield b'data: [DONE]'


def advance(session, state, model, deadline):
    """Validate an entire response before dispatch, preserve raw history for replay."""
    step = len(state['events']) + 1
    messages, omitted = recovery_view(render(session, True))
    packets, calls, _ = validate(model(step, messages), MODEL, set(SCHEMA), deadline)
    message = assemble(packets, calls)
    session.history.append(message)
    actions = message.get('tool_calls', [])
    results = dispatch(session, actions, deadline)
    if not results:
        raise RuntimeError('no tool call')
    state['events'].append(dict(step=step, tools=[c['name'] for c in calls],
                                results=results, omitted=omitted, patch=sha(session.patch())))
    if results == ['submitted']:
        state['stop'] = 'finish'


def accept(candidate, root):
    """Independent end check. Never pass the acceptance cases to scripted_model."""
    create(root)
    if candidate == BASE:
        return False
    file = root / PATH
    file.write_text(candidate, encoding='utf-8')
    return check_cases(file.read_text(encoding='utf-8'),
                       [(0, 600), (4999, 600), (5000, 0), (5001, 0), (10000, 0)]) == 0


def run(model=scripted_model, limit=12):
    with tempfile.TemporaryDirectory(prefix='repoharness-') as tmp:
        base = Path(tmp)
        work = base / 'work'
        create(work)
        git = shutil.which('git')
        if git:
            subprocess.run([git, 'init', '--quiet', '--template=', str(work)], check=True)
        session = Session(work)
        session.history.append(dict(role='user', content=ISSUE))
        state = dict(identity=IDENTITY, events=[], stop=None)
        checkpoint = base / 'state.json'
        deadline = time.monotonic() + 30
        resumed = False
        for step in range(1, limit + 1):
            advance(session, state, model, deadline)
            save(session, state, checkpoint)
            if step == 6:
                # Reconstruct the edited file and the conversation in a clean checkout.
                fresh = base / 'resumed'
                create(fresh)
                session = Session(fresh)
                state = restore(session, checkpoint, IDENTITY)
                resumed = True
            if state['stop']:
                break
        candidate = session.source(PATH).read_text(encoding='utf-8')
        passed = accept(candidate, base / 'verification')
        return dict(events=state['events'], stop=state['stop'] or 'limit',
                    patch=session.patch(), accepted=passed, restored=resumed,
                    git=bool(git), stale=sum(m.get('content', '') == 'Stale after edit. Refresh if needed.'
                                            for m in render(session, True)))


if __name__ == '__main__':
    result = run()
    print('RepoHarness · 离线模拟模型 · 临时' + (' Git 仓库' if result['git'] else '源码目录'))
    for event in result['events']:
        label = ' / '.join(s.splitlines()[0] for s in event['results'])
        print(f"{event['step']:02d}  {','.join(event['tools']):7s}  {label}")
        if event['omitted']:
            print('    本轮视图省略了两对无变化编辑记录，原始历史保留')
        if event['step'] == 6:
            print('    已在新目录恢复检查点与源码')
    print(result['patch'])
    print('独立验收', 'PASS' if result['accepted'] else 'FAIL', '· 结束方式', result['stop'])
    if not (result['accepted'] and result['stop'] == 'finish' and result['restored']):
        raise SystemExit(1)

"""Non-destructive recovery view after repeated rejected no-op edits."""
import json


def noop(call):
    fn=call.get('function',{})
    if fn.get('name')!='edit':return False
    try:
        args=json.loads(fn['arguments'])
        return args['old'].rstrip('\n')==args['new'].rstrip('\n')
    except (ValueError,TypeError,KeyError,AttributeError):
        return False


def rejected(history):
    """Only complete, paired, single edit failures since the most recent applied edit."""
    pairs=[]
    for i,msg in enumerate(history[:-1]):
        calls=msg.get('tool_calls') or []
        if msg.get('role')!='assistant' or len(calls)!=1:continue
        tool=history[i+1]
        if tool.get('role')!='tool' or tool.get('tool_call_id')!=calls[0]['id']:continue
        if calls[0]['function']['name']!='edit':continue
        if tool['content'].startswith('Edited '):
            pairs.clear()
        elif tool['content'].startswith('Invalid action: Only trailing line breaks changed.') and noop(calls[0]):
            pairs.append(i)
    return pairs


def recovery_view(messages):
    pairs=rejected(messages)
    if len(pairs)<2:return messages,0
    skip={i+j for i in pairs for j in (0,1)}
    view=[m for i,m in enumerate(messages) if i not in skip]
    note=(f'{len(pairs)} edits rejected: old and new were identical. No source was changed by those attempts. '
          'Use a smaller unique substring instead of copying the whole function. Identify the exact expression '
          'to remove or replace and send a genuinely different new expression. If uncertain, test the issue first.')
    view.append(dict(role='user',content=note))
    return view,len(pairs)

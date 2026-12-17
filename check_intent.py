"""Conservative AST classification of Python snippets used only to inspect files."""
import ast
from pathlib import PurePosixPath

READ_COMMANDS={'cat','head','tail','grep','rg','wc','ls','find','sed'}
RUNNERS={'run','Popen','call','check_output','check_call'}


def reader(expr):
    if not isinstance(expr,ast.Call):return False
    fn=expr.func
    if isinstance(fn,ast.Name) and fn.id in ('print','len','str','repr','list','tuple','enumerate','sorted'):
        return True
    if not isinstance(fn,ast.Attribute):return False
    if fn.attr in ('strip','rstrip','lstrip','split','splitlines','decode','read','readline','readlines','read_text'):
        return True
    if fn.attr not in RUNNERS or not isinstance(fn.value,ast.Name) or fn.value.id!='subprocess':
        return False
    if not expr.args or any(k.arg=='shell' for k in expr.keywords):return False
    try:
        args=ast.literal_eval(expr.args[0])
    except (ValueError,TypeError,RecursionError):return False
    if not isinstance(args,(list,tuple)) or not args or not all(isinstance(a,str) for a in args):return False
    cmd=PurePosixPath(args[0]).name
    return cmd in READ_COMMANDS and not (cmd=='find' and any(x in args for x in ['-exec','-execdir','-delete']))


def inspect_only(code):
    """A narrow positive signal, never a grant of permissions or a claim about execution safety."""
    try:
        tree=ast.parse(code)
    except (SyntaxError,ValueError,RecursionError):return False
    saw_read=False
    for node in ast.walk(tree):
        if isinstance(node,ast.Import):
            if any(m.name!='subprocess' or m.asname for m in node.names):return False
        if isinstance(node,(ast.ImportFrom,ast.Assert,ast.Raise,ast.If,ast.Try,ast.FunctionDef,ast.ClassDef,
                            ast.Lambda,ast.AsyncFunctionDef,ast.Compare)):return False
        if isinstance(node,ast.Call):
            if not reader(node):return False
            if isinstance(node.func,ast.Attribute) and node.func.attr in RUNNERS:saw_read=True
    return saw_read


def tag_result(tag,code):
    if tag=='zero_exit' and inspect_only(code):return 'inspection'
    return tag

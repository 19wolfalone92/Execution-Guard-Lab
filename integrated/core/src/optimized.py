"""Exact candidate optimizations, preserving the baseline registry and input schemas.
Only two fixed pure functions are replaced after differential tests; all other
algorithms and JSON validation remain in the original lab module.
"""
import ast, statistics

def code(source):
    try: tree=ast.parse(source)
    except (SyntaxError,ValueError,RecursionError):raise ValueError('invalid_python_syntax') from None
    nodes=funcs=branches=0;imports=set()
    function_types={ast.FunctionDef,ast.AsyncFunctionDef}
    branch_types={ast.If,ast.For,ast.AsyncFor,ast.While,ast.IfExp,ast.ExceptHandler,ast.comprehension,ast.Match}
    # ast.parse constructs concrete stdlib AST types; count exact types.
    # ast.walk preserves occurrences (including shared operator nodes), as does
    # the explicit stack. No deduplication by object identity.
    stack=[tree];pop=stack.pop;extend=stack.extend;children=ast.iter_child_nodes
    while stack:
        node=pop();kind=type(node);nodes+=1
        funcs+=kind in function_types
        branches+=kind in branch_types
        if kind is ast.ImportFrom and node.module:imports.add(node.module.split('.')[0])
        elif kind is ast.Import:imports.update(a.name.split('.')[0] for a in node.names)
        extend(children(node))
    return {'syntax_valid':True,'nodes':nodes,'functions':funcs,'branch_nodes':branches,'import_roots':sorted(imports),'scope':'python_ast_only_not_execution_or_full_complexity'}

def series(values,window):
    window=int(window)
    if window>len(values):raise ValueError('window_exceeds_series')
    # Rolling integer sums preserve the exact mean. For long mixed/float
    # windows, use a common power-of-two denominator, not floating sums.
    # Match statistics.mean's per-window int/float coercion and round only once.
    if all(type(x) is int for x in values):
        total=sum(values[:window]);averages=[]
        for i in range(window,len(values)+1):
            if i>window:total+=values[i-1]-values[i-window-1]
            averages.append(total//window if total%window==0 else total/window)
    elif window >= 16 and len(values)-window+1 >= 16:
        ratios = [v.as_integer_ratio() for v in values]
        scale = max(d for _, d in ratios)
        scaled = [n * (scale // d) for n, d in ratios]
        flags = [type(v) is float for v in values]
        total = sum(scaled[:window]); floats = sum(flags[:window])
        divisor = scale * window
        averages = []
        for i in range(window, len(values)+1):
            if i > window:
                total += scaled[i-1] - scaled[i-window-1]
                floats += flags[i-1] - flags[i-window-1]
            averages.append(total//divisor if not floats and total%divisor == 0 else total/divisor)
    else: averages=[statistics.mean(values[i-window:i]) for i in range(window,len(values)+1)]
    return {'moving_average':averages,'changes':[b-a for a,b in zip(values,values[1:])],'window':window}

def install(registry):
    for name,fn in [('code_structure_analyze',code),('time_series_analyze',series)]:
        spec,_=registry[name];registry[name]=(spec,fn)

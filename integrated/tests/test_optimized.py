import json, random
import pytest
from lab import TOOLS
from integrated.core.src.optimized import code,series

def exact(a,b):
    assert json.dumps(a,sort_keys=True,allow_nan=False)==json.dumps(b,sort_keys=True,allow_nan=False)
@pytest.mark.parametrize('source',['','x=1\n'*4000,'import a.b, c\nfrom .d.e import f\n','async def f():\n async for x in y:\n  if x: return x\n','match x:\n case 1: pass\n','x=[a for a in b if a]\ntry: pass\nexcept Exception: pass\n'])
def test_ast(source):exact(TOOLS['code_structure_analyze'][1](source=source),code(source))
def test_invalid_ast():
    for fn in (TOOLS['code_structure_analyze'][1],code):
        with pytest.raises(ValueError,match='invalid_python_syntax'):fn(source='def :')
@pytest.mark.parametrize('kind',['int','float','mixed'])
def test_series(kind):
    rng=random.Random(408)
    for _ in range(120):
        vals=[rng.randrange(-10**12,10**12) for _ in range(rng.randint(1,256))]
        if kind!='int':vals=[v/7 if kind=='float' or i%2 else v for i,v in enumerate(vals)]
        w=rng.randint(1,len(vals));exact(TOOLS['time_series_analyze'][1](values=vals,window=w),series(vals,w))

@pytest.mark.parametrize('source',[
'@decorator\nclass Café:\n async def f(self):\n  async def inner():\n   return 1\n  return await inner()\n',
'from ..pkg import x\nimport alpha.beta as z\nclass C:\n def f(self):\n  try:\n   return [i for i in range(3) if i]\n  except Exception:\n   pass\n',
'x = a + b + c + d\ny = (x if x else 0)\nmatch y:\n case [a, *b]: pass\n',
'x=1\n'*4000,
'\n'.join('def f%d(): return %d'%(i,i) for i in range(500)),
'变量 = 1\nπ = 3\n',
'async def f():\n async with x:\n  async for i in y:\n   if i: break\n'])
def test_ast_extended(source):
    exact(TOOLS['code_structure_analyze'][1](source=source),code(source))

@pytest.mark.parametrize('kind',['float','mixed','subnormal','coercion','cancellation'])
def test_rolling_exact_wide_windows(kind):
    import math
    from fractions import Fraction
    import statistics
    rng = random.Random(6904)
    tiny = math.nextafter(0.0, 1.0)
    for _ in range(80):
        n = rng.randint(32,256)
        window = rng.randint(16,n-15)
        ints = [rng.randrange(-10**12,10**12) for _ in range(n)]
        if kind == 'float': values = [v/7 for v in ints]
        elif kind == 'mixed': values = [v if i%3 else v/11 for i,v in enumerate(ints)]
        elif kind == 'subnormal': values = [rng.choice([tiny,-tiny,0,-0.0,v/7,v]) for v in ints]
        elif kind == 'coercion': values = [1]*n; values[n//2] = 1.0
        else: values = [rng.choice([1e12,-1e12,0.1,-0.1,tiny,-tiny,0.0]) for _ in range(n)]
        old = TOOLS['time_series_analyze'][1](values=values,window=window)
        result = series(values,window)
        exact(old,result)
        for i, actual in enumerate(result['moving_average']):
            segment = values[i:i+window]
            rational = sum(map(Fraction,segment))/window
            expected = int(rational) if all(type(v) is int for v in segment) and rational.denominator == 1 else float(rational)
            assert type(actual) is type(expected)
            assert actual == expected
            if actual == 0 and type(actual) is float:
                assert math.copysign(1.0,actual) == math.copysign(1.0,statistics.mean(segment))

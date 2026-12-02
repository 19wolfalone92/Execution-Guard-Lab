"""CP71 opt-in exact-v2 wire contract; legacy MCP response remains unchanged.
String transport for wide integer and all binary64 values avoids normalization
hazards. Exact mathematical integers are not inferred from rounded floats.
"""
import json,decimal,math,re,struct
D=decimal.Decimal; SAFE=2**53-1
class ContractError(ValueError):pass

def parse(raw):
 def pairs(seq):
  out={}
  for k,v in seq:
   if k in out:raise ContractError('duplicate key')
   out[k]=v
  return out
 return json.loads(raw,parse_float=D,parse_int=lambda x:D(x) if x=="-0" else int(x),parse_constant=lambda x:(_ for _ in ()).throw(ContractError('nonfinite')),object_pairs_hook=pairs)

def encode_number(sc,operation,integral_operands):
 v=sc['result']; exact=sc.get('exact_integer'); request_id=sc['request_id']
 if exact is not None:
  if not isinstance(exact,str) or not re.fullmatch(r'-?(0|[1-9][0-9]{0,24})',exact) or D(v)!=D(exact):raise ContractError('inconsistent exact integer')
  i=int(exact)
  if abs(i)<=SAFE or operation not in ('add','subtract','multiply') or not integral_operands:raise ContractError('unexpected exact integer')
  return {'contract':'exact-v2','kind':'integer','precision':'exact','result':exact,'exact_integer':exact,'request_id':request_id}
 # Only integral +,-,* arithmetic is exact. Preserve binary64 signed zero.
 if operation in ('add','subtract','multiply') and integral_operands and not (isinstance(v,D) and v.is_zero() and v.is_signed()):
  if D(v)!=D(v).to_integral_value() or abs(v)>SAFE:raise ContractError('missing exact integer')
  return {'contract':'exact-v2','kind':'integer','precision':'exact','result':int(v),'request_id':request_id}
 f=float(v)
 if not math.isfinite(f):raise ContractError('nonfinite result')
 # String round-trip of the IEEE754 value; NOT exact rational/decimal arithmetic.
 return {'contract':'exact-v2','kind':'binary64','precision':'binary64','result':repr(f),'request_id':request_id}

def transform(wire,request):
 parsed=parse(wire)
 if 'error' in parsed or parsed.get('result',{}).get('isError'):return wire
 body=parsed['result'];sc=body['structuredContent']; txt=parse(body['content'][0]['text'])
 if sc!=txt:raise ContractError('content mismatch')
 args=request['params']['arguments']; integral=all(not isinstance(args[k],bool) and isinstance(args[k],(int,D,float)) and math.isfinite(float(args[k])) and float(args[k]).is_integer() for k in ('a','b'))
 tagged=encode_number(sc,args['operation'],integral)
 body['structuredContent']=tagged;body['content']=[{'type':'text','text':json.dumps(tagged,ensure_ascii=True,separators=(',',':'))}]
 return json.dumps(parsed,ensure_ascii=True,separators=(',',':'),allow_nan=False)

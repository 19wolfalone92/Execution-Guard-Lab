"""Local negotiation proof. Production discovery and all 52 original schemas unchanged."""
import copy,json,subprocess,importlib.util,importlib.metadata,sys
from pathlib import Path
from jsonschema import Draft202012Validator,ValidationError
H=Path(__file__).parent

def catalog_for_contract(legacy,contract):
 if contract not in ('legacy','exact-v2'):raise ValueError('unsupported explicit contract')
 cat=copy.deepcopy(legacy)
 if contract=='exact-v2':
  for tool in cat:
   if tool['name']=='math_calculate':tool['outputSchema']=json.loads((H/'numeric-schema.json').read_text())
 return cat

def main():
 q=json.dumps({'jsonrpc':'2.0','id':'list','method':'tools/list','params':{}})
 p=subprocess.run(['node',str(H/'wasm-child.mjs'),'batch','-'],input=q+'\n',text=True,capture_output=True,check=True,timeout=10);legacy=json.loads(json.loads(p.stdout)['wire'])['result']['tools'];assert len(legacy)==26
 new=catalog_for_contract(legacy,'exact-v2');assert catalog_for_contract(legacy,'legacy')==legacy;assert all(a['inputSchema']==b['inputSchema'] for a,b in zip(legacy,new));assert sum(a!=b for a,b in zip(legacy,new))==1
 for tool in new+legacy:
  for key in ('inputSchema','outputSchema'):Draft202012Validator.check_schema(tool[key])
 out=next(x['outputSchema'] for x in new if x['name']=='math_calculate');old=next(x['outputSchema'] for x in legacy if x['name']=='math_calculate')
 rows=json.loads((H/'NUMERIC-TRANSPORT-TESTS.json').read_text())['results'];n=0;legacy_rejected=0;sdk=importlib.util.find_spec('mcp') is not None;sdk_count=0
 if sdk:
  from mcp.types import Tool,CallToolResult
  assert importlib.metadata.version('mcp')=='2.3.0'
  for tool in legacy+new:Tool.model_validate(tool)
 for r in rows:
  if 'tagged' not in r:continue
  res=json.loads(r['tagged'])['result'];Draft202012Validator(out).validate(res['structuredContent']);n+=1
  try:Draft202012Validator(old).validate(res['structuredContent'])
  except ValidationError:legacy_rejected+=1
  if sdk:CallToolResult.model_validate(res);sdk_count+=1
 assert legacy_rejected==n
 if '--require-sdk' in sys.argv and not sdk:raise AssertionError('required pinned SDK not installed')
 (H/'CATALOG-SDK.json').write_text(json.dumps({'scope':'Local reference client negotiation only, no hosted forwarding; SDK model validation not SDK E2E','legacy_tools':len(legacy),'legacy_schemas':52,'input_schemas_unchanged':26,'output_schemas_unchanged_in_legacy':26,'output_schemas_changed_only_in_explicit_exact_v2':1,'tagged_validated':n,'old_schema_rejects_tagged':legacy_rejected,'sdk':{'status':'PASS' if sdk else 'BLOCKED','models_validated':sdk_count,'version':importlib.metadata.version('mcp') if sdk else None,'reason':None if sdk else 'SDK package absent in local runtime'}},indent=2));print('catalog 26/52 legacy unchanged; explicit tagged',n,'SDK',sdk)
if __name__=='__main__':main()

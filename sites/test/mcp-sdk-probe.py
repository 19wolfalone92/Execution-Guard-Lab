"""Independent pinned official MCP SDK; loopback synthetic fixture only."""
import asyncio
import hashlib
import importlib.metadata
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from jsonschema import Draft202012Validator
import httpx2

async def main(url):
    assert urlsplit(url).hostname == '127.0.0.1'
    version = importlib.metadata.version('mcp')
    assert version == '2.3.0', version
    catalog = json.loads((Path(__file__).resolve().parents[1] / 'worker/catalog.json').read_text())
    expected_names = {x['name'] for x in catalog} | {'lab_health', 'lab_sha256', 'lab_numeric_verify'}
    async with httpx2.AsyncClient(trust_env=False, timeout=httpx2.Timeout(20.0)) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            assert str(client.protocol_version) == '2026-07-28', client.protocol_version
            listed = await client.list_tools()
            assert {t.name for t in listed.tools} == expected_names
            assert len(listed.tools) == 26
            for tool in listed.tools:
                dumped = tool.model_dump(by_alias=True, exclude_none=True)
                for key in ('inputSchema', 'outputSchema'):
                    Draft202012Validator.check_schema(dumped[key])
            positive = []
            for name,args,expected in [
                ('lab_health',{}, {'version':'1.0.4','status':'ok'}),
                ('lab_sha256',{'text':'abc'}, {'sha256':hashlib.sha256(b'abc').hexdigest()}),
                ('lab_numeric_verify',{'values':[2,-3,4]}, {'count':3,'sum':3,'sum_of_squares':29}),
                ('math_calculate',{'operation':'multiply','a':7,'b':8},{'result':56}),
            ]:
                r = await client.call_tool(name,args)
                assert not r.is_error
                result = dict(r.structured_content)
                rid = result.pop('request_id')
                assert result == expected, (name,result,expected)
                assert json.loads(r.content[0].text) == r.structured_content
                positive.append({'tool':name,'request_id':rid,'result':result})
            negative = await client.call_tool('math_calculate',{'operation':'divide','a':1,'b':0})
            assert negative.is_error
            # SDK may reject an unknown tool locally or propagate server error;
            # record only the observed behavior, not inferred transport evidence.
            try:
                unknown = await client.call_tool('__unknown_lab__',{})
            except Exception as exc:
                unknown_status=type(exc).__name__
            else:
                assert unknown.is_error
                unknown_status='tool_error'
            print(json.dumps({'status':'PASS','sdk':version,'protocol':str(client.protocol_version),'tools':len(listed.tools),'schemas':52,'positive':positive,'negative':'division_by_zero tool error','unknown':unknown_status}))

asyncio.run(main(sys.argv[1]))

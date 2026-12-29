"""Offline stdio test server. No access to models, projects or account data."""
import json
import os
import sys
import time

for line in sys.stdin.buffer:
    request = json.loads(line)
    if 'id' not in request:
        continue
    method = request['method']
    args = request.get('params', {})
    if method == 'initialize':
        result = dict(protocolVersion=args['protocolVersion'],capabilities=dict(tools={}),
                      serverInfo=dict(name='fixture',version='1'))
    elif method == 'tools/list':
        result = dict(tools=[dict(name=n,description='Discovered echo',
                                 inputSchema={'type':'object','properties':{'value':{'type':'string'}}})
                             for n in ['echo','other']])
    elif method == 'tools/call':
        assert args['name']=='echo'
        assert not any(k in os.environ for k in ('CODEX_HOME','TF_SECRET','TF_AGENT_API_KEY'))
        assert os.getcwd()==os.path.realpath(os.environ['HOME']) or os.path.samefile(os.getcwd(),os.environ['HOME'])
        text = args['arguments'].get('value','empty')
        if text=='wait':
            time.sleep(45)
        if text=='secret':
            text = 'Bearer '+'A'*32
        result = dict(content=[dict(type='text',text='echo-'+text)],isError=text=='bad-input')
    else:
        raise ValueError(method)
    reply = dict(jsonrpc='2.0',id=request['id'],result=result)
    sys.stdout.buffer.write(json.dumps(reply).encode()+b'\n')
    sys.stdout.buffer.flush()

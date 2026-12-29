"""Manager-mediated tools. Single-use tickets and results stay in this service process."""
from dataclasses import dataclass, field
from pathlib import Path
import threading
import time
import uuid

from attempt_sandbox import _contains_secret
from node_catalog import MAX_RESULT
from planner import need


@dataclass
class Request:
    fields: dict
    expires: float
    ready: threading.Event = field(default_factory=threading.Event)
    text: str | None = None


class Mailbox:
    def __init__(self):
        self.lock = threading.Lock()
        self.waiters = {}

    @staticmethod
    def valid(request,state):
        f = request.fields
        return (f['id']==state['id'] and f['v']==state['v'] and state['phase']=='running'
                and state['active'].get(f['node'],{}).get('id')==f['attempt']
                and not request.ready.is_set() and time.monotonic()<request.expires)

    def pending(self,state):
        with self.lock:
            return [req.fields.copy() for req in self.waiters.values() if self.valid(req,state)]

    def invoke(self,access,alias,tool,arguments,timeout):
        key = uuid.uuid4().hex
        fields = dict(id=access.key,v=access.version,node=access.node['id'],attempt=access.ticket,
                      request=key,plugin=alias,tool=tool,arguments=arguments)
        req = Request(fields,time.monotonic()+min(90,timeout))
        with self.lock:
            self.waiters[key]=req
        try:
            while not req.ready.wait(.08):
                need(not access.is_set(),'plugin_cancelled')
                with self.lock:
                    if req.ready.is_set():
                        break
                    need(time.monotonic()<req.expires,'host_timeout')
            need(req.text is not None,'host_declined')
            need(not access.is_set(),'plugin_cancelled')
            return req.text
        finally:
            with self.lock:
                self.waiters.pop(key,None)

    def reply(self,state,arg):
        # Called with the engine read transaction and session binding already verified.
        with self.lock:
            req = self.waiters.get(arg.get('request'))
            need(req and self.valid(req,state),'stale_request')
            need(all(arg.get(k)==req.fields[k] for k in ('id','v','node','attempt','plugin','tool')),
                 'request_scope')
            denied = arg.get('decline') is True
            need(denied != ('text' in arg),'host_result')
            if not denied:
                text = arg['text']
                need(isinstance(text,str) and len(text.encode())<=MAX_RESULT,'plugin_result_size')
                need(not _contains_secret(Path('result.txt'),text.encode()),'plugin_result_sensitive')
                req.text = text
            req.ready.set()
            return dict(accepted=True,request=arg['request'])

"""Local dependency hints. Resolve only names already authorized by the caller."""
import ast,posixpath as path,re
from html.parser import HTMLParser

def python(name,text,files,row):
    try:tree=ast.parse(text)
    except (SyntaxError,ValueError,RecursionError,OverflowError):
        row['parsed']=False
        return set()
    row['parsed']=True
    used=set()
    here=path.dirname(name)
    package=path.join(here,'__init__.py') in files
    def resolve(module,level=0):
        if level:
            base=here.split('/') if here else []
            if level>len(base)+1:return None
            roots=['/'.join(base[:len(base)+1-level])]
        else:
            roots=['','src']
            if not package:roots.append(here)
        parts=module.split('.')
        for i,part in enumerate(parts):
            last=i==len(parts)-1
            namespaces=[]
            for root in roots:
                prefix=path.join(root,part)
                init=path.join(prefix,'__init__.py')
                if init in files:
                    if last:return init
                    # A regular package supersedes all earlier namespace portions.
                    roots=[prefix]
                    break
                if prefix+'.py' in files:return prefix+'.py' if last else None
                namespaces.append(prefix)
            else:roots=namespaces
    for n in ast.walk(tree):
        if isinstance(n,(ast.AsyncFor,ast.For,ast.If,ast.IfExp,ast.While,ast.ExceptHandler,ast.comprehension)):row['branches']+=1
        if isinstance(n,ast.BoolOp):row['branches']+=len(n.values)-1
        if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('test_'):row['tests']+=1
        if isinstance(n,ast.Import):
            used.update(resolve(a.name) for a in n.names)
        if isinstance(n,ast.ImportFrom):
            module=n.module or ''
            for a in n.names:
                full=(module+'.' if module else '')+a.name
                used.add(resolve(full,n.level) or resolve(module,n.level))
    return used-{None,name}

_regex_after=frozenset((
    '(', '[', '{', ',', ';', ':', '?', '=', '!', '~', '+', '-', '*', '/', '%',
    '&', '|', '^', '&&', '||', '??', '<', '>', 'return', 'throw', 'case',
    'delete', 'typeof', 'void', 'new', 'in', 'instanceof', 'yield', 'await',
    'else', 'do', 'default',
))

_jsx_open=re.compile(r'<([\w$.:-]+|(?=>))(?=[\s/>])')
_jsx_close=re.compile(r'</\s*([\w$.:-]*)\s*>')
_line_end=re.compile(r'[\r\n\u2028\u2029]')
_css_hex=r'[0-9a-fA-F]{1,6}'
_css_space=r'(?:\r\n|[ \t\r\n\f])'
_css_escape=re.compile(rf'\\(?:({_css_hex}){_css_space}?|\r\n|[\r\n\f]|(.))')
_raw_url=re.compile(rf'''\(\s*((?:[^\s()'"\\]|\\(?:{_css_hex}{_css_space}|[^\r\n\f]))+)\s*\)''')

def _css_unescape(match):
    if not match[1]:return match[2] or ''
    code=int(match[1],16)
    if not code or 0xd800<=code<=0xdfff or code>0x10ffff:return '\ufffd'
    return chr(code)

def _regex_end(text,i):
    i+=1
    in_class=escaped=False
    while i<len(text) and text[i] not in '\r\n\u2028\u2029':
        ch=text[i];i+=1
        if escaped:escaped=False
        elif ch=='\\':escaped=True
        elif ch=='[':in_class=True
        elif ch==']':in_class=False
        elif ch=='/' and not in_class:
            while i<len(text) and text[i].isalpha():i+=1
            return i,True
    return i,False

def tokens(text,*,line_comments=True):
    i=0
    can_regex=True
    retry_at=0
    prev=None
    async_decl=function_decl=False
    parens=[]
    braces=[]
    class_decls=[]
    brackets=0
    jsx=[]
    jsx_end=0
    while i<len(text):
        ch=text[i]
        if ch.isspace():i+=1;continue
        if line_comments and text.startswith('//',i):
            end=_line_end.search(text,i+2)
            if not end:break
            i=end.end();continue
        if text.startswith('/*',i):
            j=text.find('*/',i+2)
            if j<0:break
            i=j+2;continue
        # A comparison can put a regex immediately after '<', even inside JSX {...}.
        if line_comments and ch in '</' and i>=jsx_end:
            in_jsx=bool(jsx and jsx[-1][1]==len(braces))
            if in_jsx and text.startswith('</',i):
                close=_jsx_close.match(text,i)
                if close and close[1]==jsx[-1][0]:
                    jsx.pop()
                    jsx_end=close.end()
            elif in_jsx and text.startswith('/>',i):
                jsx.pop()
                jsx_end=i+2
            elif ch=='<' and (can_regex or in_jsx):
                opening=_jsx_open.match(text,i)
                if opening:jsx.append((opening[1],len(braces)))
        if line_comments and ch=='/' and can_regex and i>=max(retry_at,jsx_end):
            end,closed=_regex_end(text,i)
            if closed:
                yield text[i:end]
                i=end;can_regex=False;prev=None;continue
            # An unterminated character class can contain many more slashes.
            retry_at=end
        if ch in ('"',chr(39),chr(96)):
            start=i;i+=1
            while i<len(text) and text[i]!=ch:i+=2 if text[i]=='\\' else 1
            if i>=len(text):break
            t=text[start:i+1];i+=1
        elif line_comments and ch in '+-' and text.startswith(ch*2,i):
            t=ch*2;i+=2
        else:
            found=word.match(text,i)
            if found:t=found[0];i=found.end()
            else:t=ch;i+=1
        if line_comments:
            # Carry a declaration across its optional star and name, then through its parameters.
            if t=='(':
                parens.append(function_decl or prev in ('if','while','for','with','switch','catch'))
                function_decl=False
            if t=='[':brackets+=1
            elif t==']':brackets-=1
            if t in ('{','async','function','class'):
                statement=(prev in (None,';','else','do','try','catch','finally') or
                           prev in (')','}') and can_regex or prev=='{' and braces[-1])
                if t=='class':
                    if statement or prev in ('export','default'):
                        class_decls.append((len(parens),brackets,len(braces)))
                elif t=='{':
                    # Skip nested braces in the extends expression.
                    if class_decls and class_decls[-1]==(len(parens),brackets,len(braces)):
                        class_decls.pop()
                        statement=True
                    braces.append(statement)
                elif t=='async':async_decl=statement or prev in ('export','default')
                else:function_decl=statement or prev in ('export','default') or prev=='async' and async_decl
            # Property names such as obj.return and obj.if are not keywords.
            prev=None if prev in ('.','?.') and t.isalpha() else t
            if t==')':can_regex=bool(parens and parens.pop())
            elif t=='}':can_regex=bool(braces and braces.pop())
            elif i==jsx_end:can_regex=False
            else:can_regex=prev in _regex_after
        elif t.lower()=='url':
            # In an unquoted CSS URL even /* is path data, not a comment opener.
            raw=_raw_url.match(text,i)
            if raw:
                yield t
                yield '('
                yield raw[1]
                i=raw.end()
                t=')'
        yield t
word=re.compile(r'[\w$]+|&&|\|\||\?\?|\?\.')
def script(text,add,row):
    seq=[None]+list(tokens(text))+[None]*4
    awaiting=False
    for i in range(1,len(seq)-4):
        prev,t,n,m=seq[i-1:i+3]
        if t in ('if','while','for','case','catch','&&','||','?','??'):row['branches']+=1
        if t in ('test','it') and n=='(':row['tests']+=1
        if t==';':awaiting=False
        if prev in ('.','?.'):continue
        spec=None
        if t in ('require','import') and n=='(':
            # Only a complete literal first argument is a static dependency.
            if seq[i+3] in (')',','):spec=m
        elif t in ('import','export'):
            awaiting=True
            if t=='import' and n and n[0] in ('"',chr(39)):spec=n
        elif awaiting and t=='from':spec=n
        if spec and spec[0] in ('"',chr(39)):
            awaiting=False
            add(spec[1:-1],True)

def css(text,add):
    seq=list(tokens(text,line_comments=False))+[None]*6
    for i,t in enumerate(seq[:-6]):
        if t=='@' and (seq[i+1] or '').lower()=='import':
            url=(seq[i+2] or '').lower()=='url' and seq[i+3]=='('
            f=seq[i+4] if url else seq[i+2]
            if f and f[0] in ('"',chr(39)):f=f[1:-1]
            elif url and f:
                end=i+4
                # Semicolons are URL data. A new '(' cannot belong to a raw URL.
                while seq[end] not in (None,'(',')'):end+=1
                if seq[end]!=')':continue
                f=''.join(seq[i+4:end])
            else:continue
            add(_css_escape.sub(_css_unescape,f))

class Markup(HTMLParser):
    def __init__(self,add,row):
        super().__init__();self.add=add;self.row=row;self.inline=None
    def handle_starttag(self,tag,attrs):
        d=dict(attrs)
        if tag=='link' and d.get('href') and 'stylesheet' in (d.get('rel') or '').lower().split():self.add(d['href'])
        if tag=='script' and (d.get('type') or '').strip(' \t\r\n\f').lower() in ('','module','text/javascript','application/javascript'):
            if d.get('src'):self.add(d['src'])
            else:self.inline='js'
        if tag=='style':self.inline='css'
    def handle_endtag(self,tag):
        if tag in ('script','style'):self.inline=None
    def handle_data(self,text):
        if self.inline=='js':script(text,self.add,self.row)
        if self.inline=='css':css(text,self.add)

def web(name,text,files,row):
    found=set()
    def add(ref,module=False):
        if module and not ref.startswith(('./','../','/')):return
        ref=re.split(r'[?#]',ref,maxsplit=1)[0]
        if not ref or ref.startswith('//') or ':' in ref:return
        target=path.normpath(path.join(path.dirname(name),ref)).lstrip('/')
        if target in files:found.add(target);return
        base,ext=path.splitext(target)
        rewrite={'.js':['.ts','.tsx'],'.jsx':['.tsx'],'.mjs':['.mts'],'.cjs':['.cts']}
        if ext in rewrite:candidates=[base+s for s in rewrite[ext]]
        else:
            candidates=[prefix+'.'+s for prefix in (target,target+'/index') for s in ('js','ts','jsx','tsx','mjs','mts','vue','css')]
        possible=set(candidates).intersection(files)
        if len(possible)==1:found.update(possible)
    suffix=path.splitext(name)[1].lower()
    if suffix in ('.html','.htm','.vue'):
        parser=Markup(add,row)
        try:parser.feed(text);parser.close()
        except (ValueError,AssertionError):row['parsed']=False
    elif suffix=='.css':css(text,add)
    elif suffix in ('.js','.ts','.jsx','.tsx','.cjs','.cts','.mjs','.mts'):script(text,add,row)
    return found-{name}

def scan(files):
    result={}
    for name,text in files.items():
        size=len(text.encode())
        row=dict(bytes=size,size=size,lines=len(text.splitlines()),branches=0,tests=0,parsed=None)
        analyze=python if name.lower().endswith('.py') else web
        row['uses']=sorted(analyze(name,text,files,row))
        result[name]=row
    return result

"""Code Atlas. Read source as data; emit a local, queryable map."""
import argparse
import ast
import collections
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import insights
import delta
import runtime

VERSION = "0.3.0"
FRONT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"}
EXT = FRONT | {".php", ".py", ".sql"}
SKIP = {"node_modules", "vendor", "dist", "build", "target", "runtime",
        "coverage", "__pycache__", "venv", "logs", "tmp", "cache", "backups",
        "generated", "release", "third_party", "uploads", "upload"}
DENY = re.compile(r'(?i)(?:^|[._-])(?:secrets?|credentials?|passwords?|passwd|private[-_]key|tokens?|accounts?\.local|backup|dump|min|bundle|env|local)(?:[._-]|$)')
MASK = re.compile(r'(?i)password|access[_ -]?key|secret|private.key|bearer |authorization:|密码|密钥|私钥|[\w+/\-=]{38,}|1[3-9]\d{9}|@[\w.]+\.[a-z]+')
def digest(buf):
    return hashlib.sha256(buf).hexdigest()

def summary(s):
    for line in s.splitlines():
        short = line.strip(" #*/\t")
        if short and not short.startswith("@"):
            return "" if MASK.search(short) else short[:140]
    return ""

def js(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

def unique(items):
    return list(dict.fromkeys(items))

def node(kind, name, start, end=None, doc="", **kw):
    return dict(kind=kind, name=name, line=start, end=end or start, note=summary(doc), **kw)

def find(pattern, text, default=""):
    m = re.search(pattern, text, re.M)
    return m[1] if m else default


def mapped_routes(raw):
    """只读取常量、别名与简单的路由元组，不加载框架或执行表达式。"""
    consts = {name:value.replace("\\\\","\\") for name,value in
              re.findall(r"""\bconst\s+(\w+)\s*=\s*'([^']+)'\s*;""",raw)}
    aliases = {var:consts.get(name) for var,name in
               re.findall(r"\$(\w+)\s*=\s*self::(\w+)\s*;",raw)}
    rows = []
    for ln,s in enumerate(raw.splitlines(),1):
        match = re.match(r"""\s*\[\s*'(get|put|delete|post|patch)'\s*,\s*'([^']+)'\s*,\s*(?:\$(\w+)\s*\.\s*)?'([^']+)@(\w+)'""",s,re.I)
        if not match:continue
        verb,path,var,cls,fn=match.groups()
        if var and not aliases.get(var):continue
        cls=(aliases.get(var,"")+cls.replace("\\\\","\\")).lstrip("\\")
        rows.append([ln,verb.upper(),path,cls,fn])
    return rows

def apply_lists(records, lists):
    # 在内存副本中应用映射，避免改变增量缓存或重复叠加。
    graph_input=dict(records)
    for setting in lists:
        prefix,sep,path=setting.partition("=")
        if not sep or not re.fullmatch(r'[\w/-]+',prefix) or path not in records:
            raise SystemExit("路由表格式为 前缀=相对路径，请先确认文件在扫描范围内")
        record=graph_input[path]=dict(graph_input[path])
        record["nodes"]=list(record["nodes"])
        rows=record.get("tuples",[])
        if not rows:raise SystemExit("路由表未匹配到静态元组，请检查文件格式")
        for ln,verb,route,cls,method in rows:
            url=prefix.strip("/")+"/"+route.strip("/")
            record["nodes"].append(node("route",verb+" "+url,ln,target=[cls,method],mapped=True))
    return graph_input

def php_record(parsed):
    if "error" in parsed:
        return {"warnings":[parsed["error"]]}
    raw = parsed["code"]
    ns = find(r'^\s*namespace\s+([\w\\]+)', raw)
    aliases = {a or c.split("\\")[-1]:c.strip("\\") for c,a in re.findall(
        r'(?:^|;)\s*use\s+([\w\\]+)(?:\s+as\s+(\w+))?\s*;', raw, re.M)}
    def qualify(c):
        if not c or c in ("self", "static", "parent"):
            return c
        if c.startswith("\\"):
            return c.lstrip("\\")
        first = c.split("\\")[0]
        return aliases.get(first, (ns+"\\"+first).strip("\\"))+c[len(first):]
    fields = dict(re.findall(r'\$this->(\w+)\s*=\s*new\s+([\w\\]+)',raw))
    items = []
    for cls, parent, ln, doc in parsed["classes"]:
        items.append(node("class",cls,ln,doc=doc,qualified=qualify(cls),parent=qualify(parent)))
    for cls, fn, visibility, start, end, doc, body, case in parsed["methods"]:
        local = dict(re.findall(r'\$(\w+)\s*=\s*new\s+([\w\\]+)',body))
        calls = []
        blanks = re.sub(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*" """.strip(), "''", body)
        for c,m in re.findall(r'\bnew\s+([\w\\]+)\s*(?:\([^;\n]*?\))?\s*\)\s*->(\w+)\s*\(',blanks):
            calls.append([qualify(c), m])
        for c,m in re.findall(r'([\w\\]+)::(\w+)\s*\(',blanks):
            if c not in ("Db","Log","Cache","Route"):
                calls.append([qualify(c),m])
        for var,prop,m in re.findall(r'\$(\w+)(?:->(\w+))?->(\w+)\s*\(',blanks):
            c = (fields.get(prop) if prop else "self") if var=="this" else local.get(var)
            if c:
                calls.append([qualify(c),m])
        tables = re.findall(r"""(?:Db::(?:name|table)|->(?:name|join|leftJoin|rightJoin))\(\s*['"]([\w]+)""",body)
        flags = [k for k,p in [("transaction",r"Db::transaction\("),("lock",r"->lock\("),
                 ("mutation",r"->(?:insert\w*|delete|save|update|inc|dec)\("),("transition",r"->transit\(")] if re.search(p,blanks)]
        rec = node("method" if cls else "function",cls+"::"+fn if cls else fn,start,end,doc,
                   owner=qualify(cls),access=visibility,calls=calls,tables=unique(tables),flags=flags)
        if case or (cls and fn.startswith("test") and cls.endswith("Test")):
            rec["kind"]="test"
            if case:
                rec["name"]=summary(fn) or "test L"+str(start)
        if not cls and not case:
            factory = find(r"^\s*\{\s*return\s+new\s+([\w\\]+)\s*\(",blanks)
            if factory:rec["helper"]=qualify(factory)
        rec["helper_calls"] = re.findall(r"(?<![\w:>$\\])(\w+)\s*\(\s*\)\s*->\s*(\w+)\s*\(",blanks)
        rec["errors"]=unique(re.findall(r"""throw\s+new\s+[\w\\]+\(\s*['"]([A-Z][A-Z0-9_]{3,90})['"]""",body))
        if fn=="service":
            rec["factory"]=qualify(find(r'return\s+new\s+([\w\\]+)',blanks))
        rec["via_service"]=unique(re.findall(r'\$this->service\(\)->(\w+)\(',blanks))
        items.append(rec)
    # ThinkPHP 的静态路由。闭包、资源路由等保留未解析提示。
    prefixes = []
    warnings = []
    for ln,line in enumerate(raw.splitlines(),1):
        if prefixes and re.match(r'^\s*}\s*\)',line):
            prefixes.pop()
        g = re.search(r"""Route::group\(\s*['"]([^'"]+)['"]""",line)
        if g and 'function' in line:
            prefixes.append(g[1].strip('/'))
        r = re.search(r"""Route::(get|post|put|patch|delete|any)\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]""",line,re.I)
        if r:
            target=r[3].replace("\\\\","\\")
            parts=re.split(r'@|::',target)
            label=r[1].upper()+" "+"/".join(prefixes+[r[2].strip('/')])
            items.append(node("route",label,ln,target=parts))
        elif re.search(r'Route::(?:get|post|put|patch|delete|any|rule|resource)\s*\(',line,re.I):
            warnings.append("dynamic route L"+str(ln))
    table=find(r"""\$name\s*=\s*['"](\w+)['"]""",raw)
    if table and re.search(r'\bextends\s+\w*Model\b',raw):
        for it in items:
            if it["kind"]=="class":
                it["tables"]=[table]
    return dict(nodes=items,warnings=warnings,tuples=mapped_routes(raw))

def py_record(text):
    tree = ast.parse(text)
    nodes,imports=[],{}
    for n in tree.body:
        if isinstance(n,ast.ImportFrom):
            for alias in n.names:
                imports[alias.asname or alias.name]=["."*n.level+(n.module or ""),alias.name]
        elif isinstance(n,ast.Import):
            for alias in n.names:
                imports[alias.asname or alias.name.split('.')[0]]=[alias.name if alias.asname else alias.name.split('.')[0],"*"]
    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.stack=[]
        def definition(self,n):
            name=".".join([item["name"].split(".")[-1] for item in self.stack]+[n.name])
            kind="class" if isinstance(n,ast.ClassDef) else "function"
            if kind=="function" and n.name.startswith("test_"):kind="test"
            it=node(kind,name,n.lineno,n.end_lineno,ast.get_docstring(n) or "",calls=[])
            nodes.append(it)
            self.stack.append(it)
            for statement in n.body:
                self.visit(statement)
            self.stack.pop()
        visit_FunctionDef=visit_AsyncFunctionDef=visit_ClassDef=definition
        def visit_Call(self,n):
            if self.stack:
                name=ast.unparse(n.func)
                if re.fullmatch(r'\w+(?:\.\w+)?',name):
                    self.stack[-1]["calls"].append(name)
            self.generic_visit(n)
    Visitor().visit(tree)
    return dict(nodes=nodes,imports=imports)

def sql_record(text):
    return insights.sql_tables(text)

def frontend_record(parsed):
    nodes=[]
    for m in parsed["methods"]:
        name=(summary(m["name"]) or "test L"+str(m["start"])) if m["test"] else m["name"]
        nodes.append(node("test" if m["test"] else "function",name,m["start"],m["end"],
                          m["doc"],calls=m["calls"],endpoints=m["endpoints"]))
    return dict(nodes=nodes,imports=parsed["imports"],warnings=parsed["errors"][:8])

def allowed(p,excluded):
    return (p.suffix.lower() in EXT and not p.name.startswith(".") and p.name not in excluded
            and not DENY.search(p.name) and not p.name.endswith(".d.ts")
            and not any(x.startswith(".") or x in SKIP|excluded for x in p.parts[:-1]))

def inventory(root, excluded):
    def unsafe(path):
        return path.is_symlink() or getattr(path,"is_junction",lambda:False)()
    for d,folders,files in os.walk(root,followlinks=False,onerror=lambda e: sys.exit(str(e))):
        folders[:]=sorted(x for x in folders if not x.startswith(".") and x not in SKIP|excluded and not unsafe(Path(d)/x))
        for f in sorted(files):
            p=Path(d)/f
            if allowed(p.relative_to(root),excluded) and not unsafe(p) and p.is_file():
                yield p.relative_to(root).as_posix(),p

def adapter(cmd,pairs,fn,records):
    try:
        proc=subprocess.run(cmd,input=js(pairs),encoding="utf-8",capture_output=True,timeout=120,check=True,cwd=HERE)
        result=json.loads(proc.stdout)
    except (OSError,subprocess.SubprocessError,ValueError) as e:
        raise SystemExit("解析器运行失败，检查版本、路径和依赖。"+str(e)[:200]) from e
    for rel,_ in pairs:
        records[rel].update(fn(result[rel]))

def working_files(root,args):
    for rel,p in inventory(root,set(args.exclude)):
        yield rel,p.read_bytes() if p.stat().st_size<=args.max_kb*1024 else None

def parse(root,old,args,blobs=None):
    records,queue={},collections.defaultdict(list)
    reused=0
    for rel,data in (working_files(root,args) if blobs is None else blobs):
        if data is None:
            records[rel]={"warnings":["over size limit"],"nodes":[]}
            continue
        sha=digest(data)
        if old.get(rel,{}).get("sha")==sha or (blobs is not None and
                old.get(rel,{}).get("content")==digest(data.replace(b"\r\n",b"\n"))):
            records[rel]=old[rel]
            reused+=1
            continue
        rec=records[rel]={"sha":sha,"nodes":[],"lines":data.count(b"\n")+1}
        ext=PurePosixPath(rel).suffix.lower()
        try:
            text=data.decode("utf-8-sig")
            if ext==".py":
                rec.update(py_record(text))
            elif ext==".sql":
                rec.update(sql_record(text))
            elif ext==".php" and args.php:
                queue["php"].append((rel,text))
            elif ext in FRONT and args.typescript:
                queue["ts"].append((rel,text))
            else:
                rec["warnings"]=["missing PHP CLI" if ext==".php" else "missing TypeScript compiler"]
        except (SyntaxError,UnicodeError,ValueError,RecursionError) as e:
            rec["warnings"]=[type(e).__name__+" line "+str(getattr(e,"lineno",0))]
        if ext not in FRONT|{".php"} or rec.get("warnings"):
            delta.fingerprints(rec,data.removeprefix(b"\xef\xbb\xbf"))
    for lang,rows in queue.items():
        for i in range(0,len(rows),80):
            chunk=rows[i:i+80]
            if lang=="php":
                adapter([args.php,"-n",str(HERE/"php_tokens.php")],chunk,php_record,records)
            else:
                adapter([args.node,str(HERE/"frontend.cjs"),args.typescript],chunk,frontend_record,records)
            for rel,text in chunk:
                delta.fingerprints(records[rel],text.encode("utf8"))
    return records,reused

def resolve_import(file, mod, files):
    parent=posixpath.dirname(file)
    if file.endswith(".py"):
        dots=len(mod)-len(mod.lstrip("."))
        if dots:
            for _ in range(dots-1):
                parent=posixpath.dirname(parent)
        else:
            parent=""
        name=mod.lstrip(".").replace(".","/")
        stem=posixpath.normpath(posixpath.join(parent,name))
        opts=[stem+".py",stem+"/__init__.py"]
    else:
        if mod.startswith("."):
            stems=[posixpath.normpath(posixpath.join(parent,mod))]
        elif mod.startswith("@/"):
            tail=mod[2:]
            stems=["src/"+tail,tail]
            if tail.startswith("addon/"):
                addon=tail.split("/",2)
                if len(addon)==3:
                    parts=file.split("/")
                    for i,p in enumerate(parts[:-1]):
                        if p in ("uni-app","admin"):
                            stems.append("/".join(parts[:i+1]+[addon[2]]))
        else:
            return None
        opts=[stem+ext for stem in stems for ext in ["",".ts",".js",".tsx",".jsx",".vue","/index.ts","/index.js"]]
    hits=set(opts)&files.keys()
    return next(iter(hits)) if len(hits)==1 else None

def graph(records):
    nodes,edges={},set()
    classes,parents,factories={}, {}, {}
    symbols,urls,tables=collections.defaultdict(list),collections.defaultdict(list),collections.defaultdict(list)
    def add(a,b,kind):
        if a and b:edges.add((a,b,kind))
    def route_key(label):
        return re.sub(r':\w+|\{\w+\}',':param',label)
    for file,rec in records.items():
        for it in rec['nodes']:
            key=(file,it['name'])
            base=file+"#"+it['name']
            uid=base if not symbols[key] else base+'@'+str(it['line'])
            if uid in nodes:uid+='-'+str(len(symbols[key]))
            symbols[key].append(uid)
            nodes[uid]=dict(it,id=uid,file=file)
            if it.get('qualified'):
                q=it['qualified']
                classes[q]=file if q not in classes else None
                parents[q]=it.get("parent")
            if it.get("factory"):factories[it["owner"]]=it["factory"]
            if it["kind"]=="route":urls[route_key(it['name'])].append(uid)
            if it["kind"]=="table":tables[it['name']].append(uid)
    def only(hits):
        return hits[0] if len(hits)==1 else None
    def lookup(file,name):
        return only(symbols.get((file,name),[]))
    def php_dest(cls,fn):
        seen=set()
        while cls and cls not in seen:
            seen.add(cls)
            file=classes.get(cls)
            if not file:return None
            k=lookup(file,cls.split("\\")[-1]+"::"+fn)
            if k:return k
            cls=parents.get(cls)
        return None
    def table_dest(name):
        hits=tables.get(name,[])
        if len(hits)<=1:return only(hits)
        return only([k for k in hits if PurePosixPath(nodes[k]["file"]).name.lower()=="install.sql"])

    helpers=collections.defaultdict(list)
    for it in nodes.values():
        if it.get("helper"):
            helpers[PurePosixPath(it['file']).parent,it['name']].append(it["helper"])
    for uid,it in nodes.items():
        f=it['file']
        for helper,method in it.get("helper_calls",[]):
            cls=only(helpers[PurePosixPath(f).parent,helper])
            if cls:add(uid,php_dest(cls,method),"helper")
        for t in it.get("tables",[]):add(uid,table_dest(t),"table")
        for label in it.get('endpoints',[]):add(uid,only(urls.get(route_key(label),[])),"http")
        if it['kind']=='route':
            target=it['target']
            dest=php_dest(*target) if len(target)==2 else None
            if dest:
                add(uid,dest,'route')
                for method in nodes[dest].get("via_service",[]):
                    add(uid,php_dest(factories.get(target[0]),method),"factory")
            else:
                it["unresolved"]=True
        for call in it.get("calls",[]):
            if isinstance(call,list):
                cls,fn=call
                if cls in ("self","static"):cls=it.get("owner")
                if cls=="parent":cls=parents.get(it.get("owner"))
                add(uid,php_dest(cls,fn),"call")
                continue
            parts=call.split(".")
            spec=records[f].get("imports",{}).get(parts[0])
            if spec:
                source,export=spec
                target=resolve_import(f,source,records)
                if not target:continue
                if export=="*" and len(parts)==2: export=parts[1]
                elif len(parts)>1:continue
                add(uid,lookup(target,export),"import")
            else:
                if len(parts)==2 and parts[0] not in ("this","self","cls"):continue
                scope=it["name"].split(".")
                if len(parts)==2:scope=scope[:-1]
                for length in range(len(scope),-1,-1):
                    k=lookup(f,".".join(scope[:length]+[parts[-1]]))
                    if k:
                        add(uid,k,'call')
                        break
    return nodes,sorted(edges)

def atomic(path,text):
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,encoding="utf-8",delete=False) as temp:
        temp.write(text)
    os.replace(temp.name,path)

def make_html(nodes,edges,relations,stale,change_summary):
    template=(HERE/"viewer.html").read_text(encoding="utf-8")
    raw=js([list(nodes.values()),edges,relations,stale,change_summary]).replace("<",r"\u003c").replace("&",r"\u0026")
    return template.replace("__DATA__",raw)

def file_index(records,nodes,edges):
    # 从已定位的调用边聚合，保留没有具名方法的文件，供 AI 按需读取。
    index={p:dict(file=p,sha=record.get("sha"),warnings=record.get("warnings",[]),
                  symbols=[],outgoing=set(),incoming=set()) for p,record in records.items()}
    for uid,node_data in nodes.items():
        index[node_data["file"]]["symbols"].append(uid)
    for a,b,_ in edges:
        left,right=nodes[a]["file"],nodes[b]["file"]
        if left!=right:
            index[left]["outgoing"].add(right)
            index[right]["incoming"].add(left)
    for item in index.values():
        for k in ("incoming","outgoing"):
            item[k]=sorted(item[k])
        yield item

def scan(args):
    root=Path(args.root).resolve(strict=True)
    out=Path(args.out).resolve()
    if not root.is_dir() or out==root or root in out.parents or out in root.parents:
        raise SystemExit("请选择与扫描目录分离的独立输出目录")
    if out.exists() and (not out.is_dir() or (any(p.name!=".atlas-write.lock" for p in out.iterdir()) and not (out/"atlas.json").is_file())):
        raise SystemExit("输出目录已包含其他资料，请使用新的专用目录")
    with runtime.writer(out):
        build(args,root,out)

def build(args,root,out):
    stamp=out/"atlas.json"
    if out.exists() and any(p.is_symlink() for p in out.iterdir()):
        raise SystemExit("输出目录内不允许符号链接")
    if args.typescript:
        args.typescript=str(Path(args.typescript).resolve(strict=True))
        if not args.node:raise SystemExit("需要 Node.js 18+")
    if args.php:
        args.php=str(Path(shutil.which(args.php) or args.php).resolve(strict=True))
    if args.node:
        args.node=str(Path(shutil.which(args.node) or args.node).resolve(strict=True))
    project=digest(str(root).encode())
    engines=[(p,Path(p).stat().st_mtime_ns) for p in (args.php,args.node,args.typescript) if p]
    signature=digest(b"".join(p.read_bytes() for p in sorted(HERE.iterdir()) if p.suffix in ('.py','.php','.cjs'))+
                     js(engines).encode())
    last=json.loads(stamp.read_text(encoding="utf8")) if stamp.exists() else {}
    if last and last.get("project")!=project:raise SystemExit("该目录属于其他项目，请另选输出位置")
    cache=out/"cache.json"
    old={}
    if cache.exists() and not args.fresh and last.get('parser')==signature:
        previous=json.loads(cache.read_text(encoding="utf8"))
        if previous.get('parser')==signature:old=previous['files']
    if args.base:
        sha,prefix,objects,repo=delta.baseline(root,args,allowed)
    files,reused=parse(root,old,args)
    nodes,edges=graph(apply_lists(files,args.route_list))
    report=None
    if args.base:
        baseline,_=parse(root,files,args,delta.blobs(objects,repo,args.max_kb*1024))
        # 旧版本可能不包含新加的路由配置文件。
        lists=[s for s in args.route_list if s.partition("=")[2] in baseline]
        prior=graph(apply_lists(baseline,lists))
        report=delta.compute(sha,prefix,baseline,files,prior,(nodes,edges),args.depth)
    notes=Path(args.notes) if args.notes else out/"reviews.json"
    if args.notes and not notes.is_file():
        raise SystemExit("找不到指定的说明文件")
    if last.get("external_notes") and not args.notes and not notes.is_file():
        raise SystemExit("上次使用了外部说明文件，请再次传入 --notes 或将说明保存为输出目录的 reviews.json")
    if args.learn:
        combined,stale=runtime.merge_reviews(out,args,nodes,files,insights)
    else:
        stale=insights.load_notes(notes if notes.is_file() else None,nodes,files)
    insights.enrich(nodes,edges)
    relations=insights.relations(nodes)
    compact={k:{field:val for field,val in item.items() if field not in ("calls","via_service","factory","helper_calls","helper","fingerprint") and val}
             for k,item in nodes.items()}
    warnings={f:v['warnings'] for f,v in files.items() if v.get("warnings")}
    stats=dict(files=len(files),reused=reused,parsed=len(files)-reused,
               dropped=len(set(old)-set(files)),symbols=len(nodes),edges=len(edges),
               by_kind=dict(collections.Counter(it['kind'] for it in nodes.values())),
               unresolved_routes=sum(bool(n.get('unresolved')) for n in nodes.values()),
               warnings=len(warnings),stale=len(stale),annotated=sum("review" in n for n in nodes.values()),
               relations=dict(collections.Counter(r['evidence'] for r in relations)))
    change_summary=delta.brief(report,10) if report is not None else None
    if report is not None:stats['changes']=change_summary['counts']
    if args.learn:atomic(out/"reviews.json",json.dumps(combined,ensure_ascii=False,indent=2))
    atomic(cache,js(dict(parser=signature,files=files)))
    atomic(out/"files.jsonl","".join(js(row)+"\n" for row in file_index(files,nodes,edges)))
    atomic(out/"symbols.jsonl","".join(js(n)+"\n" for n in compact.values()))
    atomic(out/"edges.jsonl","".join(js(dict(src=a,dst=b,kind=k))+"\n" for a,b,k in edges))
    atomic(out/"relations.jsonl","".join(js(row)+"\n" for row in relations))
    manifest=dict(version=VERSION,project=project,parser=signature,external_notes=bool(args.notes),
                  route_lists=args.route_list,stats=stats,generated_at=runtime.now(),base=report and report['base'],
                  warnings=warnings,stale=stale,files={f:v.get('sha') for f,v in files.items()})
    if report is not None or last.get("base"):
        atomic(out/"changes.json",js(report))
        atomic(out/"changes.md",delta.markdown(report) if report else "当前扫描没有指定 Git 基线。")
    atomic(out/"index.html",make_html(compact,edges,relations,stale,change_summary))
    atomic(stamp,json.dumps(manifest,ensure_ascii=False,indent=2))
    # MCP 一次只读一个已完成的版本，避免前后两次刷新内容混合。
    atomic(out/"snapshot.json",js(dict(manifest=manifest,nodes=compact,edges=edges,relations=relations,changes=report)))
    print(js(stats),flush=True)
    if warnings:print("扫描存在提示，请查看 atlas.json 的 warnings（含动态路由或缺失解析器）",file=sys.stderr)

def read_records(file):
    with file.open(encoding='utf-8') as fh:
        for line in fh:yield json.loads(line)

def query(args):
    folder=Path(args.out)
    nodes={it['id']:it for it in read_records(folder/'symbols.jsonl')}
    key=args.term.casefold()
    if args.command=='er':
        nodes={k:n for k,n in nodes.items() if n["kind"]=="table"}
        names=[k for k,n in nodes.items() if n["name"]==args.term and PurePosixPath(n["file"]).name.lower()=="install.sql"]
        if len(names)==1:args.term=names[0]
    if args.command=='search':
        matches=[m for m in nodes.values() if (not args.kind or m['kind']==args.kind)
                 and key in (m['id']+' '+m.get('explanation','')+' '+' '.join(m.get('errors',[]))+' '+' '.join(m.get('tables',[]))).casefold()]
        matches.sort(key=lambda m:(m['name'].casefold()!=key,key not in m['name'].casefold(),m['id']))
        print(js(dict(total=len(matches),shown=min(len(matches),args.limit))))
        for m in matches[:args.limit]: print(js(m))
        return
    hits=[args.term] if args.term in nodes else [k for k,v in nodes.items() if v['name']==args.term]
    if len(hits)!=1:
        raise SystemExit("找不到唯一符号，请先 search，再传完整 id。匹配数 "+str(len(hits)))
    uid=hits[0]
    n=nodes[uid]
    if args.command=='er':
        return insights.er_diagram(list(read_records(folder/'relations.jsonl')),nodes,uid,args.infer,args.limit)
    if args.command=='flow':
        return insights.business_flow(n,args.mermaid)
    if args.command in ('explain','tests'):
        edges=[(x['src'],x['dst'],x['kind']) for x in read_records(folder/'edges.jsonl')]
        if args.command=='tests':
            return insights.related_tests(uid,nodes,edges,args.depth,args.limit)
        if args.template:
            manifest=json.loads((folder/'atlas.json').read_text(encoding='utf8'))
            template=dict(id=uid,summary="",evidence={n['file']:manifest['files'][n['file']]},
                          steps=[dict(label="",file=n['file'],line=n['line'],next={})])
            print(json.dumps([template],ensure_ascii=False,indent=2))
        else:
            print(js(dict(symbol=n,upstream=[a for a,b,_ in edges if b==uid][:args.limit],
                          downstream=[b for a,b,_ in edges if a==uid][:args.limit])))
        return
    reverse=args.command=="impact"
    index=collections.defaultdict(list)
    for edge in read_records(folder/'edges.jsonl'):
        index[edge['dst' if reverse else 'src']].append(edge)
    levels={hits[0]:0}
    pending=collections.deque(hits)
    lines=[]
    truncated=False
    while pending:
        here=pending.popleft()
        if levels[here]>=args.depth:continue
        for e in index[here]:
            there=e['src' if reverse else 'dst']
            if there not in levels:
                if len(levels)>=args.limit:
                    truncated=True
                    continue
                levels[there]=levels[here]+1
                pending.append(there)
            lines.append(e)
    if args.mermaid:
        ids={k:'n'+str(i) for i,k in enumerate(levels)}
        print('flowchart LR')
        for k,alias in ids.items():
            n=nodes[k]
            text=re.sub(r'[^\w :./-]','_',n['name']+" / "+n['file']+":"+str(n['line']))
            print('    '+alias+'["'+text+'"]')
        for e in lines: print("    "+ids[e['src']]+" -->|"+e['kind']+"| "+ids[e['dst']])
        if truncated:print('    %% node limit reached')
    else:
        print(js(dict(direction=args.command,limited=truncated,
                      nodes=[dict(id=k,depth=d,line=nodes[k]['line'],note=nodes[k].get('note','')) for k,d in levels.items()],edges=lines)))

def main():
    if hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr,"reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description="Code Atlas · 本地代码地图")
    subs=parser.add_subparsers(dest="command",required=True)
    s=argparse.ArgumentParser(add_help=False)
    s.add_argument("root")
    s.add_argument("--out",required=True)
    s.add_argument("--php",default=shutil.which('php'))
    s.add_argument("--typescript",help="可信 TypeScript 编译器的绝对路径")
    s.add_argument("--node",default=shutil.which('node'))
    s.add_argument("--exclude",action="append",default=[],help="额外排除的文件或目录名，可重复")
    s.add_argument("--max-kb",type=int,default=2048)
    s.add_argument("--route-list",action="append",default=[],help="挂载前缀=PHP 路由表相对路径，可重复")
    s.add_argument("--notes",help="经源码核对的本地业务说明 JSON")
    s.add_argument("--fresh",action="store_true")
    s.add_argument("--base",help="比较的本机 Git 提交，如 HEAD 或 HEAD~1")
    s.add_argument("--repo",help="基线所在的 Git 仓库，默认扫描目录所在仓库")
    s.add_argument("--prefix",help="基线仓库中与源码目录对应的子目录")
    s.add_argument("--depth",type=int,default=4)
    s.set_defaults(learn=None,replace=False,author=None)
    single=subs.add_parser("scan",parents=[s])
    single.add_argument("--learn",help="校验并合并知识条目")
    single.add_argument("--replace",action="store_true")
    single.add_argument("--author")
    watcher=subs.add_parser("watch",parents=[s])
    watcher.add_argument("--interval",type=float,default=5)
    watcher.add_argument("--cycles",type=int,default=0,help="检查轮数，默认持续运行")
    change=subs.add_parser("changes")
    change.add_argument("--out",required=True)
    change.add_argument("--limit",type=int,default=12)
    for name in ("search","trace","impact","explain","tests","flow","er"):
        q=subs.add_parser(name)
        q.add_argument("term")
        q.add_argument("--out",required=True)
        q.add_argument("--limit",type=int,default=15 if name=="search" else 35)
        if name=="search":q.add_argument("--kind")
        if name=="er":q.add_argument("--infer",action="store_true")
        if name=="explain":q.add_argument("--template",action="store_true")
        if name in ("trace","impact","flow"):q.add_argument("--mermaid",action="store_true")
        if name in ("trace","impact","tests"):q.add_argument("--depth",type=int,default=2)
    args=parser.parse_args()
    if getattr(args,'limit',1)<1 or getattr(args,'depth',1)<0 or getattr(args,'max_kb',1)<1:parser.error("参数超出范围")
    if args.command=="changes":
        snapshot=json.loads((Path(args.out)/"snapshot.json").read_text(encoding="utf8"))
        if not snapshot["changes"]:parser.error("先执行 scan --base")
        print(js(delta.brief(snapshot["changes"],args.limit)))
    elif args.command in ("watch","scan"):
        if (args.repo is not None or args.prefix is not None) and not args.base:parser.error("需要 --base")
        if args.learn and args.notes:parser.error("--learn 与 --notes 不能同时使用")
        if (args.replace or args.author) and not args.learn:parser.error("需要 --learn")
        if args.command=="watch":runtime.watch(args,scan,inventory,delta)
        else:scan(args)
    else:query(args)

if __name__=="__main__":
    main()

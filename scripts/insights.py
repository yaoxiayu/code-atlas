"""本地证据、测试关联和 Mermaid 输出，不运行待分析项目。"""
import collections
import json
import re
from pathlib import Path, PurePosixPath


def sql_tables(text):
    """解析常用 CREATE TABLE，按引号和括号拆列，跳过注释与字符串内容。"""
    token = re.compile(
        r"""--[^\n]*|/\*.*?\*/|'(?:''|\\.|[^'\\])*'|"""
        r"""["\x60\[][^"\x60\]]*["\x60\]]|\w+|[(),.;]""", re.S)
    lines = []
    line, last = 1, 0
    for m in token.finditer(text):
        line += text.count("\n", last, m.start())
        last = m.start()
        word = m[0]
        if word.startswith(("--", "/*")):
            continue
        word = "?" if word.startswith("'") else word.strip('"\x60[]').replace("{{prefix}}", "")
        lines.append((word, line))
    words = [x[0] for x in lines]
    upper = [x.upper() for x in words]

    def identifier(index):
        if index >= len(words):
            return "", index
        name = words[index]
        index += 1
        while index+1 < len(words) and words[index] == ".":
            name += "." + words[index+1]
            index += 2
        return name, index

    def keys(parts):
        if "(" not in parts or ")" not in parts:
            return []
        return [p for p in parts[parts.index("(")+1:parts.index(")")] if re.fullmatch(r"\w+",p)]

    result = []
    i = 0
    while i < len(words):
        i += 1
        if upper[i-1] != "CREATE":
            continue
        start = lines[i-1][1]
        if upper[i:i+1] == ["TEMPORARY"]:
            i += 1
        if upper[i:i+1] != ["TABLE"]:
            continue
        i += 1
        if upper[i:i+3] == ["IF","NOT","EXISTS"]:
            i += 3
        name, i = identifier(i)
        if not name or words[i:i+1] != ["("]:
            continue
        i += 1
        groups, begin, depth = [], i, 1
        while i < len(words):
            current = words[i]
            if current == "(":
                depth += 1
            if current == ")":
                depth -= 1
            if not depth or (current == "," and depth == 1):
                if i > begin:
                    groups.append((begin, i))
                begin = i+1
            i += 1
            if not depth:
                break
        if depth:
            continue
        columns, primary, foreign = [], [], []
        for a, b in groups:
            clause = upper[a:b]
            fields = words[a:b]
            if len(fields) < 2:
                continue
            if clause[0] == "CONSTRAINT":
                fields, clause = fields[2:], clause[2:]
            if len(fields) < 2:
                continue
            if clause[:2] == ["PRIMARY","KEY"]:
                primary.extend(keys(fields))
                continue
            if clause[0] in ("INDEX","KEY","UNIQUE","CHECK","FULLTEXT","SPATIAL"):
                continue
            if clause[:2] == ["FOREIGN","KEY"]:
                local = keys(fields)
            else:
                local = [fields[0]]
                if not re.fullmatch(r"\w+",fields[0]):
                    continue
                columns.append({"name":fields[0],"type":fields[1],"line":lines[a][1]})
                if "PRIMARY" in clause:
                    primary.extend(local)
            if "REFERENCES" in clause and local:
                dest, pos = identifier(a + upper[a:b].index("REFERENCES") + 1)
                remote = keys(words[pos:b])
                if dest:
                    foreign.append(dict(source=local,table=dest,target=remote,line=lines[a][1]))
        result.append(dict(kind="table",name=name,line=start,end=lines[i-1][1],
                           columns=columns,primary=primary,foreign=foreign))
    return {"nodes":result}


def relations(nodes):
    by_name = collections.defaultdict(list)
    for k,n in nodes.items():
        if n["kind"] == "table":
            by_name[n["name"]].append(k)
    canonical = {}
    for name, ids in by_name.items():
        preferred = [k for k in ids if PurePosixPath(nodes[k]['file']).name.lower()=="install.sql"]
        if len(ids)==1 or len(preferred)==1:
            canonical[name]=(preferred or ids)[0]
    rows = []
    for name,uid in canonical.items():
        n=nodes[uid]
        declared=set()
        for fk in n.get("foreign",[]):
            declared.update(fk["source"])
            dest=fk["table"]
            if dest not in canonical and "." in name and "." not in dest:
                dest=name.rsplit(".",1)[0]+"."+dest
            target=canonical.get(dest)
            columns=fk["target"] or nodes.get(target,{}).get("primary",[])
            rows.append(dict(src=uid,dst=target,table=dest,fields=fk["source"],
                             target=columns,line=fk["line"],evidence="declared"))
        for col in n.get("columns",[]):
            key=col['name']
            if key in declared or not key.endswith("_id") or key in ("site_id","tenant_id"):
                continue
            stem=key[:-3]
            if not stem:
                continue
            prefix=name.rsplit(".",1)[0]+"." if "." in name else ""
            basename=name.split(".")[-1]
            parts=basename.split("_")
            choices=[]
            for depth in range(len(parts)-1,-1,-1):
                candidates=["_".join(parts[:depth]+[stem+s]) for s in ("","s")]
                choices=[prefix+x for x in candidates if prefix+x in canonical and prefix+x!=name]
                if choices:
                    break
            if len(choices)!=1:
                continue
            dest=canonical[choices[0]]
            table=nodes[dest]
            if table.get('primary') not in (['id'],[key]):
                continue
            rows.append(dict(src=uid,dst=dest,table=choices[0],fields=[key],
                             target=table["primary"],line=col['line'],evidence="candidate"))
    return rows


def diagram_text(s):
    return re.sub(r'[^\w .:/，。、（）%+-]','_',str(s))[:144]


def er_diagram(rows,nodes,uid,include_candidates,limit):
    chosen=[r for r in rows if (uid in (r['src'],r['dst'])) and r['dst']
            and (include_candidates or r['evidence']=='declared')]
    print("erDiagram")
    print("    %% FK = explicit reference, guess = naming inference. Cardinality is schematic.")
    names={}
    table_ids=[uid]
    for r in chosen[:limit]:
        table_ids.extend([r['src'],r['dst']])
    for tid in dict.fromkeys(table_ids):
        name=re.sub(r'[^a-zA-Z0-9_]','_',nodes[tid]['name'])
        names[tid]='T'+str(len(names))+'_'+name
        print('    '+names[tid]+' {')
        relevant=set(nodes[tid].get('primary',[]))
        for r in chosen[:limit]:
            if r["src"]==tid:relevant.update(r['fields'])
            if r["dst"]==tid:relevant.update(r['target'])
        for col in nodes[tid].get('columns',[]):
            if col['name'] in relevant:
                print('        '+re.sub(r'\W','_',col['type'])+' '+col['name']+(' PK' if col['name'] in nodes[tid].get('primary',[]) else ''))
        print('    }')
    for r in chosen[:limit]:
        label=('FK' if r['evidence']=='declared' else 'guess')+' '+','.join(r['fields'])
        print('    '+names[r['dst']]+' |o..o{ '+names[r['src']]+' : "'+diagram_text(label)+'"')
    if not chosen:print('    %% no resolved relations for this selection')
    if len(chosen)>limit:print('    %% relation limit reached')


def describe(n, outgoing):
    if n['kind']=='table':
        return '建表声明，识别到 '+str(len(n.get('columns',[])))+' 个字段。'
    verb={'method':'方法','function':'函数','class':'类或接口','test':'测试用例','route':'路由'}.get(n['kind'],'定义')
    pieces=[]
    if n.get('note'):
        pieces.append('源码注释写明「'+n['note']+'」')
    if n.get('review'):
        pieces.append('业务说明为「'+n['review']['summary']+'」')
    labels={'transaction':'显式事务','mutation':'写操作调用','lock':'行锁','transition':'状态流转'}
    if n.get('flags'):
        pieces.append('识别到'+'、'.join(labels[x] for x in n['flags']))
    if n.get('tables'):
        pieces.append('涉及表 '+'、'.join(n['tables'][:5]))
    if outgoing:
        names=list(dict.fromkeys(outgoing))
        pieces.append('直接关联 '+'、'.join(names[:4])+(' 等' if len(names)>4 else ''))
    if not pieces:
        return verb+' '+n['name']+' 未提取到明确职责，需查看源码。'
    return '。'.join(pieces)+'。'


def enrich(nodes,edges):
    outs=collections.defaultdict(list)
    for a,b,k in edges:
        if k!='table':outs[a].append(nodes[b]['name'])
    for uid,n in nodes.items():
        n["explanation"]=describe(n,outs[uid])


def load_notes(path,nodes,files):
    if not path:return []
    data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    return validate_notes(data,nodes,files)


def validate_notes(data,nodes,files):
    if not isinstance(data,list):raise SystemExit("说明文件必须是 JSON 数组")
    stale=[]
    for row in data:
        uid=row['id']
        n=nodes.get(uid)
        evidence=row.get('evidence',{})
        if not n or n['file'] not in evidence or not all(sha and files.get(f,{}).get('sha')==sha for f,sha in evidence.items()):
            stale.append(uid)
            continue
        if not isinstance(row.get('summary'),str) or not row['summary'].strip():
            raise SystemExit('缺少业务说明 '+uid)
        steps=row.get('steps',[])
        for step in steps:
            if not isinstance(step.get('label'),str) or not step['label']:
                raise SystemExit('缺少流程节点文字 '+uid)
            if step['file'] not in evidence or not isinstance(step['line'],int) or not 1<=step['line']<=files[step['file']]['lines']:
                raise SystemExit('流程步骤缺少文件依据或行号 '+uid)
            for label,dest in step.get('next',{}).items():
                if not isinstance(dest,int) or not 0<=dest<len(steps):
                    raise SystemExit('流程分支目标超出范围 '+uid)
        reachable=set()
        if steps:
            todo=[0]
            while todo:
                index=todo.pop()
                if index in reachable:continue
                reachable.add(index)
                todo.extend(steps[index].get("next",{}).values())
        if len(reachable)!=len(steps):raise SystemExit('存在无法从起点到达的步骤 '+uid)
        if n.get('review'):raise SystemExit('业务说明重复 '+uid)
        n['review']=dict(summary=row['summary'],steps=steps,evidence=evidence,
                         author=row.get("author",""),saved_at=row.get("saved_at",""))
    return stale


def business_flow(n,mermaid):
    review=n.get("review",{})
    steps=review.get("steps",[])
    if not steps:
        raise SystemExit('没有与源码版本匹配的业务步骤。请先用 explain --template 生成说明模板，核对源码后补完并用 scan --notes 导入。静态关联可用 trace --mermaid。')
    if not mermaid:
        print(json.dumps(review,ensure_ascii=False))
        return
    print("flowchart TD")
    for i,step in enumerate(steps):
        start,end=('{"','"}') if len(step.get('next',{}))>1 else ('["','"]')
        label=diagram_text(step['label'])+' L'+str(step['line'])
        print(f'    s{i}{start}{label}{end}')
        for branch,dest in step.get('next',{}).items():
            mid='|'+diagram_text(branch)+'|' if branch else ''
            print(f'    s{i} -->{mid} s{dest}')


def related_tests(uid,nodes,edges,depth,limit):
    callers=collections.defaultdict(list)
    for a,b,kind in edges:
        if kind!='table' or nodes[uid]['kind']=='table':
            callers[b].append(a)
    found=[]
    queue=collections.deque([[uid]])
    visited={uid}
    while queue:
        chain=queue.popleft()
        if len(chain)>depth:continue
        for src in callers[chain[-1]]:
            if src in visited:continue
            visited.add(src)
            extended=chain+[src]
            if nodes[src]['kind']=='test':
                found.append(dict(test=src,line=nodes[src]['line'],path=extended[::-1]))
            else:queue.append(extended)
    print(json.dumps(dict(total=len(found),executed=False,matches=found[:limit]),ensure_ascii=False))

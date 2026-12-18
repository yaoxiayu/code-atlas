"""Read a local Git tree without checkout and compare it with an indexed working directory."""
import collections
import hashlib
from pathlib import Path, PurePosixPath
import subprocess


def git(repo, *args, stdin=None):
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], input=stdin, capture_output=True,
            timeout=90, check=True)
        return result.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit("无法读取本地 Git 历史，请检查仓库、子目录及提交号。") from exc


def commit(repo, ref):
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref+"^{commit}").decode().strip()


def baseline(root, args, allowed):
    repo = Path(args.repo).resolve(strict=True) if args.repo else root
    prefix = args.prefix
    if prefix is None:
        prefix = git(repo,"rev-parse","--show-prefix").decode("utf8").strip().rstrip("/")
    if prefix and (prefix.startswith("/") or "\\" in prefix or ":" in prefix or ".." in prefix.split("/")):
        raise SystemExit("Git 子目录请使用相对仓库根目录的正斜杠路径")
    prefix = prefix.strip("/")
    sha = commit(repo,args.base)
    tree = sha+":"+prefix if prefix else sha
    listing = git(repo,"ls-tree","--full-tree","-rlz",tree)
    objects=[]
    for row in listing.split(b"\0"):
        if not row:
            continue
        header,raw=row.split(b"\t",1)
        mode,typ,oid,size=header.split()
        if typ!=b"blob" or mode not in (b"100644",b"100755"):
            continue
        name=raw.decode("utf8")
        if allowed(PurePosixPath(name),set(args.exclude)):
            objects.append((name,oid,int(size)))
    return sha, prefix, objects, repo


def blobs(objects,repo,max_bytes):
    # 分批取原始 blob，避免一次加载完整历史工程或调用工作区过滤器。
    batch=[]
    total=0
    def read(chunk):
        buf=git(repo,"cat-file","--batch",stdin=b''.join(oid+b"\n" for _,oid,_ in chunk))
        offset=0
        for name,oid,size in chunk:
            end=buf.index(b"\n",offset)
            if buf[offset:end].split()!=[oid,b'blob',str(size).encode()]:
                raise SystemExit("Git 对象读取不完整")
            offset=end+1
            yield name,buf[offset:offset+size]
            offset+=size+1
    for row in objects:
        if row[2]>max_bytes:
            yield row[0],None
            continue
        if batch and total+row[2]>8*1024*1024:
            yield from read(batch)
            batch=[]
            total=0
        batch.append(row)
        total+=row[2]
    if batch:
        yield from read(batch)


def fingerprints(record,source):
    source=source.replace(b"\r\n",b"\n")
    record['content']=hashlib.sha256(source).hexdigest()
    lines=source.split(b"\n")
    for it in record['nodes']:
        span=lines[it['line']-1:it['end']]
        it['fingerprint']=hashlib.sha256(b"\n".join(span)).hexdigest()


def changed_files(before,after):
    result=[]
    for f in sorted(before.keys() | after.keys()):
        if f not in before:
            state="added"
        elif f not in after:
            state="deleted"
        elif before[f].get('content')!=after[f].get('content'):
            state="modified"
        else:
            continue
        result.append(dict(file=f,status=state))
    return result


def compute(sha,prefix,before,after,old_graph,new_graph,depth):
    old,old_edges=old_graph
    new,new_edges=new_graph
    files=changed_files(before,after)
    changes=[]
    # 同一方法只有行号发生平移时不判为修改；调用绑定变化另行标出。
    adj=collections.defaultdict(set)
    for a,b,k in set(old_edges)^set(new_edges):
        adj[a].add((b,k))
    touched={row['file'] for row in files}
    starts=set()
    for uid in sorted(new.keys()|old.keys()):
        a,b=old.get(uid),new.get(uid)
        if not a:
            kind='added'
        elif not b:
            kind='deleted'
        elif a.get('fingerprint')!=b.get('fingerprint'):
            kind='modified'
        elif uid in adj:
            kind='relinked'
        else:
            continue
        n=b or a
        changes.append(dict(id=uid,status=kind,file=n['file'],kind=n['kind'],
                            before_line=a and a['line'],after_line=b and b['line']))
        starts.add(uid)
    # 分别在两个版本上反查，不能拼接两代边形成不存在的链路。
    upstream={}
    for version,nodes,edges in [('current',new,new_edges),('base',old,old_edges)]:
        rev=collections.defaultdict(list)
        for a,b,k in edges:
            rev[b].append(a)
        reach=sorted(starts & nodes.keys())
        todo=collections.deque([[k] for k in reach])
        visited=set(reach)
        while todo:
            path=todo.popleft()
            here=path[-1]
            item=nodes[here]
            if len(path)>1 or item['kind'] in ('test','route'):
                prev=upstream.get(here)
                if not prev or len(prev['path'])>len(path):
                    upstream[here]=dict(id=here,kind=item['kind'],file=item['file'],
                                        line=item['line'],snapshot=version,path=path[::-1])
            if len(path)>depth:
                continue
            for src in rev[here]:
                if src not in visited:
                    visited.add(src)
                    todo.append(path+[src])
    links=sorted(upstream.values(),key=lambda r:(len(r['path']),r['id']))
    tests=[r for r in links if r['kind']=='test' and r['id'] in new]
    removed_tests=[r for r in links if r['kind']=='test' and r['id'] not in new]
    routes=[r for r in links if r['kind']=='route']
    unlocalized=sorted(touched-{s['file'] for s in changes})
    missing=sorted({f for records in (before,after) for f,v in records.items() if not v.get('sha')})
    return dict(base=sha,prefix=prefix,depth=depth,files=files,symbols=changes,upstream=links,
                tests=tests,removed_tests=removed_tests,routes=routes,unlocalized=unlocalized,skipped=missing,executed=False,
                base_warnings={f:r['warnings'] for f,r in before.items() if r.get('warnings')})


def brief(report,limit):
    rows=('files','symbols','routes','tests','removed_tests','upstream','unlocalized','skipped')
    result={k:report[k] for k in ('base','depth','prefix','executed')}
    result['counts']={k:len(report[k]) for k in rows}
    result['base_warning_count']=len(report['base_warnings'])
    result.update({k:report[k][:limit] for k in rows})
    return result


def markdown(report):
    data=brief(report,50)
    counts=data['counts']
    lines=['# Git 影响分析','',f"基线 {report['base']}　子目录 {report['prefix'] or '/'}　反查 {report['depth']} 层",'',
           f"变更 {counts['files']} 个文件，{counts['symbols']} 个符号受直接修改或调用关系变化影响。找到 {counts['routes']} 个相关路由、{counts['tests']} 个测试候选。",
           '', '仅比较扫描范围内的工作区与本地 Git 提交。包括范围内的未跟踪源码。以下仅为静态候选，未运行测试；各组最多列 50 条。完整结果见 changes.json。','']
    for key,title in [('files','变更文件'),('symbols','直接变更和重新关联'),('routes','相关路由'),('tests','建议复查的测试'),('removed_tests','仅在旧版出现的测试（含改名）'),
                      ('unlocalized','有文件差异，未定位到符号'),('skipped','超出大小限制')]:
        lines.extend(['## '+title,''])
        for r in data[key]:
            if isinstance(r,str):text=r
            elif 'path' in r:text=r['snapshot']+' · '+' → '.join(r['path'])
            else:text=r['status']+' · '+r.get('id',r['file'])
            lines.append('- '+text.replace('<','&lt;').replace('>','&gt;').replace('[','&#91;').replace('\n',' '))
        if not data[key]:lines.append('未发现')
        lines.append('')
    return '\n'.join(lines)

"""单写者锁、增量监听与本机已核对说明的合并。"""
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import time


@contextlib.contextmanager
def writer(folder):
    if not folder.is_dir():
        folder.mkdir(parents=True,exist_ok=True)
    marker=folder/".atlas-write.lock"
    if marker.is_symlink():
        raise SystemExit("锁文件不得为符号链接")
    with marker.open("a+b") as handle:
        if os.name=="nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size==0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            acquire=lambda:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            acquire=lambda:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            acquire()
        except OSError as e:
            raise SystemExit("已有扫描正在写入此地图，请稍后重试") from e
        try:
            yield
        finally:
            if os.name=="nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")


def merge_reviews(folder,args,nodes,files,insights):
    target=folder/"reviews.json"
    old=json.loads(target.read_text(encoding='utf-8-sig')) if target.exists() else []
    additions=json.loads(Path(args.learn).read_text(encoding='utf-8-sig'))
    if not isinstance(additions,list) or not additions or not isinstance(old,list):
        raise SystemExit("知识条目必须使用非空 JSON 数组")
    ids={row['id'] for row in old}
    if len(ids)!=len(old):
        raise SystemExit("原知识库有重复 ID，未写入")
    added=set()
    for row in additions:
        uid=row['id']
        if uid in added or (uid in ids and not args.replace):
            raise SystemExit("条目已存在，请复核后显式指定 --replace 或去掉重复 ID")
        added.add(uid)
        row['saved_at']=now()
        if args.author:
            row['author']=args.author
    combined=[r for r in old if r['id'] not in added]+additions
    stale=insights.validate_notes(combined,nodes,files)
    if added.intersection(stale):
        raise SystemExit("新条目的来源哈希已过期或符号不存在，请核对源码后重试")
    if added.intersection(ids):
        history=folder / "review-history.jsonl"
        with history.open("a",encoding="utf8") as fp:
            for r in old:
                if r['id'] in added:
                    fp.write(json.dumps(dict(replaced_at=now(),previous=r),ensure_ascii=False)+"\n")
    return combined,stale


def watch(args, scan, inventory, delta):
    if args.interval<0.1 or args.cycles<0:
        raise SystemExit("监听间隔至少 0.1 秒，轮数不能为负数")
    root=Path(args.root).resolve(strict=True)
    out=Path(args.out).resolve()
    notes=Path(args.notes) if args.notes else out/"reviews.json"

    def snapshot():
        h=hashlib.sha256()
        for rel,p in inventory(root,set(args.exclude)):
            st=p.stat()
            h.update(repr((rel,st.st_mtime_ns,st.st_size)).encode())
        if notes.is_file():h.update(notes.read_bytes())
        if args.base:
            h.update(delta.commit(args.repo or root,args.base).encode())
        return h.digest()

    previous=None
    cycles=0
    try:
        while True:
            try:
                current=snapshot()
                if current!=previous:
                    scan(args)
                    previous=current
                cycles+=1
            except FileNotFoundError:
                if not root.is_dir():raise SystemExit('源目录不存在，已停止监听')
                cycles+=1
            if args.cycles and cycles>=args.cycles:return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "scripts" / "atlas.py"
PHP = os.getenv("ATLAS_PHP") or shutil.which("php")
TS = os.getenv("ATLAS_TYPESCRIPT")


class AtlasTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "源 码"
        self.src.mkdir()
        self.out = self.src.parent / "地图"

    def write(self, name, text):
        p = self.src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf8")

    def cli(self, *args, fail=False):
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(CLI), *map(str,args), "--out", str(self.out)],
                                capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode != 0, fail, result.stderr)
        return result.stdout

    def scan(self, *args):
        return json.loads(self.cli("scan", self.src, *args))

    def test_incremental_python(self):
        self.write("shop.py", "from stock import reserve\n\ndef submit():\n    reserve()")
        self.write("stock.py", 'def reserve():\n    """预留库存"""\n    pass')
        self.assertEqual(self.scan()["parsed"], 2)
        self.assertEqual(self.scan()["reused"], 2)
        file_rows = [json.loads(s) for s in (self.out/"files.jsonl").read_text("utf8").splitlines()]
        self.assertEqual(next(i for i in file_rows if i["file"]=="stock.py")["incoming"], ["shop.py"])
        self.assertIn("stock.py#reserve", self.cli("search", "预留库存"))
        self.assertIn("shop.py#submit", self.cli("impact", "reserve"))
        self.assertIn("-->|import|", self.cli("trace", "submit", "--mermaid"))
        self.write("stock.py", "def renamed(): pass")
        self.assertEqual(self.scan()["parsed"], 1)
        self.assertEqual(json.loads(self.cli("trace", "submit"))["edges"], [])
        (self.src / "stock.py").unlink()
        self.assertEqual(self.scan()["dropped"], 1)
        self.assertEqual(self.scan("--fresh")["reused"], 0)

    def test_project_isolation(self):
        self.write('x.py', 'def hello(): pass')
        self.scan()
        before = (self.out / 'atlas.json').read_bytes()
        other = self.src.parent / 'other'
        other.mkdir()
        self.cli('scan', other, fail=True)
        self.assertEqual((self.out / 'atlas.json').read_bytes(), before)
        self.assertFalse((self.src / 'atlas.json').exists())

    def test_scope_and_ambiguity(self):
        for p in ["main.py", "副本.py", ".hidden/x.py", "dist/main.py", "credentials.py", "vendor/main.py"]:
            self.write(p, "def start(): pass")
        self.assertEqual(self.scan()["files"], 2)
        self.cli("trace", "start", fail=True)
        self.assertIn("main.py#start", self.cli("trace", "main.py#start"))
        self.assertEqual(self.scan("--exclude", "副本.py")["files"], 1)
        self.out = self.src / "map"
        self.cli("scan", self.src, fail=True)
        self.assertFalse(self.out.exists())

    def test_syntax_and_cycle(self):
        self.write("broken.py", "def aha(: pass")
        self.write("loop.py", "def go():\n    return go()")
        self.write("tables.sql", "-- CREATE TABLE old(id int);\nCREATE TABLE items(id int);")
        stat = self.scan()
        self.assertEqual(stat["warnings"], 1)
        self.assertEqual(stat["by_kind"]["table"], 1)
        self.assertEqual(len(json.loads(self.cli("trace", "go"))["nodes"]), 1)
        self.assertIn("items", (self.out / "index.html").read_text(encoding="utf8"))

    @unittest.skipUnless(PHP, "set ATLAS_PHP for PHP tests")
    def test_php_inheritance_and_dispatch(self):
        self.write("controllers.php", r"""<?php
namespace Store;
class BasePage {public function items(){return $this->service()->getList();}}
class Page extends BasePage {protected function service(){return new Items();}}
class Items {public function getList(){return Db::name('inventory')->select();}}
""")
        self.write("routes.php", r"""<?php
Route::group('web', function(){
  Route::get('items','Store\Page@items');
});
""")
        self.write("list.php", r"""<?php
class Links {
 const C='Store\\';
 public function map(){ $c=self::C; return [
 ['get','list',$c . 'Page@items','staff'],
 ]; }
}""")
        self.write("schema.sql", "CREATE TABLE inventory (id INT);")
        opts = ["--php", PHP, "--route-list", "desk=list.php"]
        stats = self.scan(*opts)
        self.assertEqual(stats["by_kind"]["route"], 2)
        self.assertEqual(stats["unresolved_routes"], 0)
        for target in ["GET web/items", "GET desk/list"]:
            flow = self.cli("trace", target, "--depth", "3")
            for needle in ["BasePage::items", "Items::getList", "schema.sql#inventory"]:
                self.assertIn(needle, flow)
        self.assertEqual(self.scan(*opts)["reused"], 4)
        self.assertEqual(self.scan("--php", PHP)["by_kind"]["route"], 1)

    @unittest.skipUnless(TS, "set ATLAS_TYPESCRIPT for JS/Vue tests")
    def test_vue_imports(self):
        self.write("client.ts", "export const getItem = (id: number) => request.get(\x60web/item/$"+"{id}\x60)")
        self.write("Item.vue", """<template><div/></template>
<script setup lang="ts">
import {getItem as fetch} from './client'
const load = () => fetch(7)
</script>""")
        self.scan("--typescript", TS)
        trace = self.cli("trace", "Item.vue#load")
        self.assertIn("client.ts#getItem", trace)
        self.assertIn("GET web/item/:id", self.cli("search", "getItem"))



    def test_real_and_inferred_schema_links(self):
        self.write('ddl.sql', """-- CREATE TABLE dummy(x int);
        CREATE TABLE client (id INTEGER PRIMARY KEY);
        CREATE TABLE orders (
          id INTEGER, client_id INTEGER REFERENCES client(id),
          title VARCHAR(80) DEFAULT 'comma, )', price DECIMAL(9,2),
          PRIMARY KEY(id));
        CREATE TABLE lines(id INTEGER PRIMARY KEY, orders_id INT, client_id INT,
          CONSTRAINT fk FOREIGN KEY(client_id) REFERENCES client(id));
        """)
        result = self.scan()
        self.assertEqual(result['relations'], {'declared':2,'candidate':1})
        strict = self.cli('er','orders')
        self.assertNotIn('guess orders_id',strict)
        self.assertIn('FK client_id',strict)
        self.assertIn('guess orders_id',self.cli('er','orders','--infer'))
        row = json.loads(self.cli('explain','orders'))['symbol']
        self.assertEqual(len(row['columns']),4)

    def test_review_flow_and_stale(self):
        self.write('app.py','def charge():\n    return 10')
        self.scan()
        notes = json.loads(self.cli('explain','charge','--template'))
        notes[0]['summary'] = '核对金额'
        notes[0]['steps'] = [
            dict(label='检查金额',line=1,file='app.py',next={'通过':1,'拒绝':2}),
            dict(label='返回',line=2,file='app.py',next={}),
            dict(label='失败',line=2,file='app.py',next={})]
        dest = self.out/'reviews.json'
        dest.write_text(json.dumps(notes),encoding='utf8')
        self.assertEqual(self.scan()['annotated'],1)
        self.assertIn('核对金额',self.cli('search','核对金额'))
        self.assertIn('s0 -->|拒绝| s2',self.cli('flow','charge','--mermaid'))
        notes[0]['steps'][0]['next']['拒绝']=7
        dest.write_text(json.dumps(notes),encoding='utf8')
        self.cli('scan',self.src,fail=True)
        self.assertIn('s0 -->|拒绝| s2',self.cli('flow','charge','--mermaid'))
        self.write('app.py','def charge():\n    return 50')
        self.assertEqual(self.scan()['stale'],1)
        self.cli('flow','charge',fail=True)
        self.assertNotIn('核对金额',self.cli('explain','charge'))

    def test_indirect_python_test(self):
        self.write('cart.py','def price(): return 5\ndef subtotal():return price()')
        self.write('test_cart.py','from cart import subtotal\ndef test_sum():assert subtotal()==5')
        self.scan()
        result=json.loads(self.cli('tests','price'))
        self.assertFalse(result['executed'])
        self.assertEqual(result['matches'][0]['path'],
                         ['test_cart.py#test_sum','cart.py#subtotal','cart.py#price'])
        self.assertEqual(json.loads(self.cli('tests','price','--depth','1'))['total'],0)

    @unittest.skipUnless(PHP, "set ATLAS_PHP")
    def test_php_named_tests(self):
        self.write("cart.php", r"""<?php
namespace Shop;
class Cart {
 public function pay(){ if (false) throw new \Exception('SHOP_CLOSED'); }
}
""")
        self.write("tests/run.php",r"""<?php
use Shop\Cart;
function svc(): Cart { return new Cart(); }
$tests['支付'] = function(){svc()->pay();};
$tests['组合'] = fn() => inside(function(){(new Cart())->pay();});
""")
        result=self.scan('--php',PHP)
        self.assertEqual(result['by_kind']['test'],2)
        self.assertEqual(json.loads(self.cli('tests','Cart::pay'))['total'],2)
        self.assertIn('SHOP_CLOSED',self.cli('explain','Cart::pay'))

    @unittest.skipUnless(TS, "set ATLAS_TYPESCRIPT")
    def test_js_tests(self):
        self.write('cart.js','export function price() {return 7}')
        self.write('cart.test.js',"import { price } from './cart'\nit('calculates total', ()=> { price() })")
        self.scan('--typescript', TS)
        result=json.loads(self.cli('tests','price'))
        self.assertEqual(result['matches'][0]['test'],'cart.test.js#calculates total')


    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.src),'-c','user.name=Test',
            '-c','user.email=test@localhost','-c','core.autocrlf=false',*args],
            stderr=subprocess.PIPE).decode('utf8').strip()

    def test_changes_with_previous_callers_and_tests(self):
        self.git('init','-q')
        self.write('src/lib.py','def price(): return 10\ndef removed(): return 7\n')
        self.write('src/view.py','from lib import price, removed\ndef run(): return price()+removed()\n')
        self.write('src/test_view.py','from view import run\ndef test_run(): assert run()==17\n')
        self.write('src/extra.py','def stale(): pass\n')
        self.write('outside.py','def unrelated(): pass')
        self.git('add','.')
        self.git('commit','-qm','initial')
        rev=self.git('rev-parse','HEAD')
        self.write('src/lib.py','def price(): return 11\n')
        self.write('src/new.py','def added(): pass')
        (self.src/'src/extra.py').unlink()
        self.write('outside.py','def unrelated(): return 1')
        self.cli('scan',self.src/'src','--base','HEAD')
        changes=json.loads(self.cli('changes'))
        self.assertEqual(changes['base'],rev)
        self.assertEqual(changes['prefix'],'src')
        self.assertEqual(changes['counts']['files'],3)
        self.assertEqual({f['status'] for f in changes['files']},{'deleted','modified','added'})
        self.assertTrue(any(n['id']=='lib.py#removed' and n['status']=='deleted' for n in changes['symbols']))
        self.assertEqual(changes['tests'][0]['id'],'test_view.py#test_run')
        self.assertFalse(changes['executed'])
        self.assertEqual(self.git('rev-parse','HEAD'),rev)
        self.cli('scan',self.src/'src')
        self.cli('changes',fail=True)
        self.assertIsNone(json.loads((self.out/'changes.json').read_text('utf8')))

    def test_separate_git_tree_and_crlf(self):
        self.git('init','-q')
        self.write('src/order.py','def submit(): return 3\n')
        self.git('add','.')
        self.git('commit','-qm','one')
        external=self.src.parent/'other'
        external.mkdir()
        (external/'order.py').write_bytes(b'def submit(): return 3\r\n')
        opts=['--base','HEAD','--repo',self.src,'--prefix','src']
        self.cli('scan',external,*opts)
        self.assertEqual(json.loads(self.cli('changes'))['counts']['files'],0)
        self.cli('scan',external,'--base','does-not-exist','--repo',self.src,fail=True)
        self.assertEqual(json.loads(self.cli('changes'))['counts']['files'],0)

    def test_knowledge_merge_replace_and_stale(self):
        self.write('shop.py','def first(): pass\ndef second(): pass')
        self.scan()
        candidate=self.src.parent/'proposed.json'
        def add(name,summary,*opts):
            rows=json.loads(self.cli('explain',name,'--template'))
            rows[0].update(summary=summary,steps=[])
            candidate.write_text(json.dumps(rows),encoding='utf8')
            self.scan('--learn',candidate,'--author','ReviewBot',*opts)
        add('first','第一次核对')
        add('second','第二条')
        self.cli('scan',self.src,'--learn',candidate,fail=True)
        add('second','新说明','--replace')
        item=json.loads(self.cli('explain','second'))['symbol']
        self.assertEqual(item['review']['summary'],'新说明')
        self.assertEqual(item['review']['author'],'ReviewBot')
        self.assertEqual(json.loads((self.out/'review-history.jsonl').read_text('utf8'))['previous']['summary'],'第二条')
        self.write('shop.py','def first(): return 4\ndef second(): pass')
        self.cli('scan',self.src,'--learn',candidate,'--replace',fail=True)
        self.assertEqual(self.scan()['stale'],2)

    def test_watch_rebuilds_then_stops(self):
        self.write('a.py','def old(): pass')
        with subprocess.Popen([sys.executable,'-I','-B','-X','utf8',str(CLI),
             'watch',str(self.src),'--out',str(self.out),'--interval','0.3','--cycles','5'],
             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8') as child:
            self.assertTrue(child.stdout.readline())
            self.write('a.py','def updated(): return 8')
            output,err=child.communicate(timeout=15)
            self.assertEqual(child.returncode,0,err)
            self.assertTrue(output)
        self.assertIn('a.py#updated',self.cli('search','updated'))
        self.assertNotIn('a.py#old',self.cli('search','old'))

    def test_renamed_tests_are_not_current_candidates(self):
        self.git('init','-q')
        self.write('test_sum.py','def test_old(): pass')
        self.git('add','.')
        self.git('commit','-qm','before')
        self.write('test_sum.py','def test_new(): pass')
        self.scan('--base','HEAD')
        diff=json.loads(self.cli('changes'))
        self.assertEqual([x['id'] for x in diff['tests']],['test_sum.py#test_new'])
        self.assertEqual([x['id'] for x in diff['removed_tests']],['test_sum.py#test_old'])

    def test_git_deletion_keeps_old_paths(self):
        self.git('init','-q')
        self.write('stock.py','def hold(): pass')
        self.write('test_stock.py','from stock import hold\ndef test_hold(): hold()')
        self.git('add','.')
        self.git('commit','-qm','initial')
        (self.src/'stock.py').unlink()
        self.scan('--base','HEAD')
        rows=json.loads(self.cli('changes'))['tests']
        self.assertEqual(rows[0]['id'],'test_stock.py#test_hold')

if __name__ == "__main__":
    unittest.main(verbosity=2)

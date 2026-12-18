// TypeScript 解析器路径由使用者提供。只解析文本，不执行项目入口、配置或构建脚本。
const fs = require('node:fs')
const ts = require(process.argv[2])
const result = {}
for (const [file, source] of JSON.parse(fs.readFileSync(0, 'utf8'))) {
    const vue = file.endsWith('.vue')
    const js = /\.[cm]?jsx?$/.test(file)
    const kind = file.endsWith('.tsx') ? ts.ScriptKind.TSX : js ? ts.ScriptKind.JSX : ts.ScriptKind.TS
    const parts = vue ? [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script\s*>/gi)] : [{1:source, index:0}]
    const methods = [], imports = {}, errors = []
    for (const part of parts) {
        const sf = ts.createSourceFile(file, part[1], ts.ScriptTarget.Latest, true, kind)
        const offset = source.slice(0,part.index).split('\n').length-1
        const line = pos => sf.getLineAndCharacterOfPosition(pos).line+1+offset
        for(const d of sf.parseDiagnostics) errors.push('TS'+d.code+' line '+line(d.start || 0))
        function visit(n, owner='') {
            if (ts.isImportDeclaration(n) && n.moduleSpecifier) {
                const source = n.moduleSpecifier.text, x = n.importClause
                if(x?.name) imports[x.name.text]=[source,'default']
                const b = x?.namedBindings
                if(b && ts.isNamespaceImport(b)) imports[b.name.text]=[source,'*']
                if(b && ts.isNamedImports(b)) for(const e of b.elements) imports[e.name.text]=[source,(e.propertyName||e.name).text]
            }
            if(ts.isClassDeclaration(n)) owner=n.name?.text || owner
            let name = ''
            if (ts.isFunctionDeclaration(n) || ts.isMethodDeclaration(n)) name=n.name?.getText(sf)
            if (ts.isVariableDeclaration(n) && n.initializer) {
                const v=n.initializer
                if (ts.isArrowFunction(v)||ts.isFunctionExpression(v)||(ts.isCallExpression(v)&&['definePageStore','computed','defineStore'].includes(v.expression.getText(sf)))) name=n.name.getText(sf)
            }
            const isTest = ts.isCallExpression(n) && /^(test|it)$/.test(n.expression.getText(sf)) &&
                n.arguments[0] && ts.isStringLiteral(n.arguments[0]) && n.arguments.length > 1
            if (isTest) name=n.arguments[0].text
            let scope=owner
            if(name && (isTest || /^[\w$]+$/.test(name))){
                const calls=new Set(), endpoints=new Set()
                function walk(z) {
                    if (z!==n && (ts.isFunctionDeclaration(z)||ts.isMethodDeclaration(z)||
                        (ts.isVariableDeclaration(z)&&z.initializer&&(ts.isArrowFunction(z.initializer)||ts.isFunctionExpression(z.initializer))))) return
                    if(ts.isCallExpression(z)) {
                        const key=z.expression.getText(sf)
                        if(/^[\w$]+(?:\.[\w$]+)?$/.test(key)) calls.add(key)
                        const http=/^(?:request|http|axios|api)\.(get|put|post|patch|delete)$/.exec(key)
                        if(http && z.arguments[0]){
                            const arg=z.arguments[0].getText(sf)
                            const url=arg.replace(/\$\{[^}]*\}/g,':id').split('?')[0].replace(/^['"\x60]|['"\x60]$/g,'')
                            if(/^[\w/:-]+$/.test(url)) endpoints.add(http[1].toUpperCase()+' '+url.replace(/^\/+/,''))
                        }
                    }
                    ts.forEachChild(z,walk)
                }
                walk(n)
                scope=owner?owner+'.'+name:name
                const comment=ts.getLeadingCommentRanges(sf.text,n.getFullStart()) || ts.getLeadingCommentRanges(sf.text,n.parent?.parent?.getFullStart()||0) || []
                const last=comment.at(-1)
                methods.push({name:scope,test:!!isTest,start:line(n.getStart(sf)),end:line(n.end),calls:[...calls],endpoints:[...endpoints],doc:last?sf.text.slice(last.pos,last.end):''})
            }
            ts.forEachChild(n,child=>visit(child,scope))
        }
        visit(sf)
    }
    result[file]={methods,imports,errors}
}
console.log(JSON.stringify(result))

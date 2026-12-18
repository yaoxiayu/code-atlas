<?php
// 只对标准输入中的字符串做词法与语法解析，绝不加载项目的 PHP 文件。
$results = [];
foreach (json_decode(stream_get_contents(STDIN), true, 512, JSON_THROW_ON_ERROR) as $pair) {
    [$path, $src] = $pair;
    try {
        $tokens = PhpToken::tokenize($src, TOKEN_PARSE);
    } catch (ParseError $e) {
        $results[$path] = ['error' => 'PHP parse error at line ' . $e->getLine()];
        continue;
    }
    $n = count($tokens);
    $rows = [];
    $doc = $class = $parent = '';
    $vis = 'public';
    $depth = 0;
    $classDepth = -1;
    $prev = null;
    $classes = [];
    $clean = '';
    foreach ($tokens as $tk) {
        $clean .= in_array($tk->id, [T_COMMENT, T_DOC_COMMENT, T_INLINE_HTML], true) ? str_repeat("\n", substr_count($tk->text, "\n")) : $tk->text;
    }
    for ($i = 0; $i < $n; $i++) {
        $t = $tokens[$i];
        if ($t->id === T_DOC_COMMENT) $doc = $t->text;
        if ($t->isIgnorable()) continue;
        if (in_array($t->id, [T_PUBLIC, T_PROTECTED, T_PRIVATE], true)) $vis = $t->text;
        if (in_array($t->id, [T_CLASS, T_INTERFACE, T_TRAIT, T_ENUM], true) && $prev !== T_DOUBLE_COLON && $prev !== T_NEW) {
            $header = '';
            for ($b = $i; $b < $n && $tokens[$b]->text !== '{'; $b++) $header .= $tokens[$b]->text;
            if (preg_match('~^\w+\s+(\w+)(?:\s+extends\s+([\w\\\\]+))?~u', $header, $match)) {
                $class = $match[1];
                $parent = $match[2] ?? '';
                $classes[] = [$class, $parent, $t->line, $doc];
                $classDepth = $depth + 1;
            }
        }
        $prev = $t->id;
        if ($t->text === ';' || $t->text === '{') { $doc = ''; $vis = 'public'; }
        if (in_array($t->id, [123, T_CURLY_OPEN, T_DOLLAR_OPEN_CURLY_BRACES], true)) $depth++;
        if ($t->id === 125 && --$depth < $classDepth) { $class = ''; $classDepth = -1; }
        if ($t->id !== T_FUNCTION) continue;
        $j = $i + 1;
        while ($j < $n && ($tokens[$j]->isIgnorable() || $tokens[$j]->text === '&')) $j++;
        if ($j >= $n) continue;
        $case = false;
        if ($tokens[$j]->id !== T_STRING) {
            // 识别 $tests['名称'] = function () { ... }，不把普通闭包当成测试。
            $prefix = substr($src, max(0, $t->pos - 1200), min($t->pos,1200));
            if (!preg_match('~\$tests\s*\[\s*([\'"])([^\r\n]+?)\1\s*\]\s*=\s*(?:static\s*)?(?:fn\s*\(\s*\)\s*=>\s*\w+\s*\(\s*)?$~', $prefix,$m)) continue;
            $case = true;
            $name = $m[2];
        } else {
            $name = $tokens[$j]->text;
        }
        while ($j < $n && !in_array($tokens[$j]->text, ['{', ';'], true)) $j++;
        $level = 0;
        $body = '';
        for ($k = $j; $k < $n; $k++) {
            $v = $tokens[$k];
            if ($v->id === T_COMMENT || $v->id === T_DOC_COMMENT) continue;
            if (in_array($v->id, [123, T_CURLY_OPEN, T_DOLLAR_OPEN_CURLY_BRACES], true)) $level++;
            if ($v->id === 125) $level--;
            $body .= $v->text;
            if (!$level) break;
        }
        $rows[] = [$class, $name, $vis, $t->line, $tokens[$k]->line, $doc, $body, $case];
        $i = $k;
        $doc = '';
        $vis = 'public';
    }
    $results[$path] = ['classes' => $classes, 'methods' => $rows, 'code' => $clean];
}
echo json_encode($results, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE | JSON_THROW_ON_ERROR);

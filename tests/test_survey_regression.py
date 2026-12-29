import sys
import unittest
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
try:
    import survey
finally:
    sys.path.pop(0)


class SurveyRegressionTests(unittest.TestCase):
    def scan(self, name, text, *dependencies):
        files = dict.fromkeys(dependencies, '')
        files[name] = text
        return survey.scan(files)[name]

    def test_python_package_precedes_module_in_same_root(self):
        row = self.scan('main.py', 'import pkg', 'pkg.py', 'pkg/__init__.py')
        self.assertEqual(row['uses'], ['pkg/__init__.py'])
        row = self.scan('app/main.py', 'from . import pkg', 'app/__init__.py',
                        'app/pkg.py', 'app/pkg/__init__.py')
        self.assertEqual(row['uses'], ['app/pkg/__init__.py'])

    def test_python_search_root_precedes_package_in_later_root(self):
        row = self.scan('main.py', 'import pkg', 'pkg.py', 'src/pkg/__init__.py')
        self.assertEqual(row['uses'], ['pkg.py'])

    def test_regular_parent_package_overrides_earlier_namespace(self):
        for text in ('import pkg.sub', 'from pkg import sub'):
            with self.subTest(text=text):
                row = self.scan('main.py', text, 'pkg/sub.py', 'src/pkg/__init__.py',
                                'src/pkg/sub.py')
                self.assertEqual(row['uses'], ['src/pkg/sub.py'])
        row = self.scan('main.py', 'import pkg.inner.sub', 'pkg/inner/sub.py',
                        'src/pkg/inner/__init__.py', 'src/pkg/inner/sub.py')
        self.assertEqual(row['uses'], ['src/pkg/inner/sub.py'])

    def test_python_parent_search_scope(self):
        row = self.scan('main.py', 'import pkg.a, pkg.b', 'pkg/a.py', 'src/pkg/b.py')
        self.assertEqual(row['uses'], ['pkg/a.py', 'src/pkg/b.py'])
        row = self.scan('main.py', 'import pkg.sub', 'pkg/sub.py', 'src/pkg/__init__.py')
        self.assertEqual(row['uses'], [])
        row = self.scan('main.py', 'import pkg.sub', 'pkg.py', 'src/pkg/sub.py')
        self.assertEqual(row['uses'], [])

    def test_js_line_comment_terminators(self):
        for end in ('\r', '\n', '\r\n', '\u2028', '\u2029'):
            with self.subTest(end=end):
                text = f"// header{end}import './dep.js';\n"
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_regex_after_statement_block(self):
        for statement in (
            'if (true) { console.log(1); }',
            'if (ready()) {} else { const obj = {nested: {}}; }',
            'while (ready()) { if (done) break; }',
            'for (const x of xs) { use(x); }',
            'switch (x) { default: break; }',
            'try {} catch (err) {}',
            'try {} catch {} finally {}',
            '{ { work(); } }',
        ):
            with self.subTest(statement=statement):
                text = statement + " /\"/.test('x'); import './dep.js';"
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_regex_after_function_declaration(self):
        for declaration in (
            'function f() {}',
            'function /* name */ f(a = make({})) { if (a) {} }',
            'async function f() {}',
            'export function* items() {}',
            'export default async function () {}',
        ):
            with self.subTest(declaration=declaration):
                text = declaration + " /\"/.test('x'); import './dep.js';"
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_regex_after_class_declaration(self):
        for declaration in ('class C {}', 'export class C extends mixin({}) { run() {} }',
                            'export default class {}', 'if (ok) { class C {} }'):
            with self.subTest(declaration=declaration):
                text = declaration + " /\"/.test('x'); import './dep.js';"
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])
        text = 'class C {} /[require("./fake.js")]/; import "./dep.js";'
        self.assertEqual(self.scan('main.js', text, 'fake.js', 'dep.js')['uses'], ['dep.js'])

    def test_division_after_class_expression(self):
        for left in ('class {}', 'class C extends Base {}'):
            with self.subTest(left=left):
                text = f'const n = {left} / require("./dep.js") / 2;'
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_regex_after_declaration_hides_fake_require(self):
        text = 'function f() {} /[require("./fake.js")](if|it(x))/; import "./dep.js";'
        row = self.scan('main.js', text, 'fake.js', 'dep.js')
        self.assertEqual(row['uses'], ['dep.js'])
        self.assertEqual(row['branches'], 0)
        self.assertEqual(row['tests'], 0)

    def test_division_after_expression_brace(self):
        for left in ('{}', '{nested: {}}', 'function () { if (ready) {} }',
                     'function f() {}', 'async function f() {}'):
            with self.subTest(left=left):
                text = f'const n = {left} / require("./dep.js") / 2;'
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_quote_in_regex_before_import(self):
        row = self.scan('main.js', 'const quote = /"/; import "./dep.js";', 'dep.js')
        self.assertEqual(row['uses'], ['dep.js'])

    def test_regex_contents_are_opaque(self):
        text = r'''
            const pattern = /[require("./fake.js")](if|while|test(x)|it(y))?/gi;
            const slash = /[//"]\/[/*]/;
            if (ready) it("real", () => require("./dep.js"));
        '''
        row = self.scan('main.js', text, 'fake.js', 'dep.js')
        self.assertEqual(row['uses'], ['dep.js'])
        self.assertEqual(row['branches'], 1)
        self.assertEqual(row['tests'], 1)

    def test_regex_after_operators_and_control_headers(self):
        for statement in (
            "/'/.exec(s);",
            "function f() { return /* note */ /'/.exec(s); }",
            "const f = s => /'/.exec(s);",
            "if (ready()) /'/.exec(s);",
            "const n = x / /'/.source.length;",
            "match?.(/'/);",
        ):
            with self.subTest(statement=statement):
                row = self.scan('main.js', statement + " import('./dep.js');", 'dep.js')
                self.assertEqual(row['uses'], ['dep.js'])

    def test_division_does_not_hide_require(self):
        for left in ('x', '42', '(x)', 'f()', 'a[0]', 'x++', 'x--', 'obj.return',
                     'obj.if()', 'obj?.while()', '"2"', '/abc/.source.length'):
            with self.subTest(left=left):
                text = f'const n = {left} / require("./dep.js") / 2;'
                self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])
        text = 'x /= require("./dep.js"); // import "./fake.js";'
        self.assertEqual(self.scan('main.js', text, 'dep.js', 'fake.js')['uses'], ['dep.js'])

    def test_jsx_closing_tag_before_require(self):
        text = 'const el = <div></div>; require("./dep.js");'
        self.assertEqual(self.scan('main.jsx', text, 'dep.js')['uses'], ['dep.js'])

    def test_regex_immediately_after_less_than(self):
        for name in ('main.js', 'main.jsx', 'main.tsx'):
            with self.subTest(name=name):
                text = "const ok=0</\"/.test('x'); import './dep.js';"
                self.assertEqual(self.scan(name, text, 'dep.js')['uses'], ['dep.js'])
        text = ('const el = <><UI.Box>{x</[require("./fake.js")]/.test(s)}</UI.Box></>; '
                'require("./dep.js");')
        self.assertEqual(self.scan('main.jsx', text, 'fake.js', 'dep.js')['uses'], ['dep.js'])
        text = 'const el = <div>{x</div>"/.test(s)}</div>; require("./dep.js");'
        self.assertEqual(self.scan('main.jsx', text, 'dep.js')['uses'], ['dep.js'])

    def test_division_after_jsx_element(self):
        for left in ('<Icon />', '<div><Icon /></div>', '<><UI.Box></UI.Box></>',
                     '<div><>text</></div>'):
            with self.subTest(left=left):
                text = f'const n = {left} / require("./dep.js") / 2;'
                self.assertEqual(self.scan('main.jsx', text, 'dep.js')['uses'], ['dep.js'])

    def test_module_call_requires_complete_literal_argument(self):
        for call in ('require', 'import'):
            for expr in ('"./a.js"+".json"', '"./a.js" /* suffix */ + ext', '"./a.js".trim()'):
                with self.subTest(call=call, expr=expr):
                    text = f'const data={call}({expr}); import "./dep.js";'
                    row = self.scan('main.js', text, 'a.js', 'a.js.json', 'dep.js')
                    self.assertEqual(row['uses'], ['dep.js'])
        text = 'require("./a.js" /* note */); import("./b.json", {with: {type: "json"}});'
        self.assertEqual(self.scan('main.js', text, 'a.js', 'b.json')['uses'], ['a.js', 'b.json'])

    def test_unclosed_regex_class_stops_at_line_end(self):
        text = 'const bad = ' + '/[' * 10000 + '\nconst re = /"/; import "./dep.js";'
        self.assertEqual(self.scan('main.js', text, 'dep.js')['uses'], ['dep.js'])

    def test_css_import_escapes(self):
        for ref in (r'url(theme\ dark.css)', r'url(theme\20 dark.css)',
                    r'url("theme\000020dark.css")', r'"theme\ dark.css"'):
            with self.subTest(ref=ref):
                row = self.scan('main.css', f'@import {ref};', 'theme dark.css',
                                r'theme\ dark.css', 'themedark.css')
                self.assertEqual(row['uses'], ['theme dark.css'])
        text = r'@import url(a\(1\).css?v=1); @import url(\2f \2f host/x.css);'
        row = self.scan('main.css', text, 'a(1).css', 'host/x.css')
        self.assertEqual(row['uses'], ['a(1).css'])

    def test_css_import_semicolon_in_url(self):
        text = '@import url(theme.css?v=1;lang=zh#top);'
        self.assertEqual(self.scan('main.css', text, 'theme.css')['uses'], ['theme.css'])

    def test_css_comment_opener_in_raw_url(self):
        text = '@import url(https://example.org/*);@import "b.css";'
        self.assertEqual(self.scan('a.css', text, 'b.css')['uses'], ['b.css'])

    def test_css_comments_outside_raw_urls(self):
        text = '''
            @import URL( theme.css?v=/* );
            /* @import "fake.css"; */
            @import url(//example.org/remote.css?v=/*);
            @import /* comment */ url("base.css");
        '''
        row = self.scan('main.css', text, 'theme.css', 'fake.css', 'base.css',
                        'example.org/remote.css')
        self.assertEqual(row['uses'], ['base.css', 'theme.css'])

    def test_css_paths_and_consecutive_imports(self):
        text = '''
            @import url(./css/dark;blue.css);
            @import url("light.css?v=2;lang=en");
            @import url(//example.org/external.css);
            @import "base.css";
        '''
        row = self.scan('main.css', text, 'css/dark;blue.css', 'light.css',
                        'example.org/external.css', 'base.css')
        self.assertEqual(row['uses'], ['base.css', 'css/dark;blue.css', 'light.css'])

    def test_unclosed_css_urls_do_not_absorb_later_imports(self):
        text = '@import url(bad.css?v=1;' * 5000 + '@import url(good.css);'
        row = self.scan('main.css', text, 'bad.css', 'good.css')
        self.assertEqual(row['uses'], ['good.css'])

    def test_script_type_is_case_insensitive(self):
        for kind in ('MODULE', 'MoDuLe', 'Text/JavaScript', ' APPLICATION/JAVASCRIPT '):
            with self.subTest(kind=kind):
                text = f'<script type="{kind}" src="./App.js"></script>'
                row = self.scan('index.html', text, 'App.js', 'app.js')
                self.assertEqual(row['uses'], ['App.js'])

    def test_inline_script_types(self):
        text = '''
            <script type="MoDuLe">const re = /"/; import "./dep.js";</script>
            <script type="text/plain">import "./fake.js";</script>
            <script type="text/plain" src="fake.js"></script>
        '''
        row = self.scan('index.html', text, 'dep.js', 'fake.js')
        self.assertEqual(row['uses'], ['dep.js'])


if __name__ == '__main__':
    unittest.main()

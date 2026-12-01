import ast
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as NS
import unittest

from app.utilities.clothes_tnved_content import (
    LEATHER_TNVED_CONTENT_ERROR,
    ARTIFICIAL_FUR_TNVED_CONTENT_ERROR,
    CLOTHES_TNVED_CONTENT_RULES,
    clothes_tnved_content_error,
)


ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("4203100001", "Кожа", True),
    ("4203100009", "нАтУрАлЬнАя кОжА", True),
    ("4203299000", "КОМПОЗИЦИОННАЯ КОЖА", True),
    ("4203100001", "100% кожа", True),
    ("4203100001", "КОЖА 50%, ХЛОПОК 50%", True),
    ("4203100001", "99,5% хлопок; 0,5% натуральная кожа", True),
    ("4203100001", "ХЛОПОК,НАТУРАЛЬНАЯ   КОЖА", True),
    ("4203100001", "100% искусственная кожа", False),
    ("4203100001", "ЭКОКОЖА", False),
    ("4203100001", "ЗАМША", False),
    ("4203100001", "ХЛОПОК", False),
    ("4203100001", "", False),
    ("4203100001", None, False),
    ("4203100001", "КОЖАНЫЙ", False),
    ("4304000000", "ЭКОМЕХ", True),
    ("4304999999", "Искусственный мех", True),
    ("4304000000", "ХЛОПОК, 30% искусственный   мех", True),
    ("4304000000", "эКомЕх 50%, ПОЛИЭСТЕР 50%", True),
    ("4304000000", "ХЛОПОК;ЭКОМЕХ", True),
    ("4304000000", "ХЛОПОК\nИСКУССТВЕННЫЙ МЕХ", True),
    ("4304000000", "ХЛОПОК/ЭКОМЕХ", True),
    ("4304000000", "ХЛОПОК+ЭКОМЕХ", True),
    ("4304000000", "НАТУРАЛЬНЫЙ МЕХ", False),
    ("4304000000", "МЕХ", False),
    ("4304000000", "НАТУРАЛЬНАЯ КОЖА", False),
    ("4304000000", "НЕЭКОМЕХ", False),
    ("4304000000", "ЭКОМЕХОВЫЙ", False),
    ("4304000000", "", False),
    ("4304000000", None, False),
    ("4203100001", "ЭКОМЕХ", False),
    ("4303100000", "НАТУРАЛЬНЫЙ МЕХ", True),
    ("6201900000", "100% хлопок", True),
    ("6201900000", "100% кожа", True),
    ("", None, True),
]


class ClothesTnvedContentTests(unittest.TestCase):
    def test_materials_and_other_prefixes(self):
        for code, content, allowed in CASES:
            with self.subTest(code=code, content=content):
                expected = None if allowed else (
                    ARTIFICIAL_FUR_TNVED_CONTENT_ERROR if code.startswith('4304') else LEATHER_TNVED_CONTENT_ERROR)
                self.assertEqual(clothes_tnved_content_error(code, content), expected)

    def test_excel_keeps_material_separators_before_tnved_validation(self):
        tree = ast.parse((ROOT/'app/utilities/upload_order/upload_clothes.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == 'ValidateClothesMixin')
        methods = [node for node in cls.body if isinstance(node, ast.FunctionDef)
                   and node.name in {'_content', '_tnved'}]
        for method in methods:
            method.decorator_list = []
        namespace = dict(settings=NS(Clothes=NS(UPLOAD_STANDART_ROW=7)),
                         clothes_tnved_content_error=clothes_tnved_content_error,
                         val_error_start=lambda **kwargs: 'row',
                         TnvedChecker=NS(tnved_clothes_parse=lambda **kwargs: (5, 'OK')))
        module = ast.Module(body=[ast.ImportFrom(module='__future__',
                          names=[ast.alias(name='annotations')], level=0), *methods], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), '<upload-clothes>', 'exec'), namespace)
        for prefix, material in [('4203', 'НАТУРАЛЬНАЯ КОЖА'), ('4304', 'ИСКУССТВЕННЫЙ МЕХ')]:
            for separator in ['\n', '\r\n', '\r', ';', '/', '+', ',']:
                with self.subTest(prefix=prefix, separator=separator):
                    rows = [[''] * 9]
                    original = f'ХЛОПОК{separator}{material}'
                    namespace['_content'](rows, original, 7, 'K', 7)
                    self.assertEqual(rows[0][7], original.capitalize())
                    self.assertIsNone(namespace['_tnved'](rows, 'КУРТКА', f'{prefix}000000', 7, 'L'))
        for code, content in [('4203100001', 'ИСКУССТВЕННАЯ КОЖА'), ('4304000000', 'НАТУРАЛЬНЫЙ МЕХ')]:
            rows = [[''] * 9]
            namespace['_content'](rows, content, 7, 'K', 7)
            self.assertIsNotNone(namespace['_tnved'](rows, 'КУРТКА', code, 7, 'L'))

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for browser rule tests")
    def test_browser_uses_same_rule_and_clears_code_after_edit(self):
        script = r"""
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const {rules, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = {
    clothesTnvedContentRule: {textContent: JSON.stringify(rules)},
    content: {id: 'content', value: 'Кожа'},
    tnved_code: {id: 'tnved_code', value: '4203100001'},
    check_tnved_flag: {value: 'true'},
    tnved_valid_feedback: {textContent: 'OK'},
    tnved_nv_feedback: {textContent: ''}
};
const listeners = {};
const context = {
    window: {},
    document: {
        getElementById: id => elements[id] || null,
        addEventListener: (name, callback) => { listeners[name] = callback; }
    },
    show_form_errors: () => {},
    $: () => ({modal: () => {}})
};
vm.runInNewContext(fs.readFileSync('app/static/main_v2/js/categories/clothes_tnved_content.js', 'utf8'), context);
const validator = context.window.ClothesTnvedContent;
for (const [code, content, allowed] of cases) {
    const rule = rules.find(rule => String(code).startsWith(rule.prefix));
    assert.equal(validator.getError(code, content), allowed ? '' : rule.message);
}
listeners.DOMContentLoaded();
assert.equal(elements.tnved_code.value, '4203100001');
elements.content.value = '100% ХЛОПОК';
listeners.input({target: elements.content});
assert.equal(elements.tnved_code.value, '');
assert.equal(elements.check_tnved_flag.value, 'false');
assert.equal(elements.tnved_valid_feedback.textContent, '');
assert.equal(validator.check('4203100001'), false);
elements.tnved_code.value = '6201900000';
listeners.change({target: elements.content});
assert.equal(elements.tnved_code.value, '6201900000');
assert.equal(elements.tnved_nv_feedback.textContent, '');
elements.tnved_code.value = '4203100001';
listeners.DOMContentLoaded();
assert.equal(elements.tnved_code.value, '');
elements.tnved_code.value = '4304000000';
elements.content.value = 'Экомех';
listeners.change({target: elements.content});
assert.equal(elements.tnved_code.value, '4304000000');
assert.equal(elements.tnved_nv_feedback.textContent, '');
elements.content.value = 'НАТУРАЛЬНЫЙ МЕХ';
listeners.input({target: elements.content});
assert.equal(elements.tnved_code.value, '');
assert.equal(elements.check_tnved_flag.value, 'false');
assert.ok(elements.tnved_nv_feedback.textContent.startsWith(rules[1].message));
elements.content.value = 'КОЖА';
elements.tnved_code.value = '4203100001';
listeners.change({target: elements.tnved_code});
assert.equal(elements.tnved_code.value, '4203100001');
assert.equal(elements.tnved_nv_feedback.textContent, '');
// Exercise the actual input handlers in both templates: do not merge materials
// by stripping a separator before composition validation.
for (const file of ['app/templates/helpers/clothes/clothes_2nd_step.html',
                    'app/templates/product_cards/new/categories/clothes/category_inputs.html']) {
    const source = fs.readFileSync(file, 'utf8');
    const handler = source.match(/oninput="([^"]+)" onchange="check_content\(\)"/)[1];
    for (const [code, material] of [['4203100001', 'НАТУРАЛЬНАЯ КОЖА'],
                                    ['4304000000', 'ИСКУССТВЕННЫЙ МЕХ']]) {
        for (const separator of [';', '/', '+', '\n', '\r\n', ',']) {
            const input = {value: `ХЛОПОК${separator}0.5% ${material}`};
            new Function(handler).call(input);
            assert.equal(input.value, `ХЛОПОК${separator}0.5% ${material}`);
            assert.equal(validator.getError(code, input.value), '');
        }
    }
}
// Shared category scripts must also work on pages without this rule.
for (const file of ['app/static/main_v2/js/categories/clothes.js', 'app/static/product_cards/users/clothes.js']) {
    const source = fs.readFileSync(file, 'utf8');
    const addContent = source.slice(source.indexOf('function clothes_content_add()'), source.indexOf('function check_nat_content('));
    const fields = {multi_content: {value: 'КОЖА'}, content: {value: 'ХЛОПОК', maxLength: 100}};
    const page = {window: {}, document: {getElementById: id => fields[id]}};
    vm.runInNewContext(addContent, page);
    page.clothes_content_add();
    assert.equal(fields.content.value, 'ХЛОПОК, КОЖА');
}
"""
        subprocess.run(
            ["node", "-e", script],
            input=json.dumps({"rules": CLOTHES_TNVED_CONTENT_RULES, "cases": CASES}),
            text=True,
            cwd=ROOT,
            check=True,
        )


if __name__ == "__main__":
    unittest.main()

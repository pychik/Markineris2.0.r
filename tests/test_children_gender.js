const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const shared = fs.readFileSync('app/static/main_v2/js/children_gender.js', 'utf8');
for (const file of ['app/static/main_v2/js/categories/clothes.js', 'app/static/product_cards/users/clothes.js']) {
    const nodes = {};
    const handlers = {};
    let clearedTnved = 0;
    function element(id) {
        const el = {id, value: '', checked: false, disabled: false, hidden: false, dataset: {},
            classList: {toggle() {}}, remove() { delete nodes[this.id]; },
            appendChild(option) { this.options.push(option); },
            after(input) { nodes[input.id] = input; },
        };
        let contents = '';
        Object.defineProperty(el, 'innerHTML', {
            get: () => contents,
            set(value) { contents = value; this.options = []; this.value = ''; },
        });
        nodes[id] = el;
        return el;
    }
    const toggle = element('is_children');
    const gender = element('gender');
    const type = element('type');
    const control = element('children_mode_control');
    gender.options = ['Жен.', 'Муж.', 'Унисекс', 'Без указания пола'].map(value => ({value}));
    const context = {
        document: {getElementById: id => nodes[id] || null, createElement: () => element(''),
            addEventListener: (event, fn) => { handlers[event] = fn; }},
        clear_tnved_input: () => { clearedTnved++; },
        setTimeout: fn => fn(),
    };
    context.window = context;
    context.$ = selector => ({
        trigger() { return this; },
        on(event, fn) { handlers[`${selector}:${event}`] = fn; return this; },
    });
    vm.createContext(context);
    vm.runInContext(shared, context);
    const source = fs.readFileSync(file, 'utf8');
    for (const name of ['fillGenderSelect', 'applyPreferredGender']) {
        const start = source.indexOf(`function ${name}(`);
        const end = source.indexOf('\nfunction ', start + 1);
        vm.runInContext(source.slice(start, end), context);
    }

    toggle.dataset.childrenSubcategory = 'common';
    type.value = 'ФУТБОЛКА';
    gender.value = 'Жен.';
    handlers.DOMContentLoaded();
    assert.equal(gender.disabled, false);
    assert.equal(gender.value, 'Жен.');
    assert.equal(toggle.checked, false);
    toggle.checked = true;
    context.clothesChildrenChanged();
    assert.equal(gender.value, 'Без указания пола');
    assert.equal(gender.disabled, true);
    assert.equal(nodes.children_gender_value.name, 'gender');
    assert.equal(nodes.children_gender_value.value, 'Без указания пола');
    assert.equal(clearedTnved, 1);

    // An asynchronous catalog response and copied gender cannot unlock or replace the forced value.
    context.fillGenderSelect(['Жен.', 'Муж.', 'Без указания пола']);
    context.applyPreferredGender('Муж.');
    assert.equal(gender.value, 'Без указания пола');
    assert.equal(gender.disabled, true);
    assert.equal(nodes.children_gender_value.value, 'Без указания пола');

    toggle.checked = false;
    context.clothesChildrenChanged();
    assert.equal(gender.disabled, false);
    assert.equal(nodes.children_gender_value, undefined);
    gender.value = 'Без указания пола';
    context.syncChildrenGender();
    assert.equal(toggle.checked, false, 'Gender must never enable children mode');

    const unavailable = {
        common: ['МАЙКА'],
        underwear: ['БОКСЕРЫ', 'БОКСЕРЫ КЛАССИЧЕСКИЕ', 'БОКСЕРЫ ОБЛЕГАЮЩИЕ', 'БОКСЕРЫ СВОБОДНЫЕ', 'КАЛЬСОНЫ'],
    };
    for (const [subcategory, types] of Object.entries(unavailable)) {
        for (const kind of types) {
            toggle.dataset.childrenSubcategory = subcategory;
            type.value = kind;
            toggle.checked = true;
            // Same callback as a Select2 type change.
            handlers['#type:change.childrenGender']();
            assert.equal(control.hidden, true, kind);
            assert.equal(toggle.checked, false, kind);
            assert.equal(toggle.disabled, true, kind);
            assert.equal(gender.disabled, false, kind);
            assert.equal(nodes.children_gender_value, undefined, kind);
            context.fillGenderSelect(subcategory === 'common' ? ['Жен.', 'Муж.'] : ['Муж.']);
            context.applyPreferredGender('Муж.');
            assert.equal(gender.value, 'Муж.');
            assert.equal(control.hidden, true);
            type.value = 'ФУТБОЛКА';
            handlers['#type:change.childrenGender']();
            assert.equal(control.hidden, false);
            assert.equal(toggle.disabled, false);
            assert.equal(toggle.checked, false);
        }
    }

    // A type in a different subcategory must retain its normal controls.
    toggle.dataset.childrenSubcategory = 'underwear';
    type.value = 'МАЙКА';
    handlers['#type:change.childrenGender']();
    assert.equal(control.hidden, false);
    console.log(`${file}: forced gender, async prefilling, submission and six unavailable types OK`);
}

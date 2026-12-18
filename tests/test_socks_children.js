const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

for (const file of ['main_v2/js/categories/socks.js', 'product_cards/users/socks.js']) {
    const source = fs.readFileSync(path.join(__dirname, '../app/static', file), 'utf8');
    const elements = {};
    const callbacks = {};
    const messages = [];
    function element(id, value = '') {
        return elements[id] = {
            value, checked: false, disabled: false, textContent: '', innerHTML: '',
            querySelector: () => null,
            classList: {toggle() {}},
        };
    }
    const toggle = element('is_children');
    const gender = element('gender', 'Унисекс');
    const sizes = element('sizes_quantity');
    const modal = element('sizesSocksDiv');
    const savedPositions = element('order_table_body_info');
    savedPositions.innerHTML = 'existing adult and child order rows';
    let savedSizes = [];
    let selectedInputs = [];
    const context = {
        document: {
            getElementById: id => elements[id],
            addEventListener: (event, callback) => { callbacks[event] = callback; },
            querySelectorAll: selector => selector.startsWith('#sizes_quantity ')
                ? savedSizes : selector.startsWith('#sizesSocksModal ') ? selectedInputs : [],
        },
        make_message: text => messages.push(text),
        setSocks() {}, enableAllTooltips() {},
        socks_types_sizes_dict: {
            'Унисекс': {'РОССИЯ': [['25', '']], 'МЕЖДУНАРОДНЫЙ': [['S', '']]},
            'Без указания пола': {'РОССИЯ': [['25', '']], 'МЕЖДУНАРОДНЫЙ': [['S', '']],
                                  'ДЛИНА СТОПЫ': [['6-8', ''], ['31-33', '']],
                                  'ОСОБЫЕ_РАЗМЕРЫ': [['ONE SIZE', '']]},
            'Детск.': {'МЕЖДУНАРОДНЫЙ': [['6', ''], ['12', '']], 'РОССИЯ': [['12', '']],
                       month: [['0-3', '']], years: [['1', ''], ['2', '']],
                       'ОСОБЫЕ_РАЗМЕРЫ': [['ONE SIZE', '']]},
        },
    };
    context.$ = selector => ({
        val(value) {
            const target = typeof selector === 'string' ? elements[selector.slice(1)] : selector;
            if (target) target.value = value;
            return this;
        },
        trigger() { return this; }, modal() {}, on(event, callback) { callbacks[event] = callback; return this; },
    });
    // Run the same shared switch rule used by the templates.
    gender.options = ['Унисекс', 'Без указания пола'].map(value => ({value}));
    gender.after = hidden => { elements[hidden.id] = hidden; };
    context.window = context;
    context.document.createElement = () => ({remove() { delete elements[this.id]; }});
    const listeners = [];
    context.document.addEventListener = (event, callback) => { listeners.push(callback); callbacks[event] = callback; };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/static/main_v2/js/children_gender.js'), 'utf8'), context);
    const preamble = source.slice(0, source.indexOf('function socks_check_sizes_quantity_valid'));
    vm.runInContext(preamble, context);
    function loadFunction(name) {
        const start = source.indexOf(`function ${name}(`);
        assert.ok(start >= 0, name);
        const end = source.indexOf('\nfunction ', start + 1);
        vm.runInContext(source.slice(start, end < 0 ? source.length : end), context);
    }
    for (const name of ['socksSizeInputId', 'normalizeSocksSizeType', 'socksSizeGroupsWithSelected',
                        'chooseSizeSocks', 'create_size_blocks', 'updateSizesQuantityBlock']) {
        loadFunction(name);
    }
    if (file.includes('product_cards')) loadFunction('socksSizeCheckId');
    callbacks.DOMContentLoaded();
    sizes.innerHTML = 'selected adult sizes';
    sizes.querySelector = () => ({});
    toggle.checked = true;
    context.socksChildrenChanged();
    assert.equal(gender.value, 'Без указания пола');
    assert.equal(gender.disabled, true);
    assert.equal(elements.children_gender_value.value, 'Без указания пола');
    assert.equal(sizes.innerHTML, '');
    assert.equal(savedPositions.innerHTML, 'existing adult and child order rows');
    assert.equal(messages.length, 1);

    context.chooseSizeSocks();
    assert.match(modal.innerHTML, /ВОЗРАСТ — МЕСЯЦЫ/);
    assert.match(modal.innerHTML, /ВОЗРАСТ — ГОДЫ/);
    assert.match(modal.innerHTML, /data-size-value="0-3" data-size-type="month"|data-size-value="0-3"\s+data-size-type="month"/);
    assert.match(modal.innerHTML, /data-size-value="1"\s+data-size-type="years"/);
    assert.doesNotMatch(modal.innerHTML, /data-size-value="S"/);
    assert.doesNotMatch(modal.innerHTML, /ДЛИНА СТОПЫ/);
    assert.notEqual(context.socksSizeInputId('12', 'РОССИЯ'), context.socksSizeInputId('12', 'МЕЖДУНАРОДНЫЙ'));
    assert.match(modal.innerHTML, /setQuantitySize\('12', 'РОССИЯ'\)/);
    assert.match(modal.innerHTML, /setQuantitySize\('12', 'МЕЖДУНАРОДНЫЙ'\)/);

    toggle.checked = false;
    context.socksChildrenChanged();
    assert.equal(gender.disabled, false);
    assert.equal(elements.children_gender_value, undefined);
    context.chooseSizeSocks();
    assert.match(modal.innerHTML, /data-size-value="S"/);
    assert.match(modal.innerHTML, /ДЛИНА СТОПЫ/);
    assert.match(modal.innerHTML, /data-size-value="31-33"/);
    const targets = [...modal.innerHTML.matchAll(/data-bs-target="([^"]+)"/g)].map(match => match[1]);
    assert.equal(targets.length, 4);
    assert.equal(new Set(targets).size, targets.length);
    for (const target of targets) {
        assert.match(target, /^#[A-Za-z][A-Za-z0-9_-]*$/);
        assert.ok(modal.innerHTML.includes(`id="${target.slice(1)}"`));
    }
    const footGroup = modal.innerHTML.match(
        /data-bs-target="([^"]+)"[^>]*>\s*ДЛИНА СТОПЫ\s*<\/button>/);
    assert.ok(footGroup, 'Foot length button must target its own panel');
    const footPanel = modal.innerHTML.slice(modal.innerHTML.indexOf(`id="${footGroup[1].slice(1)}"`));
    assert.match(footPanel, /data-size-value="6-8"/);
    assert.match(footPanel, /data-size-value="31-33"/);
    assert.doesNotMatch(modal.innerHTML, /data-size-type="month"/);

    // Previously saved sizes outside the new grid must survive opening the modal
    // and selecting another size, with their original quantities intact.
    toggle.checked = true;
    function savedRow(size, kind, quantity) {
        return {querySelector: selector => ({textContent: {
            '#size_info': size, '#size_type_info': kind, '#quantity_info': String(quantity),
        }[selector]})};
    }
    savedSizes = [savedRow('1,5', 'years', 5), savedRow('7', 'РОССИЯ', 3),
                  savedRow('ONE SIZE', 'МЕЖДУНАРОДНЫЙ', 2)];
    context.chooseSizeSocks();
    const inputs = [...modal.innerHTML.matchAll(/<input\b[^>]*>/g)].map(([tag]) => {
        const attrs = Object.fromEntries([...tag.matchAll(/([\w-]+)="([^"]*)"/g)]
            .map(([, key, value]) => [key, value]));
        return {value: attrs.value || '', disabled: /\bdisabled\b/.test(tag),
                getAttribute: key => attrs[key]};
    });
    for (const [size, kind, quantity] of [['1,5', 'years', '5'], ['7', 'РОССИЯ', '3'],
                                         ['ONE SIZE', 'ОСОБЫЕ_РАЗМЕРЫ', '2']]) {
        const matching = inputs.filter(input => input.getAttribute('data-size-value') === size
            && input.getAttribute('data-size-type') === kind);
        assert.equal(matching.length, 1);
        assert.equal(matching[0].disabled, false);
        assert.equal(matching[0].value, quantity);
    }
    assert.ok(!context.socks_types_sizes_dict['Детск.'].years.some(([size]) => size === '1,5'));
    const added = inputs.find(input => input.getAttribute('data-size-value') === '2'
        && input.getAttribute('data-size-type') === 'years');
    added.disabled = false;
    added.value = '1';
    selectedInputs = inputs.filter(input => !input.disabled);
    context.updateSizesQuantityBlock();
    for (const size of ['1,5', '7', 'ONE SIZE', '2']) {
        assert.ok(sizes.innerHTML.includes(`name="size" value="${size}"`));
    }
    assert.match(sizes.innerHTML, /name="quantity" value="5"/);
    assert.match(sizes.innerHTML, /name="quantity" value="3"/);
    savedSizes = [];
    selectedInputs = [];

    gender.value = 'Детск.';
    callbacks['change.socksChildren'].call(gender);
    assert.equal(toggle.checked, true);
    assert.equal(gender.value, 'Без указания пола');
    assert.equal(gender.disabled, true);
    assert.equal(elements.children_gender_value.value, 'Без указания пола');

    toggle.disabled = true;
    sizes.innerHTML = 'frozen child sizes';
    context.socksChildrenChanged();
    assert.equal(sizes.innerHTML, 'frozen child sizes');
    console.log(`${file}: child/adult grids, labels, draft reset, saved positions and distinct size IDs OK`);
}

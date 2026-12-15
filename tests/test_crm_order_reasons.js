const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/static/crm_mod/js/crm_main_v1_1.js'), 'utf8');
const elements = {};
const requests = [];
const modals = [];
const removed = [];
function element(id) {
    const classes = new Set();
    return elements[id] = {
        value: '', innerHTML: '', textContent: '', hidden: true, disabled: false,
        dataset: {}, listeners: {}, attrs: {},
        classList: {add: name => classes.add(name), remove: name => classes.delete(name)},
        setAttribute(name, value) { this.attrs[name] = value; },
        removeAttribute(name) { delete this.attrs[name]; },
        addEventListener(name, fn) { this.listeners[name] = fn; },
        focus() { this.focused = true; },
    };
}
for (const kind of ['cancel', 'problem']) {
    for (const id of [`${kind}_order_form`, `${kind}_order_comment`, `${kind}_order_error`,
        `${kind}_orderModalLabel`, `order_${kind}_block`, `${kind}_button`]) element(id);
}
const $ = selector => ({
    modal(action) { modals.push([selector, action]); },
    html() { return this; }, append() { return this; }, focus() {},
});
$.ajax = options => requests.push(options);
const context = {
    document: {
        getElementById: id => elements[id],
        querySelector: selector => elements[selector.includes('cancel') ? 'cancel_button' : 'problem_button'],
    }, $, console, make_message() {}, loadingCircle() {}, close_Loading_circle() {},
    get_current_category: () => 'clothes', initializeJSPage() {}, setTimeout() {},
    removeOrder: (...args) => removed.push(args),
};
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function validate_order_reason('), source.indexOf('function change_operator(')), context);

for (const kind of ['cancel', 'problem']) {
    const open = () => kind === 'cancel'
        ? context.cancel_order('1_123', '123', 'new', '/cancel', 'csrf')
        : context.problem_order('/problem', 'new', 2, 'csrf', 'card', '123', '1_123', 'new');
    open();
    const form = elements[`${kind}_order_form`];
    const input = elements[`${kind}_order_comment`];
    const error = elements[`${kind}_order_error`];
    const submit = () => form.listeners.submit({preventDefault() {}});
    const initialRequests = requests.length;
    for (const value of ['', '   ', 'ab', 'x'.repeat(151)]) {
        input.value = value;
        const initialModals = modals.length;
        submit();
        assert.equal(requests.length, initialRequests, `${kind}: invalid reason must not send a request`);
        assert.equal(modals.length, initialModals, `${kind}: invalid reason must keep the modal open`);
        assert.equal(error.hidden, false);
        assert.equal(input.attrs['aria-invalid'], 'true');
        if (!value.trim()) assert.equal(error.textContent, kind === 'cancel' ? 'Напишите причину отмены' : 'Напишите описание проблемы');
    }
    input.value = '  тест  ';
    input.listeners.input.call(input);
    assert.equal(error.hidden, true);
    assert.equal(input.attrs['aria-invalid'], undefined);
    submit();
    const request = requests.at(-1);
    assert.equal(request.data[`${kind}_order_comment`], 'тест');
    submit();
    assert.equal(requests.length, initialRequests + 1, `${kind}: duplicate submission must be ignored`);
    request.error();
    request.complete();
    assert.equal(input.value, '  тест  ', `${kind}: failed request must preserve the reason`);
    submit();
    const retry = requests.at(-1);
    retry.success({status: 'error', message: 'Rejected'});
    retry.complete();
    assert.notEqual(elements[`order_${kind}_block`].innerHTML, '', `${kind}: rejected action must preserve the modal`);
    submit();
    const success = requests.at(-1);
    success.success({status: 'success', message: 'OK', quantity: 0, htmlresponse: ''});
    success.complete();
    assert.equal(elements[`order_${kind}_block`].innerHTML, '');
    assert.equal(modals.at(-1)[1], 'hide');
}
assert.equal(removed.length, 2);
console.log('CRM cancellation and problem reason validation: OK');

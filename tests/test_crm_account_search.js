const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../app/static/crm_mod/js/account_search.js'), 'utf8');
const main = fs.readFileSync(path.join(__dirname, '../app/static/crm_mod/js/crm_main_v1_1.js'), 'utf8');

function setup(enabled = true) {
    const elements = {};
    for (const id of ['searchOrderMode', 'searchOrdertext', 'searchOrderHelp',
                      'accountOrdersModal', 'accountOrdersResults', 'accountOrdersModalLabel', 'OrderSearchResult', 'blockModalFileLinkAttach']) {
        elements[id] = {
            value: '', textContent: '', innerHTML: '', dataset: {}, listeners: {},
            setAttribute(name, value) { this[name] = value; },
            removeAttribute(name) { delete this[name]; },
            replaceChildren() { this.innerHTML = ''; this.textContent = ''; },
            querySelectorAll: () => [], focus() {},
            addEventListener(name, callback) { this.listeners[name] = callback; },
        };
    }
    elements.searchOrderMode.value = 'number';
    elements.searchOrderMode.dataset.emailUrl = '/search_orders_email';
    elements.searchOrderMode.dataset.innUrl = '/search_orders_inn';
    if (!enabled) delete elements.searchOrderMode;
    const requests = [], numberRequests = [], messages = [];
    let shown = 0, hidden = 0;
    let isShown = false;
    elements.accountOrdersModal.classList = {contains: () => isShown};
    const modal = {
        show() { shown++; isShown = true; elements.accountOrdersModal.listeners['shown.bs.modal']?.(); },
        hide() { hidden++; isShown = false; elements.accountOrdersModal.listeners['hidden.bs.modal']?.(); },
    };
    let attachMarkup = '';
    Object.defineProperty(elements.blockModalFileLinkAttach, 'innerHTML', {
        get() { return attachMarkup; },
        set(html) {
            attachMarkup = html;
            if (elements.modalFileLink) elements.modalFileLink.connected = false;
            delete elements.modalFileLink;
            if (html) elements.modalFileLink = {
                connected: true, listeners: {},
                addEventListener(name, callback) { this.listeners[name] = callback; },
                remove() { this.connected = false; if (elements.modalFileLink === this) delete elements.modalFileLink; },
            };
        },
    });
    const jquery = selector => ({
        html() {}, append() {},
        modal(action) {
            const element = elements[selector.slice(1)];
            if (!element) return;
            if (action === 'show') context.document.listeners['show.bs.modal']?.({target: element});
            if (action === 'hide') {
                element.listeners['hidden.bs.modal']?.();
                if (element.connected) context.document.listeners['hidden.bs.modal']?.({target: element});
            }
        },
    });
    jquery.ajax = options => numberRequests.push(options);
    const context = {
        window: {}, document: {getElementById: id => elements[id], listeners: {},
            addEventListener(name, callback) { this.listeners[name] = callback; },
            querySelectorAll: () => []},
        bootstrap: {Modal: {getInstance: element => element === elements.accountOrdersModal ? modal : {dispose() { element.disposed = true; }},
                            getOrCreateInstance: () => modal},
                    Tooltip: {getInstance: () => null}},
        AbortController, URLSearchParams, queueMicrotask,
        fetch: (url, options) => new Promise(resolve => requests.push({url, options, resolve})),
        make_message: message => messages.push(message), init_tooltip() {},
        initializeJSPage(document) { document._crmClickHandler = () => {}; },
        clear_user_messages() {}, setTimeout(callback, delay) { if (delay === 0) callback(); }, $: jquery,
        removeTooltip() {}, decrement_quantity() {},
    };
    vm.createContext(context);
    vm.runInContext(main.slice(main.indexOf('function clear_search_order_res()'), main.indexOf('function get_current_category()')), context);
    vm.runInContext(main.slice(main.indexOf('function removeOrder('), main.indexOf('function removeTooltip(')), context);
    vm.runInContext(main.slice(main.indexOf('function process_attach_file('), main.indexOf('function check_attach_file(')), context);
    vm.runInContext(source, context);
    context.CrmAccountSearch = context.window.CrmAccountSearch;
    return {context, elements, requests, numberRequests, messages, shown: () => shown, hidden: () => hidden};
}

async function respond(request, data, ok = true) {
    request.resolve({ok, json: async () => data});
    await new Promise(resolve => setImmediate(resolve));
}

(async () => {
    assert.equal(setup(false).context.window.CrmAccountSearch, undefined);
    const env = setup();
    const {elements: e, context: c} = env;
    const api = c.window.CrmAccountSearch;
    e.searchOrdertext.value = '12_34';
    c.search_crm_order('/number', 'csrf');
    assert.equal(env.numberRequests.length, 1);
    assert.equal(env.numberRequests[0].data.search_order_idn, '12_34');

    e.searchOrderMode.value = 'email';
    api.toggle();
    assert.equal(e.searchOrdertext.type, 'email');
    assert.equal(e.searchOrdertext.placeholder, 'Введите email пользователя');
    assert.equal(e.searchOrdertext.value, '');
    e.searchOrdertext.value = 'invalid';
    await api.search('csrf');
    assert.equal(env.requests.length, 0);
    assert.equal(env.messages.length, 1);
    e.searchOrdertext.value = ' Client@Example.org ';
    c.search_crm_order('/number', 'csrf');
    assert.equal(env.requests.length, 1);
    assert.equal(env.requests[0].options.body.get('account'), 'Client@Example.org');
    assert.equal(env.requests[0].options.headers['X-CSRFToken'], 'csrf');
    await respond(env.requests[0], {status: 'success', htmlresponse: '<section>results</section>'});
    assert.equal(e.accountOrdersResults.innerHTML, '<section>results</section>');

    const hiddenBefore = env.hidden();
    const second = api.search('csrf');
    assert.equal(env.hidden(), hiddenBefore, 'repeated search must not hide and re-open an existing modal');
    e.searchOrderMode.value = 'number';
    api.toggle();
    assert.equal(env.requests[1].options.signal.aborted, true);
    await respond(env.requests[1], {status: 'success', htmlresponse: 'stale'});
    await second;
    assert.equal(e.accountOrdersResults.innerHTML, '');
    assert.equal(e.searchOrdertext.placeholder, 'Введите номер заказа');
    assert.equal(e.searchOrdertext.type, 'text');

    e.searchOrderMode.value = 'email';
    api.toggle();
    e.searchOrdertext.value = 'client@example.org';
    const denied = api.search('csrf');
    await respond(env.requests[2], {status: 'danger', message: 'Недостаточно прав'}, false);
    await denied;
    assert.equal(e.accountOrdersResults.textContent, 'Недостаточно прав');
    e.searchOrderMode.value = 'inn';
    api.toggle();
    assert.equal(e.searchOrdertext.placeholder, 'Введите ИНН фирмы заказа');
    assert.equal(e.searchOrdertext.type, 'text');
    assert.equal(e.searchOrdertext.inputMode, 'numeric');
    assert.equal(e.searchOrdertext.maxlength, '12');
    for (const invalid of ['', '123', '12345678901', '1234567890123', '１２３４５６７８９０', '12345 7890']) {
        e.searchOrdertext.value = invalid;
        await api.search('csrf');
    }
    assert.equal(env.requests.length, 3);
    e.searchOrdertext.value = ' 0000123456 ';
    c.search_crm_order('/number', 'inn-csrf');
    assert.equal(env.requests.length, 4);
    assert.equal(env.requests[3].url, '/search_orders_inn');
    assert.equal(env.requests[3].options.body.get('account'), '0000123456');
    assert.equal(env.requests[3].options.headers['X-CSRFToken'], 'inn-csrf');
    assert.equal(e.accountOrdersModalLabel.textContent, 'Заказы по ИНН фирмы заказа');
    await respond(env.requests[3], {status: 'success', htmlresponse: '<section>inn results</section>'});
    assert.equal(e.accountOrdersResults.innerHTML, '<section>inn results</section>');
    e.searchOrdertext.value = '123456789012';
    const staleInn = api.search('csrf');
    e.searchOrderMode.value = 'email';
    api.toggle();
    assert.equal(env.requests[4].options.signal.aborted, true);
    await respond(env.requests[4], {status: 'success', htmlresponse: 'stale inn'});
    await staleInn;
    assert.equal(e.accountOrdersResults.innerHTML, '');
    e.searchOrderMode.value = 'number';
    api.toggle();
    assert.equal(e.searchOrdertext.maxlength, undefined);
    e.searchOrderMode.value = 'inn';
    api.toggle();
    e.searchOrdertext.value = '1234567890';
    const first = api.search('csrf');
    await respond(env.requests[5], {status: 'success', htmlresponse: 'full status cards'});
    await first;
    // A successful shared stage transition removes the old card and refreshes the search.
    c.removeOrder(null, 42, 'count');
    assert.equal(env.requests.length, 7);
    await respond(env.requests[6], {status: 'success', htmlresponse: 'updated status cards'});
    assert.equal(e.accountOrdersResults.innerHTML, 'updated status cards');
    const actionModal = {};
    c.document.listeners['show.bs.modal']({target: actionModal});
    const requestCount = env.requests.length;
    c.removeOrder(null, 42, 'count');
    assert.equal(env.requests.length, requestCount, 'refresh waits for the action modal to close');
    c.document.listeners['hidden.bs.modal']({target: actionModal});
    assert.equal(env.requests.length, requestCount + 1);
    await respond(env.requests[requestCount], {status: 'success', htmlresponse: 'after action dialog'});
    assert.equal(e.accountOrdersResults.innerHTML, 'after action dialog');
    for (const closeMethod of ['header button', 'footer button', 'Escape', 'backdrop']) {
        const previousRequests = env.requests.length;
        c.process_attach_file('/file', '/link', 'csrf', '42', '1_42');
        const attachment = e.modalFileLink;
        assert.equal(e.accountOrdersModal.classList.contains('show'), false);
        if (closeMethod.endsWith('button')) {
            const buttons = [...e.blockModalFileLinkAttach.innerHTML.matchAll(/<button[^>]*data-bs-dismiss="modal"[^>]*>/g)];
            const button = buttons[closeMethod === 'header button' ? 0 : 1][0];
            const inline = /onclick="([^"]*)"/.exec(button);
            if (inline) vm.runInContext(inline[1], c);
        }
        c.$('#modalFileLink').modal('hide');
        assert.equal(e.accountOrdersModal.classList.contains('show'), true, closeMethod + ' returns to search');
        assert.equal(attachment.connected, true, 'cleanup waits until the close event has bubbled');
        await Promise.resolve();
        assert.equal(attachment.connected, false);
        assert.equal(attachment.disposed, true);
        assert.equal(e.accountOrdersResults.innerHTML, 'after action dialog');
        assert.equal(e.searchOrderMode.value, 'inn');
        assert.equal(e.searchOrdertext.value, '1234567890');
        assert.equal(env.requests.length, previousRequests, 'cancel preserves the existing results without a request');
    }
    console.log('OK: number/email/INN modes, format validation, CSRF, stale responses, access errors, shared stage actions modal handoff and attachment cancellation');
})().catch(error => { console.error(error); process.exitCode = 1; });

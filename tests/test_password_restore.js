const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('app/templates/user_control/user_email_password_restore.html', 'utf8');
const source = html.split('<script>')[1].split('</script>')[0];

async function check(fetchResult, expectedText, success = false) {
    const button = {};
    const message = {};
    let submit;
    const form = {
        action: '/get_restore_link',
        querySelector: () => button,
        setAttribute() {}, removeAttribute() {},
        addEventListener: (_, listener) => { submit = listener; }
    };
    let calls = 0;
    let resolveFetch;
    const response = new Promise(resolve => { resolveFetch = resolve; });
    vm.runInNewContext(source, {
        document: {getElementById: id => id === 'restore-password-form' ? form : message},
        FormData: class {},
        fetch: async (_, options) => {
            calls++;
            assert.equal(options.headers['X-Requested-With'], 'XMLHttpRequest');
            await response;
            if (fetchResult instanceof Error) throw fetchResult;
            return fetchResult;
        }
    });
    const pending = submit({preventDefault() {}});
    assert.equal(button.disabled, true);
    await submit({preventDefault() {}});
    assert.equal(calls, 1, 'Repeated submit must not send another request');
    resolveFetch();
    await pending;
    assert.equal(button.disabled, false);
    assert.equal(message.hidden, false);
    assert.ok(message.textContent.includes(expectedText), message.textContent);
    assert.ok(message.className.includes(success ? 'alert-success' : 'alert-danger'));
}

(async () => {
    const json = (status, data) => ({
        ok: status === 200, status,
        headers: {get: () => 'application/json'},
        json: async () => data
    });
    await check(json(200, {success: true, message: 'Отправлено'}), 'Спам', true);
    await check(json(429, {success: false, message: 'Дневной лимит'}), 'Дневной лимит');
    await check(json(502, {success: false, message: 'Ошибка отправки'}), 'Ошибка отправки');
    await check({status: 400, headers: {get: () => 'text/html'}}, 'Обновите страницу');
    await check({status: 503, headers: {get: () => 'text/html'}}, 'временно недоступен');
    await check(new Error('offline'), 'Проверьте почту');
    console.log('6 recovery form scenarios passed');
})().catch(error => { console.error(error); process.exitCode = 1; });

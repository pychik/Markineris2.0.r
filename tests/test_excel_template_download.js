const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../app/static/main_v2/js/common_excel_upload.js'), 'utf8');

function deferred() {
    let resolve;
    const promise = new Promise(done => { resolve = done; });
    return {promise, resolve};
}

function setup(fetchResponse) {
    const state = {messages: [], fetching: 0, loading: false, links: [], revoked: [], timers: []};
    const select = {value: '/download/template.xlsx', disabled: false};
    const button = {disabled: false};
    const context = {
        document: {
            getElementById: id => id === 'DownloadTemplates' ? select : null,
            body: {appendChild() {}},
            createElement: () => {
                const link = {click() {this.clicked = true;}, remove() {this.removed = true;}};
                state.links.push(link);
                return link;
            },
        },
        window: {URL: {
            createObjectURL: () => 'blob:template',
            revokeObjectURL: url => state.revoked.push(url),
        }},
        fetch: async (...args) => {state.fetching++; state.request = args; return fetchResponse();},
        loadingCircle: () => {state.loading = true;},
        close_Loading_circle: () => {state.loading = false;},
        make_message: (message, type) => state.messages.push({message, type}),
        setTimeout: callback => state.timers.push(callback),
    };
    vm.runInNewContext(source, context);
    context.window.initCommonExcelUpload({requestPath: '/upload', categoryName: 'Обувь'});
    return {state, select, button, download: () => context.window.downloadExcelTemplate(button)};
}

function response({ok = true, disposition = 'attachment; filename="template.xlsx"', blob} = {}) {
    return {ok, headers: {get: name => name === 'Content-Disposition' ? disposition : null},
            blob: blob || (async () => ({size: 123}))};
}

async function main() {
    const pendingFetch = deferred();
    const pendingBlob = deferred();
    const current = setup(() => pendingFetch.promise);
    const downloading = current.download();
    assert.equal(current.state.loading, true);
    assert.equal(current.button.disabled, true);
    assert.equal(current.select.disabled, true);
    assert.equal(current.state.messages.length, 0);
    await current.download();
    assert.equal(current.state.fetching, 1, 'Duplicate clicks cannot generate a second file');
    const filename = 'носки_по каждому размеру.xlsx';
    pendingFetch.resolve(response({disposition: `attachment; filename*=UTF-8''${encodeURIComponent(filename)}`,
                                   blob: () => pendingBlob.promise}));
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(current.state.loading, true, 'Keep the spinner until the full file is received');
    assert.equal(current.state.links.length, 0);
    pendingBlob.resolve({size: 123});
    await downloading;
    assert.equal(current.state.loading, false);
    assert.equal(current.button.disabled, false);
    assert.equal(current.select.disabled, false);
    assert.equal(current.state.links[0].download, filename);
    assert.equal(current.state.links[0].clicked, true);
    assert.equal(current.state.links[0].removed, true);
    assert.equal(current.state.messages[0].type, 'success');
    assert.equal(current.state.messages[0].message, 'Шаблон «Обувь» подготовлен и скачан.');
    assert.equal(current.state.request[1].credentials, 'same-origin');
    assert.equal(current.state.revoked.length, 0, 'Do not revoke the URL before the browser reads it');
    current.state.timers.forEach(callback => callback());
    assert.deepEqual(current.state.revoked, ['blob:template']);

    for (const fetchResponse of [
        async () => response({ok: false}),
        async () => response({disposition: ''}), // A login page or server HTML must not download.
        async () => response({blob: async () => ({size: 0})}),
        async () => {throw new Error('offline');},
        async () => response({blob: async () => {throw new Error('interrupted body');}}),
    ]) {
        const failed = setup(fetchResponse);
        await failed.download();
        assert.equal(failed.state.loading, false);
        assert.equal(failed.button.disabled, false);
        assert.equal(failed.select.disabled, false);
        assert.equal(failed.state.links.length, 0);
        assert.equal(failed.state.messages[0].type, 'error');
        await failed.download();
        assert.equal(failed.state.fetching, 2, 'Retry must work after a failure');
    }

    for (const disposition of ['attachment; filename=sample.xlsx; size=123',
                                "attachment; filename*=UTF-8''%broken"]) {
        const current = setup(async () => response({disposition}));
        await current.download();
        assert.equal(current.state.messages[0].type, 'success');
        assert.equal(current.state.links[0].download, disposition.includes('%broken') ? 'шаблон.xlsx' : 'sample.xlsx');
    }

    const unselected = setup(async () => assert.fail('No request without a selected template'));
    unselected.select.value = '#';
    await unselected.download();
    assert.equal(unselected.state.loading, false);
    assert.equal(unselected.state.fetching, 0);
    assert.equal(unselected.state.messages[0].type, 'warning');
    console.log('Excel template download: spinner, success, failures, retries and filenames OK');
}

main().catch(error => {console.error(error); process.exitCode = 1;});

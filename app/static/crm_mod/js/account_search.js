(function () {
    const modeSelect = document.getElementById('searchOrderMode');
    if (!modeSelect) return;
    const input = document.getElementById('searchOrdertext');
    const help = document.getElementById('searchOrderHelp');
    const modalElement = document.getElementById('accountOrdersModal');
    const body = document.getElementById('accountOrdersResults');
    const title = document.getElementById('accountOrdersModalLabel');
    const modes = {
        number: {placeholder: 'Введите номер заказа', title: 'Заказы по номеру заказа'},
        email: {placeholder: 'Введите email пользователя', title: 'Заказы по email пользователя'},
        inn: {placeholder: 'Введите ИНН фирмы заказа', title: 'Заказы по ИНН фирмы заказа'},
    };
    let controller = null;
    let revision = 0;
    let lastCsrf = null;
    let dirty = false;
    let resumeAfterAction = false;

    function cancel() {
        revision += 1;
        controller?.abort();
        controller = null;
        body.removeAttribute('aria-busy');
    }

    function clear(hide = true) {
        cancel();
        if (hide) {
            lastCsrf = null;
            dirty = false;
            resumeAfterAction = false;
            bootstrap.Modal.getInstance(modalElement)?.hide();
        }
        body.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(element => {
            bootstrap.Tooltip.getInstance(element)?.dispose();
        });
        body.replaceChildren();
    }

    function changeMode() {
        clear_search_order_res();
        input.value = '';
        const mode = modeSelect.value;
        input.type = mode === 'email' ? 'email' : 'text';
        input.inputMode = mode === 'inn' ? 'numeric' : mode === 'email' ? 'email' : 'text';
        if (mode === 'number') input.removeAttribute('maxlength');
        else input.setAttribute('maxlength', mode === 'inn' ? '12' : '254');
        input.placeholder = modes[mode].placeholder;
        input.setAttribute('aria-label', input.placeholder);
        const hint = `${input.placeholder} и нажмите кнопку Поиск. Для очистки результата нажмите Очистить`;
        help.setAttribute('data-bs-title', hint);
        bootstrap.Tooltip.getInstance(help)?.setContent({'.tooltip-inner': hint});
        input.focus();
    }

    async function search(csrf) {
        const mode = modeSelect.value;
        if (mode !== 'email' && mode !== 'inn') return;
        const account = input.value.trim();
        if (mode === 'inn' && !/^(?:[0-9]{10}|[0-9]{12})$/.test(account)) {
            make_message('Введите ИНН фирмы заказа: 10 или 12 цифр.', 'warning');
            return;
        }
        if (mode === 'email' && (!account || account.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(account))) {
            make_message('Введите полный email пользователя.', 'warning');
            return;
        }
        clear(false);
        lastCsrf = csrf;
        dirty = false;
        const currentRevision = revision;
        controller = new AbortController();
        title.textContent = modes[mode].title;
        body.textContent = 'Загрузка заказов…';
        body.setAttribute('aria-busy', 'true');
        bootstrap.Modal.getOrCreateInstance(modalElement).show();
        try {
            const response = await fetch(mode === 'inn' ? modeSelect.dataset.innUrl : modeSelect.dataset.emailUrl, {
                method: 'POST',
                headers: {'X-CSRFToken': csrf, 'X-Requested-With': 'XMLHttpRequest'},
                body: new URLSearchParams({account}),
                signal: controller.signal,
            });
            if (currentRevision !== revision) return;
            const data = await response.json();
            if (currentRevision !== revision) return;
            if (!response.ok || data.status !== 'success') {
                body.textContent = data.message || 'Не удалось выполнить поиск.';
                return;
            }
            body.innerHTML = data.htmlresponse;
            // Общий обработчик обслуживает и карточки в модальном окне,
            // даже если основная доска ещё не загрузилась.
            if (!document._crmClickHandler) initializeJSPage(document);
            else init_tooltip(body);
        } catch (error) {
            if (currentRevision === revision && error.name !== 'AbortError') {
                body.textContent = 'Не удалось загрузить заказы. Повторите поиск.';
            }
        } finally {
            if (currentRevision === revision) {
                controller = null;
                body.removeAttribute('aria-busy');
            }
        }
    }

    function refreshChangedOrders() {
        if (dirty && lastCsrf !== null && modalElement.classList.contains('show')) {
            search(lastCsrf);
        }
    }

    function orderChanged() {
        if (lastCsrf === null || (!modalElement.classList.contains('show') && !resumeAfterAction)) return;
        dirty = true;
        setTimeout(refreshChangedOrders, 0);
    }

    // Действия штатных карточек открывают общие модальные окна CRM.
    // На время такого действия убираем окно поиска, затем возвращаем результаты.
    document.addEventListener('show.bs.modal', event => {
        if (event.target !== modalElement && modalElement.classList.contains('show')) {
            resumeAfterAction = true;
            bootstrap.Modal.getInstance(modalElement)?.hide();
        }
    });
    document.addEventListener('hidden.bs.modal', event => {
        if (event.target !== modalElement && resumeAfterAction) {
            resumeAfterAction = false;
            bootstrap.Modal.getOrCreateInstance(modalElement).show();
        }
    });
    modalElement.addEventListener('shown.bs.modal', refreshChangedOrders);
    modalElement.addEventListener('hidden.bs.modal', cancel);
    window.CrmAccountSearch = {toggle: changeMode, clear, search, orderChanged, isAccountMode: () => modeSelect.value === 'email' || modeSelect.value === 'inn'};
})();

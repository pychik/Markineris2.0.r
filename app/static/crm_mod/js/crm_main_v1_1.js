function init_tooltip(document){
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(tooltipTriggerEl => {
            bootstrap.Tooltip.getOrCreateInstance(tooltipTriggerEl);
        });
}
function getCrmConfig(document) {
  const el = document.getElementById('crm-config');
  return {
    orderDetailsUrl: el ? el.dataset.orderDetailsUrl : null,
  };
}

async function loadOrderDetails(order, document) {
  let details = order.querySelector('.order__details');
  if (!details) {
    details = document.createElement('div');
    details.className = 'order__details';
    details.dataset.loaded = "0";
    const all = order.querySelector('.order__all') || order;
    // вставим перед footer/roll если надо — но просто prepend ок
    all.prepend(details);
  }

  if (details.dataset.loaded === "1") return;
  if (details.dataset.loading === "1") return;
  details.dataset.loading = "1";

  const { orderDetailsUrl } = getCrmConfig(document);
  const orderId = order.dataset.orderId;

  if (!orderDetailsUrl) {
    details.dataset.loading = "0";
    details.innerHTML = `<div class="text-danger small">Нет crm-config[data-order-details-url]</div>`;
    return;
  }
  if (!orderId) {
    details.dataset.loading = "0";
    details.innerHTML = `<div class="text-danger small">Нет data-order-id у .order</div>`;
    return;
  }

  details.innerHTML = `<div class="text-muted small">Загрузка...</div>`;

  try {
    const src = window.location.pathname; // или pathname+search, если надо
    const resp = await fetch(`${orderDetailsUrl}?order_id=${encodeURIComponent(orderId)}&src=${encodeURIComponent(src)}`, {
      headers: { "X-Requested-With": "XMLHttpRequest" }
    });

    // если вдруг редирект/403 и вернулась HTML-страница — покажем
    const ct = resp.headers.get("content-type") || "";
    if (!ct.includes("application/json")) {
      const text = await resp.text();
      details.innerHTML = `<div class="text-danger small">Не JSON ответ (${resp.status}).</div>`;
      details.dataset.loading = "0";
      return;
    }

    const data = await resp.json();
    if (data.status !== "success") {
      details.innerHTML = `<div class="text-danger small">${data.message || "Ошибка загрузки"}</div>`;
      details.dataset.loading = "0";
      return;
    }

    details.innerHTML = data.html;
    details.dataset.loaded = "1";
    details.dataset.loading = "0";
    init_tooltip(details);
  } catch (e) {
    details.innerHTML = `<div class="text-danger small">Fetch error</div>`;
    details.dataset.loading = "0";
  }
}


function validate_order_reason(inputId, errorId, emptyMessage) {
    const input = document.getElementById(inputId);
    const value = input.value.trim();
    const error = document.getElementById(errorId);
    if (value.length < 3 || value.length > 150) {
        error.textContent = !value ? emptyMessage : (
            value.length < 3 ? 'Введите минимум 3 символа' : 'Введите не более 150 символов');
        error.hidden = false;
        input.classList.add('is-invalid');
        input.setAttribute('aria-invalid', 'true');
        input.focus();
        return null;
    }
    input.classList.remove('is-invalid');
    input.removeAttribute('aria-invalid');
    error.hidden = true;
    return value;
}

function cancel_order(order_idn, o_id, decrement_id, url_text, csrf) {
    document.getElementById("cancel_orderModalLabel").innerHTML = `Вы хотите отменить заказ номер ${order_idn}!`;
    document.getElementById("order_cancel_block").innerHTML = `
        <div class="modal-body text-justify">
            <form id="cancel_order_form" method="post" action="${url_text}" novalidate
                  title="Отменить заказ № ${order_idn}">
                <input type="hidden" name="csrf_token" value="${csrf}"/>
                <label for="cancel_order_comment">Причина отмены заказа!</label>
                <input type="text" minlength="3" maxlength="150" id="cancel_order_comment"
                       name="cancel_order_comment" class="form-control" aria-describedby="cancel_order_error"
                       placeholder="Введите причину отмены" required>
                <div id="cancel_order_error" class="text-danger small mt-1" aria-live="polite" hidden></div>
            </form>
        </div>
        <div class="modal-footer">
            <button type="button" class="btn btn-sm btn-secondary" onclick="clear_cancel_order()" data-bs-dismiss="modal">Отмена</button>
            <button class="btn btn-sm bg-danger text-white mt-1" type="submit" form="cancel_order_form">
                Отправить заказ в отменённые</button>
        </div>`;
    document.getElementById('cancel_order_form').addEventListener('submit', function(event) {
        event.preventDefault();
        provide_cancel_order(url_text, csrf, o_id, decrement_id);
    });
    document.getElementById('cancel_order_comment').addEventListener('input', function() {
        this.classList.remove('is-invalid');
        this.removeAttribute('aria-invalid');
        document.getElementById('cancel_order_error').hidden = true;
    });
    $('#cancel_orderModal').modal('show');
}

function clear_cancel_order() {
    document.getElementById("cancel_orderModalLabel").innerHTML = '';
    document.getElementById("order_cancel_block").innerHTML = '';
}

function provide_cancel_order(url, csrf, o_id, decrement_id) {
    const form = document.getElementById('cancel_order_form');
    const input = document.getElementById('cancel_order_comment');
    if (!form || !input || form.dataset.submitting === 'true') return;

    const comment = validate_order_reason('cancel_order_comment', 'cancel_order_error', 'Напишите причину отмены');
    if (comment === null) return;

    form.dataset.submitting = 'true';
    const button = document.querySelector('[form="cancel_order_form"]');
    button.disabled = true;
    $.ajax({
        url: url,
        headers: {"X-CSRFToken": csrf},
        method: "POST",
        data: {'cancel_order_comment': comment},
        success: function(data) {
            if (data.status === 'success') {
                removeOrder(document.getElementById('cancel_order' + o_id), o_id, decrement_id);
                $('#cancel_orderModal').modal('hide');
                clear_cancel_order();
            }
            make_message(data.message, data.status);
        },
        error: function() {
            const error = document.getElementById('cancel_order_error');
            if (error) {
                error.textContent = 'Не удалось отменить заказ. Обновите страницу и попробуйте снова';
                error.hidden = false;
            }
        },
        complete: function() {
            form.dataset.submitting = 'false';
            button.disabled = false;
        }
    });
}

// url, block, stage, csrf, clicked_block, order_id, order_idn, decrement_id
// document.getElementById('problem_order_form').submit()
function problem_order(url, block, stage, csrf, clicked_block_id, order_id, order_idn, decrement_id){
    document.getElementById("problem_orderModalLabel").innerHTML = `Вы хотите указать проблему в заказе номер ${order_idn}!`
    document.getElementById("order_problem_block").innerHTML = `<div class="modal-body text-justify">
          <form method="post" id="problem_order_form" action="${url}" novalidate
            title="Указать проблему заказа № ${order_idn}">
            <input type="hidden" name="csrf_token" value="${csrf}"/>
            <label style="font_size:14:px">Проблема в заказе!</label>
            <input type="text" minlength="3" maxlength="150" id="problem_order_comment" name="problem_order_comment" class="form-control" aria-describedby="problem_order_error"
                   placeholder="Введите описание проблемы" required>
            <div id="problem_order_error" class="text-danger small mt-1" aria-live="polite" hidden></div>
          </form>
          <div class="modal-footer">
            <button type="button" class="btn btn-sm btn-secondary" onclick="clear_problem_order()" data-bs-dismiss="modal">Отмена</button>
            <button class="btn btn-sm bg-error mt-1" type="submit" form="problem_order_form">
            Отправить заказ в проблемные</button>
          </div>
        </div>`
    document.getElementById('problem_order_form').addEventListener('submit', function(event) {
        event.preventDefault();
        provide_problem_order(url, block, stage, csrf, clicked_block_id, order_id, order_idn, decrement_id);
    });
    document.getElementById('problem_order_comment').addEventListener('input', function() {
        this.classList.remove('is-invalid');
        this.removeAttribute('aria-invalid');
        document.getElementById('problem_order_error').hidden = true;
    });
    $('#problem_orderModal').modal('show')
}

function clear_problem_order(){
    document.getElementById("problem_orderModalLabel").innerHTML = ''
    document.getElementById("order_problem_block").innerHTML = ''
}

function provide_problem_order(url, block, stage, csrf, clicked_block_id, order_id, order_idn, decrement_id){
    const form = document.getElementById('problem_order_form');
    if (!form || form.dataset.submitting === 'true') return;
    const comment = validate_order_reason('problem_order_comment', 'problem_order_error', 'Напишите описание проблемы');
    if (comment !== null) {
        form.dataset.submitting = 'true';
        loadingCircle();
        let category = get_current_category();

        $.ajax({
        url:url,
        method:"POST",
        headers:{"X-CSRFToken": csrf},
        data:{'stage': stage,
              'category': category,
              'problem_order_comment': comment},
        success:function(data)
        {
            // console.log(data);

          if (data.status === 'success') {
               console.log(data);
               removeOrder(document.getElementById(clicked_block_id), order_id, decrement_id);
               make_message(data.message, 'success');
               if(stage>8){return}
               let blockElement = $('#' + block);
               blockElement.html(data);
               $('#' + block + '_quantity').html('(' + data.quantity + ')');
               blockElement.append(data.htmlresponse);
               initializeJSPage(document.getElementById(block));
               blockElement.focus();

               $('#problem_orderModal').modal('hide')
               clear_problem_order();
          }
          else{
              make_message(data.message, data.status);
          }
        },
         error: function() {
            make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
        },
        complete: function() {
            close_Loading_circle();
            delete form.dataset.submitting;
        }
       });

       setTimeout(function() {clear_user_messages();}, 15000);

    }
}

function change_operator(o_id, order_idn, url, csrf){
    var manager_array = '';
    for(var x=0; x<managers_list.length; x++){
        manager_array += `<option value="${managers_list[x][0]}">${managers_list[x][1]}</option>`;
    }

    var oper_form = `<div class="modal-body text-justify">
                                <form method="post" id="change_operator_form" action="${url}"
                                    title="Поменять оператора(менеджера) заказа ${order_idn}">
                                    <input type="hidden" name="csrf_token" value="${csrf}"/>
                                    <label style="font_size:14:px">Выберите оператора из выпадающего списка!</label>
                                    <select class="form-control" id="operator_id" name="operator_id" required>
                                       <option disabled selected value="">Выберите оператора...</option>\` +
                                        ${manager_array} + \`</select>
                                </form>
                            </div>
                            <div class="modal-footer">
                                <button type="button" class="btn btn-sm btn-secondary" onclick="clear_change_operator()" data-bs-dismiss="modal">Отмена</button>
                                <button class="btn btn-sm btn-primary" type="button" onclick="post_change_operator('${url}', '${csrf}', '${o_id}')">Поменять оператора(менеджера заказа)</button>
                            </div>`
    // alert(ob);
    document.getElementById("change_operatorModalLabel").innerHTML = `Вы хотите поменять менеджера в заказе номер ${order_idn}!`
    document.getElementById("change_operator_block").innerHTML = oper_form;


    $('#change_operatorModal').modal('show')
}

function clear_change_operator(){
    document.getElementById("change_operatorModalLabel").innerHTML = ''
    document.getElementById("change_operator_block").innerHTML = ''
}

function post_change_operator(url, csrf, o_id){
    if(document.getElementById('change_operator_form').reportValidity()){
        $.ajax({
        url: url,
        headers: {"X-CSRFToken": csrf},
        method: "POST",
        data: {'operator_id': document.getElementById('operator_id').value},
        success: function (data) {
            // make_message(data.message, data.status);
            // console.log(data);
            if (data.status === 'success') {
                $('#change_operatorModal').modal('hide');
                clear_change_operator();
                // document.getElementById(`managerNameBlock_${o_id}`).innerHTML = data.manager_block;
                filter_category_manager(update_managers_url);
                update_crm_info();
                clear_search_order_res();
            }
            make_message(data.message, data.status);

        },
        error: function () {
            make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
            // close_Loading_circle();
        }
        });

    }
}

function upload_order_input(input_id, selected_filename, o_id, url, csrf) {

    if (!window.FileReader) { // This is VERY unlikely, browser support is near-universal
        console.log("Попробуйте другой браузер! Ваш не поддерживает функционал загрузки файлов.");
        return;
    }
    var input = document.getElementById(input_id);

    if (!input.files) { // This is VERY unlikely, browser support is near-universal
        alert("Попробуйте другой браузер! Ваш не поддерживает функционал загрузки файлов.");
    } else if (!input.files[0]) {
        alert("Please select a file before clicking 'Load'");
    } else {
        var file = input.files[0];
        if (file.size >= OF_MAX_SIZE) {
            let mes = file.name + " весит " + file.size + " байт. Это больше установленного лимита " +  OF_MAX_SIZE

            // clear input file
            input.value = '';
            attach_link(o_id, mes, url, csrf);
        } else {
            $(selected_filename).text($('#' + input_id)[0].files[0].name);
        }
    }
}

function filter_category_manager(url){
    // window.location.href = url + document.getElementById("selectManager").value;
    let category = get_current_category();
    let manager_select = document.getElementById("selectManager");
    let manager_id = manager_select.value;
    removeTooltip(manager_select);
    // Iterate through each element
    update_url_temp = url + '&category=' + category + '&filtered_manager_id=' + manager_id;

    update_crm_info();

}

function attach_link(o_id, mes, url, csrf){
        document.getElementById("attach_linkModalLabel").innerHTML = `${mes} Прикрепить ссылку на файл к заказу ${o_id}?`
        document.getElementById("attach_link_block").innerHTML = `<form id="attach_link_form" method="post" action="${url}"
                                title="Прикрепить ссылку на файл к заказу № ${o_id}"><input type="hidden" name="csrf_token" value="${csrf}"/>
                                <label style="font_size:14:px">Ссылка на файл</label>
                                <input type="text" minlength="5" maxlength="100" id="of_link" name="of_link" class="form-control"
                                       placeholder="Вставьте ссылку на файл" required>
                                </form>`
        $('#attach_linkModal').modal('show')
    }

function clear_attach_link(){
    document.getElementById("cancel_orderModalLabel").innerHTML = ''
    document.getElementById("order_cancel_block").innerHTML = ''

}

function copy_buffer(str, message_block) {
    let tmp = document.createElement('INPUT'), // Создаём новый текстовой input
        focus = document.activeElement; // Получаем ссылку на элемент в фокусе (чтобы не терять фокус)

    tmp.value = str; // Временному input вставляем текст для копирования

    document.body.appendChild(tmp); // Вставляем input в DOM
    tmp.select(); // Выделяем весь текст в input
    document.execCommand('copy'); // Магия! Копирует в буфер выделенный текст (см. команду выше)
    document.body.removeChild(tmp); // Удаляем временный input
    focus.focus(); // Возвращаем фокус туда, где был


    var text = `Текст ${str} скопирован в буфер`;
    // alert(text);
    make_message(text, 'success')
}

function loadingCircle() {

      var overlay = document.getElementById("overlay_loading");
      overlay.style.display = "block";

    }
function close_Loading_circle(){
    var overlay = document.getElementById("overlay_loading");
  overlay.style.display = "";
}

function timer_pad ( val ) { return val > 9 ? val : "0" + val; }

function timing_management(delta, obj_id, min_id, sec_id){
    setInterval( function(){

       if (delta > delta_timer_color*60 && document.getElementById(obj_id).classList.contains('blink_me') !== true){

                    document.getElementById(obj_id).classList.remove('badge-warning');
                    document.getElementById(obj_id).classList.add('bg-error');
                    document.getElementById(obj_id).classList.add('blink_me')

            }
            $(`#${sec_id}`).html(timer_pad(++delta%60));
            $(`#${min_id}`).html(timer_pad(Math.floor(delta/60)));

        }, 1000);

}


function change_external_problem_stage(url, csrf, element_id, executor) {
    $.ajax({
        url: url,
        headers: {"X-CSRFToken": csrf},
        method: "POST",
        data: {'executor': executor},
        success: function (data) {
``            // make_message(data.message, data.status);
            if (data.status === 'success') {
                // update_url_category();
                // update_crm_info();
                 $('#' + element_id).html(data.html_block);

            }
            // make_message(data.message, data.status);
        },
        error: function () {
            make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
            // close_Loading_circle();
        }
    });
}



function clear_user_messages() {
    var allAlerts = document.querySelectorAll('.alert');

    allAlerts.forEach(function (el) {
        el.getElementsByTagName("button")[0].click();
     });
    // $('#alert-message-error').alert('close');
    // $('#alert-message-warning').alert('close');
    // $('#alert-message-success').alert('close');
    // ;
}


function update_crm_info(url){
   if (url) {
       update_url_temp = url;
   }
   if (!update_url_temp) {
       update_url_temp = update_url;
   }

   const boardHost = document.getElementById('update_all_info');
   const boardSequence = boardHost ? Number(boardHost.dataset.boardSequence || 0) + 1 : 0;
   if (boardHost) boardHost.dataset.boardSequence = String(boardSequence);

   $.ajax({
    url:update_url_temp,
    method:"GET",
    success:function(data)
    {
        if (boardHost && Number(boardHost.dataset.boardSequence) !== boardSequence) return;
        if (data.status === 'success') {
            $('#update_all_info').html(data.htmlresponse);
            if (typeof crmApplyBoardSummary === 'function') crmApplyBoardSummary(data);
            initializeJSPage(document);
            make_message('Данные успешно обновлены ', 'success');
            // make_message(msg, data.status);
            // setTimeout(function() {location.reload(true);}, 5000);
        }
        else{
            make_message('Нет карточек заказов. Проверьте категории или оператора!', 'warning');
        }
    },
     error: function() {
        if (boardHost && Number(boardHost.dataset.boardSequence) !== boardSequence) return;
        make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
    }
   });

   setTimeout(function() {clear_user_messages();}, 15000);

}


function update_url_category(){
    let category = get_current_category();
    update_url_temp = update_url + '&category=' + category;
}

function update_category_crm_info(url, category, block, manager_flag){
    const items = document.querySelectorAll('.categories__item');

    var url_proc = url + '&category=' + category;
    if (manager_flag==='1'){
        let manager_id = document.getElementById("selectManager").value;
        url_proc = url + '&category=' + category + '&filtered_manager_id=' + manager_id;
    }
    // Iterate through each element
    items.forEach(item => {
      // Remove the 'categories__item--active' class
      item.classList.remove('categories__item--active');
    });
    block.classList.add('categories__item--active');
    update_url_temp = url_proc;
    update_crm_info();

}

function make_message(message, type) {
    document.getElementById('all_messages').innerHTML = '';
    let title = '';
    let message_image = '';
    let icon_block = ''

    if (type === 'danger') {
        type = 'error';
    }

    if (type === 'error') {
        title = 'Ошибка';
        // message_image = message_icon_error;
        icon_block = `<svg xmlns="http://www.w3.org/2000/svg" width="66" height="66" viewBox="0 0 66 66" fill="none">
                        <path fill-rule="evenodd" clip-rule="evenodd" d="M35.569 8.05446C41.3576 8.41751 46.7845 11.322 50.7642 15.3156C55.4675 20.3984 58 26.5703 58 33.8314C58 39.6403 55.8293 45.0862 52.2113 49.8059C48.5934 54.1626 43.5284 57.4301 37.7397 58.5193C31.9511 59.6084 26.1624 58.8823 21.0973 55.9779C16.0323 53.0734 12.0526 48.7167 9.88182 43.2709C7.71107 37.8251 7.34928 31.6531 9.15823 26.2073C10.9672 20.3984 14.2233 15.6786 19.2884 12.4111C23.9917 9.14363 29.7803 7.6914 35.569 8.05446ZM37.3779 54.8887C42.0812 53.7995 46.4227 51.2581 49.6788 47.2645C52.5731 43.2709 54.3821 38.5512 54.0203 33.4684C54.0203 27.6595 51.8496 21.8506 47.8699 17.857C44.2519 14.2264 39.9105 12.0481 34.8454 11.685C30.1421 11.322 25.077 12.4111 21.0973 15.3156C17.1176 18.22 14.2233 22.2136 12.7761 27.2964C11.329 32.0162 11.329 37.099 13.4997 41.8187C15.6705 46.5384 18.9266 50.169 23.2681 52.7104C27.6096 55.2518 32.6746 55.9779 37.3779 54.8887ZM33.0364 31.6531L41.7194 22.5767L44.2519 25.1181L35.569 34.1945L44.2519 43.2709L41.7194 45.8123L33.0364 36.7359L24.3535 45.8123L21.8209 43.2709L30.5039 34.1945L21.8209 25.1181L24.3535 22.5767L33.0364 31.6531Z" fill="#9C9C9C"/>
                      </svg>`
    } else if (type === 'warning') {
        title = 'Предупреждение';
        message_image = message_icon_warning;
        icon_block = `<img src="${message_image}" alt="" width="66" height="66" class="img-fluid ">`
    } else {
        title = 'Успех';
        message_image = message_icon_success;
        icon_block = `<img src="${message_image}" alt="" width="66" height="66" class="img-fluid ">`
    }
    var block_messages = document.getElementById('all_messages');
    block_messages.insertAdjacentHTML('beforeend', `<div id="alert-message-${type}" class="toast toast-${type}" role="alert" data-bs-delay="30000" aria-live="assertive" aria-atomic="true">
                            <div class="toast-header">
                                <strong class="me-auto fw-bold ">${title}</strong>
                                <button type="button" class="btn-close" data-bs-dismiss="toast" aria-label="Закрыть"></button>
                            </div>
                            <div class="toast-body d-flex align-items-center ">
                                ${icon_block}
                                <p class="mt-2">${message}</p>
                            </div>
                        </div>`);
    show_user_messages()
}


function make_connection_error_message(message) {
    document.getElementById('all_messages').innerHTML = '';
    let title = 'Ошибка соединения!';

    var block_messages = document.getElementById('all_messages');
    block_messages.insertAdjacentHTML('beforeend', `<div id="alert-message-error" class="toast toast-error" role="alert" data-bs-delay="30000" aria-live="assertive" aria-atomic="true">
                            <div class="toast-header">
                                <strong class="me-auto fw-bold ">${title}</strong>
                                <button type="button" class="btn-close" data-bs-dismiss="toast" aria-label="Закрыть"></button>
                            </div>
                            <div class="toast-body d-flex align-items-center ">
                                <p class="mt-2">${message}</p>
                            </div>
                        </div>`);
    show_user_messages()
}


function clear_search_order_res(){
        window.CrmAccountSearch?.clear();
        $('#OrderSearchResult').html('');
    }


function search_crm_order(url, csrf){
    if (window.CrmAccountSearch?.isAccountMode()) {
        window.CrmAccountSearch.search(csrf);
        return;
    }
    // clear_search_order_res();
    let search = document.getElementById('searchOrdertext').value;

    const regex = /^[a-zA-Z0-9]+_[a-zA-Z0-9]+$/;
    let re_check = regex.test(search);
    // console.log(re_check);
    if (search.length < 2 || !re_check){
        make_message('Введите полный номер заказа в формате <b>ЧИСЛО</b>_<b>ЧИСЛО</b>', 'warning');
        return
    }
    // console.log(search);
    $.ajax({
    url:url,
    headers:{"X-CSRFToken": csrf},
    method:"POST",
    data: {'search_order_idn': search},
    success:function(data)
    {
        if (window.CrmAccountSearch?.isAccountMode()
            || document.getElementById('searchOrdertext').value !== search) return;
        // make_message(data.message, data.status);

        // update_crm_info(update_agents_url);
        if (data.status !== 'success'){
            make_message(data.message, data.status);
            return
        }

        $("#OrderSearchResult").html(data);
        $("#OrderSearchResult").append(data.htmlresponse);
        initializeJSPage(document.getElementById('OrderSearchResult'));
    },
     error: function() {
        make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
        // close_Loading_circle();
    }
   });

   setTimeout(function() {clear_user_messages();}, 15000);
}

function get_current_category() {
    // Find the active category item
    const activeItem = document.querySelector('.categories__item--active');

    if (activeItem) {
        // Extract the onclick attribute value
        const onclickValue = activeItem.getAttribute('onclick');

        // Extract the category name from the onclick attribute
        // The onclick attribute value is like: update_category_crm_info(update_url, 'category_name', this)
        // So we need to extract 'category_name'
        const matches = onclickValue.match(/'([^']+)'/);

        if (matches && matches[1]) {
            return matches[1];
        }
    }

    // Return null or a default value if no active category is found
    return 'all';
}

// function decrement_quantity(decrement_block){
//     let quantityElement = document.getElementById(decrement_block);
//         if (quantityElement) {
//             let currentQuantity = parseInt(quantityElement.textContent.replace(/[()]/g, ''));
//             if (!isNaN(currentQuantity) && currentQuantity > 0) {
//                 let newQuantity = currentQuantity - 1;
//                 quantityElement.textContent = `(${newQuantity})`;
//             }
//         }
// }

function decrement_quantity(decrement_id) {

    let quantityElement = document.getElementById(decrement_id);

    if (quantityElement) {
        let currentQuantity = parseInt(quantityElement.textContent.replace(/[()]/g, ''));
        if (!isNaN(currentQuantity) && currentQuantity > 0) {
            let newQuantity = currentQuantity - 1;
            quantityElement.textContent = `(${newQuantity})`;
        }
    }
}

function removeOrder(element, o_id, decrement_id) {
    // Find the closest parent element with the class 'orders__item'
    removeTooltip(element);

    let card_id = "cardCommonBlock_" + o_id;

    let elements = document.querySelectorAll('[id^="' + card_id + '"]');
    elements.forEach(el => {
        if (el) {
            el.remove();
        }
    });
    if (elements.length > 0) {
        decrement_quantity(decrement_id);
    }
    document.getElementById('OrderSearchResult').innerHTML="";
}

function removeTooltip(element){
    var tooltipInstance = bootstrap.Tooltip.getInstance(element);
    if (tooltipInstance) {
        tooltipInstance.hide();
    }
}

// update columns of stages and moves special orders
function update_spec_block_info(url, block, stage, csrf, clicked_block, order_id, order_idn, decrement_id){
   loadingCircle();
   let category = get_current_category();

   $.ajax({
    url:url,
    method:"POST",
    headers:{"X-CSRFToken": csrf},
    data:{'stage': stage,
          'category': category,
          'order_id': order_id},
    success:function(data)
    {
        // console.log(data);

      close_Loading_circle();
      if (data.status === 'success') {
          if (clicked_block){
               // console.log({'orderblock': order_block});
               removeOrder(clicked_block, order_id, decrement_id);
               make_message(data.message, 'success');
               if(stage>8){return}
              }
          let blockElement = $('#' + block);
          blockElement.html(data);
          $('#' + block + '_quantity').html('(' + data.quantity + ')');
          blockElement.append(data.htmlresponse);
          // resetJSPage();
          initializeJSPage(document.getElementById(block));
          blockElement.focus();
          // make_message('Страница обновлена успешно', 'success');
          // make_message(msg, data.status);
          // setTimeout(function() {location.reload(true);}, 5000);
      }
      else{
          make_message(data.message, data.status);
      }
    },
     error: function() {
        close_Loading_circle();
        make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
    }
   });

   setTimeout(function() {clear_user_messages();}, 15000);

}

function init_tooltip(document){
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(tooltipTriggerEl => {
            bootstrap.Tooltip.getOrCreateInstance(tooltipTriggerEl);
        });
}

function getCrmConfig(document) {
  const el = document.getElementById('crm-config');
  return {
    orderDetailsUrl: el ? el.dataset.orderDetailsUrl : null,
  };
}

async function loadOrderDetails(order, document) {
  let details = order.querySelector('.order__details');
  if (!details) {
    details = document.createElement('div');
    details.className = 'order__details';
    details.dataset.loaded = "0";
    const all = order.querySelector('.order__all') || order;
    // вставим перед footer/roll если надо — но просто prepend ок
    all.prepend(details);
  }

  if (details.dataset.loaded === "1") return;
  if (details.dataset.loading === "1") return;
  details.dataset.loading = "1";

  const { orderDetailsUrl } = getCrmConfig(document);
  const orderId = order.dataset.orderId;

  if (!orderDetailsUrl) {
    details.dataset.loading = "0";
    details.innerHTML = `<div class="text-danger small">Нет crm-config[data-order-details-url]</div>`;
    return;
  }
  if (!orderId) {
    details.dataset.loading = "0";
    details.innerHTML = `<div class="text-danger small">Нет data-order-id у .order</div>`;
    return;
  }

  details.innerHTML = `<div class="text-muted small">Загрузка...</div>`;

  try {
    const src = window.location.pathname; // или pathname+search, если надо
    const resp = await fetch(`${orderDetailsUrl}?order_id=${encodeURIComponent(orderId)}&src=${encodeURIComponent(src)}`, {
      headers: { "X-Requested-With": "XMLHttpRequest" }
    });

    // если вдруг редирект/403 и вернулась HTML-страница — покажем
    const ct = resp.headers.get("content-type") || "";
    if (!ct.includes("application/json")) {
      const text = await resp.text();
      details.innerHTML = `<div class="text-danger small">Не JSON ответ (${resp.status}).</div>`;
      details.dataset.loading = "0";
      return;
    }

    const data = await resp.json();
    if (data.status !== "success") {
      details.innerHTML = `<div class="text-danger small">${data.message || "Ошибка загрузки"}</div>`;
      details.dataset.loading = "0";
      return;
    }

    details.innerHTML = data.html;
    details.dataset.loaded = "1";
    details.dataset.loading = "0";
    init_tooltip(details);
  } catch (e) {
    details.innerHTML = `<div class="text-danger small">Fetch error</div>`;
    details.dataset.loading = "0";
  }
}

function initializeJSPage(document) {
  init_tooltip(document);

  if (document._crmClickHandler) {
    document.removeEventListener('click', document._crmClickHandler, true);
  }

  document._crmClickHandler = async function(event) {
    const roll = event.target.closest('.order__roll');
    if (roll) {
      const order = roll.closest('.order');
      if (order) {
        event.stopPropagation();
        order.classList.remove('active');
      }
      return;
    }

    const header = event.target.closest('.order__header');
    if (header) {
      const order = header.closest('.order');
      if (!order) return;

      if (event.target.closest('[onclick]')) return;

      event.stopPropagation();

      const willOpen = !order.classList.contains('active');
      order.classList.toggle('active');

      if (willOpen) {
        await loadOrderDetails(order, document);
      }
      return;
    }

    const order = event.target.closest('.order');
    if (order && !order.classList.contains('active')) {
      if (event.target.closest('[onclick]')) return;

      order.classList.add('active');
      await loadOrderDetails(order, document);
    }
  };

  document.addEventListener('click', document._crmClickHandler, true);
}


function process_attach_file(file_url, link_url, csrf, o_id, order_idn){
    // order{{ n.id }}_file_input', '#order{{ n.id }}_selected_filename', {{ n.id }}, '{{ url_for('crm_d.attach_of_link', manager=n.manager, manager_id=n.manager_id, o_id=n.id) }}', '{{ csrf_token() }}'
    var modal_block = document.getElementById("blockModalFileLinkAttach")
    modal_block.innerHTML = `<div class="modal fade" id="modalFileLink" tabindex="-1" aria-labelledby="Окно выбора менеджера" aria-hidden="true">
        <div class="modal-dialog modal-dialog-centered">
            <div class="modal-content">
                <div class="modal-header ">
                    <h5 class="modal-title " id="attach_file_title">Прикрепите файлы заказа ${order_idn}</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" onclick="document.getElementById('blockModalFileLinkAttach').innerHTML='';"
                     aria-label="Закрыть"></button>
                </div>
                <div class="modal-body">
                    <form id="mainForm">
                        <!-- Переключатель -->
                        <div class="form-check form-switch mb-4">
                            <input class="form-check-input border border-light" type="checkbox" id="modalLinkFileToggleSwitch"
                                   onclick="attach_file_link_toggle();">
                            <span class="form-check-label" for="modalLinkFiletoggleSwitch" id="moadlFileLinkToggleLabel">Прикрепить архив</span>
                        </div>

                        <!-- Группа для загрузки файла -->
                        <div class="mb-3" id="modalFileUploadGroup">
                            <div class="input-group">
                                <button class="btn btn-secondary font-12" type="button" onclick="document.getElementById('order${o_id}_file_input').click();">Выбрать файл...</button>
                                <span id="order${o_id}_attachFileName" class="form-control">Файл не выбран</span>
                                
                                <input type="file" class="form-control" accept=".rar, .zip" id="order${o_id}_file_input" style="display: none;" onchange="attachFileUpdateFileName('${o_id}')"
                                 name="order_file" aria-label="Upload" lang="ru">
                                 
                                <button class="btn btn-outline-warning" type="button" onclick="process_post_attach_file('order${o_id}_file_input', '${file_url}','${csrf}', '${o_id}');">Сохранить</button>
                            </div>

                        </div>

                        <!-- Группа для ввода ссылки -->
                        <div class="mb-3" id="modalLinkInputGroup" style="display: none;">
<!--                            <label for="linkInput" class="form-label">Или прикрепите ссылку</label>-->
                            <div class="input-group">
                                <input type="url" class="form-control" minlength="5" maxlength="100" id="of_link${o_id}" name="of_link" placeholder="Введите ссылку">
                                <button class="btn btn-primary" type="button" onclick="process_post_attach_link('of_link${o_id}', '${link_url}','${csrf}', '${o_id}');">Сохранить</button>
                            </div>
                        </div>
                    </form>
                </div>

                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal" 
                    onclick="document.getElementById('blockModalFileLinkAttach').innerHTML='';">Закрыть</button>
                </div>
            </div>
        </div>
    </div>`
    $('#modalFileLink').modal('show');
}


function check_attach_file(file_input_id) {
    let file_input = document.getElementById(file_input_id);
    if (!file_input.files) { // This is VERY unlikely, browser support is near-universal
        alert("Попробуйте другой браузер! Ваш не поддерживает функционал загрузки файлов.");
    } else if (!file_input.files[0]) {
        alert("Выберите файл для загрузки");
    } else {
        var file = file_input.files[0];
        if (file.size >= OF_MAX_SIZE) {
            let mes = file.name + " весит " + file.size + " байт. Это больше установленного лимита " +  OF_MAX_SIZE

            // clear input file
            file_input.value = '';
            alert(mes);
        }
        else {
            return true
        }
    }
    return false
}

function process_post_attach_file(file_input_id, file_url, csrf, o_id){
    if (check_attach_file(file_input_id)){
        $('#modalFileLink').modal('hide');
        loadingCircle();
        let file_input = document.getElementById(file_input_id);
        let formData = new FormData();
        formData.append('order_file', file_input.files[0]);

        $.ajax({
            url: file_url,
            headers:{"X-CSRFToken": csrf},
            method: "POST",
            data: formData,
            processData: false,  // Don't process the files
            contentType: false,  // Set the content type to false as jQuery will tell the server its a query string request
            success: function(data){
                if (data.status === 'success'){
                    let cardBlocks = document.querySelectorAll(`#cardCommonBlock_${o_id}`);

                    for (let i = 0; i < cardBlocks.length; i++) {
                        let cardFileBlock = cardBlocks[i].querySelector(`#orderFile_${o_id}`);
                        let cardFooterBlock = cardBlocks[i].querySelector(`#footer_card_btns${o_id}`);

                        if (cardFileBlock) {
                            cardFileBlock.innerHTML = data.htmlresponse_file;
                        }
                        if (cardFooterBlock) {
                            cardFooterBlock.innerHTML = data.htmlresponse_footer;
                        }
                        init_tooltip(cardBlocks[i]);
                    }

                    // let cardFileBlock = `#orderFile_${o_id}`;
                    // let cardFooterBlock = `#footer_card_btns${o_id}`;
                    // $(cardFileBlock).html(data);
                    // $(cardFileBlock).append(data.htmlresponse_file);
                    // $(cardFooterBlock).html(data);
                    // $(cardFooterBlock).append(data.htmlresponse_footer);
                    make_message(data.message, 'success')
                    // init_tooltip(document.getElementById(`cardCommonBlock_${o_id}`));
                }
                else{
                    make_message(data.message, 'error');
                }
                document.getElementById('blockModalFileLinkAttach').innerHTML='';
                close_Loading_circle();
            },
            error: function() {
                document.getElementById('blockModalFileLinkAttach').innerHTML='';
                close_Loading_circle();
                make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
            }
        });
    }
}

function attachFileUpdateFileName(o_id) {
        const fileInput = document.getElementById('order' + o_id + '_file_input');
        const fileName = document.getElementById('order'+ o_id + '_attachFileName');

        if (fileInput.files.length > 0) {
            fileName.textContent = fileInput.files[0].name;
        } else {
            fileName.textContent = 'Файл не выбран';
        }
    }

function check_link(link_value, link_block) {
    const minLength = parseInt(link_block.getAttribute('minlength'), 10);
    const maxLength = parseInt(link_block.getAttribute('maxlength'), 10);
    if (link_value.length >= minLength && link_value.length <= maxLength && link_block.checkValidity()) {
        return true;
    } else {
        make_message('Некорректная ссылка', 'warning');
        return false;
    }
}

function process_post_attach_link(link_input_id, link_url, csrf, o_id){
    let link_block = document.getElementById(link_input_id);
    let link_value  =link_block.value;
    if (check_link(link_value, link_block)){
        $('#modalFileLink').modal('hide');
        loadingCircle();
        $.ajax({
            url: link_url,
            headers:{"X-CSRFToken": csrf},
            method: "POST",
            data: {'of_link': link_value},
            success: function(data){
                if (data.status === 'success'){
                    let cardBlocks = document.querySelectorAll(`#cardCommonBlock_${o_id}`);

                    for (let i = 0; i < cardBlocks.length; i++) {
                        let cardFileBlock = cardBlocks[i].querySelector(`#orderFile_${o_id}`);
                        let cardFooterBlock = cardBlocks[i].querySelector(`#footer_card_btns${o_id}`);
                        if (cardFileBlock) {
                            cardFileBlock.innerHTML = data.htmlresponse_file;
                        }
                        if (cardFooterBlock) {
                            cardFooterBlock.innerHTML = data.htmlresponse_footer;
                        }
                        init_tooltip(cardBlocks[i]);
                    }

                    // let cardFileBlock = `#orderFile_${o_id}`;
                    // let cardFooterBlock = `#footer_card_btns${o_id}`;
                    // $(cardFileBlock).html(data);
                    // $(cardFileBlock).append(data.htmlresponse_file);
                    // $(cardFooterBlock).html(data);
                    // $(cardFooterBlock).append(data.htmlresponse_footer);
                    make_message(data.message, 'success')
                    // init_tooltip(document.getElementById(`cardCommonBlock_${o_id}`));
                }
                else{
                    make_message(data.message, 'error');
                }
                document.getElementById('blockModalFileLinkAttach').innerHTML='';
                close_Loading_circle();
            },
            error: function() {
                document.getElementById('blockModalFileLinkAttach').innerHTML='';
                close_Loading_circle();
                make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
            }
        });
    }
    else{
        $('#modalFileLink').modal('hide');
    }
}

function process_post_delete_file(url, csrf, o_id){
    loadingCircle();
    $.ajax({
        url: url,
        headers:{"X-CSRFToken": csrf},
        method: "POST",
        data: {},
        success: function(data) {
            if (data.status === 'success'){
                let cardBlocks = document.querySelectorAll(`#cardCommonBlock_${o_id}`);
                    for (let i = 0; i < cardBlocks.length; i++) {
                        let cardFileBlock = cardBlocks[i].querySelector(`#orderFile_${o_id}`);
                        let cardFooterBlock = cardBlocks[i].querySelector(`#footer_card_btns${o_id}`);
                        if (cardFileBlock) {
                            cardFileBlock.innerHTML = data.htmlresponse_file;
                        }
                        if (cardFooterBlock) {
                            cardFooterBlock.innerHTML = data.htmlresponse_footer;
                        }
                        init_tooltip(cardBlocks[i]);
                    }
                make_message(data.message, 'success')
                // init_tooltip(document.getElementById(`cardCommonBlock_${o_id}`));
            }
            else{
                make_message(data.message, 'error');
            }
            document.getElementById('blockModalFileLinkAttach').innerHTML='';
            close_Loading_circle();
        },
        error: function() {
            document.getElementById('blockModalFileLinkAttach').innerHTML='';
            close_Loading_circle();
            make_message('Ошибка CSRF. Обновите страницу и попробуйте снова', 'danger');
        }
    });
}

function attach_file_link_toggle(){
    // Переключение между элементами
        var switcher = document.getElementById("modalLinkFileToggleSwitch");
        var fileUploadGroup = document.getElementById('modalFileUploadGroup');
        var linkInputGroup = document.getElementById('modalLinkInputGroup');
        var toggleLabel = document.getElementById('moadlFileLinkToggleLabel');

        if (switcher.checked) {
            fileUploadGroup.style.display = 'none';
            linkInputGroup.style.display = 'block';
            toggleLabel.textContent = 'Прикрепить ссылку';
            switcher.classList.add('bg-light'); // Добавление фона bg-info
        } else {
            fileUploadGroup.style.display = 'block';
            linkInputGroup.style.display = 'none';
            toggleLabel.textContent = 'Прикрепить архив';
            switcher.classList.remove('bg-light'); // Удаление фона bg-info
        }

}


function get_crm_operator_report_page() {
    return $('#crm_operator_reports_page');
}

function get_active_crm_operator_report_key() {
    return get_crm_operator_report_page().attr('data-active-report') || 'avg_processing';
}

function get_crm_operator_report_month_limit(reportKey) {
    const configuredLimits = window.CRM_OPERATOR_REPORT_MONTH_LIMITS || {};
    const configuredLimit = parseInt(configuredLimits[reportKey], 10);
    if (configuredLimit) {
        return configuredLimit;
    }
    if (reportKey === 'full_metrics') {
        return 12;
    }
    return reportKey === 'daily_category' ? 1 : 4;
}

function get_crm_operator_report_min_date() {
    const configuredMinDate = window.CRM_OPERATOR_REPORT_MIN_DATE;
    if (configuredMinDate instanceof Date && !isNaN(configuredMinDate.getTime())) {
        return configuredMinDate;
    }
    if (typeof configuredMinDate === 'string') {
        const parsedMinDate = parse_avg_order_processing_time_rpt_date(configuredMinDate);
        if (parsedMinDate) {
            return parsedMinDate;
        }
    }
    return new Date(2022, 0, 1);
}

function get_crm_operator_report_min_date_label() {
    return window.CRM_OPERATOR_REPORT_MIN_DATE_LABEL || '01.01.2022';
}

function set_crm_operator_report_dates(dateFrom, dateTo) {
    const dateFromInput = $('#date_from');
    const dateToInput = $('#date_to');
    dateFromInput.datepicker('option', 'maxDate', dateTo);
    dateToInput.datepicker('option', 'minDate', dateFrom);
    dateFromInput.datepicker('setDate', dateFrom).trigger('change');
    dateToInput.datepicker('setDate', dateTo).trigger('change');
    update_crm_operator_month_picker_active();
}

function get_crm_report_month_range(year, monthIndex) {
    const now = new Date();
    const minDate = get_crm_operator_report_min_date();
    let dateFrom = new Date(year, monthIndex, 1);
    let dateTo = new Date(year, monthIndex + 1, 0);

    if (dateFrom < minDate) {
        dateFrom = new Date(minDate.getTime());
    }
    if (dateTo > now) {
        dateTo = now;
    }
    return {dateFrom: dateFrom, dateTo: dateTo};
}

function render_crm_operator_month_picker(year) {
    const picker = $('#crm_report_month_picker');
    if (!picker.length) {
        return;
    }

    const monthNames = ($.datepicker.regional.ru && $.datepicker.regional.ru.monthNamesShort) || [
        'Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн',
        'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек'
    ];
    const now = new Date();
    const minDate = get_crm_operator_report_min_date();
    const minYear = minDate.getFullYear();
    const currentYear = now.getFullYear();

    year = Math.min(Math.max(parseInt(year, 10) || currentYear, minYear), currentYear);
    picker.attr('data-year', year);
    $('#crm_report_month_year').text(year);
    $('#crm_report_month_prev').prop('disabled', year <= minYear);
    $('#crm_report_month_next').prop('disabled', year >= currentYear);
    picker.empty();

    monthNames.forEach(function(monthName, monthIndex) {
        const monthStart = new Date(year, monthIndex, 1);
        const monthEnd = new Date(year, monthIndex + 1, 0);
        const isFutureMonth = monthStart > now;
        const isBeforeMinMonth = monthEnd < minDate;
        const btn = $('<button type="button" class="btn btn-outline-secondary btn-sm crm-report-month-picker__btn"></button>');
        btn.text(monthName);
        btn.attr('data-month', monthIndex);
        btn.prop('disabled', isFutureMonth || isBeforeMinMonth);
        picker.append(btn);
    });

    update_crm_operator_month_picker_active();
}

function update_crm_operator_month_picker_active() {
    const dateFrom = parse_avg_order_processing_time_rpt_date($('#date_from').val());
    const pickerYear = parseInt($('#crm_report_month_picker').attr('data-year'), 10);

    $('.crm-report-month-picker__btn').removeClass('active');
    if (!dateFrom || dateFrom.getFullYear() !== pickerYear) {
        return;
    }

    $('.crm-report-month-picker__btn[data-month="' + dateFrom.getMonth() + '"]').addClass('active');
}

function get_crm_operator_default_manager_id() {
    return get_crm_operator_report_page().attr('data-default-manager-id') || '';
}

function get_crm_operator_selected_manager_name() {
    let selected = $('#manager_filter option:selected');
    return selected.data('manager-name') || selected.text() || '';
}

function ensure_crm_daily_report_manager(reportKey) {
    if (reportKey !== 'daily_category') {
        return;
    }
    let managerSelect = $('#manager_filter');
    if (managerSelect.val()) {
        return;
    }
    let defaultManagerId = get_crm_operator_default_manager_id();
    if (defaultManagerId) {
        managerSelect.val(defaultManagerId).trigger('change');
    }
}

function get_crm_operator_report_table_target(reportKey) {
    const targets = {
        avg_processing: '#avg_order_processing_time_table',
        operator_category: '#operator_category_table',
        daily_category: '#daily_category_table'
    };
    return targets[reportKey] || targets.avg_processing;
}

function get_crm_operator_report_url(reportKey, mode) {
    const attrs = {
        avg_processing: {
            table: 'data-avg-processing-table-url',
            download: 'data-avg-processing-download-url'
        },
        operator_category: {
            table: 'data-operator-category-table-url',
            download: 'data-operator-category-download-url'
        },
        daily_category: {
            table: 'data-daily-category-table-url',
            download: 'data-daily-category-download-url'
        },
        full_metrics: {
            download: 'data-full-metrics-download-url'
        }
    };
    const attrName = attrs[reportKey] && attrs[reportKey][mode];
    return attrName ? get_crm_operator_report_page().attr(attrName) : null;
}

$(document).on('shown.bs.tab', '.crm-operator-report-tab', function () {
    const reportKey = $(this).data('report-key');
    get_crm_operator_report_page().attr('data-active-report', reportKey);
    ensure_crm_daily_report_manager(reportKey);
});

$(document).on('click', '.crm-report-month-picker__btn', function (event) {
    event.preventDefault();
    event.stopPropagation();
    const monthIndex = parseInt($(this).attr('data-month'), 10);
    const year = parseInt($('#crm_report_month_picker').attr('data-year'), 10);
    const range = get_crm_report_month_range(year, monthIndex);
    set_crm_operator_report_dates(range.dateFrom, range.dateTo);
});

$(document).on('click', '#crm_report_month_prev', function () {
    if ($(this).prop('disabled')) {
        return;
    }
    const picker = $('#crm_report_month_picker');
    render_crm_operator_month_picker(parseInt(picker.attr('data-year'), 10) - 1);
});

$(document).on('click', '#crm_report_month_next', function () {
    if ($(this).prop('disabled')) {
        return;
    }
    const picker = $('#crm_report_month_picker');
    render_crm_operator_month_picker(parseInt(picker.attr('data-year'), 10) + 1);
});

$(function () {
    const picker = $('#crm_report_month_picker');
    if (picker.length) {
        render_crm_operator_month_picker(picker.attr('data-year'));
    }
    $('#date_from, #date_to').on('change', update_crm_operator_month_picker_active);
});

function refresh_crm_operator_report() {
    const reportKey = get_active_crm_operator_report_key();
    if (reportKey === 'full_metrics') {
        make_message('Для отчета с полными метриками доступно только скачивание файла', 'warning');
        return;
    }
    ensure_crm_daily_report_manager(reportKey);
    bck_crm_operator_report(reportKey, get_crm_operator_report_url(reportKey, 'table'));
}

function download_crm_operator_report(csrf) {
    const reportKey = get_active_crm_operator_report_key();
    ensure_crm_daily_report_manager(reportKey);
    download_crm_operator_report_file(reportKey, get_crm_operator_report_url(reportKey, 'download'), csrf);
}

function bck_crm_operator_report(reportKey, url) {
    let sort_mode = $('input[name="sort_type"]:checked').val();
    let date_from = $('#date_from').val();
    let date_to = $('#date_to').val();
    let manager = $('#manager_filter').val();

    if (!validate_avg_order_processing_time_rpt_dates(date_from, date_to, get_crm_operator_report_month_limit(reportKey))) {
        return;
    }

    loadingCircle();
    $.ajax({
        url: url,
        method: "GET",
        data: {
            date_from: date_from,
            date_to: date_to,
            sort_type: sort_mode,
            manager: manager,
        },
        success: function (data) {
            $(get_crm_operator_report_table_target(reportKey)).html(data.htmlresponse);
        },
        error: function(xhr, status, error) {
            show_crm_operator_report_ajax_error(xhr);
            console.error('Error:', error);
        },
        complete: function() {
            close_Loading_circle();
        }
    });
}

function bck_avg_order_processing_time_rpt(url) {
    bck_crm_operator_report('avg_processing', url);
}

function download_crm_operator_report_file(reportKey, url, csrf) {
    let sort_mode = $('input[name="sort_type"]:checked').val();
    let date_from = $('#date_from').val();
    let date_to = $('#date_to').val();
    let manager = $('#manager_filter').val();

    if (!validate_avg_order_processing_time_rpt_dates(date_from, date_to, get_crm_operator_report_month_limit(reportKey))) {
        return;
    }

    loadingCircle();
    $.ajax({
        url: url,
        headers: { "X-CSRFToken": csrf },
        method: "POST",
        data: {date_from: date_from,
            date_to: date_to,
            sort_type: sort_mode,
            manager: manager,
    },
        xhrFields: {
            responseType: 'blob' // Set response type to blob
        },

        success: function(response, status, xhr) {
            if (xhr.status === 200) {
                var blob = new Blob([response], { type: xhr.getResponseHeader('Content-Type') || 'application/octet-stream' });
                var link = document.createElement('a');

                var dataName = xhr.getResponseHeader('data_file_name');

                link.href = window.URL.createObjectURL(blob);
                // console.log()
                link.download = decodeURIComponent(dataName) || 'отчет_операторов.xlsx'; //
                link.click();
            } else {
                // Handle other status codes
                console.error('Error:', xhr.status);
            }
        },
        error: function(xhr, status, error) {
            // Error handling
            show_crm_operator_report_ajax_error(xhr);
            console.error('Error:', error);
        },
        complete: function() {
            close_Loading_circle();
        }
    });

}

function show_crm_operator_report_ajax_error(xhr) {
    if (xhr && xhr.responseJSON && xhr.responseJSON.message) {
        make_message(xhr.responseJSON.message, 'warning');
        return;
    }
    if (xhr && xhr.response instanceof Blob) {
        xhr.response.text().then(function (text) {
            try {
                const data = JSON.parse(text);
                make_message(data.message || 'Ошибка формирования отчета', 'warning');
            } catch (e) {
                make_message('Ошибка формирования отчета', 'warning');
            }
        });
        return;
    }
    make_message('Ошибка формирования отчета', 'warning');
}

function parse_avg_order_processing_time_rpt_date(dateText) {
    let parts = dateText.split('.');
    if (parts.length !== 3) {
        return null;
    }
    let day = parseInt(parts[0], 10);
    let month = parseInt(parts[1], 10) - 1;
    let year = parseInt(parts[2], 10);
    let date = new Date(year, month, day);
    if (date.getFullYear() !== year || date.getMonth() !== month || date.getDate() !== day) {
        return null;
    }
    return date;
}

function add_months_avg_order_processing_time_rpt(date, months) {
    let result = new Date(date.getTime());
    let day = result.getDate();
    result.setMonth(result.getMonth() + months);
    if (result.getDate() !== day) {
        result.setDate(0);
    }
    return result;
}

function validate_avg_order_processing_time_rpt_dates(date_from, date_to, maxMonths) {
    maxMonths = maxMonths || 4;
    let dateFrom = parse_avg_order_processing_time_rpt_date(date_from);
    let dateTo = parse_avg_order_processing_time_rpt_date(date_to);
    const minDate = get_crm_operator_report_min_date();
    const minDateLabel = get_crm_operator_report_min_date_label();

    if (!dateFrom || !dateTo) {
        make_message('Выберите корректный период отчета', 'warning');
        return false;
    }
    if (dateFrom < minDate || dateTo < minDate) {
        make_message('Период отчета не может быть раньше ' + minDateLabel, 'warning');
        return false;
    }
    if (dateFrom > dateTo) {
        make_message('Дата "C" не может быть больше даты "По"', 'warning');
        return false;
    }
    if (dateTo > add_months_avg_order_processing_time_rpt(dateFrom, maxMonths)) {
        make_message('Максимальный диапазон отчета - ' + maxMonths + ' мес.', 'warning');
        return false;
    }
    return true;
}

function loadOrderCompanyOperatorModal(order_id) {
  const url = LOAD_ORDER_PROCESS_INFO_URL + '?order_id=' + order_id;

  fetch(url, {
    method: "GET",
    headers: {
      "Accept": "application/json"
    }
  })
  .then(res => {
    if (res.status === 403) throw new Error("csrf");
    if (!res.ok) throw new Error("general");
    return res.json();
  })
  .then(data => {
    if (data.status === "success") {
      // Удаляем старую модалку (если вдруг осталась)
      const existing = document.getElementById("modal-process-order");
      if (existing) {existing.remove();}

      // Вставляем HTML модалки в DOM
      document.body.insertAdjacentHTML("beforeend", data.htmlresponse);

      // Инициализируем и показываем модалку через Bootstrap 5 API
      const modalEl = document.getElementById("modal-process-order");
      const modal = new bootstrap.Modal(modalEl);

      modal.show()    ;

      // console.log("Модалка успешно загружена для заказа", order_id);
    } else {
      make_message(data.message || "Не удалось получить данные.", "warning");
    }
  })
  .catch(err => {
    if (err.message === "csrf") {
      make_message("Обновите страницу", "danger");
    } else {
      make_message("Проверьте подключение к интернету или обратитесь к администратору", "warning");
    }
  });
}

function closeOrderCompanyOperatorModal() {
  const modalEl = document.getElementById('modal-process-order');
  if (!modalEl) return;

  // Снять фокус с активного элемента — это устраняет warning
  if (document.activeElement && modalEl.contains(document.activeElement)) {
    document.activeElement.blur();
  }

  const modal = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);
  modal.hide();
}

function submitOrderCompanyOperatorForm() {
  const modalEl = document.getElementById("modal-process-order");
  if (!modalEl || modalEl.dataset.saving === "1") return;
  const saveButton = modalEl.querySelector("#order-process-save-button");
  if (saveButton?.disabled) return;
  const errorEl = modalEl.querySelector("#order-process-save-error");
  if (errorEl) {
    errorEl.textContent = "";
    errorEl.classList.add("d-none");
  }

  function showSaveError(message) {
    if (errorEl) {
      errorEl.textContent = message;
      errorEl.classList.remove("d-none");
    }
    make_message(message, "danger");
  }

  const orderId = modalEl.dataset.orderId; // важно: data-order-id должен быть задан
  const isPcOrder = modalEl.dataset.pcOrder === "1";
  const csrfToken = document.getElementById("csrf_token")?.value;

  let payload = {
    order_id: orderId
  };

  if (isPcOrder) {
    const rows = Array.from(modalEl.querySelectorAll("[data-pc-upd-row]"));
    const companiesUpd = rows.map(row => ({
      company: row.querySelector("[data-pc-company]")?.value || "",
      upd_number: row.querySelector("[data-pc-upd-input]")?.value || ""
    }));

    if (!companiesUpd.length || companiesUpd.some(row => !row.company || !row.upd_number.trim())) {
      showSaveError("Заполните УПД по всем компаниям заказа");
      return;
    }

    payload.companies_upd = companiesUpd;
  } else {
    const company = document.getElementById("companySelect")?.value;
    const updNumber = document.getElementById("updInput")?.value;

    if (!company || !updNumber) {
      showSaveError("Заполните все поля");
      return;
    }

    payload.company = company;
    payload.upd_number = updNumber;
  }

  modalEl.dataset.saving = "1";
  if (saveButton) saveButton.disabled = true;
  loadingCircle();
  fetch( UPDATE_ORDER_PROCESS_INFO_URL, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken
    },
    body: JSON.stringify(payload)
  })
  .then(async res => ({ ok: res.ok, data: await res.json().catch(() => ({})) }))
  .then(({ ok, data }) => {
    if (ok && data.status === "success") {
      make_message(data.message, "success");
      closeOrderCompanyOperatorModal();
      const iconSelector = `#cardCommonBlock_${orderId} [data-role="upd-icon"]`;
      const iconEl = document.querySelector(iconSelector);

      if (iconEl) {
          iconEl.classList.remove("mred");
          iconEl.classList.add("active");

          if (data.processing_info) {
            iconEl.setAttribute("data-bs-title", data.processing_info);
          }

          // Обновим tooltip (если Bootstrap 5)
          const tooltipInstance = bootstrap.Tooltip.getInstance(iconEl);
          if (tooltipInstance) {
            tooltipInstance.setContent({ '.tooltip-inner': data.processing_info });
          } else {
            new bootstrap.Tooltip(iconEl);
          }
      }

    } else {
      showSaveError(data.message || "Ошибка при сохранении");
    }
  })
  .catch(err => {
    showSaveError("Сервер не отвечает. Повторите позже.");
    console.error(err);
  })
  .finally(() => {
    close_Loading_circle();
    modalEl.dataset.saving = "0";
    if (saveButton) saveButton.disabled = false;
  });
}

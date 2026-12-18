function childrenModeUnavailable() {
    const subcategory = document.getElementById('is_children')?.dataset?.childrenSubcategory;
    const unavailableTypes = {
        common: ['МАЙКА'],
        underwear: ['БОКСЕРЫ', 'БОКСЕРЫ КЛАССИЧЕСКИЕ', 'БОКСЕРЫ ОБЛЕГАЮЩИЕ', 'БОКСЕРЫ СВОБОДНЫЕ', 'КАЛЬСОНЫ'],
    };
    const type = (document.getElementById('type')?.value || '').replace(/--/g, '').trim().toUpperCase();
    return (unavailableTypes[subcategory] || []).includes(type);
}

// A disabled select is not submitted, so keep its value in a hidden input.
function syncChildrenGender() {
    const toggle = document.getElementById('is_children');
    const select = document.getElementById('gender');
    if (!toggle || !select) return;
    const unavailable = childrenModeUnavailable();
    const control = document.getElementById('children_mode_control');
    if (control) {
        control.hidden = unavailable;
        toggle.disabled = unavailable;
    }
    if (unavailable) {
        toggle.checked = false;
        toggle.classList.toggle('bg-warning', false);
        toggle.classList.toggle('border-warning', false);
    }
    let hidden = document.getElementById('children_gender_value');
    if (toggle.checked) {
        const values = Array.from(select.options).map(option => option.value);
        select.value = values.includes('Без указания пола') ? 'Без указания пола' : '';
        select.disabled = true;
        if (!hidden) {
            hidden = document.createElement('input');
            hidden.type = 'hidden';
            hidden.id = 'children_gender_value';
            hidden.name = 'gender';
            select.after(hidden);
        }
        hidden.value = select.value;
    } else if (hidden) {
        select.disabled = false;
        hidden.remove();
    }
    if (window.$) $('#gender').trigger('change.select2');
}

function clothesChildrenChanged() {
    const toggle = document.getElementById('is_children');
    toggle.classList.toggle('bg-warning', toggle.checked);
    toggle.classList.toggle('border-warning', toggle.checked);
    const before = document.getElementById('gender').value;
    syncChildrenGender();
    if (before !== document.getElementById('gender').value && typeof clear_tnved_input === 'function') {
        clear_tnved_input();
    }
}

document.addEventListener('DOMContentLoaded', function () {
    syncChildrenGender();
    if (window.$) {
        $('#type').on('change.childrenGender', syncChildrenGender);
    } else {
        document.getElementById('type')?.addEventListener('change', syncChildrenGender);
    }
});

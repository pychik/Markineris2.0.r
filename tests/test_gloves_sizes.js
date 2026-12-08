const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

for (const file of ['app/static/main_v2/js/categories/clothes.js', 'app/static/product_cards/users/clothes.js']) {
    const source = fs.readFileSync(file, 'utf8');
    const dictionaries = {'РОССИЯ': ['0', '10', '12'], 'ОБХВАТ ЛАДОНИ': ['8', '10', '30'], 'МЕЖДУНАРОДНЫЙ': ['S']};
    function item(kind) {
        let quantityText = '1';
        const quantityNode = {get textContent() {return quantityText;}, set textContent(value) {quantityText = String(value);}};
        const values = {'#size_info': {textContent: '10'}, '#size_type_info': {textContent: kind},
            '#quantity_info': quantityNode, 'input[name="quantity"]': {value: '1'}};
        return {removed: false, querySelector: key => values[key], remove() {this.removed = true;}};
    }
    const russian = item('РОССИЯ');
    const palm = item('ОБХВАТ ЛАДОНИ');
    const international = item('МЕЖДУНАРОДНЫЙ');
    let selected = [];
    function input(kind, quantity) {
        return {value: String(quantity), getAttribute: key => ({'data-size': '10', 'data-size-type': kind}[key])};
    }
    const context = {
        clothes_types_sizes_dict: dictionaries, special_clothes_sizes: ['ONE SIZE', 'ЕДИНЫЙ РАЗМЕР'],
        clothesAccordionId: kind => kind.replaceAll(' ', '_'), setClothes() {},
        document: {
            getElementById: () => ({querySelectorAll: () => [russian, palm, international]}),
            querySelectorAll: () => selected,
        },
    };
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function clothesSizeKey('), source.indexOf('function chooseSizeClothes(')), context);
    vm.runInContext(source.slice(source.indexOf('function updateSizesQuantityBlock()'), source.indexOf('function subcategory_size_add(')), context);
    assert.notEqual(context.clothesSizeInputId('10', 'РОССИЯ'), context.clothesSizeInputId('10', 'ОБХВАТ ЛАДОНИ'));
    selected = [input('РОССИЯ', 2), input('ОБХВАТ ЛАДОНИ', 3)];
    context.updateSizesQuantityBlock();
    assert.equal(Number(russian.querySelector('#quantity_info').textContent), 2);
    assert.equal(Number(palm.querySelector('#quantity_info').textContent), 3);
    assert.equal(russian.removed, false);
    assert.equal(palm.removed, false);
    selected = [input('РОССИЯ', 4)];
    context.updateSizesQuantityBlock();
    assert.equal(russian.removed, false);
    assert.equal(palm.removed, true);
    assert.equal(international.removed, false, "free international size must survive changes to numeric sizes");
    vm.runInContext(source.slice(source.indexOf('function subcategory_size_add('), source.indexOf('function clear_clothesSizes_modal(')), context);
    // Reject fractions in both numeric types before adding anything to the DOM.
    for (const kind of ['РОССИЯ', 'ОБХВАТ ЛАДОНИ']) {
        for (const value of ['10.5', '10,5', '10 см']) {
            const error = {textContent: ''};
            context.document.getElementById = id => id.startsWith('subcategorySizeError') ? error :
                {value, addEventListener() {}};
            context.subcategory_size_add(kind);
            assert.match(error.textContent, /целое число/);
        }
    }
    // Other subcategories retain their existing key behavior.
    delete dictionaries['ОБХВАТ ЛАДОНИ'];
    assert.equal(context.clothesSizeKey('42', 'РОССИЯ'), '42');
}
console.log('OK: equal glove sizes with different types update and remove independently in both forms');

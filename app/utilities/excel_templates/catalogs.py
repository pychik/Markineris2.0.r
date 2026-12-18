"""Use the same dictionaries as the order upload validators."""

from config import settings
from tezaurus.runtime_catalogs import (
    get_all_countries, get_colors, get_rd_countries, get_clothes_tnved_types,
    get_clothes_tnved_genders, get_clothes_tnved_pairs,
)
from utilities.categories_data.accessories_data import (
    HATS_TYPES, GLOVES_TYPES, SHAWLS_TYPES,
    HATS_TNVED_DICT, GLOVES_TNVED_DICT, SHAWLS_TNVED_DICT,
)
from utilities.categories_data.swimming_accessories_data import (
    SWIMMING_ACCESSORIES_TYPES, SWIMMING_ACCESSORIES_TNVED_DICT,
)

from .renderer import Reference, TemplateCatalogs


def _reference(key, title, columns, ref_column, values):
    values = tuple(dict.fromkeys(str(value) for value in values))
    return Reference(key, title, tuple(columns), ref_column, values)


def _local_tnved_rows(mapping):
    return tuple((name, '', str(code), description)
                 for name, (_, pairs) in mapping.items() for code, description in pairs)


def _plain_codes(codes):
    return tuple(('', '', str(code), '') for code in dict.fromkeys(codes))


def get_template_catalogs(key: str) -> TemplateCatalogs:
    colors = get_colors()
    countries = get_all_countries()
    rd_types = settings.RD_TYPES
    if key == 'shoes':
        references = (
            _reference('types', 'Вид обуви', ('F',), 'B', settings.Shoes.TYPES),
            _reference('colors', 'Цвет', ('G',), 'B', colors),
            _reference('sizes', 'Размер в штихмассовой системе', ('H',), 'B', settings.Shoes.SIZES_ALL),
            _reference('materials', 'Материал верха и подкладки', ('I', 'J'), 'B', settings.Shoes.MATERIALS_UP_LINEN),
            _reference('bottom', 'Материал подошвы', ('K',), 'B', settings.Shoes.MATERIALS_BOTTOM),
            _reference('genders', 'Пол', ('O',), 'B', settings.Shoes.GENDERS),
            _reference('countries', 'Страна', ('T',), 'B', countries),
            _reference('rd', 'Тип разрешительной документации', ('U',), 'B', rd_types),
        )
        tnved = _plain_codes(settings.Shoes.TNVEDS_ALL)
    elif key == 'linen':
        references = (
            _reference('types', 'Вид товара', ('F',), 'D', settings.Linen.TYPES_UPLOAD),
            _reference('colors', 'Цвет', ('G',), 'E', colors),
            _reference('ages', 'Возраст потребителя', ('H',), 'F', settings.Linen.CUSTOMER_AGES),
            _reference('textiles', 'Тип текстиля', ('I',), 'G', settings.Linen.TEXTILE_TYPES),
            _reference('countries', 'Страна', ('O',), 'H', countries),
            _reference('rd', 'Тип разрешительной документации', ('P',), 'I', rd_types),
        )
        tnved = _plain_codes(settings.Linen.TNVED_ALL)
    elif key == 'parfum':
        references = (
            _reference('volumes', 'Единица объёма', ('D',), 'E', settings.Parfum.VOLUMES),
            _reference('packages', 'Тип упаковки', ('F',), 'F', settings.Parfum.PACKAGE_TYPES),
            _reference('materials', 'Материал упаковки', ('G',), 'G', settings.Parfum.MATERIAL_PACKAGES),
            _reference('types', 'Тип парфюмерии', ('H',), 'H', settings.Parfum.TYPES),
            _reference('countries', 'Страна', ('K',), 'I', countries),
            _reference('rd', 'Тип разрешительной документации', ('L',), 'J', rd_types),
        )
        tnved = _plain_codes(settings.Parfum.TNVED_CODE)
    else:
        references, tnved = _clothes_catalogs(key, colors, countries, rd_types)
    # The second historical example has no RD. Choose a country that is valid
    # without client-supplied documents, using the same rule as the importer.
    category = key if key in ('shoes', 'linen', 'parfum') else 'clothes'
    country_column = {'shoes': 'T', 'linen': 'O', 'parfum': 'K'}.get(key, 'N')
    allowed_countries = get_rd_countries(category)
    examples = []
    if allowed_countries:
        examples.append((f'{country_column}8', allowed_countries[0]))
    if key == 'socks':
        socks_code = settings.Socks.SOCKS_TNVED_DICT['НОСКИ'][0][0]
        hydro_code = settings.Socks.SOCKS_TNVED_DICT['ГИДРОНОСКИ'][0][0]
        examples.extend((('F7', 'НОСКИ'), ('H7', 'Без указания пола'), ('J7', '18'), ('L7', socks_code), ('S7', 'Да'),
                         ('F8', 'ГИДРОНОСКИ'), ('J8', '25'), ('L8', hydro_code), ('S8', 'Нет')))
    elif key == 'parfum':
        types = next(reference.values for reference in references if reference.key == 'types')
        if len(types) >= 2:
            examples.extend((('H7', types[0]), ('H8', types[1])))
    return TemplateCatalogs(tuple(references), tuple(tnved), tuple(examples))


def _clothes_catalogs(key, colors, countries, rd_types):
    local = {
        'swimming_accessories': (SWIMMING_ACCESSORIES_TYPES, SWIMMING_ACCESSORIES_TNVED_DICT),
        'hats': (HATS_TYPES, HATS_TNVED_DICT),
        'gloves': (GLOVES_TYPES, GLOVES_TNVED_DICT),
        'shawls': (SHAWLS_TYPES, SHAWLS_TNVED_DICT),
        'socks': (settings.Socks.TYPES, settings.Socks.SOCKS_TNVED_DICT),
    }
    if key in ('clothes', 'underwear'):
        subcategory = 'common' if key == 'clothes' else key
        types = get_clothes_tnved_types(subcategory)
        genders_by_type = {name: get_clothes_tnved_genders(subcategory, name) for name in types}
        genders = list(dict.fromkeys(gender for values in genders_by_type.values() for gender in values))
        tnved = tuple((name, gender, str(code), description)
                      for name in types for gender in genders_by_type[name]
                      for code, description in get_clothes_tnved_pairs(subcategory, name, gender))
    else:
        types, mapping = local[key]
        genders = settings.Socks.GENDERS if key == 'socks' else settings.Clothes.GENDERS
        tnved = _local_tnved_rows(mapping)

    size_types = list(settings.Socks.SIZE_TYPES_ALL if key == 'socks' else settings.Clothes.CLOTHES_SIZE_TYPES)
    if key in ('hats', 'gloves', 'shawls'):
        size_types = [value for value in size_types if value != settings.Clothes.ROST_SIZE_TYPE]
    if key == 'gloves' and settings.Clothes.PALM_CIRCUMFERENCE_SIZE_TYPE not in size_types:
        size_types.append(settings.Clothes.PALM_CIRCUMFERENCE_SIZE_TYPE)
    if key == 'shawls' and settings.Clothes.LENGTH_WIDTH_SIZE_TYPE not in size_types:
        size_types.append(settings.Clothes.LENGTH_WIDTH_SIZE_TYPE)
    if key != 'shawls':
        size_types = [value for value in size_types if value != settings.Clothes.LENGTH_WIDTH_SIZE_TYPE]

    ref_columns = ('A', 'B', 'C', 'D', 'E', 'F') if key == 'socks' else ('D', 'E', 'F', 'G', 'H', 'I')
    references = [
        _reference('types', 'Вид товара', ('F',), ref_columns[0], types),
        _reference('colors', 'Цвет', ('G',), ref_columns[1], colors),
        _reference('genders', 'Целевой пол', ('H',), ref_columns[2], genders),
        _reference('size_types', 'Тип размера', ('I',), ref_columns[3], size_types),
        _reference('countries', 'Страна', ('N',), ref_columns[4], countries),
        _reference('rd', 'Тип разрешительной документации', ('O',), ref_columns[5], rd_types),
    ]
    if key == 'socks':
        references.append(_reference('children', 'Детский товар', ('S',), 'G', ('Да', 'Нет')))
    else:
        references.append(_reference('children', 'Детская одежда', ('S',), 'J', ('Да', 'Нет')))
    return references, tnved

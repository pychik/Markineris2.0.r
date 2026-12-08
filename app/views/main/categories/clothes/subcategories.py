from config import settings
from models import ClothesSubcategories
from tezaurus.runtime_catalogs import (
    get_clothes_all_tnved,
    get_clothes_tnved_pairs,
    get_clothes_tnved_types,
)
from utilities.categories_data.accessories_data import HATS_TNVED_DICT, HATS_TYPES, HATS_NAME, GLOVES_TNVED_DICT, \
    GLOVES_TYPES, GLOVES_NAME, SHAWLS_TNVED_DICT, SHAWLS_TYPES, SHAWLS_NAME, HATS_TNVEDS, GLOVES_TNVEDS, SHAWLS_TNVEDS
from utilities.categories_data.swimming_accessories_data import SWIMMING_ACCESSORIES_TNVED_DICT, \
    SWIMMING_ACCESSORIES_TYPES, SWIMMING_ACCESSORIES_NAME, SWIMMING_ACCESSORIES_TNVEDS
from views.main.categories.clothes.schemas import SubCategoriesCreds
from utilities.categories_data.underwear_data import (UNDERWEAR_TYPES, UNDERWEAR_TNVED_DICT,
                                                      UNDERWEAR_NAME, UNDERWEAR_TNVEDS, UNDERWEAR_TYPES_CARDS)


def _without_rost_size_type(size_types: dict) -> dict:
    filtered = dict(size_types)
    filtered.pop(settings.Clothes.ROST_SIZE_TYPE, None)
    return filtered


# todo understand real need of double request for globals
class Underwear:
    clothes_all_tnved = UNDERWEAR_TNVED_DICT,
    clothes_sizes = settings.Clothes.SIZES_ALL,
    clothes_types_sizes_dict = settings.Clothes.SIZE_ALL_DICT,
    types = UNDERWEAR_TYPES


class ClothesSubcategoryProcessor:
    def __init__(self, subcategory: str = ClothesSubcategories.common.value, is_cards: bool = False):
        self._subcategory = subcategory
        self._is_cards = is_cards

    @property
    def subcategory(self) -> str:
        return self._subcategory

    def get_creds(self) -> SubCategoriesCreds:
        match self.subcategory:
            case ClothesSubcategories.underwear.value:
                scc = SubCategoriesCreds(clothes_all_tnved=get_clothes_all_tnved(self.subcategory),
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=settings.Clothes.SIZE_ALL_DICT,
                                         types=get_clothes_tnved_types(self.subcategory, is_cards=self._is_cards),
                                         subcategory_name=UNDERWEAR_NAME)
            case ClothesSubcategories.swimming_accessories.value:
                scc = SubCategoriesCreds(clothes_all_tnved=SWIMMING_ACCESSORIES_TNVEDS,
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=settings.Clothes.SIZE_ALL_DICT,
                                         types=SWIMMING_ACCESSORIES_TYPES,
                                         subcategory_name=SWIMMING_ACCESSORIES_NAME)
            case ClothesSubcategories.hats.value:
                scc = SubCategoriesCreds(clothes_all_tnved=HATS_TNVEDS,
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=_without_rost_size_type(settings.Clothes.SIZE_ALL_DICT),
                                         types=HATS_TYPES,
                                         subcategory_name=HATS_NAME)
            case ClothesSubcategories.gloves.value:
                gloves_size_types = _without_rost_size_type(settings.Clothes.SIZE_ALL_DICT)
                gloves_size_types = {
                    settings.Clothes.DEFAULT_SIZE_TYPE: tuple(str(i) for i in range(13)),
                    settings.Clothes.PALM_CIRCUMFERENCE_SIZE_TYPE: tuple(str(i) for i in range(8, 31)),
                    **{kind: sizes for kind, sizes in gloves_size_types.items()
                       if kind != settings.Clothes.DEFAULT_SIZE_TYPE},
                }
                scc = SubCategoriesCreds(clothes_all_tnved=GLOVES_TNVEDS,
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=gloves_size_types,
                                         types=GLOVES_TYPES,
                                         subcategory_name=GLOVES_NAME)
            case ClothesSubcategories.shawls.value:
                shawls_size_types = _without_rost_size_type(settings.Clothes.SIZE_ALL_DICT)
                shawls_size_types[settings.Clothes.LENGTH_WIDTH_SIZE_TYPE] = tuple()
                scc = SubCategoriesCreds(clothes_all_tnved=SHAWLS_TNVEDS,
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=shawls_size_types,
                                         types=SHAWLS_TYPES,
                                         subcategory_name=SHAWLS_NAME)
            case _:  # case ClothesSubcategories.common.value:
                scc = SubCategoriesCreds(clothes_all_tnved=get_clothes_all_tnved(self.subcategory),
                                         clothes_sizes=settings.Clothes.SIZES_ALL,
                                         clothes_types_sizes_dict=settings.Clothes.SIZE_ALL_DICT,
                                         types=get_clothes_tnved_types(self.subcategory, is_cards=self._is_cards),
                                         subcategory_name='')
        return scc

    @staticmethod
    def get_tnveds(subcategory: str = ClothesSubcategories.common.value, cl_type: str = '', cl_gender: str = '') -> tuple | None:

        match subcategory:
            case ClothesSubcategories.underwear.value:
                if cl_type not in get_clothes_tnved_types(subcategory):
                    return
                return tuple(get_clothes_tnved_pairs(subcategory, cl_type, cl_gender))
            case ClothesSubcategories.swimming_accessories.value:
                tnved_dict = SWIMMING_ACCESSORIES_TNVED_DICT
            case ClothesSubcategories.hats.value:
                tnved_dict = HATS_TNVED_DICT
            case ClothesSubcategories.gloves.value:
                tnved_dict = GLOVES_TNVED_DICT
            case ClothesSubcategories.shawls.value:
                tnved_dict = SHAWLS_TNVED_DICT
            case _:  # case ClothesSubcategories.common.value:
                if cl_type not in get_clothes_tnved_types(subcategory):
                    return
                return tuple(get_clothes_tnved_pairs(subcategory, cl_type, cl_gender))

        return tnved_dict.get(cl_type)[1]

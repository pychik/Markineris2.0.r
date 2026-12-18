"""The children's switch constrains gender; gender never enables the switch."""

CHILDREN_MODE_UNAVAILABLE_TYPES = {
    "common": frozenset({"МАЙКА"}),
    "underwear": frozenset({"БОКСЕРЫ", "БОКСЕРЫ КЛАССИЧЕСКИЕ", "БОКСЕРЫ ОБЛЕГАЮЩИЕ",
                            "БОКСЕРЫ СВОБОДНЫЕ", "КАЛЬСОНЫ"}),
}


def children_mode_unavailable(clothes_type: str | None, subcategory: str | None = None) -> bool:
    subcategory = subcategory if subcategory not in (None, "", "None") else "common"
    return (clothes_type or "").replace("--", "").strip().upper() in CHILDREN_MODE_UNAVAILABLE_TYPES.get(subcategory, ())


def children_gender_error(is_children: bool, gender: str, *,
                          clothes_type: str | None = None, subcategory: str | None = None) -> str | None:
    if not is_children:
        return None
    if children_mode_unavailable(clothes_type, subcategory):
        return f'Для вида товара «{clothes_type.strip()}» детский режим недоступен. Выключите «Детская одежда».'
    if gender != "Без указания пола":
        return f'Для детского товара выберите пол «Без указания пола» (сейчас: «{gender or "не указан"}»).'
    return None


def parse_children_flag(value: str) -> bool:
    flag = str(value or "").strip().lower()
    if flag in ("", "nan", "none", "нет", "no", "false", "0"):
        return False
    if flag in ("да", "yes", "true", "1"):
        return True
    raise ValueError('В колонке «Детская одежда» укажите «Да» или «Нет».')

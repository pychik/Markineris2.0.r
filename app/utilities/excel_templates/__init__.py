"""Generate upload workbooks without reading the legacy XLSX files."""

from .renderer import TEMPLATE_FILENAMES, build_workbook


def generate_template(filename: str, *, appearance: str = 'new'):
    """Return an XLSX stream for a supported name, or None for other downloads."""
    key = next((key for key, name in TEMPLATE_FILENAMES.items() if name == filename), None)
    if key is None:
        return None

    from .catalogs import get_template_catalogs

    return build_workbook(key, get_template_catalogs(key), appearance=appearance)

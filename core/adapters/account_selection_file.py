"""Read the ordinary account source selection without inherited password fields."""
from core.adapters.channel_catalogue_file import read_channel_definitions
from core.adapters.setup_document import load
from core.contracts.channel_schema import needs


def read_visible_assets(root):
    rows = load(root).get("assets") or []
    if not rows:
        return []
    definitions = read_channel_definitions()
    protected = {field["key"]
                 for channel in definitions.get("channels") or []
                 for field in needs(channel) if field.get("secret")}
    return [{key: value for key, value in row.items() if key not in protected}
            if isinstance(row, dict) else row for row in rows]


def read_selected_assets(root):
    return [row for row in read_visible_assets(root) if isinstance(row, dict)]

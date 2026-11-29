"""Image URLs for authored game assets."""

import re

_VALID_SLUG_RE = re.compile(r"^[a-zA-Z0-9_]+$")


def slug_asset_url(slug: str) -> str:
    """Build a slug-based image asset URL (for pre-generated core game images)."""
    if not _VALID_SLUG_RE.match(slug):
        raise ValueError(f"Invalid asset slug: {slug!r}")
    return f"/api/assets/images/{slug}"


def compute_item_image_url(item_data: dict) -> str | None:
    """Build the image URL for an assigned catalog asset."""
    asset_id = (item_data.get("art_template") or {}).get("asset_id")
    return slug_asset_url(asset_id) if asset_id else None

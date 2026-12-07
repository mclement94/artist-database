# artistdb/models.py
"""
Plain data objects for artworks and location logs.

The data itself lives in the Google Sheet (see artistdb/repository/).
These classes only describe one row, plus a few convenience properties
the HTML templates use (images, exc_vat, inc_vat, ...).
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

# Columns of the "Artworks" tab, in the order used for a brand-new sheet.
# The app finds columns by header name, so people may reorder them in the
# sheet (but should not rename them).
ARTWORK_FIELDS = [
    "id",
    "title",
    "year",
    "series",
    "medium",
    "dimensions",
    "description",
    "edition_type",
    "edition_info",
    "status",
    "for_sale",
    "price",
    "notes",
    "images",             # comma-separated Google Drive file IDs
    "certificate_image",  # Drive file ID of the image used on certificates
    "sort_order",
    "created_at",
    "deleted",
    "updated_at",
    "updated_by",
]

# Fields a person edits in the app (used for change detection / conflicts)
EDITABLE_FIELDS = [
    "title", "year", "series", "medium", "dimensions", "description",
    "edition_type", "edition_info", "status", "for_sale", "price", "notes",
    "images", "certificate_image",
]

LOG_FIELDS = ["log_id", "artwork_id", "location", "note", "changed_at", "changed_by"]

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def parse_time(value: str) -> Optional[datetime]:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in (TIME_FORMAT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.rstrip("Z"), fmt)
        except ValueError:
            continue
    return None


def parse_price(text):
    """
    "3.500€" -> 3500.0, "30.000€  excl." -> 30000.0, "1.250,50" -> 1250.5,
    "€ 1,250.50" -> 1250.5, "900" -> 900.0, "" / "on request" -> None
    """
    if not text:
        return None
    m = re.search(r"\d[\d.,\s]*", str(text))
    if not m:
        return None
    num = re.sub(r"\s", "", m.group(0)).rstrip(".,")
    if "." in num and "," in num:
        # whichever comes last is the decimal separator
        dec, thou = (",", ".") if num.rfind(",") > num.rfind(".") else (".", ",")
        num = num.replace(thou, "").replace(dec, ".")
    elif "." in num or "," in num:
        sep = "." if "." in num else ","
        parts = num.split(sep)
        if len(parts) > 2 or len(parts[-1]) == 3:
            num = "".join(parts)              # 3.500 / 1.000.000 -> thousands
        else:
            num = ".".join(parts)             # 12,5 / 12.50 -> decimals
    try:
        return float(num)
    except ValueError:
        return None


def format_eur(amount) -> str:
    """3500 -> "€ 3.500,00" """
    if amount is None:
        return ""
    s = f"{amount:,.2f}"                      # 3,500.00
    return "€ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def truthy(value) -> bool:
    return str(value or "").strip().lower() in ("true", "yes", "1", "y", "x", "waar", "ja")


@dataclass
class Artwork:
    id: str
    title: str = ""
    year: str = ""
    series: str = ""
    medium: str = ""
    dimensions: str = ""
    description: str = ""
    edition_type: str = ""
    edition_info: str = ""
    status: str = "working"
    for_sale: bool = False
    price: str = ""
    notes: str = ""
    images: list = field(default_factory=list)
    certificate_image_filename: str = ""
    sort_order: float = 0.0
    created_at: Optional[datetime] = None
    deleted: bool = False
    updated_at: str = ""
    updated_by: str = ""
    row: int = 0  # sheet row number (1-based) when it was read; informational only

    @classmethod
    def from_row(cls, values: dict, row: int = 0) -> "Artwork":
        def s(key):
            return str(values.get(key, "") or "").strip()

        try:
            sort_order = float(s("sort_order").replace(",", ".") or 0)
        except ValueError:
            sort_order = 0.0

        return cls(
            id=s("id"),
            title=s("title"),
            year=s("year"),
            series=s("series"),
            medium=s("medium"),
            dimensions=s("dimensions"),
            description=s("description"),
            edition_type=s("edition_type"),
            edition_info=s("edition_info"),
            status=(s("status").lower() or "working"),
            for_sale=truthy(values.get("for_sale")),
            price=s("price"),
            notes=s("notes"),
            images=[x.strip() for x in s("images").split(",") if x.strip()],
            certificate_image_filename=s("certificate_image"),
            sort_order=sort_order,
            created_at=parse_time(s("created_at")),
            deleted=truthy(values.get("deleted")),
            updated_at=s("updated_at"),
            updated_by=s("updated_by"),
            row=row,
        )

    def field_values(self) -> dict:
        """The editable fields as the strings stored in the sheet."""
        return {
            "title": self.title,
            "year": self.year,
            "series": self.series,
            "medium": self.medium,
            "dimensions": self.dimensions,
            "description": self.description,
            "edition_type": self.edition_type,
            "edition_info": self.edition_info,
            "status": self.status,
            "for_sale": "TRUE" if self.for_sale else "FALSE",
            "price": self.price,
            "notes": self.notes,
            "images": ",".join(self.images),
            "certificate_image": self.certificate_image_filename,
        }

    # ---- template helpers (same names the templates used before) ----

    @property
    def image_filename(self) -> Optional[str]:
        """Main image: the certificate image, else the first image."""
        return self.certificate_image or None

    @property
    def certificate_image(self) -> Optional[str]:
        if self.certificate_image_filename and self.certificate_image_filename in self.images:
            return self.certificate_image_filename
        return self.images[0] if self.images else None

    @property
    def exc_vat(self):
        """Price excluding VAT (6%), as a number. Reads European notation: "3.500€" = 3500, "1.250,50" = 1250.5"""
        return parse_price(self.price)

    @property
    def inc_vat(self):
        """Price including VAT (6%)"""
        exc = self.exc_vat
        if exc is None:
            return None
        return exc * 1.06


@dataclass
class LocationLog:
    log_id: str
    artwork_id: str
    location: str = ""
    note: str = ""
    changed_at: Optional[datetime] = None
    changed_by: str = ""

    @classmethod
    def from_row(cls, values: dict) -> "LocationLog":
        def s(key):
            return str(values.get(key, "") or "").strip()

        return cls(
            log_id=s("log_id"),
            artwork_id=s("artwork_id"),
            location=s("location"),
            note=s("note"),
            changed_at=parse_time(s("changed_at")),
            changed_by=s("changed_by"),
        )

"""What a request in plain words is about: which model, which field, and which screen of Odoo it changes.

Everything about Odoo comes from the snapshot. What the snapshot does not know stays empty, so that nobody builds
on a guess.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from sudoo.intelligence.v4_store import V4SnapshotDB

_ODOO_NAME = re.compile(
    r"(sale|purchase|account|stock|res|product|project|hr|crm|mrp|mail|ir|pos|website|helpdesk|event|fleet)\..+"
)
_FILE_ENDINGS = (".py", ".xml", ".csv", ".js", ".io", ".com")
# The model people mean with a word, in the seven languages of the bridge. The first line that fits wins.
_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "purchase.order",
        ("purchase", "compra", "commande fournisseur", "achat", "bestellung", "einkauf", "zakup", "acquist"),
    ),
    (
        "sale.order",
        ("sale", "bon de commande", "commande client", "pedido de venda", "encomenda", "auftrag", "verkauf")
        + ("zamówieni", "ordine di vendita"),
    ),
    ("account.move", ("invoice", "facture", "fatura", "rechnung", "faktura", "fattura", "account")),
    ("res.partner", ("partner", "customer", "client", "cliente", "kunde", "klient", "contact")),
    (
        "stock.picking",
        ("stock", "picking", "warehouse", "delivery", "livraison", "entrega", "lieferung", "magazyn"),
    ),
    ("product.template", ("product", "produit", "produto", "produkt", "prodotto")),
)


def detect_model(prompt: str, db: V4SnapshotDB | None) -> str:
    """The technical name of the model a request is about, or "" when the request does not say."""
    p = prompt.lower()
    names = [n for n in re.findall(r"\b[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+\b", p) if not n.endswith(_FILE_ENDINGS)]
    for name in names:
        if db is not None and db.get_model(name) is not None:
            return name
    for name in names:
        if _ODOO_NAME.fullmatch(name):
            return name  # written out, though this snapshot does not have it
    return next((model for model, words in _WORDS if any(word in p for word in words)), "")


def screen_to_extend(db: V4SnapshotDB, model: str, home: str) -> tuple[str, str, frozenset[str]]:
    """The form that Odoo opens for a model, the module it comes from, and the fields that stand on it.

    ``home`` is the module that defines the model. Its own form comes first: another module may bring one that Odoo
    prefers, but nobody knows whether that module is installed.
    """
    for installed in (db.expand_installed_modules([home]), None):
        for view in db.find_views_for_model(model, "form", installed=installed):
            if view["mode"] == "primary" and view["active"]:
                arch = (db.resolve_view(view["xml_id"], installed=installed) or {}).get("arch", "")
                fields = re.findall(r"<field\b[^>]*?\bname=[\"']([^\"']+)", arch)
                return view["xml_id"], view["source_module"], frozenset(fields)
    return "", "", frozenset()


# "after vat", "nach dem Feld vat", "après le champ vat", "po polu vat", "depois do campo vat"
_PLACE = re.compile(
    r"\b(?:after|before|inside|nach|vor|apr[eè]s|avant|despu[eé]s\s+d(?:el|e)|antes\s+d(?:el|e|[eo]|a)|"
    r"depois\s+d(?:o|a|e)|po|przed|dopo|prima\s+di)\s+"
    r"(?:the\s+|dem\s+|den\s+|der\s+|das\s+|le\s+|la\s+|l['’]|el\s+|o\s+|a\s+|il\s+|lo\s+)?"
    r"(?:field|campo|feld|champ|pole|polu|polo|colonne|columna)?\s*"
    r"[`'\"«„]?([a-z][a-z0-9_]{1,60})[`'\"»“]?",
    re.IGNORECASE,
)
# Field names that are also everyday words, so a request that uses one does not mean the field.
_EVERYDAY = re.compile(r"name|type|date|state|active|notes?|email|phone|color|lang|city|street|title|ref|code|user")
_USUAL_PLACES = ("invoice_date", "date_order", "payment_term_id", "partner_id", "vat", "name")


def place_for_field(prompt: str, on_screen: Collection[str], new_field: str) -> str:
    """The field of the screen that a new one goes next to, or "" when the screen has none that fits."""
    for match in _PLACE.finditer(prompt):
        if match.group(1).lower() in on_screen:
            return match.group(1).lower()
    p = prompt.lower()
    for name in sorted(on_screen):
        # The name in the request may also be the one of the field that is asked for.
        if len(name) >= 3 and not _EVERYDAY.fullmatch(name) and name != new_field.removeprefix("x_"):
            if re.search(rf"\b{re.escape(name)}\b", p):
                return name
    return next((name for name in _USUAL_PLACES if name in on_screen), min(on_screen, default=""))


def detect_field(prompt: str) -> tuple[str, str, str]:
    """Extract a sensible field technical name, label, and Odoo field type from a multilingual prompt."""
    quoted = re.search(r"[«\"'„]([^»\"'”]{2,48})[»\"'”]", prompt)
    label = quoted.group(1).strip() if quoted else ""
    p = prompt.lower()
    if any(
        k in p
        for k in (
            "jours",
            "days",
            "dias",
            "tage",
            "dni",
            "giorni",
            "integer",
            "count",
            "number",
            "délai",
            "lead time",
            "prazo",
        )
    ):
        ftype = "Integer"
        default_name = "x_delivery_lead_days"
        default_label = label or "Delivery Lead Time (Days)"
    elif any(k in p for k in ("date", "data", "datum", "deadline")):
        ftype = "Date"
        default_name = "x_target_date"
        default_label = label or "Target Date"
    elif any(k in p for k in ("approv", "state", "status", "estado", "statut", "genehmig")):
        ftype = "Selection"
        default_name = "x_approval_state"
        default_label = label or "Approval Status"
    elif any(k in p for k in ("bool", "check", "flag", "ativo", "active")):
        ftype = "Boolean"
        default_name = "x_is_flagged"
        default_label = label or "Flagged"
    else:
        ftype = "Char"
        default_name = "x_custom_note"
        default_label = label or "Custom Note"
    return default_name, default_label, ftype

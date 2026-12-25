"""Parse and analyze XML views for migration."""

from dataclasses import dataclass, field

from lxml import etree


@dataclass
class ViewAnalysis:
    """Analysis of a view for migration purposes."""

    xml_id: str
    model: str
    view_type: str
    uses_tree_tag: bool = False
    uses_expand_attr: bool = False
    deprecated_elements: list[str] = field(default_factory=list)
    xpath_targets: list[str] = field(default_factory=list)
    field_references: list[str] = field(default_factory=list)


def analyze_view_arch(arch_str: str, xml_id: str = "", model: str = "") -> ViewAnalysis:
    """Analyze a view arch for migration-relevant patterns."""
    analysis = ViewAnalysis(xml_id=xml_id, model=model, view_type="")

    try:
        root = etree.fromstring(arch_str.encode() if isinstance(arch_str, str) else arch_str)
    except etree.XMLSyntaxError:
        # Try wrapping in a root element
        try:
            root = etree.fromstring(f"<data>{arch_str}</data>".encode())
        except etree.XMLSyntaxError:
            return analysis

    # Detect view type
    for tag in ["form", "tree", "list", "kanban", "search", "calendar", "pivot", "graph"]:
        if root.tag == tag or root.find(f".//{tag}") is not None:
            analysis.view_type = tag
            break

    # Check for deprecated <tree> tag
    if root.tag == "tree" or root.find(".//tree") is not None:
        analysis.uses_tree_tag = True

    # Check for expand attribute on search groups
    for group in root.iter("group"):
        if group.get("expand"):
            analysis.uses_expand_attr = True

    # Collect field references
    for field_elem in root.iter("field"):
        name = field_elem.get("name", "")
        if name:
            analysis.field_references.append(name)

    # Collect xpath targets (for inherited views)
    for xpath in root.iter("xpath"):
        expr = xpath.get("expr", "")
        if expr:
            analysis.xpath_targets.append(expr)

    # Check for deprecated attributes
    deprecated_attrs = ["decoration-bf", "decoration-it", "states"]
    for elem in root.iter():
        for attr in deprecated_attrs:
            if elem.get(attr) is not None:
                analysis.deprecated_elements.append(f"{elem.tag}[@{attr}]")

    return analysis

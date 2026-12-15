"""Region-level XML logic shared by the YAML converter and the Worksheet API.

Turns worksheet ``<region>`` elements into editable dicts and back, keeping
everything that was not edited verbatim.
"""

import base64
import copy
from typing import Any, Callable, Dict, List, Optional, Tuple

from lxml import etree

from mcdx_utils import MATH_NS, WS_NS, XAML_NS, WORKSHEET_NSMAP, parse_xml, to_xml_bytes
from mcdx_xaml import edit_paragraphs, flowdocument_text
from math_notation import (id_name, mathml_to_string, string_to_mathml, transfer_id_attributes,
                           transfer_integral_algorithms)


def _get_text_from_xaml(elem: etree._Element) -> str:
    """Extract plain text from a XAML FlowDocument element (one line per paragraph)."""
    return flowdocument_text(elem)


def _make_xaml_flowdoc(text: str, attrs: Optional[Dict[str, str]] = None) -> etree._Element:
    """Create a XAML FlowDocument element with the given text."""
    return edited_flowdoc(text, None, None, attrs)


def edited_flowdoc(text: str, placeholder: Optional[etree._Element], package_doc: Optional[etree._Element],
                   attrs: Optional[Dict[str, str]] = None) -> etree._Element:
    """The placeholder FlowDocument for a text region whose text becomes ``text``
    (one paragraph per line). The current content (the placeholder's, if it
    has any, else the XAML package's ``package_doc``) is reused: unedited
    paragraphs and characters keep their formatting. The placeholder's own
    attributes (font, colours) are kept, or ``attrs`` when there is none."""
    fd = etree.Element(f"{{{XAML_NS}}}FlowDocument", nsmap={None: XAML_NS})
    for k, v in (dict(placeholder.attrib) if placeholder is not None else attrs or {}).items():
        fd.set(k, v)
    if text:  # keep spaces at the ends of runs (Prime's packages do the same)
        fd.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    if placeholder is not None and len(placeholder):
        old = list(placeholder)
    elif package_doc is not None:
        old = list(package_doc)
    else:
        old = []
    if text:
        for block in edit_paragraphs(old, text):
            fd.append(block)
    return fd


def _flowdoc_text(fd: Optional[etree._Element], item_idref: Optional[str],
                  text_lookup: Optional[Callable[[str], Optional[str]]]) -> str:
    """A text region's text: the worksheet FlowDocument if it has content,
    otherwise the linked XAML package (see mcdx_xaml)."""
    text = _get_text_from_xaml(fd) if fd is not None else ""
    if not text and text_lookup is not None and item_idref:
        text = text_lookup(item_idref) or ""
    return text


def region_to_dict(region: etree._Element,
                   text_lookup: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, Any]:
    """Convert a worksheet region to an editable dictionary.

    ``text_lookup`` maps a text region's ``item-idref`` to its text (from the
    XAML package); without it, text comes only from worksheet.xml.
    """
    result: Dict[str, Any] = {
        "type": "unknown",
        "region_id": region.get("region-id"),
        "attributes": dict(region.attrib),
    }

    # Remove namespace-polluted attributes for cleanliness
    for key in list(result["attributes"].keys()):
        if "}" in key:
            del result["attributes"][key]

    parent = parent_region(region)
    if parent is not None:
        # Inline math inside a text region; informational, repack keeps it there.
        result["parent_region_id"] = parent.get("region-id")

    math = region.find(f"{{{WS_NS}}}math")
    text = region.find(f"{{{WS_NS}}}text")
    plot = region.find(f"{{{WS_NS}}}plot")

    if math is not None:
        result["type"] = "math"
        result["result_ref"] = math.get("resultRef")
        if len(math) > 0:
            math_inner = math[0]
            mtag = math_inner.tag.split('}')[-1] if '}' in math_inner.tag else math_inner.tag
            result["math_tag"] = mtag
            try:
                result["math_string"] = mathml_to_string(math_inner)
            except Exception as e:
                result["math_string"] = f"# ERROR: {e}"
            # Preserve original XML for round-trip fallback
            result["original_xml"] = base64.b64encode(
                to_xml_bytes(math_inner, declaration=False, pretty=False)
            ).decode("ascii")
        else:
            result["math_string"] = ""
            result["original_xml"] = ""
            result["math_tag"] = ""

    elif text is not None:
        result["type"] = "text"
        result["item_idref"] = text.get("item-idref")
        result["is_text_block"] = text.get("is-text-block")
        fd = text.find(f"{{{XAML_NS}}}FlowDocument")
        result["text"] = _flowdoc_text(fd, result["item_idref"], text_lookup)
        if fd is not None:
            # Preserve original FlowDocument XML
            result["original_xml"] = base64.b64encode(
                to_xml_bytes(fd, declaration=False, pretty=False)
            ).decode("ascii")
        else:
            result["original_xml"] = ""

    elif plot is not None:
        result["type"] = "plot"
        result["description"] = _describe_plot(plot)
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(plot, declaration=False, pretty=False)
        ).decode("ascii")

    else:
        # Unknown region type - preserve as-is
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(region, declaration=False, pretty=False)
        ).decode("ascii")

    return result


def parent_region(region: etree._Element) -> Optional[etree._Element]:
    """The region this one is nested in (inline math lives in ``text/regions``)."""
    return next(region.iterancestors(f"{{{WS_NS}}}region"), None)


def _describe_plot(plot: etree._Element) -> str:
    """Generate a human-readable description of a plot region."""
    lines = []
    tag = plot.tag.split("}")[-1] if "}" in plot.tag else plot.tag
    lines.append(f"Plot type: {tag}")
    for child in plot:
        ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        lines.append(f"  {ctag}: {dict(child.attrib)}")
    return "\n".join(lines)


class RepackError(Exception):
    """An edited region could not be turned back into Mathcad XML."""


# YAML keys that carry fallback data rather than editable content.
_FALLBACK_KEYS = {"original_xml", "parent_region_id"}


def _editable_view(data: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in data.items() if k not in _FALLBACK_KEYS}


def _decode_original(data: Dict[str, Any]) -> Optional[etree._Element]:
    b64 = data.get("original_xml") or ""
    if not b64:
        return None
    try:
        return parse_xml(base64.b64decode(b64))
    except Exception as e:
        print(f"  Warning: Failed to decode original_xml of region {data.get('region_id')}: {e}")
        return None


def _original_part(rtype: str, data: Dict[str, Any], orig: Optional[etree._Element]) -> Optional[etree._Element]:
    """Return a copy of the region's original content element.

    Prefer the region from the unpacked worksheet.xml (exact original); fall
    back to the base64 ``original_xml`` stored in the YAML.
    """
    if orig is not None:
        if rtype == "math":
            m = orig.find(f"{{{WS_NS}}}math")
            if m is not None and len(m) > 0:
                return copy.deepcopy(m[0])
        elif rtype == "text":
            fd = orig.find(f"{{{WS_NS}}}text/{{{XAML_NS}}}FlowDocument")
            if fd is not None:
                return copy.deepcopy(fd)
        elif rtype == "plot":
            pl = orig.find(f"{{{WS_NS}}}plot")
            if pl is not None:
                return copy.deepcopy(pl)
        else:
            return copy.deepcopy(orig)
    return _decode_original(data)


def _label_defined_ids(math: etree._Element) -> None:
    """Give identifiers being defined Prime's default label, ``labels="*"``.

    That is what Prime 12 writes for a new definition: the defined name, a
    function's name and parameters, and an indexed variable's base; inside
    programs also local definitions and ``for`` variables, and the unit names
    of a unit override (``x = _ km/hr``). Ids that
    already carry labels (taken over from the original) are left alone.
    """
    ids = []
    defining = [math] if math.tag in (f"{{{MATH_NS}}}define", f"{{{MATH_NS}}}globalDefine") else []
    defining += list(math.iter(f"{{{MATH_NS}}}localDefine", f"{{{MATH_NS}}}for"))
    for definition in defining:
        if not len(definition):
            continue
        lhs = definition[0]
        tag = etree.QName(lhs).localname
        if tag == "id":
            ids.append(lhs)
        elif tag == "function":
            ids += list(lhs.iter(f"{{{MATH_NS}}}id"))
        elif tag == "apply" and len(lhs) > 1 and etree.QName(lhs[0]).localname == "indexer" \
                and etree.QName(lhs[1]).localname == "id":
            ids.append(lhs[1])
        elif tag == "matrix":  # [a, b] ← ...
            ids += [c for c in lhs if etree.QName(c).localname == "id"]
    for override in math.iter(f"{{{MATH_NS}}}unitOverride"):  # the units of "x = _ km"
        ids += list(override.iter(f"{{{MATH_NS}}}id"))
    for el in ids:
        if "labels" not in el.attrib:
            attrs = list(el.attrib.items())
            el.attrib.clear()
            el.set("labels", "*")  # Prime writes labels before xml:space
            for k, v in attrs:
                el.set(k, v)


def defined_functions(maths) -> set:
    """Names of the functions these math elements define (``f(x) := ...``)."""
    names = set()
    for m in maths:
        for tag in ("define", "globalDefine"):
            for d in m.iter(f"{{{MATH_NS}}}{tag}"):
                if len(d) and etree.QName(d[0]).localname == "function":
                    head = d[0].find(f"{{{MATH_NS}}}id")
                    if head is not None:
                        names.add(id_name(head))
    return names


def math_from_string(
    math_str: str, math_tag: str = "", original: Optional[etree._Element] = None,
    own_functions: Optional[set] = None,
) -> etree._Element:
    """Build a region's math element from its text notation.

    ``original`` is the region's previous math element; identifier labels are
    carried over from it. ``own_functions`` are names the worksheet defines as
    functions: calls to them don't get the keyword label even where the name is
    a Prime keyword (root, find, ...). Raises on parse errors.
    """
    math_inner = string_to_mathml(math_str)
    for ident in math_inner.iter(f"{{{MATH_NS}}}id"):
        if ident.get("labels") == "KEYWORD" and id_name(ident) in (own_functions or ()):
            del ident.attrib["labels"]
    if original is not None:
        transfer_id_attributes(math_inner, original)
        transfer_integral_algorithms(math_inner, original)
    _label_defined_ids(math_inner)
    # Wrap eval regions that contain simple expressions
    if math_tag == "eval" and math_inner.tag != f"{{{MATH_NS}}}eval":
        eval_el = etree.Element(f"{{{MATH_NS}}}eval")
        eval_el.append(math_inner)
        uo = etree.SubElement(eval_el, f"{{{MATH_NS}}}unitOverride")
        uo.append(etree.Element(f"{{{MATH_NS}}}placeholder"))
        math_inner = eval_el
    return math_inner


def dict_to_region(
    data: Dict[str, Any],
    orig: Optional[etree._Element] = None,
    allow_fallback: bool = False,
    text_lookup: Optional[Callable[[str], Optional[str]]] = None,
    document_lookup: Optional[Callable[[str], Optional[etree._Element]]] = None,
    own_functions: Optional[set] = None,
) -> Tuple[etree._Element, bool]:
    """Convert a region dictionary back to an XML element.

    ``orig`` is the region with the same id in the unpacked worksheet.xml, if
    any. Returns ``(element, changed)``: unchanged regions are copied verbatim
    from ``orig``; for edited regions, every part that was not edited is still
    taken from the original.

    Raises RepackError if an edited math string cannot be parsed, unless
    ``allow_fallback`` is set and original XML exists to fall back to.
    """
    if orig is not None and _editable_view(region_to_dict(orig, text_lookup)) == _editable_view(data):
        return copy.deepcopy(orig), False

    rtype = data.get("type", "unknown")
    original = _original_part(rtype, data, orig)

    if rtype == "unknown":
        # original_xml holds the whole region; it is not editable.
        if original is None:
            raise RepackError("unknown region type without original XML")
        return original, orig is None

    # Default namespace, like Prime (the root also binds "ws" to it).
    region = etree.Element(f"{{{WS_NS}}}region", nsmap={None: WS_NS})
    if orig is not None:
        # Namespaced attributes are not exported to YAML; keep them.
        for k, v in orig.attrib.items():
            if "}" in k:
                region.set(k, v)
    attrs = dict(data.get("attributes", {}))
    if "region_id" in data:
        attrs["region-id"] = str(data["region_id"])
    for k, v in attrs.items():
        region.set(k, str(v))

    if rtype == "math":
        math = etree.SubElement(region, f"{{{WS_NS}}}math")
        if data.get("result_ref"):
            math.set("resultRef", str(data["result_ref"]))

        math_str = data.get("math_string", "") or ""
        math_tag = data.get("math_tag", "")

        original_str: Optional[str] = None
        if original is not None:
            try:
                original_str = mathml_to_string(original)
            except Exception:
                original_str = None

        math_inner: Optional[etree._Element] = None
        if original is not None and math_str == original_str:
            math_inner = original
        elif math_str and not math_str.startswith("# ERROR"):
            try:
                math_inner = math_from_string(math_str, math_tag, original, own_functions)
            except Exception as e:
                if original is None or not allow_fallback:
                    raise RepackError(f"cannot parse math string {math_str!r}: {e}") from e
                print(f"  Warning: region {data.get('region_id')}: cannot parse {math_str!r} ({e}); "
                      f"keeping the original math")
                math_inner = original
        elif original is not None:
            math_inner = original
        elif math_str:
            raise RepackError(f"math string {math_str!r} has no original XML to fall back to")

        if math_inner is not None:
            math.append(math_inner)

    elif rtype == "text":
        text = etree.SubElement(region, f"{{{WS_NS}}}text")
        if data.get("item_idref"):
            text.set("item-idref", data["item_idref"])
        if data.get("is_text_block"):
            text.set("is-text-block", data["is_text_block"])

        text_content = data.get("text", "") or ""
        fd: Optional[etree._Element] = None
        if original is not None and text_content == _flowdoc_text(original, data.get("item_idref"), text_lookup):
            fd = original
        elif text_content:
            idref = data.get("item_idref")
            package_doc = document_lookup(idref) if document_lookup is not None and idref else None
            fd = edited_flowdoc(text_content, original, package_doc)
        else:
            fd = original
        orig_text = orig.find(f"{{{WS_NS}}}text") if orig is not None else None
        if orig_text is not None:
            # Keep the original's other children (nested inline-math regions)
            # in place; repack swaps in edited nested regions afterwards.
            for child in orig_text:
                if child.tag == f"{{{XAML_NS}}}FlowDocument":
                    if fd is not None:
                        text.append(fd)
                        fd = None
                else:
                    text.append(copy.deepcopy(child))
        if fd is not None:
            text.append(fd)

    elif rtype == "plot":
        if original is not None:
            region.append(original)

    return region, True


def all_regions(root: etree._Element) -> List[etree._Element]:
    return root.findall(f".//{{{WS_NS}}}region")


def plain_attrs(elem: etree._Element) -> Dict[str, str]:
    return {k: v for k, v in elem.attrib.items() if "}" not in k}


def worksheet_root(base_root: Optional[etree._Element], attrs: Dict[str, Any]) -> etree._Element:
    """A new <worksheet> root that takes over ``base_root``'s children.

    Prime binds both the default namespace and "ws" to the worksheet
    namespace. lxml gives moved elements the first matching prefix, so the
    default namespace is declared first to keep Prime's unprefixed form.
    ``attrs`` replace the plain (non-namespaced) root attributes.
    """
    nsmap = dict(base_root.nsmap) if base_root is not None else dict(WORKSHEET_NSMAP)
    nsmap = {None: WS_NS, **{k: v for k, v in nsmap.items() if k is not None}}
    root = etree.Element(f"{{{WS_NS}}}worksheet", nsmap=nsmap)
    for k, v in attrs.items():
        root.set(k, str(v))
    if base_root is not None:
        for k, v in base_root.attrib.items():
            if "}" in k:
                root.set(k, v)
        for child in list(base_root):
            root.append(child)
    return root

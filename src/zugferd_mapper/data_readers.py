from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from jsonpath_ng import parse as parse_jsonpath
from lxml import etree
from pydantic import BaseModel, Field

from zugferd_mapper.profile import DataSourceConfig


class DiscoveredField(BaseModel):
    path: str
    sample_values: list[str] = Field(default_factory=list)


class DiscoveredCollection(BaseModel):
    lines_path: str
    count: int
    fields: list[DiscoveredField] = Field(default_factory=list)


class DataInspectionResult(BaseModel):
    detected_format: Literal["xml", "csv", "json"]
    top_level_fields: list[DiscoveredField] = Field(default_factory=list)
    collections: list[DiscoveredCollection] = Field(default_factory=list)


def detect_data_format(path: str | Path, configured: str = "auto") -> Literal["xml", "csv", "json"]:
    if configured in ("xml", "csv", "json"):
        return configured  # type: ignore[return-value]
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".xml":
        return "xml"
    if ext == ".json":
        return "json"
    if ext in (".csv", ".tsv", ".txt"):
        return "csv"
    head = p.read_bytes()[:256].lstrip()
    if head.startswith(b"<"):
        return "xml"
    if head.startswith((b"{", b"[")):
        return "json"
    return "csv"


class BaseDataDocument:
    format_name: Literal["xml", "csv", "json"]

    def query_scalar(self, path: str) -> str | None:
        raise NotImplementedError

    def iter_rows(self, lines_path: str) -> list[RowAccessor]:
        raise NotImplementedError


class RowAccessor:
    def get(self, path: str) -> str | None:
        raise NotImplementedError

    def to_flat_dict(self) -> dict[str, Any]:
        raise NotImplementedError


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


class XmlRowAccessor(RowAccessor):
    def __init__(self, element: etree._Element, namespaces: dict[str, str]):
        self.element = element
        self.namespaces = namespaces

    def get(self, path: str) -> str | None:
        if not path:
            return None
        res = _eval_xpath(self.element, path, self.namespaces)
        return res

    def to_flat_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for attr_k, attr_v in self.element.attrib.items():
            out[f"@{_local_name(attr_k)}"] = attr_v
            out[_local_name(attr_k)] = attr_v
        for child in self.element.iter():
            if child is self.element or not isinstance(child.tag, str):
                continue
            rel = _relative_element_path(self.element, child)
            text = (child.text or "").strip()
            if text:
                out[rel] = text
                lname = _local_name(child.tag)
                out.setdefault(lname, text)
            for ak, av in child.attrib.items():
                ak_local = _local_name(ak)
                out[f"{rel}/@{ak_local}"] = av
        return out


def _relative_element_path(root_el: etree._Element, descendant: etree._Element) -> str:
    parts: list[str] = []
    cur: etree._Element | None = descendant
    while cur is not None and cur is not root_el:
        parts.append(_local_name(cur.tag))
        cur = cur.getparent()
    parts.reverse()
    return "/".join(parts)


def _eval_xpath(node: etree._Element, expr: str, namespaces: dict[str, str]) -> str | None:
    try:
        res = node.xpath(expr, namespaces=namespaces or None)
    except etree.XPathEvalError:
        # Fallback for unprefixed XPaths when default XML namespace is present
        res = _fallback_localname_xpath(node, expr)
    if res is None:
        return None
    if isinstance(res, (str, int, float, bool)):
        s = str(res).strip()
        return s if s else None
    if isinstance(res, list):
        for item in res:
            if isinstance(item, etree._Element):
                txt = "".join(item.itertext()).strip()
                if txt:
                    return txt
            else:
                txt = str(item).strip()
                if txt:
                    return txt
    return None


def _fallback_localname_xpath(node: etree._Element, expr: str) -> Any:
    """Translate simple '/A/B/@c' or 'Child/Sub' into local-name() predicates if default NS blocks XPath."""
    if "local-name(" in expr:
        return None
    prefix = ""
    rest = expr.strip()
    if rest.startswith("//"):
        prefix = ".//"
        rest = rest[2:]
    elif rest.startswith("/"):
        prefix = "/"
        rest = rest[1:]
    else:
        prefix = "./"
    segments = [seg for seg in rest.split("/") if seg]
    converted: list[str] = []
    for seg in segments:
        if seg.startswith("@") or seg in (".", "..") or "[" in seg or "(" in seg:
            converted.append(seg)
        else:
            converted.append(f"*[local-name()='{seg}']")
    new_expr = prefix + "/".join(converted)
    try:
        return node.xpath(new_expr)
    except etree.XPathEvalError:
        return None


class XmlDataDocument(BaseDataDocument):
    format_name: Literal["xml", "csv", "json"] = "xml"

    def __init__(self, path: Path, config: DataSourceConfig):
        parser = etree.XMLParser(recover=True, remove_blank_text=False, resolve_entities=False)
        self.tree = etree.parse(str(path), parser)
        self.root = self.tree.getroot()
        # Collect non-None namespace prefixes automatically if not explicitly provided
        auto_ns = {k: v for k, v in (self.root.nsmap or {}).items() if k}
        auto_ns.update(config.namespaces or {})
        self.namespaces = auto_ns

    def query_scalar(self, path: str) -> str | None:
        val = _eval_xpath(self.root, path, self.namespaces)
        if val is None and self.root.nsmap.get(None):
            res = _fallback_localname_xpath(self.root, path)
            if isinstance(res, list) and res:
                first = res[0]
                if isinstance(first, etree._Element):
                    return "".join(first.itertext()).strip() or None
                return str(first).strip() or None
        return val

    def iter_rows(self, lines_path: str) -> list[RowAccessor]:
        nodes: Any = []
        try:
            nodes = self.root.xpath(lines_path, namespaces=self.namespaces or None)
        except etree.XPathEvalError:
            nodes = []
        if not nodes and self.root.nsmap.get(None):
            nodes = _fallback_localname_xpath(self.root, lines_path) or []
        return [
            XmlRowAccessor(el, self.namespaces)
            for el in nodes
            if isinstance(el, etree._Element)
        ]


class DictRowAccessor(RowAccessor):
    def __init__(self, row: dict[str, Any]):
        self.row = row

    def get(self, path: str) -> str | None:
        if not path:
            return None
        if path in self.row:
            val = self.row[path]
            return None if val is None or str(val).strip() == "" else str(val).strip()
        # Dot-path navigation for nested JSON objects
        cur: Any = self.row
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return None
        if cur is None or isinstance(cur, (dict, list)):
            return None
        s = str(cur).strip()
        return s if s else None

    def to_flat_dict(self) -> dict[str, Any]:
        flat: dict[str, Any] = {}

        def _walk(prefix: str, obj: Any) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    key = f"{prefix}.{k}" if prefix else str(k)
                    _walk(key, v)
                    if prefix:
                        flat.setdefault(str(k), v)
            elif not isinstance(obj, list):
                flat[prefix] = obj

        _walk("", self.row)
        return flat


class CsvDataDocument(BaseDataDocument):
    format_name: Literal["xml", "csv", "json"] = "csv"

    def __init__(self, path: Path, config: DataSourceConfig):
        raw_bytes = path.read_bytes()
        text = None
        for enc in [config.encoding, "utf-8-sig", "cp1252", "latin-1"]:
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = raw_bytes.decode("utf-8", errors="replace")

        lines = text.splitlines()
        delimiter = config.csv_delimiter
        if lines:
            sample = "\n".join(lines[:10])
            try:
                sniffed = csv.Sniffer().sniff(sample, delimiters=";,\t|")
                if config.csv_delimiter == ";" and ";" not in lines[0] and sniffed.delimiter in lines[0]:
                    delimiter = sniffed.delimiter
            except csv.Error:
                pass

        reader = csv.DictReader(lines, delimiter=delimiter)
        self.headers = [h for h in (reader.fieldnames or []) if h is not None]
        self.rows = [
            {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in r.items() if k is not None}
            for r in reader
        ]

    def query_scalar(self, path: str) -> str | None:
        if not self.rows:
            return None
        val = self.rows[0].get(path)
        return str(val).strip() if val else None

    def iter_rows(self, lines_path: str) -> list[RowAccessor]:
        return [DictRowAccessor(r) for r in self.rows]


class JsonDataDocument(BaseDataDocument):
    format_name: Literal["xml", "csv", "json"] = "json"

    def __init__(self, path: Path, config: DataSourceConfig):
        self.data = json.loads(path.read_text(encoding=config.encoding))

    def query_scalar(self, path: str) -> str | None:
        if not path:
            return None
        val = _eval_json_query(self.data, path)
        if isinstance(val, list):
            val = val[0] if val else None
        if val is None or isinstance(val, (dict, list)):
            return None
        s = str(val).strip()
        return s if s else None

    def iter_rows(self, lines_path: str) -> list[RowAccessor]:
        if isinstance(self.data, list) and lines_path in ("$", "$[*]", "*", ""):
            return [DictRowAccessor(r) for r in self.data if isinstance(r, dict)]
        matched = _eval_json_query(self.data, lines_path)
        if isinstance(matched, list):
            if len(matched) == 1 and isinstance(matched[0], list):
                matched = matched[0]
            return [DictRowAccessor(r) for r in matched if isinstance(r, dict)]
        return []


def _eval_json_query(data: Any, expr: str) -> Any:
    # Support simple dot paths ('header.invoice_no', 'items') as well as JSONPath ('$.items[*]')
    if not expr.startswith("$") and "[" not in expr and "*" not in expr:
        cur = data
        for part in expr.strip(".").split("."):
            if not part:
                continue
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        if cur is not None:
            return cur
    jp_expr = expr if expr.startswith("$") else f"$.{expr}"
    parsed = parse_jsonpath(jp_expr)
    return [m.value for m in parsed.find(data)]


def load_data_document(path: str | Path, config: DataSourceConfig | None = None) -> BaseDataDocument:
    cfg = config or DataSourceConfig()
    p = Path(path)
    fmt = detect_data_format(p, cfg.format)
    if fmt == "xml":
        return XmlDataDocument(p, cfg)
    if fmt == "json":
        return JsonDataDocument(p, cfg)
    return CsvDataDocument(p, cfg)


def inspect_data_file(path: str | Path, config: DataSourceConfig | None = None) -> DataInspectionResult:
    """Auto-discover repeating line-item collections, field paths, and sample values for unknown exports."""
    cfg = config or DataSourceConfig()
    p = Path(path)
    fmt = detect_data_format(p, cfg.format)

    if fmt == "csv":
        doc = CsvDataDocument(p, cfg)
        fields: list[DiscoveredField] = []
        for h in doc.headers:
            samples: list[str] = []
            for r in doc.rows[:15]:
                v = r.get(h)
                if v and v not in samples:
                    samples.append(v[:80])
                if len(samples) >= 3:
                    break
            fields.append(DiscoveredField(path=h, sample_values=samples))
        return DataInspectionResult(
            detected_format="csv",
            top_level_fields=fields,
            collections=[
                DiscoveredCollection(lines_path="*", count=len(doc.rows), fields=fields)
            ],
        )

    if fmt == "json":
        doc = JsonDataDocument(p, cfg)
        top_fields: list[DiscoveredField] = []
        collections: list[DiscoveredCollection] = []

        def _scan_json(prefix: str, obj: Any) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    sub = f"{prefix}.{k}" if prefix else k
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        col_fields = _collect_dict_samples(v[:25])
                        collections.append(
                            DiscoveredCollection(
                                lines_path=f"$.{sub}[*]",
                                count=len(v),
                                fields=col_fields,
                            )
                        )
                    elif isinstance(v, dict):
                        _scan_json(sub, v)
                    elif v is not None and not isinstance(v, list):
                        top_fields.append(DiscoveredField(path=sub, sample_values=[str(v)[:80]]))
            elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
                collections.append(
                    DiscoveredCollection(
                        lines_path="$[*]",
                        count=len(obj),
                        fields=_collect_dict_samples(obj[:25]),
                    )
                )

        _scan_json("", doc.data)
        collections.sort(key=lambda c: c.count, reverse=True)
        return DataInspectionResult(
            detected_format="json",
            top_level_fields=top_fields,
            collections=collections,
        )

    # XML auto-discovery
    xml_doc = XmlDataDocument(p, cfg)
    tree = xml_doc.tree
    root = xml_doc.root

    def _abs_local_path(el: etree._Element) -> str:
        parts: list[str] = []
        cur: etree._Element | None = el
        while cur is not None and isinstance(cur.tag, str):
            parts.append(_local_name(cur.tag))
            cur = cur.getparent()
        parts.reverse()
        return "/" + "/".join(parts)

    path_counts: Counter[str] = Counter()
    path_elements: dict[str, list[etree._Element]] = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        ap = _abs_local_path(el)
        path_counts[ap] += 1
        if len(path_elements.setdefault(ap, [])) < 30:
            path_elements[ap].append(el)

    # Repeating elements that themselves have child elements or attributes are candidate row collections
    collections = []
    collection_prefixes: list[str] = []
    for ap, cnt in path_counts.most_common():
        sample_els = path_elements[ap]
        has_structure = any(len(e) > 0 or len(e.attrib) > 0 for e in sample_els)
        if cnt >= 2 and has_structure:
            collection_prefixes.append(ap)
            field_samples: dict[str, list[str]] = {}
            for row_el in sample_els:
                for attr_k, attr_v in row_el.attrib.items():
                    key = f"@{_local_name(attr_k)}"
                    _push_sample(field_samples, key, attr_v)
                for sub in row_el.iter():
                    if sub is row_el or not isinstance(sub.tag, str):
                        continue
                    rel = _relative_element_path(row_el, sub)
                    txt = (sub.text or "").strip()
                    if txt and len(sub) == 0:
                        _push_sample(field_samples, rel, txt)
                    for ak, av in sub.attrib.items():
                        _push_sample(field_samples, f"{rel}/@{_local_name(ak)}", av)
            if field_samples:
                collections.append(
                    DiscoveredCollection(
                        lines_path=ap,
                        count=cnt,
                        fields=[
                            DiscoveredField(path=fp, sample_values=sv)
                            for fp, sv in field_samples.items()
                        ],
                    )
                )

    # Top-level non-repeating scalar elements
    top_fields = []
    for ap, cnt in path_counts.items():
        if cnt == 1 and not any(ap.startswith(cp + "/") for cp in collection_prefixes):
            el = path_elements[ap][0]
            txt = (el.text or "").strip()
            if txt and len(el) == 0:
                top_fields.append(DiscoveredField(path=ap, sample_values=[txt[:80]]))
            for ak, av in el.attrib.items():
                top_fields.append(
                    DiscoveredField(path=f"{ap}/@{_local_name(ak)}", sample_values=[av[:80]])
                )

    collections.sort(key=lambda c: c.count, reverse=True)
    return DataInspectionResult(
        detected_format="xml",
        top_level_fields=top_fields,
        collections=collections,
    )


def _push_sample(store: dict[str, list[str]], key: str, val: str) -> None:
    s = val.strip()
    if not s:
        return
    arr = store.setdefault(key, [])
    if s[:80] not in arr and len(arr) < 3:
        arr.append(s[:80])


def _collect_dict_samples(rows: list[dict[str, Any]]) -> list[DiscoveredField]:
    store: dict[str, list[str]] = {}
    for r in rows:
        acc = DictRowAccessor(r)
        for k, v in acc.to_flat_dict().items():
            if v is not None:
                _push_sample(store, k, str(v))
    return [DiscoveredField(path=k, sample_values=v) for k, v in store.items()]

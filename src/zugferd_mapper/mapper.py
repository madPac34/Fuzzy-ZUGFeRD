from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from zugferd_mapper.data_readers import BaseDataDocument, RowAccessor, load_data_document
from zugferd_mapper.models import (
    FIELD_CATALOG,
    CanonicalInvoice,
    FieldProvenance,
    InvoiceLineItem,
    MissingFieldIssue,
    MissingFieldsError,
)
from zugferd_mapper.pdf_extractor import PdfPageExtractor, apply_regex_capture
from zugferd_mapper.profile import (
    FieldRule,
    LineFieldRule,
    MappingProfile,
    PdfZoneConfig,
    RowCondition,
)
from zugferd_mapper.transforms import (
    apply_transforms,
    map_country_code,
    map_unit_code,
    parse_date_value,
    parse_decimal,
    parse_german_address_block,
    render_template,
    vat_category_from_rate,
)


class MappingResult(BaseModel):
    invoice: CanonicalInvoice
    missing_fields: list[MissingFieldIssue] = Field(default_factory=list)
    skipped_rows: int = 0
    folded_comment_rows: int = 0
    warnings: list[str] = Field(default_factory=list)


def _matches_condition(row: RowAccessor, cond: RowCondition) -> bool:
    val = row.get(cond.field)
    s = "" if val is None else str(val).strip()
    if cond.is_empty is True and s != "":
        return False
    if cond.is_empty is False and s == "":
        return False
    if cond.equals is not None and s != cond.equals:
        return False
    if cond.not_equals is not None and s == cond.not_equals:
        return False
    if cond.matches_regex is not None and not re.search(cond.matches_regex, s, flags=re.IGNORECASE):
        return False
    return True


def _coerce_for_target_field(field_path: str, value: Any, profile: MappingProfile) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None

    meta = FIELD_CATALOG.get(field_path)
    if meta:
        if meta.input_type == "date":
            return parse_date_value(value)
        if meta.input_type == "decimal":
            return parse_decimal(value)
    if field_path.endswith(".country_code"):
        return map_country_code(value, default_country=profile.default_country)
    if isinstance(value, str):
        return value.strip()
    return value


def _set_nested_field(
    invoice: CanonicalInvoice, field_path: str, value: Any, *, overwrite: bool = False
) -> None:
    if field_path == "header.notes":
        if isinstance(value, list):
            items = [str(x).strip() for x in value if x and str(x).strip()]
            if overwrite:
                invoice.header.notes = items
            else:
                invoice.header.notes.extend(items)
        elif value and str(value).strip():
            if overwrite:
                invoice.header.notes = [str(value).strip()]
            else:
                invoice.header.notes.append(str(value).strip())
        return
    parts = field_path.split(".")
    if len(parts) != 2:
        raise ValueError(f"Unsupported canonical field path: {field_path!r}")
    section_name, attr_name = parts
    section = getattr(invoice, section_name, None)
    if section is None or not hasattr(section, attr_name):
        raise ValueError(f"Unknown canonical field path: {field_path!r}")
    setattr(section, attr_name, value)


def _unescape_sep(sep: str | None, fallback: str = " ") -> str:
    raw = fallback if sep is None else sep
    return raw.replace("\\n", "\n").replace("\\t", "\t")


def _resolve_multi_paths(
    getter,
    path_spec: str | list[str],
    combine_mode: str = "choice",
    delimiter: str = " ",
) -> str | None:
    paths = [path_spec] if isinstance(path_spec, str) else [p for p in path_spec if p]
    values: list[str] = []
    for p in paths:
        v = getter(p)
        if v is not None and str(v).strip() != "":
            values.append(str(v).strip())
            if combine_mode != "join":
                return values[0]
    if not values:
        return None
    sep = _unescape_sep(delimiter, " ")
    return sep.join(values)


def _resolve_document_data_rule(
    data_doc: BaseDataDocument,
    lines_path: str,
    rule: FieldRule,
    rows: list[RowAccessor] | None = None,
) -> str | None:
    if not rule.path:
        return None

    row_list = rows if rows is not None else data_doc.iter_rows(lines_path)

    if rule.row_mode in ("unique_join", "all_join"):
        collected: list[str] = []
        seen: set[str] = set()
        for row in row_list:
            rv = _resolve_multi_paths(
                row.get,
                rule.path,
                combine_mode=rule.combine_mode,
                delimiter=rule.delimiter,
            )
            if rv is not None and str(rv).strip() != "":
                cleaned = str(rv).strip()
                if rule.row_mode == "unique_join":
                    if cleaned not in seen:
                        seen.add(cleaned)
                        collected.append(cleaned)
                else:
                    collected.append(cleaned)
        if collected:
            return _unescape_sep(rule.row_delimiter, ", ").join(collected)
        return _resolve_multi_paths(
            data_doc.query_scalar,
            rule.path,
            combine_mode=rule.combine_mode,
            delimiter=rule.delimiter,
        )

    # row_mode == "first": when combining multiple fields (especially line/row cols), evaluate row-by-row first
    if isinstance(rule.path, list) and len(rule.path) > 1 and row_list:
        for row in row_list:
            rv = _resolve_multi_paths(
                lambda p, r=row: (
                    v
                    if (v := r.get(p)) is not None and str(v).strip() != ""
                    else data_doc.query_scalar(p)
                ),
                rule.path,
                combine_mode=rule.combine_mode,
                delimiter=rule.delimiter,
            )
            if rv is not None and str(rv).strip() != "":
                return rv

    return _resolve_multi_paths(
        data_doc.query_scalar,
        rule.path,
        combine_mode=rule.combine_mode,
        delimiter=rule.delimiter,
    )


def map_invoice(
    *,
    pdf_path: str | Path | None,
    data_path: str | Path,
    profile: MappingProfile,
    manual_overrides: dict[str, Any] | None = None,
    strict_missing: bool = False,
) -> MappingResult:
    """Map an old PDF + structured export (XML/CSV/JSON) into a CanonicalInvoice using a MappingProfile."""
    invoice = CanonicalInvoice()
    invoice.seller.country_code = profile.default_country
    invoice.buyer.country_code = profile.default_country
    warnings: list[str] = []

    data_doc: BaseDataDocument = load_data_document(data_path, profile.data_source)
    pdf_ext: PdfPageExtractor | None = None
    if pdf_path is not None and Path(pdf_path).exists():
        pdf_ext = PdfPageExtractor(
            pdf_path,
            default_ocr_mode=profile.pdf_extraction.ocr_mode,
            ocr_lang=profile.pdf_extraction.ocr_lang,
            dpi=profile.pdf_extraction.dpi,
        )

    zone_cache: dict[str, tuple[str, str]] = {}
    addr_cache: dict[str, tuple[dict[str, str], str]] = {}

    def _read_zone(rule: FieldRule) -> tuple[str, str, str]:
        if pdf_ext is None:
            return "", "pdf_text", "no PDF loaded"
        if rule.zone:
            zcfg = profile.pdf_extraction.zones.get(rule.zone)
            if zcfg is None:
                warnings.append(f"Profile references undefined PDF zone {rule.zone!r}")
                return "", "pdf_text", f"missing zone {rule.zone}"
            cache_key = f"zone:{rule.zone}"
            if cache_key not in zone_cache:
                zres = pdf_ext.extract_zone(page=zcfg.page, bbox=zcfg.bbox, ocr_mode=zcfg.ocr_mode)
                zone_cache[cache_key] = (zres.text, zres.method)
            txt, method = zone_cache[cache_key]
            return txt, method, f"zone={rule.zone} (page={zcfg.page})"
        else:
            page_spec = rule.page if rule.page is not None else "first"
            cache_key = f"inline:{page_spec}:{rule.bbox}"
            if cache_key not in zone_cache:
                zres = pdf_ext.extract_zone(page=page_spec, bbox=rule.bbox)
                zone_cache[cache_key] = (zres.text, zres.method)
            txt, method = zone_cache[cache_key]
            return txt, method, f"page={page_spec} bbox={rule.bbox}"

    rows = data_doc.iter_rows(profile.data_source.lines_path)

    # 1. Resolve header, seller, buyer, payment, extracted_totals fields
    for field_path, rule_list in profile.fields.items():
        for rule in rule_list:
            raw_val: Any = None
            src_type: str = "static"
            detail = ""

            if rule.source == "static":
                raw_val = rule.value
                src_type = "static"
                detail = "profile static value"
            elif rule.source == "data":
                if rule.path:
                    raw_val = _resolve_document_data_rule(
                        data_doc,
                        profile.data_source.lines_path,
                        rule,
                        rows=rows,
                    )
                    src_type = "data"
                    detail = f"{data_doc.format_name}:{rule.path} ({rule.combine_mode}/{rule.row_mode})"
            elif rule.source == "pdf":
                z_txt, method, z_detail = _read_zone(rule)
                raw_val = apply_regex_capture(z_txt, rule.regex)
                src_type = method
                detail = f"{z_detail}" + (f" regex={rule.regex!r}" if rule.regex else "")
            elif rule.source == "pdf_address_block":
                z_txt, method, z_detail = _read_zone(rule)
                cache_k = z_detail
                if cache_k not in addr_cache:
                    addr_cache[cache_k] = (
                        parse_german_address_block(z_txt, default_country=profile.default_country),
                        method,
                    )
                parsed_addr, addr_method = addr_cache[cache_k]
                part_key = rule.address_part or field_path.split(".")[-1]
                raw_val = parsed_addr.get(part_key)
                src_type = addr_method
                detail = f"{z_detail} address.{part_key}"

            if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
                continue

            try:
                transformed = apply_transforms(
                    raw_val,
                    rule.transforms,
                    unit_map=profile.unit_map,
                    default_unit_code=profile.default_unit_code,
                    vat_map=profile.vat_category_map,
                    default_country=profile.default_country,
                )
                coerced = _coerce_for_target_field(field_path, transformed, profile)
            except Exception as exc:
                warnings.append(f"Field {field_path}: transform failed on {raw_val!r} ({exc})")
                continue

            if coerced is not None and (not isinstance(coerced, str) or coerced.strip() != ""):
                _set_nested_field(invoice, field_path, coerced)
                invoice.provenance[field_path] = FieldProvenance(
                    field_path=field_path,
                    source_type=src_type,  # type: ignore[arg-type]
                    detail=detail,
                    raw_value=str(raw_val)[:120],
                )
                break

    # 2. Apply manual user overrides (from UI manual input or CLI --set)
    for field_path, raw_override in (manual_overrides or {}).items():
        if raw_override is None or (isinstance(raw_override, str) and not raw_override.strip()):
            continue
        coerced = _coerce_for_target_field(field_path, raw_override, profile)
        if coerced is not None:
            _set_nested_field(invoice, field_path, coerced, overwrite=True)
            invoice.provenance[field_path] = FieldProvenance(
                field_path=field_path,
                source_type="manual",
                detail="manual user input",
                raw_value=str(raw_override)[:120],
            )

    # 3. Map line items from structured export
    skipped_rows = 0
    folded_comment_rows = 0
    pending_next_comments: list[str] = []
    fold_rule = profile.data_source.fold_comment_row

    def _eval_line_rule(row: RowAccessor, flat_ctx: dict[str, Any], lrule: LineFieldRule | None) -> Any:
        if lrule is None:
            return None
        val: Any = None
        if lrule.path:
            val = _resolve_multi_paths(
                row.get,
                lrule.path,
                combine_mode=lrule.combine_mode,
                delimiter=lrule.delimiter,
            )
        elif lrule.template:
            val = render_template(lrule.template, flat_ctx)
        elif lrule.static is not None:
            val = lrule.static

        if (val is None or (isinstance(val, str) and not val.strip())) and lrule.default is not None:
            val = lrule.default
        if val is None:
            return None
        return apply_transforms(
            val,
            lrule.transforms,
            unit_map=profile.unit_map,
            default_unit_code=profile.default_unit_code,
            vat_map=profile.vat_category_map,
            default_country=profile.default_country,
        )

    lf = profile.line_fields
    seq_idx = 0
    for row_num, row in enumerate(rows, start=1):
        # Check comment-folding rule first so comment rows aren't discarded if configured to fold
        if fold_rule is not None and _matches_condition(row, fold_rule.when):
            comment_txt = (
                _resolve_multi_paths(
                    row.get,
                    fold_rule.text_path,
                    combine_mode=fold_rule.combine_mode,
                    delimiter=fold_rule.column_delimiter,
                )
                or ""
            ).strip()
            if comment_txt:
                folded_comment_rows += 1
                if fold_rule.attach_to == "previous" and invoice.lines:
                    prev = invoice.lines[-1]
                    sep = _unescape_sep(fold_rule.delimiter, "\n")
                    cur = str(getattr(prev, fold_rule.target_field) or "").strip()
                    if fold_rule.fold_mode == "choice":
                        if not cur:
                            setattr(prev, fold_rule.target_field, comment_txt)
                    else:
                        updated = f"{cur}{sep}{comment_txt}" if cur else comment_txt
                        setattr(prev, fold_rule.target_field, updated)
                else:
                    pending_next_comments.append(comment_txt)
            else:
                skipped_rows += 1
            continue

        # Check explicit skip_row_if conditions
        if any(_matches_condition(row, cond) for cond in profile.data_source.skip_row_if):
            skipped_rows += 1
            continue

        flat_ctx = row.to_flat_dict()
        raw_name = _eval_line_rule(row, flat_ctx, lf.get("name"))
        raw_qty = _eval_line_rule(row, flat_ctx, lf.get("quantity"))
        raw_price = _eval_line_rule(row, flat_ctx, lf.get("net_unit_price"))

        if raw_qty is None or raw_price is None:
            warnings.append(
                f"Row {row_num}: skipped incomplete line item (name={raw_name!r}, qty={raw_qty!r}, price={raw_price!r})"
            )
            skipped_rows += 1
            continue

        if pending_next_comments and fold_rule and fold_rule.target_field == "name":
            between_sep = _unescape_sep(fold_rule.delimiter, " | ")
            attach_sep = _unescape_sep(fold_rule.delimiter, " — ")
            cur_name = str(raw_name).strip() if raw_name is not None else ""
            if fold_rule.fold_mode == "choice":
                prefix = pending_next_comments[0]
                pending_next_comments.clear()
                if not cur_name:
                    raw_name = prefix
            else:
                prefix = between_sep.join(pending_next_comments)
                pending_next_comments.clear()
                raw_name = f"{prefix}{attach_sep}{cur_name}" if cur_name else prefix

        if raw_name is None or (isinstance(raw_name, str) and not str(raw_name).strip()):
            warnings.append(
                f"Row {row_num}: skipped incomplete line item (name={raw_name!r}, qty={raw_qty!r}, price={raw_price!r})"
            )
            skipped_rows += 1
            continue

        seq_idx += 1
        line_id_val = _eval_line_rule(row, flat_ctx, lf.get("line_id"))
        line_id = str(line_id_val).strip() if line_id_val else str(seq_idx)

        qty = parse_decimal(raw_qty)
        net_price = parse_decimal(raw_price)
        if qty is None or net_price is None:
            warnings.append(f"Row {row_num}: invalid numeric quantity or price")
            skipped_rows += 1
            continue

        base_qty_raw = _eval_line_rule(row, flat_ctx, lf.get("price_base_quantity"))
        base_qty = parse_decimal(base_qty_raw) if base_qty_raw is not None else Decimal("1")
        if not base_qty or base_qty == 0:
            base_qty = Decimal("1")

        disc_raw = _eval_line_rule(row, flat_ctx, lf.get("line_discount_amount"))
        disc_amt = abs(d) if (disc_raw is not None and (d := parse_decimal(disc_raw)) is not None and d != 0) else None

        line_net_raw = _eval_line_rule(row, flat_ctx, lf.get("line_net_amount"))
        line_net = parse_decimal(line_net_raw) if line_net_raw is not None else None

        unit_raw = _eval_line_rule(row, flat_ctx, lf.get("unit_code"))
        unit_code = map_unit_code(
            unit_raw,
            custom_map=profile.unit_map,
            default_code=profile.default_unit_code,
        )

        vat_rate_raw = _eval_line_rule(row, flat_ctx, lf.get("vat_rate"))
        vat_rate = parse_decimal(vat_rate_raw) if vat_rate_raw is not None else Decimal("19.00")
        if vat_rate is None:
            vat_rate = Decimal("19.00")

        vat_cat_raw = _eval_line_rule(row, flat_ctx, lf.get("vat_category"))
        if vat_cat_raw is not None:
            vat_cat = vat_category_from_rate(vat_cat_raw, custom_vat_map=profile.vat_category_map)
        else:
            vat_cat = vat_category_from_rate(vat_rate, custom_vat_map=profile.vat_category_map)

        desc = _eval_line_rule(row, flat_ctx, lf.get("description"))
        line_note = _eval_line_rule(row, flat_ctx, lf.get("line_note"))

        if pending_next_comments:
            between_sep = _unescape_sep(fold_rule.delimiter if fold_rule else None, " | ")
            default_attach = " | " if (fold_rule and fold_rule.target_field == "line_note") else " — "
            attach_sep = _unescape_sep(fold_rule.delimiter if fold_rule else None, default_attach)
            if fold_rule and fold_rule.fold_mode == "choice":
                prefix = pending_next_comments[0]
                pending_next_comments.clear()
                if fold_rule.target_field == "line_note":
                    if not (line_note and str(line_note).strip()):
                        line_note = prefix
                else:
                    if not (desc and str(desc).strip()):
                        desc = prefix
            else:
                prefix = between_sep.join(pending_next_comments)
                pending_next_comments.clear()
                if fold_rule and fold_rule.target_field == "line_note":
                    cur_note = str(line_note).strip() if line_note is not None else ""
                    line_note = f"{prefix}{attach_sep}{cur_note}" if cur_note else prefix
                else:
                    cur_desc = str(desc).strip() if desc is not None else ""
                    desc = f"{prefix}{attach_sep}{cur_desc}" if cur_desc else prefix

        item = InvoiceLineItem(
            line_id=line_id,
            name=str(raw_name).strip(),
            description=str(desc).strip() if desc else None,
            seller_item_id=str(v).strip() if (v := _eval_line_rule(row, flat_ctx, lf.get("seller_item_id"))) else None,
            buyer_item_id=str(v).strip() if (v := _eval_line_rule(row, flat_ctx, lf.get("buyer_item_id"))) else None,
            gtin=str(v).strip() if (v := _eval_line_rule(row, flat_ctx, lf.get("gtin"))) else None,
            quantity=qty,
            unit_code=unit_code,
            net_unit_price=net_price,
            price_base_quantity=base_qty,
            line_discount_amount=disc_amt,
            line_net_amount=line_net,
            vat_category=vat_cat,
            vat_rate=vat_rate,
            line_note=str(line_note).strip() if line_note else None,
        )
        invoice.lines.append(item)

    # Ensure unique line IDs across long exports (BR-21 / duplicate BT-126 protection)
    seen_ids: set[str] = set()
    for idx, ln in enumerate(invoice.lines, start=1):
        if ln.line_id in seen_ids:
            ln.line_id = f"{ln.line_id}-{idx}"
        seen_ids.add(ln.line_id)

    missing = invoice.detect_missing_fields(
        extra_required=profile.required_fields,
        require_delivery_date=profile.require_delivery_date,
    )
    if not invoice.lines:
        missing.insert(
            0,
            MissingFieldIssue(
                field_path="lines",
                bt_id="BG-25",
                label="Invoice Line Items",
                reason=f"Zero valid line items matched lines_path={profile.data_source.lines_path!r} (BR-16 requires >= 1 line)",
                suggested_page="first",
            ),
        )

    if strict_missing and missing:
        raise MissingFieldsError(missing)

    return MappingResult(
        invoice=invoice,
        missing_fields=missing,
        skipped_rows=skipped_rows,
        folded_comment_rows=folded_comment_rows,
        warnings=warnings,
    )

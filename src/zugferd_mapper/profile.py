from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field


class RowCondition(BaseModel):
    field: str
    equals: str | None = None
    not_equals: str | None = None
    is_empty: bool | None = None
    matches_regex: str | None = None


class CommentFoldRule(BaseModel):
    when: RowCondition
    text_path: str | list[str]
    combine_mode: Literal["choice", "join"] = "join"
    column_delimiter: str = " - "
    fold_mode: Literal["join", "choice"] = "join"
    delimiter: str | None = None
    attach_to: Literal["next", "previous"] = "next"
    target_field: Literal["name", "description", "line_note"] = "description"


class DataSourceConfig(BaseModel):
    format: Literal["auto", "xml", "excel_xml", "csv", "json"] = "auto"
    encoding: str = "utf-8"
    csv_delimiter: str = ";"
    namespaces: dict[str, str] = Field(default_factory=dict)
    lines_path: str = "//Position"
    skip_row_if: list[RowCondition] = Field(default_factory=list)
    fold_comment_row: CommentFoldRule | None = None


class PdfZoneConfig(BaseModel):
    page: Literal["first", "last"] | int = "first"
    bbox: tuple[float, float, float, float] | None = None
    ocr_mode: Literal["inherit", "auto", "force_ocr", "text_only"] = "inherit"


class PdfExtractionConfig(BaseModel):
    ocr_mode: Literal["auto", "force_ocr", "text_only"] = "auto"
    ocr_lang: str = "deu+eng"
    dpi: int = 300
    zones: dict[str, PdfZoneConfig] = Field(default_factory=dict)


class FieldRule(BaseModel):
    source: Literal["static", "data", "pdf", "pdf_address_block"]
    value: Any = None
    path: str | list[str] | None = None
    combine_mode: Literal["choice", "join"] = "choice"
    delimiter: str = " "
    row_mode: Literal["first", "unique_join", "all_join"] = "first"
    row_delimiter: str = ", "
    zone: str | None = None
    page: Literal["first", "last"] | int | None = None
    bbox: tuple[float, float, float, float] | None = None
    regex: str | None = None
    address_part: Literal["name", "street", "street2", "postal_code", "city", "country_code"] | None = None
    transforms: list[str] = Field(default_factory=list)


class LineFieldRule(BaseModel):
    path: str | list[str] | None = None
    combine_mode: Literal["choice", "join"] = "choice"
    delimiter: str = " "
    static: Any = None
    template: str | None = None
    transforms: list[str] = Field(default_factory=list)
    default: Any = None


class ReconciliationConfig(BaseModel):
    enabled: bool = True
    compare_pdf_gross: bool = True
    compare_pdf_net: bool = True
    compare_pdf_vat: bool = False
    rounding_tolerance: Decimal = Decimal("0.02")


class MappingProfile(BaseModel):
    profile_name: str = "default_profile"
    description: str = ""
    target_profile: Literal["EN16931"] = "EN16931"
    default_country: str = "DE"
    default_unit_code: str = "C62"
    require_delivery_date: bool = True
    required_fields: list[str] = Field(default_factory=list)

    data_source: DataSourceConfig = Field(default_factory=DataSourceConfig)
    pdf_extraction: PdfExtractionConfig = Field(default_factory=PdfExtractionConfig)

    # Each field_path can have either a single FieldRule or a fallback list of FieldRules
    fields: dict[str, list[FieldRule]] = Field(default_factory=dict)
    line_fields: dict[str, LineFieldRule] = Field(default_factory=dict)

    unit_map: dict[str, str] = Field(default_factory=dict)
    vat_category_map: dict[str, str] = Field(default_factory=dict)
    reconciliation: ReconciliationConfig = Field(default_factory=ReconciliationConfig)

    @classmethod
    def from_yaml_str(cls, content: str) -> MappingProfile:
        raw = yaml.safe_load(content) or {}
        return cls.from_dict(raw)

    @classmethod
    def from_file(cls, path: str | Path) -> MappingProfile:
        return cls.from_yaml_str(Path(path).read_text(encoding="utf-8"))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MappingProfile:
        data = dict(raw)
        # Allow shorthand single dict instead of list in 'fields'
        raw_fields = data.get("fields") or {}
        norm_fields: dict[str, list[Any]] = {}
        for k, v in raw_fields.items():
            if isinstance(v, list):
                norm_fields[k] = v
            elif isinstance(v, dict):
                norm_fields[k] = [v]
            else:
                norm_fields[k] = [{"source": "static", "value": v}]
        data["fields"] = norm_fields

        raw_line_fields = data.get("line_fields") or {}
        norm_lines: dict[str, Any] = {}
        for k, v in raw_line_fields.items():
            if isinstance(v, (str, list)):
                norm_lines[k] = {"path": v}
            else:
                norm_lines[k] = v
        data["line_fields"] = norm_lines
        return cls.model_validate(data)

    def to_yaml_str(self) -> str:
        dumped = self.model_dump(mode="json", exclude_none=True)
        return yaml.safe_dump(dumped, sort_keys=False, allow_unicode=True, width=100)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_yaml_str(), encoding="utf-8")

from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from zugferd_mapper.data_readers import DataInspectionResult, inspect_data_file
from zugferd_mapper.models import FIELD_CATALOG
from zugferd_mapper.pdf_extractor import PdfPageExtractor, apply_regex_capture
from zugferd_mapper.pipeline import convert_batch, convert_single_invoice, discover_invoice_pairs, run_dry_run
from zugferd_mapper.profile import MappingProfile
from zugferd_mapper.transforms import BUILTIN_UNIT_MAP, parse_german_address_block

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROFILES_DIR = PROJECT_ROOT / "profiles"
SAMPLES_DIR = PROJECT_ROOT / "samples"
STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSIONS_ROOT = Path(tempfile.gettempdir()) / "zugferd_mapper_sessions"

PROFILES_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
SESSIONS_ROOT.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="ZUGFeRD EN 16931 Studio", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class WorkspaceSession(BaseModel):
    session_id: str
    pdf_path: str
    data_path: str
    pdf_name: str
    data_name: str
    total_pages: int
    first_page_size: tuple[int, int]
    last_page_size: tuple[int, int]
    data_inspection: DataInspectionResult
    suggested_profile: str | None = None


_SESSIONS: dict[str, WorkspaceSession] = {}


class ZonePreviewRequest(BaseModel):
    page: Literal["first", "last"] = "first"
    bbox: tuple[float, float, float, float] | None = None
    ocr_mode: Literal["auto", "force_ocr", "text_only"] = "auto"
    regex: str | None = None
    address_part: Literal["name", "street", "street2", "postal_code", "city", "country_code"] | None = None


class DryRunRequest(BaseModel):
    profile_yaml: str
    manual_overrides: dict[str, Any] = Field(default_factory=dict)
    line_preview_limit: int = 100


class ConvertRequest(BaseModel):
    profile_yaml: str
    manual_overrides: dict[str, Any] = Field(default_factory=dict)
    validate_mustang: bool = True
    fail_on_reconcile_warn: bool = False


class SaveProfileRequest(BaseModel):
    profile_yaml: str


class FormatProfileRequest(BaseModel):
    profile: dict[str, Any]


class LoadSampleRequest(BaseModel):
    sample_stem: str


class BatchRunRequest(BaseModel):
    input_dir: str
    output_dir: str
    profile_yaml: str
    validate_mustang: bool = True
    workers: int = 2


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = STATIC_DIR / "index.html"
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.post("/api/profile/parse")
def parse_profile_yaml(req: SaveProfileRequest) -> dict[str, Any]:
    try:
        parsed = MappingProfile.from_yaml_str(req.profile_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid profile YAML: {exc}") from exc
    return {"yaml": parsed.to_yaml_str(), "parsed": parsed.model_dump(mode="json")}


@app.post("/api/profile/format")
def format_profile_dict(req: FormatProfileRequest) -> dict[str, Any]:
    try:
        parsed = MappingProfile.from_dict(req.profile)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid profile object: {exc}") from exc
    return {"yaml": parsed.to_yaml_str(), "parsed": parsed.model_dump(mode="json")}


@app.get("/api/catalog")
def get_catalog() -> dict[str, Any]:
    profiles = sorted(p.stem for p in PROFILES_DIR.glob("*.yaml"))
    samples = []
    for pdf_p, data_p in discover_invoice_pairs(SAMPLES_DIR):
        samples.append(
            {
                "stem": pdf_p.stem,
                "pdf_name": pdf_p.name,
                "data_name": data_p.name,
                "format": data_p.suffix.lstrip(".").lower(),
            }
        )
    return {
        "fields": [m.model_dump(mode="json") for m in FIELD_CATALOG.values()],
        "profiles": profiles,
        "samples": samples,
        "default_samples_dir": str(SAMPLES_DIR),
        "default_out_dir": str(PROJECT_ROOT / "outbox"),
        "builtin_units_sample": dict(list(BUILTIN_UNIT_MAP.items())[:25]),
    }


@app.get("/api/profiles/{name}")
def get_profile(name: str) -> dict[str, Any]:
    safe_name = Path(name).stem
    base_dir = SESSIONS_ROOT if safe_name == "_draft" else PROFILES_DIR
    target = base_dir / f"{safe_name}.yaml"
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Profile {safe_name!r} not found")
    yaml_text = target.read_text(encoding="utf-8")
    parsed = MappingProfile.from_yaml_str(yaml_text)
    return {"name": safe_name, "yaml": yaml_text, "parsed": parsed.model_dump(mode="json")}


@app.put("/api/profiles/{name}")
def save_profile(name: str, req: SaveProfileRequest) -> dict[str, Any]:
    safe_name = "".join(ch for ch in Path(name).stem if ch.isalnum() or ch in ("_", "-"))
    if not safe_name:
        raise HTTPException(status_code=400, detail="Invalid profile name")
    try:
        parsed = MappingProfile.from_yaml_str(req.profile_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid profile YAML: {exc}") from exc
    parsed.profile_name = safe_name
    base_dir = SESSIONS_ROOT if safe_name == "_draft" else PROFILES_DIR
    target = base_dir / f"{safe_name}.yaml"
    target.write_text(parsed.to_yaml_str(), encoding="utf-8")
    return {"saved": safe_name, "yaml": parsed.to_yaml_str()}


def _init_session(pdf_file: Path, data_file: Path, suggested_profile: str | None = None) -> WorkspaceSession:
    sid = uuid.uuid4().hex[:12]
    sdir = SESSIONS_ROOT / sid
    sdir.mkdir(parents=True, exist_ok=True)

    ext = PdfPageExtractor(pdf_file)
    png1, w1, h1, _, total_pages = ext.render_page_png_bytes("first", dpi=150)
    (sdir / "page_first.png").write_bytes(png1)

    if total_pages > 1:
        png_last, wl, hl, _, _ = ext.render_page_png_bytes("last", dpi=150)
    else:
        png_last, wl, hl = png1, w1, h1
    (sdir / "page_last.png").write_bytes(png_last)

    inspection = inspect_data_file(data_file)
    if suggested_profile is None and inspection.detected_format == "excel_xml":
        if (PROFILES_DIR / "local_hm.yaml").exists():
            suggested_profile = "local_hm"
        elif (PROFILES_DIR / "hm_spreadsheet_xml.yaml").exists():
            suggested_profile = "hm_spreadsheet_xml"
    ws = WorkspaceSession(
        session_id=sid,
        pdf_path=str(pdf_file),
        data_path=str(data_file),
        pdf_name=pdf_file.name,
        data_name=data_file.name,
        total_pages=total_pages,
        first_page_size=(w1, h1),
        last_page_size=(wl, hl),
        data_inspection=inspection,
        suggested_profile=suggested_profile,
    )
    _SESSIONS[sid] = ws
    return ws


@app.post("/api/session/upload")
async def upload_session(
    pdf: UploadFile = File(...),
    data: UploadFile = File(...),
) -> dict[str, Any]:
    up_dir = SESSIONS_ROOT / f"upload_{uuid.uuid4().hex[:10]}"
    up_dir.mkdir(parents=True, exist_ok=True)

    pdf_name = Path(pdf.filename or "invoice.pdf").name
    data_name = Path(data.filename or "items.xml").name
    pdf_dest = up_dir / pdf_name
    data_dest = up_dir / data_name

    with pdf_dest.open("wb") as fp:
        shutil.copyfileobj(pdf.file, fp)
    with data_dest.open("wb") as fd:
        shutil.copyfileobj(data.file, fd)

    ws = _init_session(pdf_dest, data_dest)
    return ws.model_dump(mode="json")


@app.post("/api/session/load-sample")
def load_sample_session(req: LoadSampleRequest) -> dict[str, Any]:
    pairs = {p.stem: (p, d) for p, d in discover_invoice_pairs(SAMPLES_DIR)}
    if req.sample_stem not in pairs:
        # Also allow loading arbitrary pair from path stem if inside workspace
        candidate_pdf = Path(req.sample_stem)
        if candidate_pdf.exists():
            for ext in (".xml", ".csv", ".json"):
                cand_d = candidate_pdf.with_suffix(ext)
                if cand_d.exists():
                    ws = _init_session(candidate_pdf, cand_d)
                    return ws.model_dump(mode="json")
        raise HTTPException(status_code=404, detail=f"Sample {req.sample_stem!r} not found")

    pdf_p, data_p = pairs[req.sample_stem]
    matching_prof = req.sample_stem if (PROFILES_DIR / f"{req.sample_stem}.yaml").exists() else None
    if not matching_prof:
        if data_p.suffix.lower() == ".xml" and (PROFILES_DIR / "example_legacy_xml.yaml").exists():
            matching_prof = "example_legacy_xml"
        elif data_p.suffix.lower() == ".csv" and (PROFILES_DIR / "example_legacy_csv.yaml").exists():
            matching_prof = "example_legacy_csv"

    ws = _init_session(pdf_p, data_p, suggested_profile=matching_prof)
    return ws.model_dump(mode="json")


def _get_ws(session_id: str) -> WorkspaceSession:
    ws = _SESSIONS.get(session_id)
    if not ws:
        raise HTTPException(status_code=404, detail="Session expired or not found")
    return ws


@app.get("/api/session/{session_id}/page/{which}.png")
def get_page_png(session_id: str, which: Literal["first", "last"]) -> Response:
    _get_ws(session_id)
    img_path = SESSIONS_ROOT / session_id / f"page_{which}.png"
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Rendered page not found")
    return FileResponse(str(img_path), media_type="image/png")


@app.post("/api/session/{session_id}/extract-zone")
def extract_zone_live(session_id: str, req: ZonePreviewRequest) -> dict[str, Any]:
    ws = _get_ws(session_id)
    try:
        ext = PdfPageExtractor(ws.pdf_path, default_ocr_mode=req.ocr_mode, dpi=300)
        zres = ext.extract_zone(page=req.page, bbox=req.bbox, ocr_mode=req.ocr_mode)
        captured = apply_regex_capture(zres.text, req.regex)
        address_parsed = parse_german_address_block(zres.text)
        if req.address_part:
            captured = address_parsed.get(req.address_part)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "raw_text": zres.text,
        "method": zres.method,
        "page_index": zres.page_index,
        "total_pages": zres.total_pages,
        "bbox": zres.bbox,
        "captured_value": captured,
        "address_parsed": address_parsed,
    }


def _serialize_pipeline_result(res, line_limit: int = 100) -> dict[str, Any]:
    payload = res.model_dump(mode="json")
    if payload.get("mapping") and payload["mapping"].get("invoice"):
        lines = payload["mapping"]["invoice"].get("lines") or []
        payload["mapping"]["total_lines_count"] = len(lines)
        payload["mapping"]["invoice"]["lines"] = lines[:line_limit]
    return payload


@app.post("/api/session/{session_id}/dry-run")
def api_dry_run(session_id: str, req: DryRunRequest) -> dict[str, Any]:
    ws = _get_ws(session_id)
    try:
        prof = MappingProfile.from_yaml_str(req.profile_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Profile YAML syntax error: {exc}") from exc

    try:
        res = run_dry_run(
            pdf_path=ws.pdf_path,
            data_path=ws.data_path,
            profile=prof,
            manual_overrides=req.manual_overrides,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _serialize_pipeline_result(res, line_limit=req.line_preview_limit)


@app.post("/api/session/{session_id}/convert")
def api_convert(session_id: str, req: ConvertRequest) -> dict[str, Any]:
    ws = _get_ws(session_id)
    try:
        prof = MappingProfile.from_yaml_str(req.profile_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Profile YAML syntax error: {exc}") from exc

    out_path = SESSIONS_ROOT / session_id / f"{Path(ws.pdf_name).stem}_zugferd.pdf"
    try:
        res = convert_single_invoice(
            pdf_path=ws.pdf_path,
            data_path=ws.data_path,
            profile=prof,
            output_pdf=out_path,
            manual_overrides=req.manual_overrides,
            validate=req.validate_mustang,
            fail_on_reconcile_warn=req.fail_on_reconcile_warn,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = _serialize_pipeline_result(res, line_limit=100)
    if res.output_pdf and Path(res.output_pdf).exists():
        payload["download_url"] = f"/api/session/{session_id}/download"
    return payload


@app.get("/api/session/{session_id}/download")
def download_generated_pdf(session_id: str) -> FileResponse:
    ws = _get_ws(session_id)
    out_path = SESSIONS_ROOT / session_id / f"{Path(ws.pdf_name).stem}_zugferd.pdf"
    if not out_path.exists():
        raise HTTPException(status_code=404, detail="Generated ZUGFeRD PDF not found")
    return FileResponse(
        str(out_path),
        media_type="application/pdf",
        filename=out_path.name,
    )


@app.post("/api/batch/run")
def api_batch_run(req: BatchRunRequest) -> dict[str, Any]:
    in_dir = Path(req.input_dir)
    if not in_dir.exists() or not in_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"Input directory {req.input_dir!r} does not exist")
    try:
        prof = MappingProfile.from_yaml_str(req.profile_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Profile YAML syntax error: {exc}") from exc

    results = convert_batch(
        input_dir=in_dir,
        output_dir=Path(req.output_dir),
        profile=prof,
        validate=req.validate_mustang,
        workers=req.workers,
    )
    return {
        "count": len(results),
        "results": [_serialize_pipeline_result(r, line_limit=5) for r in results],
    }

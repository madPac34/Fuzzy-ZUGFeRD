from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from zugferd_mapper.data_readers import inspect_data_file
from zugferd_mapper.pdf_extractor import PdfPageExtractor, apply_regex_capture
from zugferd_mapper.pipeline import convert_batch, convert_single_invoice, run_dry_run
from zugferd_mapper.profile import FieldRule, MappingProfile, PdfZoneConfig

app = typer.Typer(
    name="zugferd-map",
    help="Universal offline ZUGFeRD 2.x (EN 16931) dynamic mapper, OCR extractor, and PDF/A-3b generator.",
    no_args_is_help=True,
)
console = Console()


def _parse_kv_overrides(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise typer.BadParameter(f"Expected field.path=value, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _render_missing_table(missing) -> Table:
    tbl = Table(title="Missing Required EN 16931 Fields", show_lines=True)
    tbl.add_column("Field Path", style="bold yellow")
    tbl.add_column("BT-ID", style="cyan")
    tbl.add_column("Label")
    tbl.add_column("Suggested PDF Page")
    tbl.add_column("Reason", style="red")
    for m in missing:
        tbl.add_row(m.field_path, m.bt_id, m.label, m.suggested_page, m.reason)
    return tbl


@app.command()
def inspect(
    data: Annotated[Path, typer.Option("--data", "-d", exists=True, help="Path to XML, CSV, or JSON export")],
    pdf: Annotated[Optional[Path], typer.Option("--pdf", "-p", exists=True, help="Optional legacy PDF invoice")] = None,
    ocr_mode: Annotated[str, typer.Option("--ocr-mode", help="auto | force_ocr | text_only")] = "auto",
    save_skeleton: Annotated[Optional[Path], typer.Option("--save-skeleton", help="Write a starter YAML profile")] = None,
) -> None:
    """Inspect an unknown XML/CSV/JSON export and Page 1 / Last Page of a legacy PDF."""
    info = inspect_data_file(data)
    console.print(Panel(f"Detected Data Format: [bold cyan]{info.detected_format.upper()}[/bold cyan]", title="Data Inspection"))

    if info.top_level_fields:
        t_top = Table(title="Discovered Document-Level Fields")
        t_top.add_column("Path", style="green")
        t_top.add_column("Sample Values")
        for f in info.top_level_fields[:30]:
            t_top.add_row(f.path, " | ".join(f.sample_values))
        console.print(t_top)

    for col in info.collections:
        t_col = Table(title=f"Candidate Line-Item Collection: [bold]{col.lines_path}[/bold] ({col.count} rows)")
        t_col.add_column("Relative Field Path", style="cyan")
        t_col.add_column("Sample Values")
        for f in col.fields:
            t_col.add_row(f.path, " | ".join(f.sample_values))
        console.print(t_col)

    if pdf:
        ext = PdfPageExtractor(pdf, default_ocr_mode=ocr_mode)  # type: ignore[arg-type]
        p1 = ext.extract_zone(page="first")
        console.print(
            Panel(
                p1.text[:1500] or "(empty)",
                title=f"PDF Page 1 of {ext.total_pages} [method={p1.method}]",
            )
        )
        if ext.total_pages > 1:
            plast = ext.extract_zone(page="last")
            console.print(
                Panel(
                    plast.text[:1500] or "(empty)",
                    title=f"PDF Last Page ({ext.total_pages}) [method={plast.method}]",
                )
            )

    if save_skeleton:
        prof = MappingProfile(profile_name=save_skeleton.stem)
        prof.data_source.format = info.detected_format
        if info.collections:
            prof.data_source.lines_path = info.collections[0].lines_path
        prof.save(save_skeleton)
        console.print(f"[bold green]Saved starter profile skeleton to {save_skeleton}[/bold green]")


@app.command()
def convert(
    pdf: Annotated[Path, typer.Option("--pdf", "-p", exists=True, help="Legacy PDF invoice")],
    data: Annotated[Path, typer.Option("--data", "-d", exists=True, help="XML, CSV, or JSON line-item export")],
    profile: Annotated[Path, typer.Option("--profile", "-c", exists=True, help="YAML mapping profile")],
    out: Annotated[Path, typer.Option("--out", "-o", help="Output ZUGFeRD PDF/A-3b path")],
    set_field: Annotated[Optional[list[str]], typer.Option("--set", "-s", help="Manual override field.path=value")] = None,
    interactive: Annotated[bool, typer.Option("--interactive/--no-interactive", "-i", help="Prompt to enter or OCR-pick missing fields")] = False,
    validate: Annotated[bool, typer.Option("--validate/--no-validate", help="Run offline Mustang CLI validation")] = True,
    fail_on_reconcile_warn: Annotated[bool, typer.Option("--fail-on-reconcile-warn", help="Fail if rounding drift warning occurs")] = False,
) -> None:
    """Convert a legacy PDF + XML/CSV/JSON export into a validated ZUGFeRD EN 16931 PDF/A-3b document."""
    prof = MappingProfile.from_file(profile)
    overrides = _parse_kv_overrides(set_field)

    dry = run_dry_run(pdf_path=pdf, data_path=data, profile=prof, manual_overrides=overrides)
    if dry.mapping and dry.mapping.missing_fields:
        console.print(_render_missing_table(dry.mapping.missing_fields))
        if not interactive:
            console.print(
                "[bold red]Aborting due to missing required fields.[/bold red] "
                "Re-run with [bold]--interactive (-i)[/bold], pass [bold]--set field=value[/bold], "
                "or use [bold]zugferd-map serve[/bold] to pick OCR zones visually."
            )
            raise typer.Exit(code=2)

        ext = PdfPageExtractor(
            pdf,
            default_ocr_mode=prof.pdf_extraction.ocr_mode,
            ocr_lang=prof.pdf_extraction.ocr_lang,
            dpi=prof.pdf_extraction.dpi,
        )
        profile_modified = False
        for m in list(dry.mapping.missing_fields):
            console.print(f"\n[bold yellow]Resolve {m.field_path}[/bold yellow] ({m.bt_id} — {m.label})")
            mode = Prompt.ask(
                "Choose resolution method",
                choices=["manual", "ocr", "skip"],
                default="manual",
            )
            if mode == "manual":
                val = Prompt.ask(f"Enter value for {m.label}", default=m.placeholder or "")
                if val.strip():
                    overrides[m.field_path] = val.strip()
            elif mode == "ocr":
                pg = Prompt.ask("PDF page", choices=["first", "last"], default=m.suggested_page)
                bbox_str = Prompt.ask("Normalized bbox 'x0,y0,x1,y1' (or blank for full page)", default="")
                bbox = None
                if bbox_str.strip():
                    parts = [float(x.strip()) for x in bbox_str.split(",")]
                    if len(parts) == 4:
                        bbox = (parts[0], parts[1], parts[2], parts[3])
                zres = ext.extract_zone(page=pg, bbox=bbox, ocr_mode="auto")  # type: ignore[arg-type]
                console.print(Panel(zres.text[:600] or "(no text)", title=f"Extracted ({zres.method})"))
                rgx = Prompt.ask("Optional regex capture (blank to use entire extracted text)", default="")
                captured = apply_regex_capture(zres.text, rgx or None)
                console.print(f"Captured value: [bold green]{captured!r}[/bold green]")
                if captured:
                    overrides[m.field_path] = captured
                    if Confirm.ask(f"Save this OCR zone rule to {profile}?", default=False):
                        zname = f"zone_{m.field_path.replace('.', '_')}"
                        prof.pdf_extraction.zones[zname] = PdfZoneConfig(page=pg, bbox=bbox)  # type: ignore[arg-type]
                        prof.fields.setdefault(m.field_path, []).append(
                            FieldRule(source="pdf", zone=zname, regex=rgx or None)
                        )
                        profile_modified = True

        if profile_modified:
            prof.save(profile)
            console.print(f"[green]Updated profile {profile}[/green]")

    res = convert_single_invoice(
        pdf_path=pdf,
        data_path=data,
        profile=prof,
        output_pdf=out,
        manual_overrides=overrides,
        validate=validate,
        fail_on_reconcile_warn=fail_on_reconcile_warn,
    )

    if res.reconciliation:
        rec = res.reconciliation
        tot = rec.computed_totals
        console.print(
            f"Lines mapped: [bold]{len(res.mapping.invoice.lines) if res.mapping else 0}[/bold] | "
            f"Net: [bold]{tot.tax_basis_total_amount} EUR[/bold] | "
            f"VAT: [bold]{tot.tax_total_amount} EUR[/bold] | "
            f"Gross: [bold]{tot.grand_total_amount} EUR[/bold] | "
            f"Reconciliation: [bold]{rec.status}[/bold]"
        )
        for comp in rec.comparisons:
            console.print(
                f"  • {comp.label}: computed={comp.computed} vs ref={comp.reference} (delta={comp.delta}) [{comp.status}]"
            )

    if res.status == "NEEDS_INPUT" and res.mapping:
        console.print(_render_missing_table(res.mapping.missing_fields))
        raise typer.Exit(code=2)

    if res.status != "SUCCESS":
        console.print(f"[bold red]Conversion failed ({res.status}):[/bold red] {res.error_message}")
        if res.validation and res.validation.errors:
            for err in res.validation.errors[:10]:
                console.print(f"  [red][{err.section}] {err.message}[/red]")
        raise typer.Exit(code=1)

    val_badge = "Mustang VALID (PDF/A-3 + EN 16931)" if (res.validation and res.validation.overall_valid) else "Validation skipped"
    console.print(f"[bold green]Generated ZUGFeRD invoice:[/bold green] {res.output_pdf} ({val_badge})")


@app.command()
def batch(
    input_dir: Annotated[Path, typer.Option("--input-dir", "-i", exists=True, help="Directory of <name>.pdf + <name>.xml|csv|json pairs")],
    profile: Annotated[Path, typer.Option("--profile", "-c", exists=True, help="YAML mapping profile")],
    out_dir: Annotated[Path, typer.Option("--out-dir", "-o", help="Output directory")],
    workers: Annotated[int, typer.Option("--workers", "-w", help="Parallel worker count")] = 2,
    validate: Annotated[bool, typer.Option("--validate/--no-validate", help="Run Mustang CLI validation")] = True,
    report: Annotated[Optional[Path], typer.Option("--report", "-r", help="Optional JSON audit report path")] = None,
) -> None:
    """Batch-convert a folder of legacy PDFs and structured exports using a YAML profile."""
    prof = MappingProfile.from_file(profile)
    results = convert_batch(
        input_dir=input_dir,
        output_dir=out_dir,
        profile=prof,
        validate=validate,
        workers=workers,
    )

    tbl = Table(title=f"Batch Conversion Summary ({len(results)} invoice pairs)", show_lines=True)
    tbl.add_column("Invoice PDF")
    tbl.add_column("Lines", justify="right")
    tbl.add_column("Gross Total", justify="right")
    tbl.add_column("Reconcile")
    tbl.add_column("Status")
    tbl.add_column("Details")

    for r in results:
        lines_cnt = str(len(r.mapping.invoice.lines)) if r.mapping else "0"
        gross = str(r.reconciliation.computed_totals.grand_total_amount) if r.reconciliation else "-"
        rec_st = r.reconciliation.status if r.reconciliation else "-"
        style = "green" if r.status == "SUCCESS" else ("yellow" if r.status == "NEEDS_INPUT" else "red")
        detail = r.output_pdf or r.error_message or ""
        if r.status == "NEEDS_INPUT" and r.mapping:
            detail = "Missing: " + ", ".join(m.bt_id for m in r.mapping.missing_fields)
        tbl.add_row(Path(r.pdf_path).name, lines_cnt, gross, rec_st, f"[{style}]{r.status}[/{style}]", detail)

    console.print(tbl)
    if report:
        report.write_text(
            json.dumps([r.model_dump(mode="json") for r in results], indent=2),
            encoding="utf-8",
        )
        console.print(f"Saved JSON batch audit report to {report}")

    if any(r.status != "SUCCESS" for r in results):
        raise typer.Exit(code=1)


@app.command()
def doctor() -> None:
    """Verify all external binaries (Ghostscript, Tesseract DE/EN, OCRmyPDF, Java, Mustang-CLI) are installed."""
    from zugferd_mapper.system_tools import bootstrap_external_tools, check_tesseract_languages

    tools = bootstrap_external_tools()
    langs = check_tesseract_languages(tools.get("tesseract"))

    tbl = Table(title="ZUGFeRD Forge Environment Doctor", show_lines=True)
    tbl.add_column("Component", style="bold")
    tbl.add_column("Status")
    tbl.add_column("Resolved Path / Details")

    missing_required = False
    checks = [
        ("Python Runtime", True, tools.get("python") or ""),
        ("Ghostscript (PDF/A-3b)", bool(tools.get("ghostscript")), tools.get("ghostscript") or "MISSING (install Ghostscript)"),
        ("Tesseract OCR", bool(tools.get("tesseract")), tools.get("tesseract") or "MISSING (install UB-Mannheim Tesseract)"),
        ("Tesseract Languages (deu+eng)", "deu" in langs and "eng" in langs, f"Installed: {', '.join(langs[:12])}" if langs else "MISSING deu/eng traineddata"),
        ("OCRmyPDF (optional accelerator)", bool(tools.get("ocrmypdf")), tools.get("ocrmypdf") or "Not found (will use Ghostscript fallback)"),
        ("Java Runtime (Mustang Validator)", bool(tools.get("java")), tools.get("java") or "MISSING (install Java 17+ / Temurin JRE)"),
        ("Mustang-CLI-2.26.0.jar", bool(tools.get("mustang_jar")), tools.get("mustang_jar") or "MISSING (tools/Mustang-CLI-2.26.0.jar)"),
    ]

    for label, ok, detail in checks:
        is_optional = "optional" in label.lower()
        if not ok and not is_optional:
            missing_required = True
        badge = "[bold green]OK[/bold green]" if ok else ("[yellow]OPTIONAL[/yellow]" if is_optional else "[bold red]MISSING[/bold red]")
        tbl.add_row(label, badge, detail)

    console.print(tbl)
    if missing_required:
        console.print("[bold red]Some required dependencies are missing.[/bold red] Run [bold]install_windows.bat[/bold] (Windows) or [bold]./scripts/setup_env.sh[/bold] (Linux).")
        raise typer.Exit(code=1)
    console.print("[bold green]All required ZUGFeRD generation, OCR, and validation tools are ready![/bold green]")


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port")] = 8000,
) -> None:
    """Launch the local ZUGFeRD Profile Studio & Batch Runner Web UI."""
    from zugferd_mapper.system_tools import bootstrap_external_tools

    bootstrap_external_tools()
    console.print(f"[bold cyan]Starting ZUGFeRD EN 16931 Studio on http://{host}:{port}[/bold cyan]")
    uvicorn.run("zugferd_mapper.web.app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()

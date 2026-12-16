import os
import shutil
from pathlib import Path

from PIL import Image, ImageDraw
from typer.testing import CliRunner

import zugferd_mapper.system_tools as st
from zugferd_mapper.cli import app
from zugferd_mapper.system_tools import (
    bootstrap_external_tools,
    check_tesseract_languages,
    negotiate_ocr_lang,
    run_tesseract_image,
)

runner = CliRunner()


def test_bootstrap_external_tools_and_doctor():
    tools = bootstrap_external_tools()
    assert tools["python"]
    assert tools["ghostscript"]
    assert tools["tesseract"]
    assert tools["tessdata_dir"]
    assert tools["java"]
    assert tools["mustang_jar"]

    langs = check_tesseract_languages(tools["tesseract"])
    assert "deu" in langs
    assert "eng" in langs

    res = runner.invoke(app, ["doctor"])
    assert res.exit_code == 0
    assert "All required ZUGFeRD generation, OCR, and validation tools are ready!" in res.stdout


def test_heals_broken_tessdata_prefix_and_handles_spaces_in_path(tmp_path: Path, monkeypatch):
    real_tools = bootstrap_external_tools()
    real_tessdata = Path(real_tools["tessdata_dir"])

    # Create a custom tessdata folder WITH SPACES in its path and ONLY eng.traineddata
    spaced_tessdata = tmp_path / "Windows Path With Spaces" / "tessdata"
    spaced_tessdata.mkdir(parents=True)
    shutil.copy2(real_tessdata / "eng.traineddata", spaced_tessdata / "eng.traineddata")

    # Simulate a broken quoted TESSDATA_PREFIX on Windows and only eng installed
    monkeypatch.setenv("TESSDATA_PREFIX", '"C:\\NonExistent\\Broken Path"')
    monkeypatch.setattr(st, "LOCAL_TESSDATA_DIR", spaced_tessdata)

    # Language negotiation falls back cleanly from 'deu+eng' to 'eng' when only eng exists
    assert negotiate_ocr_lang("deu+eng", spaced_tessdata) == "eng"

    # Render a clear test image and run Tesseract OCR with spaced path
    img = Image.new("RGB", (400, 100), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 28), "INVOICE 2026", fill=(0, 0, 0), font_size=28)

    txt = run_tesseract_image(img, lang="deu+eng", psm="6")
    assert "INVOICE" in txt.upper()
    assert "2026" in txt

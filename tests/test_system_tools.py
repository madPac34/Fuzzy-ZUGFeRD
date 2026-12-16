from typer.testing import CliRunner

from zugferd_mapper.cli import app
from zugferd_mapper.system_tools import bootstrap_external_tools, check_tesseract_languages

runner = CliRunner()


def test_bootstrap_external_tools_and_doctor():
    tools = bootstrap_external_tools()
    assert tools["python"]
    assert tools["ghostscript"]
    assert tools["tesseract"]
    assert tools["java"]
    assert tools["mustang_jar"]

    langs = check_tesseract_languages(tools["tesseract"])
    assert "deu" in langs
    assert "eng" in langs

    res = runner.invoke(app, ["doctor"])
    assert res.exit_code == 0
    assert "All required ZUGFeRD generation, OCR, and validation tools are ready!" in res.stdout

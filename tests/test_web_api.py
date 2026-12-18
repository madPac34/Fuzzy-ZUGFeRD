from pathlib import Path

from fastapi.testclient import TestClient

from zugferd_mapper.web.app import app

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"

client = TestClient(app)


def test_web_studio_catalog_dryrun_and_zone_ocr():
    cat = client.get("/api/catalog")
    assert cat.status_code == 200
    data = cat.json()
    assert "example_legacy_xml" in data["profiles"]
    assert any(s["stem"] == "long_collective_1500_lines" for s in data["samples"])

    # Load incomplete scenario and resolve missing fields via OCR zone endpoint + manual override
    ws_resp = client.post("/api/session/load-sample", json={"sample_stem": "long_collective_1500_lines"})
    assert ws_resp.status_code == 200
    sid = ws_resp.json()["session_id"]

    page_png = client.get(f"/api/session/{sid}/page/first.png")
    assert page_png.status_code == 200
    assert page_png.headers["content-type"] == "image/png"

    incomplete_yaml = (PROFILES / "incomplete_demo.yaml").read_text(encoding="utf-8")
    dry1 = client.post(
        f"/api/session/{sid}/dry-run",
        json={"profile_yaml": incomplete_yaml, "manual_overrides": {}},
    )
    assert dry1.status_code == 200
    assert dry1.json()["status"] == "NEEDS_INPUT"

    # Extract delivery date via interactive zone picker endpoint on Page 1
    zone_res = client.post(
        f"/api/session/{sid}/extract-zone",
        json={
            "page": "first",
            "bbox": [0.52, 0.08, 0.96, 0.28],
            "ocr_mode": "auto",
            "regex": r"Lieferdatum:\s*(?P<value>\d{2}\.\d{2}\.\d{4})",
        },
    )
    assert zone_res.status_code == 200
    assert zone_res.json()["captured_value"] == "12.12.2026"

    # Pass resolved OCR value + manual IBAN override -> dry-run transitions to SUCCESS
    dry2 = client.post(
        f"/api/session/{sid}/dry-run",
        json={
            "profile_yaml": incomplete_yaml,
            "manual_overrides": {
                "header.delivery_date": zone_res.json()["captured_value"],
                "payment.iban": "DE89370400440532013000",
            },
        },
    )
    assert dry2.status_code == 200
    assert dry2.json()["status"] == "SUCCESS"
    assert dry2.json()["mapping"]["total_lines_count"] == 1500
    assert "<rsm:CrossIndustryInvoice" in dry2.json()["cii_xml_preview"]


def test_profile_parse_format_and_multicolumn_bt_catalog():
    cat = client.get("/api/catalog").json()
    bt_map = {f["field_path"]: f["bt_id"] for f in cat["fields"]}
    assert bt_map["header.notes"] == "BT-22"
    assert bt_map["buyer.contact_email"] == "BT-58"

    prof_dict = {
        "profile_name": "ui_roundtrip_test",
        "data_source": {"format": "xml", "lines_path": "/Root/Item"},
        "fields": {
            "header.notes": {
                "source": "data",
                "path": ["ColA", "ColB"],
                "combine_mode": "join",
                "delimiter": " - ",
                "row_mode": "unique_join",
                "row_delimiter": " | ",
            }
        },
        "line_fields": {
            "description": {
                "path": ["Pos", "Beschreibung", "Hinweis"],
                "combine_mode": "join",
                "delimiter": " | ",
            }
        },
    }
    fmt_resp = client.post("/api/profile/format", json={"profile": prof_dict})
    assert fmt_resp.status_code == 200
    yaml_str = fmt_resp.json()["yaml"]
    assert "unique_join" in yaml_str

    parse_resp = client.post("/api/profile/parse", json={"profile_yaml": yaml_str})
    assert parse_resp.status_code == 200
    parsed = parse_resp.json()["parsed"]
    assert parsed["fields"]["header.notes"][0]["path"] == ["ColA", "ColB"]
    assert parsed["fields"]["header.notes"][0]["row_mode"] == "unique_join"
    assert parsed["line_fields"]["description"]["combine_mode"] == "join"
    assert parsed["line_fields"]["description"]["delimiter"] == " | "


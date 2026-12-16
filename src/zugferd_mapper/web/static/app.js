(() => {
  const state = {
    catalogFields: [],
    session: null,
    currentPage: "first",
    lastBbox: null,
    lastCapturedValue: null,
    pickingForField: null,
    manualOverrides: {},
    parsedProfile: null,
    lastResult: null,
  };

  const el = (id) => document.getElementById(id);

  function showToast(msg) {
    const t = el("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => t.classList.add("hidden"), 3400);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function apiJson(url, opts = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (!resp.ok) {
      let detail = resp.statusText;
      try {
        const err = await resp.json();
        detail = err.detail || JSON.stringify(err);
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  // Initialize Catalog, Samples & Profiles
  async function initCatalog() {
    const cat = await apiJson("/api/catalog");
    state.catalogFields = cat.fields || [];

    const targetSel = el("zone-target-field");
    targetSel.innerHTML = state.catalogFields
      .map((f) => `<option value="${escapeHtml(f.field_path)}">${escapeHtml(f.bt_id)} · ${escapeHtml(f.label)}</option>`)
      .join("");

    const sampleSel = el("sample-select");
    sampleSel.innerHTML = `<option value="">-- Load sample pair --</option>` +
      (cat.samples || [])
        .map((s) => `<option value="${escapeHtml(s.stem)}">${escapeHtml(s.pdf_name)} + ${escapeHtml(s.data_name)}</option>`)
        .join("");

    const profSel = el("profile-select");
    profSel.innerHTML = `<option value="">-- Select YAML profile --</option>` +
      (cat.profiles || [])
        .map((p) => `<option value="${escapeHtml(p)}">${escapeHtml(p)}.yaml</option>`)
        .join("");

    el("batch-input-dir").value = cat.default_samples_dir || "";
    el("batch-output-dir").value = cat.default_out_dir || "";

    if (cat.profiles && cat.profiles.length > 0) {
      await loadProfileByName(cat.profiles[0]);
      profSel.value = cat.profiles[0];
    } else {
      el("profile-yaml-textarea").value = defaultStarterYaml();
    }
  }

  function defaultStarterYaml() {
    return [
      "profile_name: custom_profile",
      "target_profile: EN16931",
      "default_country: DE",
      "default_unit_code: C62",
      "data_source:",
      "  format: auto",
      "  lines_path: //Position",
      "pdf_extraction:",
      "  ocr_mode: auto",
      "  ocr_lang: deu+eng",
      "  zones: {}",
      "fields: {}",
      "line_fields:",
      "  name: { path: Title }",
      "  quantity: { path: Qty, transforms: [parse_decimal] }",
      "  unit_code: { path: Unit, transforms: [map_unit] }",
      "  net_unit_price: { path: UnitPriceNet, transforms: [parse_decimal] }",
      "  vat_rate: { path: TaxPct, transforms: [parse_decimal] }",
      ""
    ].join("\n");
  }

  async function loadProfileByName(name) {
    if (!name) return;
    const data = await apiJson(`/api/profiles/${encodeURIComponent(name)}`);
    el("profile-yaml-textarea").value = data.yaml;
    el("save-profile-name-input").value = data.name;
    state.parsedProfile = data.parsed;
    renderSavedZoneOverlays();
  }

  async function activateSession(ws) {
    state.session = ws;
    state.manualOverrides = {};
    state.lastBbox = null;
    el("active-doc-indicator").textContent = `${ws.pdf_name} (${ws.total_pages}p) + ${ws.data_name}`;
    el("active-doc-indicator").className = "badge badge-pass";
    el("dry-run-btn").disabled = false;
    el("convert-validate-btn").disabled = false;
    el("download-pdf-link").classList.add("hidden");

    if (ws.suggested_profile) {
      el("profile-select").value = ws.suggested_profile;
      await loadProfileByName(ws.suggested_profile);
    }

    refreshPdfPageImage();
    renderSchemaExplorer(ws.data_inspection);
    await executeDryRun();
  }

  function refreshPdfPageImage() {
    if (!state.session) return;
    const which = el("pdf-page-select").value;
    state.currentPage = which;
    const img = el("pdf-page-img");
    img.onload = () => renderSavedZoneOverlays();
    img.src = `/api/session/${state.session.session_id}/page/${which}.png?t=${Date.now()}`;
    el("pdf-empty-placeholder").classList.add("hidden");
    el("pdf-canvas-container").classList.remove("hidden");
    el("active-selection-rect").classList.add("hidden");
  }

  function renderSavedZoneOverlays() {
    const layer = el("saved-zones-layer");
    layer.innerHTML = "";
    const zones = state.parsedProfile?.pdf_extraction?.zones || {};
    for (const [zName, zCfg] of Object.entries(zones)) {
      const zPage = String(zCfg.page || "first");
      if (zPage !== state.currentPage) continue;
      if (!Array.isArray(zCfg.bbox) || zCfg.bbox.length !== 4) continue;
      const [x0, y0, x1, y1] = zCfg.bbox;
      const div = document.createElement("div");
      div.className = "zone-overlay";
      div.style.left = `${x0 * 100}%`;
      div.style.top = `${y0 * 100}%`;
      div.style.width = `${(x1 - x0) * 100}%`;
      div.style.height = `${(y1 - y0) * 100}%`;
      div.innerHTML = `<span class="zone-overlay-label">${escapeHtml(zName)}</span>`;
      layer.appendChild(div);
    }
  }

  // Interactive Bounding-Box Drawing on PDF Canvas
  function setupCanvasInteractions() {
    const stageWrap = el("pdf-stage-wrap");
    const container = el("pdf-canvas-container");
    const imgEl = el("pdf-page-img");
    const rectEl = el("active-selection-rect");
    let dragging = false;
    let startX = 0;
    let startY = 0;

    function relCoords(ev) {
      // Measure directly against the rendered <img> element so scrolling or container sizing never clamps y
      const bounds = imgEl.getBoundingClientRect();
      if (!bounds.width || !bounds.height) {
        return { x: 0, y: 0 };
      }
      const x = Math.max(0, Math.min(1, (ev.clientX - bounds.left) / bounds.width));
      const y = Math.max(0, Math.min(1, (ev.clientY - bounds.top) / bounds.height));
      return { x, y };
    }

    container.addEventListener("mousedown", (ev) => {
      if (!state.session || ev.button !== 0) return;
      dragging = true;
      const pt = relCoords(ev);
      startX = pt.x;
      startY = pt.y;
      rectEl.style.left = `${startX * 100}%`;
      rectEl.style.top = `${startY * 100}%`;
      rectEl.style.width = "0%";
      rectEl.style.height = "0%";
      rectEl.classList.remove("hidden");
      ev.preventDefault();
    });

    window.addEventListener("mousemove", (ev) => {
      if (!dragging) return;
      if (stageWrap) {
        const sb = stageWrap.getBoundingClientRect();
        const edgeZone = 32;
        if (ev.clientY > sb.bottom - edgeZone) {
          stageWrap.scrollTop += 18;
        } else if (ev.clientY < sb.top + edgeZone) {
          stageWrap.scrollTop -= 18;
        }
      }
      const pt = relCoords(ev);
      const x0 = Math.min(startX, pt.x);
      const y0 = Math.min(startY, pt.y);
      const w = Math.abs(pt.x - startX);
      const h = Math.abs(pt.y - startY);
      rectEl.style.left = `${x0 * 100}%`;
      rectEl.style.top = `${y0 * 100}%`;
      rectEl.style.width = `${w * 100}%`;
      rectEl.style.height = `${h * 100}%`;
    });

    window.addEventListener("mouseup", async (ev) => {
      if (!dragging) return;
      dragging = false;
      const pt = relCoords(ev);
      const x0 = Number(Math.min(startX, pt.x).toFixed(4));
      const y0 = Number(Math.min(startY, pt.y).toFixed(4));
      const x1 = Number(Math.max(startX, pt.x).toFixed(4));
      const y1 = Number(Math.max(startY, pt.y).toFixed(4));
      if (x1 - x0 < 0.008 || y1 - y0 < 0.008) {
        rectEl.classList.add("hidden");
        return;
      }
      state.lastBbox = [x0, y0, x1, y1];
      await testLiveZoneExtraction();
    });
  }

  function suggestDefaultRegexForField(fieldPath) {
    const meta = state.catalogFields.find((f) => f.field_path === fieldPath);
    if (!meta) return "";
    if (meta.input_type === "date") return "(?P<value>\\d{2}\\.\\d{2}\\.\\d{4}|\\d{4}-\\d{2}-\\d{2})";
    if (meta.input_type === "decimal") return "(?P<value>-?[\\d\\.]+,\\d{2})";
    if (fieldPath === "payment.iban") return "(?P<value>[A-Z]{2}\\d{2}[A-Z0-9\\s]{10,30})";
    if (fieldPath.endsWith(".vat_id")) return "(?P<value>[A-Z]{2}\\d{8,12})";
    return "";
  }

  window.startZonePickerForField = function (fieldPath, suggestedPage) {
    state.pickingForField = fieldPath;
    el("zone-target-field").value = fieldPath;
    el("zone-regex-input").value = suggestDefaultRegexForField(fieldPath);

    if (suggestedPage && el("pdf-page-select").value !== suggestedPage) {
      el("pdf-page-select").value = suggestedPage;
      refreshPdfPageImage();
    }

    const meta = state.catalogFields.find((f) => f.field_path === fieldPath);
    const label = meta ? `${meta.bt_id} · ${meta.label}` : fieldPath;
    el("picker-target-text").textContent = `Picking OCR zone for ${label} — drag a box around it on the PDF below`;
    el("picker-target-banner").classList.remove("hidden");
    el("pdf-pane-heading").scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  async function testLiveZoneExtraction() {
    if (!state.session || !state.lastBbox) return;
    const regex = el("zone-regex-input").value.trim() || null;
    const ocrMode = el("pdf-ocr-mode").value;
    el("zone-method-badge").textContent = "Extracting...";

    try {
      const res = await apiJson(`/api/session/${state.session.session_id}/extract-zone`, {
        method: "POST",
        body: JSON.stringify({
          page: state.currentPage,
          bbox: state.lastBbox,
          ocr_mode: ocrMode,
          regex: regex,
        }),
      });

      el("zone-raw-output").textContent = res.raw_text || "(No text found in zone — try Force Tesseract OCR)";
      el("zone-method-badge").textContent = res.method === "pdf_ocr" ? "TESSERACT OCR" : "PDF TEXT LAYER";
      el("zone-method-badge").className = res.method === "pdf_ocr" ? "badge badge-warn" : "badge badge-pass";

      state.lastCapturedValue = res.captured_value;
      el("zone-captured-preview").textContent = res.captured_value ?? "(no regex match)";
      const hasCapture = Boolean(res.captured_value && String(res.captured_value).trim());
      el("apply-zone-override-btn").disabled = !hasCapture;
      el("save-zone-to-profile-btn").disabled = !state.lastBbox;
    } catch (err) {
      showToast(`OCR zone extraction failed: ${err.message}`);
    }
  }

  async function executeDryRun() {
    if (!state.session) return;
    const yamlText = el("profile-yaml-textarea").value;
    try {
      const res = await apiJson(`/api/session/${state.session.session_id}/dry-run`, {
        method: "POST",
        body: JSON.stringify({
          profile_yaml: yamlText,
          manual_overrides: state.manualOverrides,
          line_preview_limit: 100,
        }),
      });
      state.lastResult = res;
      renderPipelineResult(res);
    } catch (err) {
      showToast(`Dry-run error: ${err.message}`);
    }
  }

  async function executeConvertAndValidate() {
    if (!state.session) return;
    const btn = el("convert-validate-btn");
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Converting PDF/A-3b & Validating...";
    el("download-pdf-link").classList.add("hidden");

    try {
      const res = await apiJson(`/api/session/${state.session.session_id}/convert`, {
        method: "POST",
        body: JSON.stringify({
          profile_yaml: el("profile-yaml-textarea").value,
          manual_overrides: state.manualOverrides,
          validate_mustang: true,
        }),
      });
      state.lastResult = res;
      renderPipelineResult(res);

      if (res.status === "NEEDS_INPUT") {
        showToast("Missing required fields raised — pick an OCR zone or enter values manually.");
      } else if (res.status === "SUCCESS") {
        if (res.download_url) {
          const dl = el("download-pdf-link");
          dl.href = res.download_url;
          dl.classList.remove("hidden");
        }
        activateTab("tab-validation");
        showToast("Generated Mustang-validated ZUGFeRD EN 16931 PDF/A-3b!");
      } else {
        activateTab("tab-validation");
        showToast(`Completed with status: ${res.status}`);
      }
    } catch (err) {
      showToast(`Conversion error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  }

  function renderPipelineResult(res) {
    const mapping = res.mapping || {};
    const inv = mapping.invoice || {};
    const recon = res.reconciliation || {};
    const totals = recon.computed_totals || {};
    const missing = mapping.missing_fields || [];

    // 1. Missing Required Fields Card
    const missingCard = el("missing-fields-card");
    const missingList = el("missing-fields-list");
    if (missing.length > 0) {
      missingCard.classList.remove("hidden");
      el("missing-count-badge").textContent = `${missing.length} missing`;
      missingList.innerHTML = missing
        .map((m) => {
          const inputType = m.input_type === "date" ? "date" : "text";
          const curVal = state.manualOverrides[m.field_path] || "";
          return `
            <div class="missing-item" data-field="${escapeHtml(m.field_path)}">
              <div>
                <div class="missing-meta-title">
                  <span class="badge badge-warn" style="margin-right:5px;">${escapeHtml(m.bt_id)}</span>
                  ${escapeHtml(m.label)}
                </div>
                <div class="missing-reason">${escapeHtml(m.reason)}</div>
              </div>
              <div class="missing-actions">
                <button class="btn btn-sm btn-amber" type="button"
                  onclick="startZonePickerForField('${escapeHtml(m.field_path)}', '${escapeHtml(m.suggested_page)}')">
                  Pick OCR Zone (${escapeHtml(m.suggested_page === "last" ? "Last Page" : "Page 1")})
                </button>
                <input type="${inputType}" class="manual-missing-input"
                  data-field="${escapeHtml(m.field_path)}"
                  placeholder="${escapeHtml(m.placeholder || "Enter manually...")}"
                  value="${escapeHtml(curVal)}" />
                <button class="btn btn-sm" type="button" onclick="applyInlineManual('${escapeHtml(m.field_path)}', false)">Apply</button>
                <button class="btn btn-sm" type="button" title="Save as static field in YAML profile" onclick="applyInlineManual('${escapeHtml(m.field_path)}', true)">Pin</button>
              </div>
            </div>`;
        })
        .join("");
    } else {
      missingCard.classList.add("hidden");
      missingList.innerHTML = "";
    }

    // 2. Totals Strip
    const totalLines = mapping.total_lines_count ?? (inv.lines ? inv.lines.length : 0);
    el("stat-lines").textContent = String(totalLines);
    el("stat-net").textContent = totals.tax_basis_total_amount ? `${totals.tax_basis_total_amount} €` : "-";
    el("stat-vat").textContent = totals.tax_total_amount ? `${totals.tax_total_amount} €` : "-";
    el("stat-gross").textContent = totals.grand_total_amount ? `${totals.grand_total_amount} €` : "-";

    const recStatus = recon.status || "-";
    const recBadgeCls =
      recStatus === "PASS" ? "badge-pass" : recStatus === "WARN" ? "badge-warn" : recStatus === "FAIL" ? "badge-fail" : "badge-neutral";
    el("stat-reconcile").innerHTML = `<span class="badge ${recBadgeCls}">${escapeHtml(recStatus)}</span>`;

    // 3. Reconciliation Comparisons
    const compWrap = el("reconcile-comparisons-wrap");
    const comps = recon.comparisons || [];
    const lineErrs = recon.line_math_mismatches || [];
    let compHtml = "";
    if (comps.length > 0) {
      compHtml += comps
        .map((c) => {
          const cls = c.status === "PASS" ? "badge-pass" : c.status === "WARN" ? "badge-warn" : "badge-fail";
          return `<div style="font-size:0.8rem; margin-bottom:4px;">
            <span class="badge ${cls}" style="margin-right:6px;">${escapeHtml(c.status)}</span>
            <strong>${escapeHtml(c.label)}:</strong> XML = <code>${escapeHtml(c.computed)} €</code> vs PDF = <code>${escapeHtml(c.reference)} €</code>
            (Δ <code>${escapeHtml(c.delta)} €</code>)
          </div>`;
        })
        .join("");
    }
    if (lineErrs.length > 0) {
      compHtml += lineErrs
        .map((e) => `<div style="font-size:0.78rem; color:var(--crimson);">• ${escapeHtml(e)}</div>`)
        .join("");
    }
    compWrap.innerHTML = compHtml;

    // 4. Resolved Header / Party / Payment Fields Table
    const prov = inv.provenance || {};
    const tbody = el("resolved-fields-tbody");
    tbody.innerHTML = state.catalogFields
      .map((meta) => {
        const [sec, key] = meta.field_path.split(".");
        const val = inv[sec] ? inv[sec][key] : null;
        const pInfo = prov[meta.field_path];
        const hasVal = val !== null && val !== undefined && String(val).trim() !== "";
        const srcBadge = pInfo
          ? `<span class="badge ${pInfo.source_type === "pdf_ocr" ? "badge-warn" : pInfo.source_type === "manual" ? "badge-pass" : "badge-neutral"}" title="${escapeHtml(pInfo.detail)}">${escapeHtml(pInfo.source_type.toUpperCase())}</span>`
          : `<span class="badge badge-neutral">-</span>`;
        return `
          <tr>
            <td><code>${escapeHtml(meta.bt_id)}</code></td>
            <td>${escapeHtml(meta.label)}</td>
            <td style="font-family:var(--font-mono); ${hasVal ? "" : "color:var(--ink-muted);"}">${hasVal ? escapeHtml(val) : "—"}</td>
            <td>${srcBadge}</td>
            <td>
              <button class="btn btn-sm" type="button" onclick="startZonePickerForField('${escapeHtml(meta.field_path)}', '${escapeHtml(meta.suggested_page)}')">Pick OCR</button>
              <button class="btn btn-sm" type="button" onclick="promptManualField('${escapeHtml(meta.field_path)}', '${escapeHtml(val ?? "")}')">Edit</button>
            </td>
          </tr>`;
      })
      .join("");

    // 5. Mapped Lines Table
    el("lines-summary-meta").textContent = `${totalLines} mapped · ${mapping.skipped_rows || 0} skipped · ${mapping.folded_comment_rows || 0} folded`;
    const linesBody = el("resolved-lines-tbody");
    const lines = inv.lines || [];
    if (lines.length === 0) {
      linesBody.innerHTML = `<tr><td colspan="8" style="text-align:center; color:var(--ink-muted);">Zero line items matched</td></tr>`;
    } else {
      linesBody.innerHTML = lines
        .map(
          (ln) => `
          <tr>
            <td class="num">${escapeHtml(ln.line_id)}</td>
            <td style="font-family:var(--font-mono);">${escapeHtml(ln.seller_item_id || "-")}</td>
            <td>
              <strong>${escapeHtml(ln.name)}</strong>
              ${ln.description ? `<div style="font-size:0.74rem; color:var(--ink-secondary);">${escapeHtml(ln.description)}</div>` : ""}
            </td>
            <td class="num">${escapeHtml(ln.quantity)}</td>
            <td><code>${escapeHtml(ln.unit_code)}</code></td>
            <td class="num">${escapeHtml(ln.net_unit_price)}</td>
            <td class="num">${escapeHtml(ln.line_net_amount ?? "")}</td>
            <td class="num">${escapeHtml(ln.vat_rate)}% (${escapeHtml(ln.vat_category)})</td>
          </tr>`
        )
        .join("");
    }

    // 6. CII XML & Mustang Validation Tab
    el("cii-xml-pre").textContent = res.cii_xml_preview || res.error_message || "(Resolve missing fields to generate EN 16931 CII XML)";
    const valBox = el("mustang-validation-summary");
    if (res.validation && res.validation.executed) {
      const v = res.validation;
      const badgeCls = v.overall_valid ? "badge-pass" : "badge-fail";
      let html = `
        <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:8px;">
          <span class="badge ${badgeCls}">Mustang Overall: ${v.overall_valid ? "VALID" : "INVALID"}</span>
          <span class="badge ${v.pdfa_valid ? "badge-pass" : "badge-fail"}">veraPDF (PDF/A-3): ${v.pdfa_valid ? "VALID" : "INVALID"}</span>
          <span class="badge ${v.xml_valid ? "badge-pass" : "badge-fail"}">EN 16931 Schematron: ${v.xml_valid ? "VALID" : "INVALID"}</span>
          ${v.profile_detected ? `<span class="badge badge-neutral">${escapeHtml(v.profile_detected)}</span>` : ""}
        </div>`;
      if (v.errors && v.errors.length > 0) {
        html += v.errors
          .map((e) => `<div style="color:var(--crimson); font-size:0.79rem; margin-top:4px;">[${escapeHtml(e.section)}] ${escapeHtml(e.message)}</div>`)
          .join("");
      }
      valBox.innerHTML = html;
    }
  }

  window.applyInlineManual = async function (fieldPath, pinToProfile) {
    const input = document.querySelector(`.manual-missing-input[data-field="${CSS.escape(fieldPath)}"]`);
    const val = input ? input.value.trim() : "";
    if (!val) {
      showToast("Enter a value first");
      return;
    }
    if (pinToProfile) {
      await appendRuleToYamlProfile(fieldPath, { source: "static", value: val }, null, null);
      delete state.manualOverrides[fieldPath];
      showToast(`Pinned static value for ${fieldPath} to profile`);
    } else {
      state.manualOverrides[fieldPath] = val;
      showToast(`Applied manual override for ${fieldPath}`);
    }
    await executeDryRun();
  };

  window.promptManualField = async function (fieldPath, currentVal) {
    const meta = state.catalogFields.find((f) => f.field_path === fieldPath);
    const val = window.prompt(`Enter manual value for ${meta ? meta.label : fieldPath}:`, currentVal || "");
    if (val === null) return;
    if (val.trim() === "") {
      delete state.manualOverrides[fieldPath];
    } else {
      state.manualOverrides[fieldPath] = val.trim();
    }
    await executeDryRun();
  };

  async function appendRuleToYamlProfile(fieldPath, ruleObj, zoneName, zoneCfg) {
    // Round-trip through backend profile parser via temporary save/dry-run structure
    // Parse existing YAML cleanly on client by asking backend or manipulating structured sections
    const currentName = (el("save-profile-name-input").value || "custom_profile").trim();
    const yamlText = el("profile-yaml-textarea").value;
    // Save via PUT /api/profiles/_working_draft or patch via helper endpoint:
    // Let's patch YAML cleanly by appending or updating via PUT /api/profiles/{currentName}
    // Better yet: keep state.parsedProfile synchronized!
    let base = state.parsedProfile;
    if (!base) {
      const saved = await apiJson(`/api/profiles/_draft`, {
        method: "PUT",
        body: JSON.stringify({ profile_yaml: yamlText }),
      });
      const loaded = await apiJson(`/api/profiles/_draft`);
      base = loaded.parsed;
    } else {
      // Sync any manual edits in textarea first
      const saved = await apiJson(`/api/profiles/_draft`, {
        method: "PUT",
        body: JSON.stringify({ profile_yaml: yamlText }),
      });
      const loaded = await apiJson(`/api/profiles/_draft`);
      base = loaded.parsed;
    }

    if (zoneName && zoneCfg) {
      base.pdf_extraction = base.pdf_extraction || { ocr_mode: "auto", ocr_lang: "deu+eng", zones: {} };
      base.pdf_extraction.zones = base.pdf_extraction.zones || {};
      base.pdf_extraction.zones[zoneName] = zoneCfg;
    }

    base.fields = base.fields || {};
    if (ruleObj.source === "static") {
      base.fields[fieldPath] = [ruleObj];
    } else {
      base.fields[fieldPath] = [ruleObj, ...(base.fields[fieldPath] || [])];
    }

    const updated = await apiJson(`/api/profiles/_draft`, {
      method: "PUT",
      body: JSON.stringify({ profile_yaml: JSON.stringify(base) }),
    });
    base.profile_name = currentName;
    el("profile-yaml-textarea").value = updated.yaml.replace("profile_name: _draft", `profile_name: ${currentName}`);
    state.parsedProfile = base;
    renderSavedZoneOverlays();
  }

  function renderSchemaExplorer(info) {
    const colBox = el("schema-collections-box");
    const tbody = el("schema-fields-tbody");
    if (!info) return;

    const cols = info.collections || [];
    colBox.innerHTML = cols
      .map(
        (c) => `
        <div style="display:flex; align-items:center; justify-content:space-between; background:var(--bg-subtle); border:1px solid var(--border-subtle); padding:8px 12px; border-radius:6px; margin-bottom:6px;">
          <div>
            <strong>Collection:</strong> <code>${escapeHtml(c.lines_path)}</code>
            <span class="badge badge-pass" style="margin-left:8px;">${c.count} rows</span>
          </div>
          <button class="btn btn-sm" type="button" onclick="setProfileLinesPath('${escapeHtml(c.lines_path)}')">Use as lines_path</button>
        </div>`
      )
      .join("");

    const allFields = [];
    for (const f of info.top_level_fields || []) {
      allFields.push({ scope: "DOC", ...f });
    }
    if (cols.length > 0) {
      for (const f of cols[0].fields || []) {
        allFields.push({ scope: "LINE", ...f });
      }
    }

    const lineTargets = [
      ["", "-- Bind to field --"],
      ["line:name", "Line: Item Name (BT-153)"],
      ["line:seller_item_id", "Line: Seller SKU (BT-155)"],
      ["line:description", "Line: Description (BT-154)"],
      ["line:quantity", "Line: Quantity (BT-129)"],
      ["line:unit_code", "Line: Unit Code (BT-130)"],
      ["line:net_unit_price", "Line: Net Unit Price (BT-146)"],
      ["line:line_net_amount", "Line: Line Net Total (BT-131)"],
      ["line:vat_rate", "Line: VAT Rate % (BT-152)"],
      ...state.catalogFields.map((cf) => [`doc:${cf.field_path}`, `Doc: ${cf.bt_id} ${cf.label}`]),
    ];

    tbody.innerHTML = allFields
      .map(
        (f, i) => `
        <tr>
          <td><span class="badge badge-neutral" style="margin-right:6px;">${f.scope}</span><code>${escapeHtml(f.path)}</code></td>
          <td style="font-family:var(--font-mono); font-size:0.75rem; color:var(--ink-secondary);">${escapeHtml((f.sample_values || []).join(" | "))}</td>
          <td>
            <select onchange="bindDiscoveredPath('${escapeHtml(f.path)}', this.value); this.value='';">
              ${lineTargets.map(([val, lbl]) => `<option value="${escapeHtml(val)}">${escapeHtml(lbl)}</option>`).join("")}
            </select>
          </td>
        </tr>`
      )
      .join("");
  }

  window.setProfileLinesPath = async function (linesPath) {
    const saved = await apiJson(`/api/profiles/_draft`, {
      method: "PUT",
      body: JSON.stringify({ profile_yaml: el("profile-yaml-textarea").value }),
    });
    const loaded = await apiJson(`/api/profiles/_draft`);
    const base = loaded.parsed;
    base.data_source = base.data_source || {};
    base.data_source.lines_path = linesPath;
    const updated = await apiJson(`/api/profiles/_draft`, {
      method: "PUT",
      body: JSON.stringify({ profile_yaml: JSON.stringify(base) }),
    });
    el("profile-yaml-textarea").value = updated.yaml;
    state.parsedProfile = base;
    showToast(`Set data_source.lines_path = ${linesPath}`);
    await executeDryRun();
  };

  window.bindDiscoveredPath = async function (srcPath, targetSpec) {
    if (!targetSpec) return;
    const loaded = await apiJson(`/api/profiles/_draft`, {
      method: "PUT",
      body: JSON.stringify({ profile_yaml: el("profile-yaml-textarea").value }),
    });
    const full = await apiJson(`/api/profiles/_draft`);
    const base = full.parsed;

    if (targetSpec.startsWith("line:")) {
      const lKey = targetSpec.slice(5);
      const transforms = [];
      if (["quantity", "net_unit_price", "line_net_amount", "vat_rate"].includes(lKey)) transforms.push("parse_decimal");
      if (lKey === "unit_code") transforms.push("map_unit");
      base.line_fields = base.line_fields || {};
      base.line_fields[lKey] = { path: srcPath, transforms };
    } else if (targetSpec.startsWith("doc:")) {
      const dKey = targetSpec.slice(4);
      const meta = state.catalogFields.find((m) => m.field_path === dKey);
      const transforms = [];
      if (meta?.input_type === "date") transforms.push("parse_date");
      if (meta?.input_type === "decimal") transforms.push("parse_decimal");
      base.fields = base.fields || {};
      base.fields[dKey] = [{ source: "data", path: srcPath, transforms }];
    }

    const updated = await apiJson(`/api/profiles/_draft`, {
      method: "PUT",
      body: JSON.stringify({ profile_yaml: JSON.stringify(base) }),
    });
    el("profile-yaml-textarea").value = updated.yaml;
    state.parsedProfile = base;
    showToast(`Mapped ${srcPath} -> ${targetSpec}`);
    await executeDryRun();
  };

  function activateTab(tabId) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabId);
    });
    document.querySelectorAll(".tab-pane").forEach((p) => {
      p.classList.toggle("hidden", p.id !== tabId);
    });
  }

  // Wire up UI Event Listeners
  function bindEvents() {
    el("nav-studio-btn").addEventListener("click", () => {
      el("nav-studio-btn").classList.add("active");
      el("nav-batch-btn").classList.remove("active");
      el("studio-view").classList.remove("hidden");
      el("batch-view").classList.add("hidden");
    });

    el("nav-batch-btn").addEventListener("click", () => {
      el("nav-batch-btn").classList.add("active");
      el("nav-studio-btn").classList.remove("active");
      el("batch-view").classList.remove("hidden");
      el("studio-view").classList.add("hidden");
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => activateTab(btn.dataset.tab));
    });

    el("sample-select").addEventListener("change", async (ev) => {
      const stem = ev.target.value;
      if (!stem) return;
      try {
        const ws = await apiJson("/api/session/load-sample", {
          method: "POST",
          body: JSON.stringify({ sample_stem: stem }),
        });
        await activateSession(ws);
      } catch (err) {
        showToast(`Failed to load sample: ${err.message}`);
      }
    });

    el("profile-select").addEventListener("change", async (ev) => {
      const name = ev.target.value;
      if (!name) return;
      await loadProfileByName(name);
      if (state.session) await executeDryRun();
    });

    el("save-profile-btn").addEventListener("click", async () => {
      const current = el("save-profile-name-input").value.trim() || el("profile-select").value || "";
      const name = window.prompt("Save YAML profile as name:", current || "my_erp_profile");
      if (!name) return;
      try {
        const res = await apiJson(`/api/profiles/${encodeURIComponent(name)}`, {
          method: "PUT",
          body: JSON.stringify({ profile_yaml: el("profile-yaml-textarea").value }),
        });
        el("profile-yaml-textarea").value = res.yaml;
        el("save-profile-name-input").value = res.saved;
        await initCatalog();
        el("profile-select").value = res.saved;
        showToast(`Saved profile profiles/${res.saved}.yaml`);
      } catch (err) {
        showToast(`Save failed: ${err.message}`);
      }
    });

    el("pdf-page-select").addEventListener("change", () => refreshPdfPageImage());
    const zoomSel = el("pdf-zoom-select");
    if (zoomSel) {
      zoomSel.addEventListener("change", () => {
        const cont = el("pdf-canvas-container");
        cont.classList.remove("zoom-fit-page", "zoom-fit-width", "zoom-150");
        cont.classList.add(zoomSel.value);
      });
    }
    el("pdf-ocr-mode").addEventListener("change", () => {
      if (state.lastBbox) testLiveZoneExtraction();
    });
    el("zone-regex-input").addEventListener("change", () => {
      if (state.lastBbox) testLiveZoneExtraction();
    });

    document.querySelectorAll(".chip[data-regex]").forEach((chip) => {
      chip.addEventListener("click", () => {
        el("zone-regex-input").value = chip.dataset.regex;
        if (state.lastBbox) testLiveZoneExtraction();
      });
    });

    el("cancel-picker-btn").addEventListener("click", () => {
      state.pickingForField = null;
      el("picker-target-banner").classList.add("hidden");
    });

    el("apply-zone-override-btn").addEventListener("click", async () => {
      const fieldPath = el("zone-target-field").value;
      if (!fieldPath || !state.lastCapturedValue) return;
      state.manualOverrides[fieldPath] = String(state.lastCapturedValue).trim();
      el("picker-target-banner").classList.add("hidden");
      showToast(`Applied OCR value to ${fieldPath}`);
      await executeDryRun();
    });

    el("save-zone-to-profile-btn").addEventListener("click", async () => {
      const fieldPath = el("zone-target-field").value;
      if (!fieldPath || !state.lastBbox) return;
      const zoneName = `zone_${fieldPath.replace(/\./g, "_")}`;
      const ocrMode = el("pdf-ocr-mode").value;
      const regex = el("zone-regex-input").value.trim() || null;
      const meta = state.catalogFields.find((m) => m.field_path === fieldPath);
      const transforms = [];
      if (meta?.input_type === "date") transforms.push("parse_date");
      if (meta?.input_type === "decimal") transforms.push("parse_decimal");
      if (fieldPath === "payment.iban") transforms.push("normalize_iban");

      await appendRuleToYamlProfile(
        fieldPath,
        { source: "pdf", zone: zoneName, regex, transforms },
        zoneName,
        { page: state.currentPage, bbox: state.lastBbox, ocr_mode: ocrMode }
      );
      delete state.manualOverrides[fieldPath];
      el("picker-target-banner").classList.add("hidden");
      showToast(`Saved OCR zone '${zoneName}' -> ${fieldPath} in profile`);
      await executeDryRun();
    });

    el("dry-run-btn").addEventListener("click", () => executeDryRun());
    el("apply-yaml-btn").addEventListener("click", () => executeDryRun());
    el("convert-validate-btn").addEventListener("click", () => executeConvertAndValidate());

    // Upload Modal
    el("open-upload-modal-btn").addEventListener("click", () => el("upload-modal").classList.remove("hidden"));
    el("close-upload-modal-btn").addEventListener("click", () => el("upload-modal").classList.add("hidden"));
    el("upload-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const resp = await fetch("/api/session/upload", { method: "POST", body: fd });
        if (!resp.ok) throw new Error(await resp.text());
        const ws = await resp.json();
        el("upload-modal").classList.add("hidden");
        await activateSession(ws);
      } catch (err) {
        showToast(`Upload failed: ${err.message}`);
      }
    });

    // Batch Runner
    el("run-batch-btn").addEventListener("click", async () => {
      const btn = el("run-batch-btn");
      btn.disabled = true;
      btn.textContent = "Running Batch...";
      const tbody = el("batch-results-tbody");
      try {
        const res = await apiJson("/api/batch/run", {
          method: "POST",
          body: JSON.stringify({
            input_dir: el("batch-input-dir").value.trim(),
            output_dir: el("batch-output-dir").value.trim(),
            profile_yaml: el("profile-yaml-textarea").value,
            validate_mustang: el("batch-validate-checkbox").checked,
            workers: 2,
          }),
        });
        tbody.innerHTML = (res.results || [])
          .map((r) => {
            const pdfName = r.pdf_path.split(/[\\/]/).pop();
            const dataName = r.data_path.split(/[\\/]/).pop();
            const linesCnt = r.mapping?.total_lines_count ?? 0;
            const gross = r.reconciliation?.computed_totals?.grand_total_amount ?? "-";
            const recSt = r.reconciliation?.status ?? "-";
            const stCls = r.status === "SUCCESS" ? "badge-pass" : r.status === "NEEDS_INPUT" ? "badge-warn" : "badge-fail";
            const missingTxt =
              r.status === "NEEDS_INPUT" && r.mapping?.missing_fields
                ? ` (${r.mapping.missing_fields.map((m) => m.bt_id).join(", ")})`
                : "";
            return `
              <tr>
                <td><strong>${escapeHtml(pdfName)}</strong></td>
                <td><code>${escapeHtml(dataName)}</code></td>
                <td class="num">${linesCnt}</td>
                <td class="num">${escapeHtml(gross)} €</td>
                <td><span class="badge badge-neutral">${escapeHtml(recSt)}</span></td>
                <td><span class="badge ${stCls}">${escapeHtml(r.status)}${escapeHtml(missingTxt)}</span></td>
                <td>
                  <button class="btn btn-sm" type="button" data-pdf-path="${escapeHtml(r.pdf_path)}" onclick="openBatchFileInStudio(this.dataset.pdfPath)">Open in Studio</button>
                </td>
              </tr>`;
          })
          .join("");
        showToast(`Batch finished (${res.count} invoices)`);
      } catch (err) {
        showToast(`Batch error: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "Run Batch Conversion";
      }
    });
  }

  window.openBatchFileInStudio = async function (pdfPath) {
    try {
      const ws = await apiJson("/api/session/load-sample", {
        method: "POST",
        body: JSON.stringify({ sample_stem: pdfPath }),
      });
      el("nav-studio-btn").click();
      await activateSession(ws);
    } catch (err) {
      showToast(`Could not open in Studio: ${err.message}`);
    }
  };

  document.addEventListener("DOMContentLoaded", async () => {
    setupCanvasInteractions();
    bindEvents();
    await initCatalog();
  });
})();

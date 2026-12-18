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
    selectedXmlColumns: [],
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

  const LINE_COMPOSER_TARGETS = [
    { key: "line_id", bt: "BT-126", label: "Line ID / Pos", numeric: false, defaultJoin: false },
    { key: "seller_item_id", bt: "BT-155", label: "Seller SKU / Art-Nr.", numeric: false, defaultJoin: false },
    { key: "buyer_item_id", bt: "BT-156", label: "Buyer Item ID", numeric: false, defaultJoin: false },
    { key: "gtin", bt: "BT-157", label: "Global Item ID (GTIN)", numeric: false, defaultJoin: false },
    { key: "name", bt: "BT-153", label: "Item Name", numeric: false, defaultJoin: true },
    { key: "description", bt: "BT-154", label: "Description", numeric: false, defaultJoin: true },
    { key: "line_note", bt: "BT-127", label: "Line Note", numeric: false, defaultJoin: true },
    { key: "quantity", bt: "BT-129", label: "Quantity", numeric: true, transforms: ["parse_decimal"] },
    { key: "unit_code", bt: "BT-130", label: "Unit Code", numeric: false, transforms: ["map_unit"] },
    { key: "net_unit_price", bt: "BT-146", label: "Net Unit Price", numeric: true, transforms: ["parse_decimal"] },
    { key: "price_base_quantity", bt: "BT-149", label: "Price Base Quantity", numeric: true, transforms: ["parse_decimal"] },
    { key: "line_discount_amount", bt: "BT-136", label: "Line Discount", numeric: true, transforms: ["parse_decimal"] },
    { key: "line_net_amount", bt: "BT-131", label: "Line Net Total", numeric: true, transforms: ["parse_decimal"] },
    { key: "vat_category", bt: "BT-151", label: "VAT Category Code", numeric: false, defaultJoin: false },
    { key: "vat_rate", bt: "BT-152", label: "VAT Rate %", numeric: true, transforms: ["normalize_vat_percent"] },
  ];

  async function syncParsedProfileFromTextarea() {
    let yamlText = el("profile-yaml-textarea").value;
    if (!yamlText || !yamlText.trim()) {
      yamlText = defaultStarterYaml();
      el("profile-yaml-textarea").value = yamlText;
    }
    const res = await apiJson("/api/profile/parse", {
      method: "POST",
      body: JSON.stringify({ profile_yaml: yamlText }),
    });
    state.parsedProfile = res.parsed;
    return res.parsed;
  }

  function ensureDataCollectionSynced(base) {
    const info = state.session?.data_inspection;
    if (!info) return;
    base.data_source = base.data_source || {};
    base.data_source.format = info.detected_format || base.data_source.format || "auto";
    const cols = info.collections || [];
    if (cols.length > 0) {
      const knownPaths = cols.map((c) => c.lines_path);
      if (!base.data_source.lines_path || !knownPaths.includes(base.data_source.lines_path)) {
        base.data_source.lines_path = cols[0].lines_path;
      }
    }
  }

  async function mutateProfile(mutatorFn, toastMessage, autoSyncCollection = false) {
    try {
      const currentName = (el("save-profile-name-input").value || "custom_profile").trim();
      const base = await syncParsedProfileFromTextarea();
      if (autoSyncCollection) {
        ensureDataCollectionSynced(base);
      }
      mutatorFn(base);
      if (currentName) {
        base.profile_name = currentName;
      }
      const formatted = await apiJson("/api/profile/format", {
        method: "POST",
        body: JSON.stringify({ profile: base }),
      });
      el("profile-yaml-textarea").value = formatted.yaml;
      state.parsedProfile = formatted.parsed;
      renderSavedZoneOverlays();
      if (state.session?.data_inspection) {
        renderSchemaExplorer(state.session.data_inspection);
      }
      if (toastMessage) showToast(toastMessage);
      if (state.session) {
        await executeDryRun();
      }
    } catch (err) {
      showToast(`Profile update failed: ${err.message}`);
    }
  }

  async function loadProfileByName(name) {
    if (!name) return;
    const data = await apiJson(`/api/profiles/${encodeURIComponent(name)}`);
    el("profile-yaml-textarea").value = data.yaml;
    el("save-profile-name-input").value = data.name;
    state.parsedProfile = data.parsed;
    renderSavedZoneOverlays();
    if (state.session?.data_inspection) {
      renderSchemaExplorer(state.session.data_inspection);
    }
  }

  async function activateSession(ws) {
    state.session = ws;
    state.manualOverrides = {};
    state.lastBbox = null;
    state.selectedXmlColumns = [];
    el("active-doc-indicator").textContent = `${ws.pdf_name} (${ws.total_pages}p) + ${ws.data_name}`;
    el("active-doc-indicator").className = "badge badge-pass";
    el("dry-run-btn").disabled = false;
    el("convert-validate-btn").disabled = false;
    el("download-pdf-link").classList.add("hidden");

    if (ws.suggested_profile) {
      el("profile-select").value = ws.suggested_profile;
      await loadProfileByName(ws.suggested_profile);
    } else {
      try {
        await syncParsedProfileFromTextarea();
      } catch (_) {}
      // If user uploaded an unknown XML/CSV/JSON whose collection doesn't match the currently loaded profile, auto-sync lines_path & format
      if (state.parsedProfile && ws.data_inspection) {
        const curLp = state.parsedProfile.data_source?.lines_path;
        const availCols = (ws.data_inspection.collections || []).map((c) => c.lines_path);
        if (availCols.length > 0 && !availCols.includes(curLp)) {
          await mutateProfile((base) => ensureDataCollectionSynced(base), null, true);
        }
      }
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
        const rawVal = inv[sec] ? inv[sec][key] : null;
        const val = Array.isArray(rawVal) ? rawVal.filter(Boolean).join(" | ") : rawVal;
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
              <button class="btn btn-sm" type="button" onclick="jumpToXmlBinderForField('${escapeHtml(meta.field_path)}')">Bind XML</button>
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
              ${ln.line_note ? `<div style="font-size:0.72rem; color:var(--ink-muted);">Note: ${escapeHtml(ln.line_note)}</div>` : ""}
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

  window.jumpToXmlBinderForField = function (fieldPath) {
    activateTab("tab-schema");
    const docSpec = `doc:${fieldPath}`;
    const bulkSel = el("bulk-bt-target");
    if (bulkSel) bulkSel.value = docSpec;
    const docSel = el("add-doc-binding-target");
    if (docSel) docSel.value = docSpec;
    const bar = el("multi-col-assign-bar");
    if (bar) bar.scrollIntoView({ behavior: "smooth", block: "nearest" });
    const meta = state.catalogFields.find((f) => f.field_path === fieldPath);
    showToast(`Select XML columns below for ${meta ? meta.bt_id + " · " + meta.label : fieldPath}`);
  };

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
    await mutateProfile((base) => {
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
    }, null, false);
  }

  function normalizePathsArray(pathVal) {
    if (!pathVal) return [];
    if (Array.isArray(pathVal)) return pathVal.filter((x) => x && String(x).trim() !== "");
    return String(pathVal).trim() ? [String(pathVal).trim()] : [];
  }

  function extractTokensFromTemplate(tpl) {
    const out = [];
    const re = /\{([^{}]+)\}/g;
    let m;
    while ((m = re.exec(tpl || "")) !== null) {
      const k = m[1].trim();
      if (k && !out.includes(k)) out.push(k);
    }
    return out;
  }

  function defaultTransformsForLineKey(lKey) {
    const t = LINE_COMPOSER_TARGETS.find((x) => x.key === lKey);
    return t?.transforms ? [...t.transforms] : [];
  }

  function setXmlFieldsOnTarget(base, targetSpec, srcPaths, combineMode, delimiter, replaceExisting = false) {
    if (!targetSpec || !Array.isArray(srcPaths) || srcPaths.length === 0) return;
    const cleanPaths = [];
    for (const raw of srcPaths) {
      const p = String(raw || "").trim();
      if (p && !cleanPaths.includes(p)) cleanPaths.push(p);
    }
    if (cleanPaths.length === 0) return;

    if (targetSpec.startsWith("line:")) {
      const lKey = targetSpec.slice(5);
      const tMeta = LINE_COMPOSER_TARGETS.find((x) => x.key === lKey);
      base.line_fields = base.line_fields || {};
      const existing = base.line_fields[lKey] || {};
      let paths = replaceExisting ? [...cleanPaths] : normalizePathsArray(existing.path);
      if (!replaceExisting && paths.length === 0 && existing.template) {
        paths = extractTokensFromTemplate(existing.template);
      }
      if (!replaceExisting) {
        for (const p of cleanPaths) {
          if (!paths.includes(p)) paths.push(p);
        }
      }
      let nextMode = combineMode || existing.combine_mode || "choice";
      let nextDelim = delimiter !== undefined && delimiter !== null ? delimiter : (existing.delimiter ?? " ");
      if (!combineMode && paths.length === 2 && !existing.combine_mode && tMeta?.defaultJoin) {
        nextMode = "join";
        nextDelim = lKey === "name" ? " - " : " | ";
      }
      const transforms = existing.transforms && existing.transforms.length > 0
        ? existing.transforms
        : defaultTransformsForLineKey(lKey);
      base.line_fields[lKey] = {
        path: paths.length === 1 ? paths[0] : paths,
        combine_mode: nextMode,
        delimiter: nextDelim,
        transforms: transforms,
      };
      if (existing.default !== undefined && existing.default !== null) {
        base.line_fields[lKey].default = existing.default;
      }
    } else if (targetSpec.startsWith("doc:")) {
      const dKey = targetSpec.slice(4);
      const meta = state.catalogFields.find((m) => m.field_path === dKey);
      base.fields = base.fields || {};
      const rules = Array.isArray(base.fields[dKey]) ? [...base.fields[dKey]] : [];
      const dataIdx = rules.findIndex((r) => r.source === "data");
      const defaultTrans = [];
      if (meta?.input_type === "date") defaultTrans.push("parse_date");
      if (meta?.input_type === "decimal") defaultTrans.push("parse_decimal");
      if (dKey === "payment.iban") defaultTrans.push("normalize_iban");

      if (dataIdx >= 0) {
        const cur = { ...rules[dataIdx] };
        const paths = replaceExisting ? [...cleanPaths] : normalizePathsArray(cur.path);
        if (!replaceExisting) {
          for (const p of cleanPaths) {
            if (!paths.includes(p)) paths.push(p);
          }
        }
        cur.path = paths.length === 1 ? paths[0] : paths;
        cur.combine_mode = combineMode || cur.combine_mode || "choice";
        cur.delimiter = delimiter !== undefined && delimiter !== null ? delimiter : (cur.delimiter ?? " ");
        cur.row_mode = cur.row_mode || "first";
        cur.row_delimiter = cur.row_delimiter ?? ", ";
        rules[dataIdx] = cur;
      } else {
        rules.unshift({
          source: "data",
          path: cleanPaths.length === 1 ? cleanPaths[0] : cleanPaths,
          combine_mode: combineMode || (cleanPaths.length > 1 ? "join" : "choice"),
          delimiter: delimiter !== undefined && delimiter !== null ? delimiter : " ",
          row_mode: "first",
          row_delimiter: ", ",
          transforms: defaultTrans,
        });
      }
      base.fields[dKey] = rules;
    }
  }

  function addXmlFieldToTarget(base, targetSpec, srcPath) {
    setXmlFieldsOnTarget(base, targetSpec, [srcPath], null, null, false);
  }

  function computeSamplePreview(paths, combineMode, delimiter, sampleMap, rowMode = "first", rowDelimiter = ", ") {
    if (!paths || paths.length === 0) return "—";
    const colSep = (delimiter ?? " ").replace(/\\n/g, " ↵ ").replace(/\\t/g, " → ");
    const rowSep = (rowDelimiter ?? ", ").replace(/\\n/g, " ↵ ").replace(/\\t/g, " → ");

    if (rowMode === "unique_join" || rowMode === "all_join") {
      const maxSamples = Math.max(1, ...paths.map((p) => (sampleMap[p] || []).length));
      const rowTexts = [];
      for (let i = 0; i < maxSamples; i++) {
        const vals = [];
        let hadIndexSample = false;
        for (const p of paths) {
          const sv = sampleMap[p] || [];
          if (i < sv.length) hadIndexSample = true;
          const raw = sv[i] ?? (paths.length > 1 ? sv[0] : undefined);
          if (raw !== undefined && String(raw).trim() !== "") {
            vals.push(String(raw).trim());
            if (combineMode !== "join") break;
          }
        }
        if (hadIndexSample && vals.length > 0) {
          const combined = vals.join(colSep);
          if (rowMode !== "unique_join" || !rowTexts.includes(combined)) {
            rowTexts.push(combined);
          }
        }
      }
      if (rowTexts.length > 0) return rowTexts.join(rowSep);
    }

    const vals = [];
    for (const p of paths) {
      const sv = sampleMap[p];
      if (sv && sv.length > 0 && String(sv[0]).trim() !== "") {
        vals.push(String(sv[0]).trim());
        if (combineMode !== "join") break;
      }
    }
    if (vals.length === 0) return "(no sample)";
    return vals.join(colSep);
  }

  const DELIMITER_PRESETS = [
    { label: 'Space (" ")', val: " " },
    { label: 'Pipe (" | ")', val: " | " },
    { label: 'Dash (" - ")', val: " - " },
    { label: 'Comma (", ")', val: ", " },
    { label: 'Slash (" / ")', val: " / " },
    { label: 'Dot (".")', val: "." },
    { label: 'Colon (": ")', val: ": " },
    { label: 'Newline ("\\n")', val: "\\n" },
  ];

  function renderSchemaExplorer(info) {
    const colBox = el("schema-collections-box");
    const composerBody = el("field-composer-tbody");
    const tbody = el("schema-fields-tbody");
    if (!info) return;

    const prof = state.parsedProfile || {};
    const activeLinesPath = prof.data_source?.lines_path || "";
    const cols = info.collections || [];

    // 0. Collections selector bar
    colBox.innerHTML =
      `<div style="font-size:0.78rem; color:var(--ink-secondary); margin-bottom:6px;">` +
      `Detected Format: <span class="badge badge-pass">${escapeHtml((info.detected_format || "xml").toUpperCase())}</span>` +
      `</div>` +
      cols
        .map((c) => {
          const isActive = c.lines_path === activeLinesPath || (cols.length === 1 && (!activeLinesPath || activeLinesPath === "*"));
          return `
            <div style="display:flex; align-items:center; justify-content:space-between; background:var(--bg-subtle); border:1px solid ${isActive ? "var(--emerald-border)" : "var(--border-subtle)"}; padding:8px 12px; border-radius:6px; margin-bottom:6px;">
              <div>
                <strong>Row Collection:</strong> <code>${escapeHtml(c.lines_path)}</code>
                <span class="badge badge-pass" style="margin-left:8px;">${c.count} rows</span>
                ${isActive ? `<span class="badge badge-pass" style="margin-left:6px;">Active lines_path</span>` : ""}
              </div>
              <button class="btn btn-sm ${isActive ? "" : "btn-primary"}" type="button" data-action="set-lines-path" data-path="${escapeHtml(c.lines_path)}">
                ${isActive ? "Active" : "Use as lines_path"}
              </button>
            </div>`;
        })
        .join("");

    // Collect all discovered fields + sample map
    const activeCol = cols.find((c) => c.lines_path === activeLinesPath) || cols[0];
    const lineDiscovered = activeCol ? activeCol.fields || [] : [];
    const docDiscovered = info.top_level_fields || [];
    const allFields = [
      ...docDiscovered.map((f) => ({ scope: "DOC", ...f })),
      ...lineDiscovered.map((f) => ({ scope: "LINE", ...f })),
    ];

    const validFieldSet = new Set(allFields.map((f) => f.path));
    state.selectedXmlColumns = state.selectedXmlColumns.filter((p) => validFieldSet.has(p));

    const sampleMap = {};
    for (const f of allFields) {
      sampleMap[f.path] = f.sample_values || [];
    }

    // Sync default unit dropdown
    const defUnitSel = el("default-unit-select");
    if (defUnitSel && prof.default_unit_code) {
      defUnitSel.value = prof.default_unit_code;
    }

    // Populate XML source field options
    const xmlFieldOptionsHtml =
      `<option value="">+ Add XML column...</option>` +
      allFields
        .map((f) => {
          const s0 = (f.sample_values && f.sample_values[0]) ? ` (${String(f.sample_values[0]).slice(0, 22)})` : "";
          return `<option value="${escapeHtml(f.path)}">${escapeHtml(f.path)}${escapeHtml(s0)}</option>`;
        })
        .join("");

    // Track reverse bindings: xmlPath -> [badge labels]
    const reverseBindings = {};
    const recordBinding = (p, label) => {
      reverseBindings[p] = reverseBindings[p] || [];
      if (!reverseBindings[p].includes(label)) reverseBindings[p].push(label);
    };

    // 1. Render Multi-Field Composer rows (Line targets + any XML-bound Document targets)
    const lineFieldsCfg = prof.line_fields || {};
    const composerRowsHtml = [];

    for (const t of LINE_COMPOSER_TARGETS) {
      const targetSpec = `line:${t.key}`;
      const rule = lineFieldsCfg[t.key] || {};
      const paths = normalizePathsArray(rule.path);
      const hasTemplate = !paths.length && Boolean(rule.template);
      const combineMode = rule.combine_mode || "choice";
      const delimiter = rule.delimiter ?? " ";

      for (const p of paths) recordBinding(p, `${t.bt} ${t.label}`);
      if (hasTemplate) {
        for (const tk of extractTokensFromTemplate(rule.template)) {
          recordBinding(tk, `${t.bt} (template)`);
        }
      }

      composerRowsHtml.push(
        renderComposerRow({
          targetSpec,
          bt: t.bt,
          label: t.label,
          paths,
          hasTemplate,
          templateStr: rule.template || "",
          combineMode,
          delimiter,
          rowMode: "first",
          rowDelimiter: ", ",
          xmlFieldOptionsHtml,
          samplePreview: hasTemplate ? rule.template : computeSamplePreview(paths, combineMode, delimiter, sampleMap),
        })
      );
    }

    // Also include any Document fields currently bound to source: 'data'
    const docFieldsCfg = prof.fields || {};
    for (const [dKey, ruleArr] of Object.entries(docFieldsCfg)) {
      const rules = Array.isArray(ruleArr) ? ruleArr : [];
      const dataRule = rules.find((r) => r.source === "data");
      if (!dataRule) continue;
      const meta = state.catalogFields.find((m) => m.field_path === dKey);
      const bt = meta ? meta.bt_id : "DOC";
      const lbl = meta ? `Doc: ${meta.label}` : `Doc: ${dKey}`;
      const paths = normalizePathsArray(dataRule.path);
      const combineMode = dataRule.combine_mode || "choice";
      const delimiter = dataRule.delimiter ?? " ";
      const rowMode = dataRule.row_mode || "first";
      const rowDelimiter = dataRule.row_delimiter ?? ", ";
      for (const p of paths) recordBinding(p, `${bt} ${meta ? meta.label : dKey}`);

      composerRowsHtml.push(
        renderComposerRow({
          targetSpec: `doc:${dKey}`,
          bt,
          label: lbl,
          paths,
          hasTemplate: false,
          templateStr: "",
          combineMode,
          delimiter,
          rowMode,
          rowDelimiter,
          xmlFieldOptionsHtml,
          samplePreview: computeSamplePreview(paths, combineMode, delimiter, sampleMap, rowMode, rowDelimiter),
        })
      );
    }

    composerBody.innerHTML = composerRowsHtml.join("");

    // Populate "Also bind XML column to Document Header BT" controls
    const docTargetSel = el("add-doc-binding-target");
    const docSourceSel = el("add-doc-binding-source");
    if (docTargetSel && docSourceSel) {
      const prevDocTarget = docTargetSel.value;
      docTargetSel.innerHTML = state.catalogFields
        .map((cf) => `<option value="doc:${escapeHtml(cf.field_path)}">${escapeHtml(cf.bt_id)} · ${escapeHtml(cf.label)}</option>`)
        .join("");
      if (prevDocTarget && [...docTargetSel.options].some((o) => o.value === prevDocTarget)) {
        docTargetSel.value = prevDocTarget;
      }
      docSourceSel.innerHTML = allFields
        .map((f) => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.path)}</option>`)
        .join("");
    }

    // Populate Bulk Multi-Column BT-XXX assignment controls & selected chips
    const bulkTargetSel = el("bulk-bt-target");
    if (bulkTargetSel) {
      const prevBulk = bulkTargetSel.value || "line:description";
      const lineOpts = LINE_COMPOSER_TARGETS
        .map((t) => `<option value="line:${escapeHtml(t.key)}">${escapeHtml(t.bt)} · ${escapeHtml(t.label)}</option>`)
        .join("");
      const docOpts = state.catalogFields
        .map((cf) => `<option value="doc:${escapeHtml(cf.field_path)}">${escapeHtml(cf.bt_id)} · ${escapeHtml(cf.label)}</option>`)
        .join("");
      bulkTargetSel.innerHTML =
        `<optgroup label="Line Item BTs (BG-25)">${lineOpts}</optgroup>` +
        `<optgroup label="Document Header / Parties / Payment BTs">${docOpts}</optgroup>`;
      if ([...bulkTargetSel.options].some((o) => o.value === prevBulk)) {
        bulkTargetSel.value = prevBulk;
      }
    }

    const selPreview = el("selected-cols-preview");
    const appendBtn = el("bulk-append-bt-btn");
    const replaceBtn = el("bulk-replace-bt-btn");
    if (selPreview) {
      if (state.selectedXmlColumns.length === 0) {
        selPreview.innerHTML = `<span style="color:var(--ink-muted); font-size:0.76rem;">Check 1 or more columns below to combine them into a single BT-XXX entry</span>`;
      } else {
        selPreview.innerHTML =
          `<span style="font-size:0.76rem; font-weight:700; margin-right:4px;">Selected (${state.selectedXmlColumns.length}):</span>` +
          state.selectedXmlColumns
            .map(
              (colPath, idx) =>
                `<span class="field-chip"><span>${idx + 1}. ${escapeHtml(colPath)}</span>` +
                `<button type="button" class="chip-action-btn" data-action="deselect-col" data-path="${escapeHtml(colPath)}" title="Unselect column">×</button></span>`
            )
            .join("");
      }
    }
    if (appendBtn) appendBtn.disabled = state.selectedXmlColumns.length === 0;
    if (replaceBtn) replaceBtn.disabled = state.selectedXmlColumns.length === 0;

    // 2. Populate Row-Folding dropdowns
    const foldCondSel = el("fold-cond-field");
    const foldTextSel = el("fold-text-field");
    if (foldCondSel && foldTextSel) {
      const colOpts = lineDiscovered
        .map((f) => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.path)}</option>`)
        .join("");
      foldCondSel.innerHTML = colOpts;
      foldTextSel.innerHTML = colOpts;
      const curFold = prof.data_source?.fold_comment_row;
      if (curFold) {
        if (curFold.when?.field) foldCondSel.value = curFold.when.field;
        if (curFold.text_path) {
          foldTextSel.value = Array.isArray(curFold.text_path) ? (curFold.text_path[0] || "") : curFold.text_path;
        }
        if (curFold.attach_to) el("fold-attach-dir").value = curFold.attach_to;
        if (curFold.target_field) el("fold-target-field").value = curFold.target_field;
        if (el("fold-mode-select") && curFold.fold_mode) el("fold-mode-select").value = curFold.fold_mode;
        if (el("fold-delimiter-input")) el("fold-delimiter-input").value = curFold.delimiter ?? "";
      }
    }

    // 3. Populate All Discovered Fields table with multi-select checkboxes + quick-add
    const quickTargets = [
      ["", "+ Add to BT-XXX..."],
      ...LINE_COMPOSER_TARGETS.map((t) => [`line:${t.key}`, `Line: ${t.bt} ${t.label}`]),
      ...state.catalogFields.map((cf) => [`doc:${cf.field_path}`, `Doc: ${cf.bt_id} ${cf.label}`]),
    ];
    const quickOptsHtml = quickTargets
      .map(([val, lbl]) => `<option value="${escapeHtml(val)}">${escapeHtml(lbl)}</option>`)
      .join("");

    tbody.innerHTML = allFields
      .map((f) => {
        const selIdx = state.selectedXmlColumns.indexOf(f.path);
        const isChecked = selIdx >= 0;
        const orderBadge = isChecked
          ? ` <span class="badge badge-pass" style="padding:1px 5px; font-size:0.68rem;">${selIdx + 1}</span>`
          : "";
        const boundList = reverseBindings[f.path] || [];
        const boundHtml = boundList.length
          ? boundList.map((b) => `<span class="badge badge-pass" style="margin:1px 3px 1px 0;">${escapeHtml(b)}</span>`).join("")
          : `<span style="color:var(--ink-muted); font-size:0.75rem;">Unbound</span>`;
        return `
          <tr>
            <td>
              <label style="display:inline-flex; align-items:center; gap:4px; cursor:pointer;">
                <input type="checkbox" data-action="toggle-select-col" data-path="${escapeHtml(f.path)}" ${isChecked ? "checked" : ""} />${orderBadge}
              </label>
            </td>
            <td><span class="badge badge-neutral" style="margin-right:6px;">${escapeHtml(f.scope)}</span><code>${escapeHtml(f.path)}</code></td>
            <td style="font-family:var(--font-mono); font-size:0.75rem; color:var(--ink-secondary);">${escapeHtml((f.sample_values || []).join(" | "))}</td>
            <td>${boundHtml}</td>
            <td>
              <select data-action="quick-bind-field" data-path="${escapeHtml(f.path)}">
                ${quickOptsHtml}
              </select>
            </td>
          </tr>`;
      })
      .join("");
  }

  function renderComposerRow({
    targetSpec,
    bt,
    label,
    paths,
    hasTemplate,
    templateStr,
    combineMode,
    delimiter,
    rowMode,
    rowDelimiter,
    xmlFieldOptionsHtml,
    samplePreview,
  }) {
    let chipsHtml = "";
    if (hasTemplate) {
      chipsHtml = `
        <span class="field-chip" title="Template rule">
          Template: ${escapeHtml(templateStr)}
          <button type="button" class="chip-action-btn" data-action="convert-template" data-target="${escapeHtml(targetSpec)}" title="Convert template placeholders into editable chips">⇄</button>
          <button type="button" class="chip-action-btn" data-action="clear-target" data-target="${escapeHtml(targetSpec)}" title="Clear mapping">×</button>
        </span>`;
    } else if (paths.length === 0) {
      chipsHtml = `<span style="color:var(--ink-muted); font-size:0.75rem; margin-right:4px;">(none)</span>`;
    } else {
      chipsHtml = paths
        .map((p, idx) => {
          const moveLeft = idx > 0
            ? `<button type="button" class="chip-action-btn" data-action="move-chip" data-target="${escapeHtml(targetSpec)}" data-index="${idx}" data-dir="-1" title="Move earlier">←</button>`
            : "";
          const moveRight = idx < paths.length - 1
            ? `<button type="button" class="chip-action-btn" data-action="move-chip" data-target="${escapeHtml(targetSpec)}" data-index="${idx}" data-dir="1" title="Move later">→</button>`
            : "";
          return `
            <span class="field-chip">
              <span>${idx + 1}. ${escapeHtml(p)}</span>
              ${moveLeft}${moveRight}
              <button type="button" class="chip-action-btn" data-action="remove-chip" data-target="${escapeHtml(targetSpec)}" data-index="${idx}" title="Remove field">×</button>
            </span>`;
        })
        .join("");
    }

    const isPreset = DELIMITER_PRESETS.some((d) => d.val === delimiter);
    const delimControls =
      combineMode === "join"
        ? `
          <select data-action="set-delimiter-preset" data-target="${escapeHtml(targetSpec)}" title="Delimiter preset" style="padding:4px 6px; font-size:0.75rem;">
            ${DELIMITER_PRESETS.map((d) => `<option value="${escapeHtml(d.val)}" ${d.val === delimiter ? "selected" : ""}>${escapeHtml(d.label)}</option>`).join("")}
            <option value="__custom__" ${!isPreset ? "selected" : ""}>Custom...</option>
          </select>
          <input type="text" class="delimiter-input" data-action="set-delimiter-custom" data-target="${escapeHtml(targetSpec)}" value="${escapeHtml(delimiter)}" title="Custom delimiter string (use \\n for newline)" />`
        : "";

    const modeHtml =
      paths.length >= 2
        ? `
          <div class="composer-mode-row">
            <select data-action="set-combine-mode" data-target="${escapeHtml(targetSpec)}" style="padding:4px 6px; font-size:0.75rem;">
              <option value="choice" ${combineMode === "choice" ? "selected" : ""}>Choice (1st non-empty)</option>
              <option value="join" ${combineMode === "join" ? "selected" : ""}>Join with delimiter</option>
            </select>
            ${delimControls}
          </div>`
        : `<span style="color:var(--ink-muted); font-size:0.74rem;">${paths.length === 1 ? "Single column (add 2nd for Join/Choice)" : "—"}</span>`;

    const isDoc = targetSpec.startsWith("doc:");
    let rowModeHtml = "";
    if (isDoc && paths.length >= 1) {
      const rm = rowMode || "first";
      const rd = rowDelimiter ?? ", ";
      rowModeHtml = `
        <div class="composer-mode-row" style="margin-top:5px;">
          <span style="font-size:0.71rem; color:var(--ink-secondary); font-weight:600;">Across lines:</span>
          <select data-action="set-row-mode" data-target="${escapeHtml(targetSpec)}" style="padding:3px 6px; font-size:0.73rem;">
            <option value="first" ${rm === "first" ? "selected" : ""}>1st non-empty line (Choice)</option>
            <option value="unique_join" ${rm === "unique_join" ? "selected" : ""}>Join unique across lines</option>
            <option value="all_join" ${rm === "all_join" ? "selected" : ""}>Join all lines</option>
          </select>
          ${rm !== "first" ? `<input type="text" class="delimiter-input" data-action="set-row-delimiter" data-target="${escapeHtml(targetSpec)}" value="${escapeHtml(rd)}" title="Delimiter across XML lines (use \\n for newline)" placeholder=", " />` : ""}
        </div>`;
    }

    return `
      <tr>
        <td>
          <code>${escapeHtml(bt)}</code>
          <div style="font-weight:600; font-size:0.79rem;">${escapeHtml(label)}</div>
        </td>
        <td>
          <div class="composer-chips">
            ${chipsHtml}
            <select data-action="add-field-to-target" data-target="${escapeHtml(targetSpec)}" style="padding:3px 7px; font-size:0.75rem; max-width:190px;">
              ${xmlFieldOptionsHtml}
            </select>
            ${paths.length > 0 ? `<button type="button" class="btn btn-sm" data-action="clear-target" data-target="${escapeHtml(targetSpec)}" title="Clear all bound fields">Clear</button>` : ""}
          </div>
        </td>
        <td>${modeHtml}${rowModeHtml}</td>
        <td style="font-family:var(--font-mono); font-size:0.74rem; color:var(--ink-secondary); max-width:190px; overflow:hidden; text-overflow:ellipsis;">
          ${escapeHtml(samplePreview)}
        </td>
      </tr>`;
  }

  function updateTargetRuleInProfile(base, targetSpec, updater) {
    if (targetSpec.startsWith("line:")) {
      const lKey = targetSpec.slice(5);
      base.line_fields = base.line_fields || {};
      const cur = base.line_fields[lKey] || { transforms: defaultTransformsForLineKey(lKey) };
      const next = updater(cur);
      if (next === null) {
        delete base.line_fields[lKey];
      } else {
        base.line_fields[lKey] = next;
      }
    } else if (targetSpec.startsWith("doc:")) {
      const dKey = targetSpec.slice(4);
      base.fields = base.fields || {};
      const rules = Array.isArray(base.fields[dKey]) ? [...base.fields[dKey]] : [];
      const idx = rules.findIndex((r) => r.source === "data");
      if (idx >= 0) {
        const next = updater(rules[idx]);
        if (next === null) {
          rules.splice(idx, 1);
        } else {
          rules[idx] = next;
        }
        if (rules.length === 0) delete base.fields[dKey];
        else base.fields[dKey] = rules;
      }
    }
  }

  function setupSchemaComposerEvents() {
    const tabSchema = el("tab-schema");
    if (!tabSchema) return;

    tabSchema.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-action]");
      if (!btn || btn.tagName === "SELECT" || btn.tagName === "INPUT") return;
      const action = btn.dataset.action;

      if (action === "deselect-col") {
        const colPath = btn.dataset.path;
        state.selectedXmlColumns = state.selectedXmlColumns.filter((p) => p !== colPath);
        if (state.session?.data_inspection) renderSchemaExplorer(state.session.data_inspection);
      } else if (action === "set-lines-path") {
        const lp = btn.dataset.path;
        await mutateProfile((base) => {
          base.data_source = base.data_source || {};
          if (state.session?.data_inspection?.detected_format) {
            base.data_source.format = state.session.data_inspection.detected_format;
          }
          base.data_source.lines_path = lp;
        }, `Set active lines_path = ${lp}`);
      } else if (action === "remove-chip") {
        const targetSpec = btn.dataset.target;
        const idx = Number(btn.dataset.index);
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            const paths = normalizePathsArray(cur.path);
            paths.splice(idx, 1);
            if (paths.length === 0) return null;
            cur.path = paths.length === 1 ? paths[0] : paths;
            return cur;
          });
        }, `Removed column from ${targetSpec}`, true);
      } else if (action === "move-chip") {
        const targetSpec = btn.dataset.target;
        const idx = Number(btn.dataset.index);
        const dir = Number(btn.dataset.dir);
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            const paths = normalizePathsArray(cur.path);
            const swapIdx = idx + dir;
            if (swapIdx >= 0 && swapIdx < paths.length) {
              const tmp = paths[idx];
              paths[idx] = paths[swapIdx];
              paths[swapIdx] = tmp;
            }
            cur.path = paths.length === 1 ? paths[0] : paths;
            return cur;
          });
        }, null, true);
      } else if (action === "clear-target") {
        const targetSpec = btn.dataset.target;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, () => null);
        }, `Cleared mapping for ${targetSpec}`, true);
      } else if (action === "convert-template") {
        const targetSpec = btn.dataset.target;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            const tokens = extractTokensFromTemplate(cur.template);
            delete cur.template;
            if (tokens.length === 0) return null;
            cur.path = tokens.length === 1 ? tokens[0] : tokens;
            cur.combine_mode = tokens.length > 1 ? "join" : "choice";
            cur.delimiter = " | ";
            return cur;
          });
        }, `Converted template into editable field chips`, true);
      }
    });

    tabSchema.addEventListener("change", async (ev) => {
      const ctrl = ev.target;
      const action = ctrl.dataset?.action;
      if (!action) return;

      if (action === "toggle-select-col") {
        const colPath = ctrl.dataset.path;
        if (ctrl.checked) {
          if (!state.selectedXmlColumns.includes(colPath)) {
            state.selectedXmlColumns.push(colPath);
          }
        } else {
          state.selectedXmlColumns = state.selectedXmlColumns.filter((p) => p !== colPath);
        }
        if (state.session?.data_inspection) {
          renderSchemaExplorer(state.session.data_inspection);
        }
      } else if (action === "add-field-to-target") {
        const srcPath = ctrl.value;
        const targetSpec = ctrl.dataset.target;
        ctrl.value = "";
        if (!srcPath) return;
        await mutateProfile((base) => {
          addXmlFieldToTarget(base, targetSpec, srcPath);
        }, `Added '${srcPath}' to ${targetSpec}`, true);
      } else if (action === "quick-bind-field") {
        const targetSpec = ctrl.value;
        const srcPath = ctrl.dataset.path;
        ctrl.value = "";
        if (!targetSpec) return;
        await mutateProfile((base) => {
          addXmlFieldToTarget(base, targetSpec, srcPath);
        }, `Added '${srcPath}' to ${targetSpec}`, true);
      } else if (action === "set-combine-mode") {
        const targetSpec = ctrl.dataset.target;
        const mode = ctrl.value;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            cur.combine_mode = mode;
            if (mode === "join" && (cur.delimiter === undefined || cur.delimiter === null)) {
              cur.delimiter = " | ";
            }
            return cur;
          });
        }, `Set ${targetSpec} mode to ${mode}`, true);
      } else if (action === "set-delimiter-preset") {
        const targetSpec = ctrl.dataset.target;
        const val = ctrl.value;
        if (val === "__custom__") return;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            cur.combine_mode = "join";
            cur.delimiter = val;
            return cur;
          });
        }, `Updated delimiter for ${targetSpec}`, true);
      } else if (action === "set-delimiter-custom") {
        const targetSpec = ctrl.dataset.target;
        const val = ctrl.value;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            cur.combine_mode = "join";
            cur.delimiter = val;
            return cur;
          });
        }, `Updated custom delimiter for ${targetSpec}`, true);
      } else if (action === "set-row-mode") {
        const targetSpec = ctrl.dataset.target;
        const rm = ctrl.value;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            cur.row_mode = rm;
            if (rm !== "first" && (cur.row_delimiter === undefined || cur.row_delimiter === null)) {
              cur.row_delimiter = ", ";
            }
            return cur;
          });
        }, `Set ${targetSpec} across-lines mode to ${rm}`, true);
      } else if (action === "set-row-delimiter") {
        const targetSpec = ctrl.dataset.target;
        const rd = ctrl.value;
        await mutateProfile((base) => {
          updateTargetRuleInProfile(base, targetSpec, (cur) => {
            cur.row_delimiter = rd;
            return cur;
          });
        }, `Updated across-lines delimiter for ${targetSpec}`, true);
      }
    });

    tabSchema.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && ev.target.dataset?.action) {
        ev.preventDefault();
        ev.target.blur();
      }
    });

    const bulkPresetSel = el("bulk-delimiter-preset");
    const bulkCustomInput = el("bulk-delimiter-custom");
    const bulkModeSel = el("bulk-combine-mode");
    if (bulkPresetSel && bulkCustomInput) {
      bulkPresetSel.addEventListener("change", () => {
        if (bulkPresetSel.value !== "__custom__") {
          bulkCustomInput.value = bulkPresetSel.value;
        } else {
          bulkCustomInput.focus();
        }
      });
    }
    if (bulkModeSel && bulkPresetSel && bulkCustomInput) {
      bulkModeSel.addEventListener("change", () => {
        const isJoin = bulkModeSel.value === "join";
        bulkPresetSel.disabled = !isJoin;
        bulkCustomInput.disabled = !isJoin;
      });
    }

    const bulkClearBtn = el("bulk-clear-sel-btn");
    if (bulkClearBtn) {
      bulkClearBtn.addEventListener("click", () => {
        state.selectedXmlColumns = [];
        if (state.session?.data_inspection) {
          renderSchemaExplorer(state.session.data_inspection);
        }
      });
    }

    const runBulkAssign = async (replaceExisting) => {
      const targetSpec = el("bulk-bt-target")?.value;
      const mode = el("bulk-combine-mode")?.value || "join";
      const delim = el("bulk-delimiter-custom")?.value ?? " | ";
      const colsToAssign = [...state.selectedXmlColumns];
      if (!targetSpec || colsToAssign.length === 0) return;
      await mutateProfile(
        (base) => {
          setXmlFieldsOnTarget(base, targetSpec, colsToAssign, mode, delim, replaceExisting);
        },
        `${replaceExisting ? "Set" : "Added"} ${colsToAssign.length} column(s) -> ${targetSpec} (${mode})`,
        true
      );
    };

    const bulkAppendBtn = el("bulk-append-bt-btn");
    if (bulkAppendBtn) {
      bulkAppendBtn.addEventListener("click", () => runBulkAssign(false));
    }
    const bulkReplaceBtn = el("bulk-replace-bt-btn");
    if (bulkReplaceBtn) {
      bulkReplaceBtn.addEventListener("click", () => runBulkAssign(true));
    }

    const defUnitSel = el("default-unit-select");
    if (defUnitSel) {
      defUnitSel.addEventListener("change", async () => {
        await mutateProfile((base) => {
          base.default_unit_code = defUnitSel.value;
        }, `Set default unit code to ${defUnitSel.value}`, false);
      });
    }

    const addDocBtn = el("add-doc-binding-btn");
    if (addDocBtn) {
      addDocBtn.addEventListener("click", async () => {
        const targetSpec = el("add-doc-binding-target").value;
        const srcPath = el("add-doc-binding-source").value;
        if (!targetSpec || !srcPath) return;
        await mutateProfile((base) => {
          addXmlFieldToTarget(base, targetSpec, srcPath);
        }, `Bound '${srcPath}' to ${targetSpec}`, true);
      });
    }

    const applyFoldBtn = el("apply-fold-rule-btn");
    if (applyFoldBtn) {
      applyFoldBtn.addEventListener("click", async () => {
        const condField = el("fold-cond-field").value;
        const textField = el("fold-text-field").value;
        const attachDir = el("fold-attach-dir").value;
        const targetField = el("fold-target-field").value;
        const foldMode = el("fold-mode-select")?.value || "join";
        const foldDelimRaw = el("fold-delimiter-input")?.value ?? "";
        if (!condField || !textField) return;
        await mutateProfile((base) => {
          base.data_source = base.data_source || {};
          const ruleObj = {
            when: { field: condField, is_empty: true },
            text_path: textField,
            fold_mode: foldMode,
            attach_to: attachDir,
            target_field: targetField,
          };
          if (foldDelimRaw !== "") {
            ruleObj.delimiter = foldDelimRaw;
          }
          base.data_source.fold_comment_row = ruleObj;
          const skips = Array.isArray(base.data_source.skip_row_if) ? base.data_source.skip_row_if : [];
          if (!skips.some((s) => s.field === condField && s.is_empty === true)) {
            skips.push({ field: condField, is_empty: true });
          }
          base.data_source.skip_row_if = skips;
        }, `Enabled row-folding (${foldMode}): empty '${condField}' -> fold '${textField}' into ${attachDir} item`, true);
      });
    }

    const clearFoldBtn = el("clear-fold-rule-btn");
    if (clearFoldBtn) {
      clearFoldBtn.addEventListener("click", async () => {
        await mutateProfile((base) => {
          if (base.data_source) {
            delete base.data_source.fold_comment_row;
          }
        }, `Disabled text-row folding`, false);
      });
    }
  }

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
    setupSchemaComposerEvents();
    bindEvents();
    await initCatalog();
  });
})();

(() => {
  "use strict";

  const state = {
    meta: null,
    currentAnalysis: null,
    lastSimPayload: null,
  };

  const $ = (id) => document.getElementById(id);

  function showError(msg) {
    const el = $("error-banner");
    if (!msg) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  async function apiGet(url) {
    const resp = await fetch(url);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  async function apiPost(url, body) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function setVerdictBadge(el, lin) {
    el.classList.remove("verdict-ok", "verdict-fail", "verdict-warn");
    if (lin.linearizable === true) {
      el.textContent = "LINEARIZABLE";
      el.classList.add("verdict-ok");
    } else if (lin.linearizable === false) {
      el.textContent = "NON-LINEARIZABLE";
      el.classList.add("verdict-fail");
    } else {
      el.textContent = "INDETERMINATE (TIMEOUT)";
      el.classList.add("verdict-warn");
    }
  }

  function renderHierarchy(hier, lin) {
    const grid = $("hierarchy-grid");
    const cards = [
      {
        name: "Linearizability",
        ok: lin.linearizable === true,
        status: lin.linearizable === true ? "Satisfied" : lin.linearizable === false ? "Violated" : "Timeout",
        note: `${lin.total_states_explored} states · ${lin.elapsed_ms} ms`,
      },
      {
        name: "Sequential Consistency",
        ok: Boolean(hier.sequential?.satisfied),
        status: hier.sequential?.satisfied ? "Satisfied" : "Violated",
        note: hier.sequential?.explanation || "",
      },
      {
        name: "Causal Consistency",
        ok: Boolean(hier.causal?.satisfied),
        status: hier.causal?.satisfied ? "Satisfied" : "Violated",
        note: hier.causal?.explanation || "",
      },
    ];

    if (hier.session?.applicable) {
      cards.push({
        name: "Read-Your-Writes",
        ok: Boolean(hier.session.read_your_writes?.satisfied),
        status: hier.session.read_your_writes?.satisfied ? "Satisfied" : "Violated",
        note: `${(hier.session.read_your_writes?.violations || []).length} violation(s)`,
      });
      cards.push({
        name: "Monotonic Reads",
        ok: Boolean(hier.session.monotonic_reads?.satisfied),
        status: hier.session.monotonic_reads?.satisfied ? "Satisfied" : "Violated",
        note: `${(hier.session.monotonic_reads?.violations || []).length} violation(s)`,
      });
    }

    grid.innerHTML = cards
      .map(
        (c) => `
      <div class="tier-card ${c.ok ? "tier-ok" : "tier-fail"}">
        <div class="tier-name">${escapeHtml(c.name)}</div>
        <div class="tier-status">${escapeHtml(c.status)}</div>
        <div class="tier-note">${escapeHtml(c.note)}</div>
      </div>`
      )
      .join("");
  }

  function renderTimeline(container, analysis, inspectorEl) {
    const ops = analysis.history.operations || [];
    const lin = analysis.linearizability;
    if (!ops.length) {
      container.innerHTML = '<p class="hint">No operations in history.</p>';
      return;
    }

    const clients = [];
    for (const op of ops) {
      if (!clients.includes(op.client)) clients.push(op.client);
    }

    const minT = Math.min(...ops.map((o) => o.start));
    const maxEnd = Math.max(
      ...ops.map((o) => (o.end != null ? o.end : o.start + 10)),
      minT + 10
    );
    const span = Math.max(maxEnd - minT, 1);

    const padLeft = 72;
    const padRight = 28;
    const padTop = 30;
    const laneH = 48;
    const width = 920;
    const height = padTop + clients.length * laneH + 24;
    const plotW = width - padLeft - padRight;

    const xOf = (t) => padLeft + ((t - minT) / span) * plotW;
    const witnessSet = new Set(lin.minimal_witness_op_ids || []);
    const linPoints = lin.linearization_points || {};

    const parts = [];
    parts.push(`<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Concurrent operation timeline">`);

    // Vertical time ticks
    const tickCount = 6;
    for (let i = 0; i <= tickCount; i++) {
      const t = minT + (span * i) / tickCount;
      const x = xOf(t);
      parts.push(`<line x1="${x}" y1="${padTop - 8}" x2="${x}" y2="${height - 16}" stroke="#223052" stroke-dasharray="3 3" />`);
      parts.push(`<text x="${x}" y="16" fill="#93a4c7" font-size="11" text-anchor="middle" font-family="monospace">t=${Number(t.toFixed(1))}</text>`);
    }

    // Swimlanes
    clients.forEach((client, idx) => {
      const y = padTop + idx * laneH;
      parts.push(`<rect x="0" y="${y}" width="${width}" height="${laneH}" fill="${idx % 2 === 0 ? "rgba(255,255,255,0.015)" : "transparent"}" />`);
      parts.push(`<text x="12" y="${y + laneH / 2 + 4}" fill="#e6ecf8" font-size="12" font-weight="700" font-family="monospace">${escapeHtml(client)}</text>`);
      parts.push(`<line x1="${padLeft}" y1="${y + laneH}" x2="${width - padRight}" y2="${y + laneH}" stroke="#1c2744" />`);
    });

    // Operations
    ops.forEach((op, idx) => {
      const laneIdx = clients.indexOf(op.client);
      const yCenter = padTop + laneIdx * laneH + laneH / 2;
      const x1 = xOf(op.start);
      const x2 = op.end != null ? Math.max(xOf(op.end), x1 + 12) : width - padRight;
      const barH = 26;
      const yTop = yCenter - barH / 2;

      let fill = "#2563eb";
      let stroke = "#60a5fa";
      let dash = "";
      if (witnessSet.has(op.id)) {
        fill = "#b91c1c";
        stroke = "#f87171";
      } else if (op.status === "info") {
        fill = "#6b21a8";
        stroke = "#c084fc";
        dash = 'stroke-dasharray="5 3"';
      } else if (op.status === "fail") {
        fill = "#475569";
        stroke = "#94a3b8";
      }

      const labelText = `${op.id}: ${op.label}`;
      const maxChars = Math.max(6, Math.floor((x2 - x1 - 10) / 6.4));
      const shortLbl = labelText.length > maxChars ? labelText.slice(0, maxChars - 1) + "…" : labelText;

      parts.push(`<g class="op-bar" data-op-idx="${idx}">`);
      parts.push(`<rect x="${x1}" y="${yTop}" width="${x2 - x1}" height="${barH}" rx="5" fill="${fill}" stroke="${stroke}" stroke-width="1.5" ${dash} />`);
      parts.push(`<text x="${x1 + 6}" y="${yCenter + 4}" fill="#f8fafc" font-size="11" font-family="monospace">${escapeHtml(shortLbl)}</text>`);

      if (linPoints[op.id] !== undefined) {
        const lx = xOf(linPoints[op.id]);
        parts.push(`<line x1="${lx}" y1="${yTop - 3}" x2="${lx}" y2="${yTop + barH + 3}" stroke="#22c55e" stroke-width="2" />`);
        parts.push(`<circle cx="${lx}" cy="${yTop - 3}" r="3.5" fill="#22c55e" />`);
      }
      parts.push(`</g>`);
    });

    parts.push("</svg>");
    container.innerHTML = parts.join("");

    if (inspectorEl) {
      inspectorEl.classList.add("hidden");
      container.querySelectorAll(".op-bar").forEach((el) => {
        el.addEventListener("click", () => {
          const op = ops[Number(el.dataset.opIdx)];
          const lp = linPoints[op.id];
          const inWitness = witnessSet.has(op.id);
          inspectorEl.innerHTML = `
            <strong>${escapeHtml(op.id)}</strong> (${escapeHtml(op.client)}) ·
            <code>${escapeHtml(op.label)}</code> ·
            interval <code>[${op.start}, ${op.end == null ? "∞" : op.end}]</code> ·
            status <code>${escapeHtml(op.status)}</code>
            ${lp !== undefined ? ` · linearization point <code>t=${lp}</code>` : ""}
            ${inWitness ? ' · <strong style="color:#fca5a5">IN MINIMAL WITNESS CORE</strong>' : ""}
          `;
          inspectorEl.classList.remove("hidden");
        });
      });
    }
  }

  function renderDetails(container, titleEl, analysis) {
    const lin = analysis.linearizability;
    if (lin.linearizable === true) {
      if (titleEl) titleEl.textContent = "Verified Linearization Order";
      const steps = lin.global_linearization || [];
      if (!steps.length) {
        container.innerHTML = '<p class="hint">Empty history is vacuously linearizable.</p>';
        return;
      }
      container.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Lin. Time</th>
              <th>Client</th>
              <th>Op ID</th>
              <th>Operation</th>
              <th>State Transition</th>
            </tr>
          </thead>
          <tbody>
            ${steps
              .map(
                (s, idx) => `
              <tr>
                <td>${idx + 1}</td>
                <td class="mono">t=${s.linearization_time}</td>
                <td class="mono">${escapeHtml(s.client)}</td>
                <td class="mono">${escapeHtml(s.op_id)}${s.was_indeterminate ? " (:info)" : ""}</td>
                <td class="mono">${escapeHtml(s.label)}</td>
                <td class="mono">${escapeHtml(s.state_before)} &rarr; ${escapeHtml(s.state_after)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      return;
    }

    if (titleEl) titleEl.textContent = "Minimal Non-Linearizable Witness & Conflict Analysis";
    const witnesses = lin.witnesses || [];
    if (!witnesses.length) {
      container.innerHTML = '<p class="hint">Verification did not produce a witness (timed out or inconclusive).</p>';
      return;
    }

    container.innerHTML = witnesses
      .map(
        (w) => `
      <div class="witness-card">
        <h3>[${escapeHtml(w.anomaly_type)}] ${escapeHtml(w.title)}</h3>
        <p>${escapeHtml(w.explanation)}</p>
        <p><strong>Minimal Core (${w.minimal_op_ids.length} ops${w.verified_minimal ? ", 1-minimal verified" : ""}):</strong>
          <code>${escapeHtml(w.minimal_op_ids.join(", "))}</code></p>
        ${
          (w.edges || []).length
            ? `<div class="edge-list">${w.edges
                .map(
                  (e) =>
                    `<span class="edge-chip">${escapeHtml(e.source)} &rarr; ${escapeHtml(e.target)} (${escapeHtml(e.label)})</span>`
                )
                .join("")}</div>`
            : ""
        }
      </div>`
      )
      .join("");
  }

  function renderAnalysis(analysis, updateEditor = false) {
    state.currentAnalysis = analysis;
    const hist = analysis.history;
    const lin = analysis.linearizability;
    const hier = analysis.hierarchy;

    $("history-title").textContent = hist.name || "Verification Verdict";
    $("history-stats").textContent = `Model: ${lin.model} · ${lin.total_ops} operations · Strongest satisfied model: ${hier.strongest_model}`;
    setVerdictBadge($("verdict-badge"), lin);
    renderHierarchy(hier, lin);
    renderTimeline($("timeline-wrap"), analysis, $("op-inspector"));
    renderDetails($("detail-content"), $("detail-title"), analysis);

    if (updateEditor) {
      $("model-select").value = hist.model || "kv";
      $("history-editor").value = JSON.stringify(hist, null, 2);
    }
  }

  async function loadPreset(presetId) {
    showError("");
    try {
      const data = await apiGet(`/api/preset?id=${encodeURIComponent(presetId)}`);
      const metaPreset = state.meta.presets.find((p) => p.id === presetId);
      $("preset-desc").textContent = metaPreset ? metaPreset.description : "";
      renderAnalysis(data, true);
    } catch (err) {
      showError(`Failed to load preset: ${err.message}`);
    }
  }

  async function analyzeEditor() {
    showError("");
    try {
      const raw = $("history-editor").value.trim();
      const model = $("model-select").value;
      let payload;
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          payload = { history: parsed, model };
        } else {
          payload = { raw, model };
        }
      } catch {
        payload = { raw, model };
      }
      const data = await apiPost("/api/analyze", payload);
      renderAnalysis(data, false);
    } catch (err) {
      showError(`Verification error: ${err.message}`);
    }
  }

  async function exportCurrent() {
    showError("");
    if (!state.currentAnalysis) return;
    try {
      const fmt = $("export-format").value;
      const data = await apiPost("/api/export", {
        history: state.currentAnalysis.history,
        format: fmt,
      });
      $("history-editor").value = data.content;
    } catch (err) {
      showError(`Export failed: ${err.message}`);
    }
  }

  function renderProtocolForm(protocolId) {
    const proto = state.meta.protocols.find((p) => p.id === protocolId);
    if (!proto) return;
    $("protocol-summary").textContent = proto.summary;
    const form = $("sim-params-form");
    form.innerHTML = proto.params
      .map((p) => {
        const val = proto.defaults[p.name];
        if (p.type === "bool") {
          return `
            <label class="checkbox-row">
              <input type="checkbox" name="${escapeHtml(p.name)}" ${val ? "checked" : ""} />
              <span>${escapeHtml(p.label)}</span>
            </label>`;
        }
        return `
          <div class="field-group">
            <label for="sim-${escapeHtml(p.name)}">${escapeHtml(p.label)}</label>
            <input id="sim-${escapeHtml(p.name)}" type="number" name="${escapeHtml(p.name)}"
                   value="${escapeHtml(val)}" min="${p.min}" max="${p.max}" />
          </div>`;
      })
      .join("");
  }

  function collectSimParams() {
    const params = {};
    const form = $("sim-params-form");
    form.querySelectorAll("input").forEach((inp) => {
      if (inp.type === "checkbox") {
        params[inp.name] = inp.checked;
      } else {
        params[inp.name] = Number(inp.value);
      }
    });
    return params;
  }

  async function runSimulation() {
    showError("");
    try {
      const protocol = $("protocol-select").value;
      const params = collectSimParams();
      const data = await apiPost("/api/simulate", { protocol, params });
      state.lastSimPayload = data;
      $("btn-send-to-editor").disabled = false;

      $("sim-title").textContent = data.history.name || protocol;
      $("sim-stats").textContent = `Model: ${data.linearizability.model} · ${data.linearizability.total_ops} ops · Strongest: ${data.hierarchy.strongest_model}`;
      setVerdictBadge($("sim-verdict-badge"), data.linearizability);

      const recBox = $("sim-recommendation");
      if (data.recommendation) {
        recBox.innerHTML = `<strong>Recommended Repair:</strong> ${escapeHtml(data.recommendation.summary)}<br><span class="hint">Suggested params: <code>${escapeHtml(JSON.stringify(data.recommendation.recommended_params))}</code></span>`;
        recBox.classList.remove("hidden");
      } else {
        recBox.classList.add("hidden");
      }

      $("sim-repair-results").classList.add("hidden");
      renderTimeline($("sim-timeline-wrap"), data, null);
      renderDetails($("sim-detail-content"), null, data);
    } catch (err) {
      showError(`Simulation error: ${err.message}`);
    }
  }

  async function runRepairVerification() {
    showError("");
    try {
      const protocol = $("protocol-select").value;
      const params = collectSimParams();
      const data = await apiPost("/api/verify-repair", {
        protocol,
        original_params: params,
        num_seeds: 10,
      });

      const box = $("sim-repair-results");
      box.innerHTML = `
        <strong>Empirical 10-Seed Repair Verification:</strong>
        Before repair: <strong>${data.before_passed}/${data.num_seeds}</strong> linearizable &rarr;
        After repair: <strong>${data.after_passed}/${data.num_seeds}</strong> linearizable
        ${data.all_repaired_passed ? " (ALL SEEDS VERIFIED LINEARIZABLE)" : ""}
        <div class="seed-grid">
          ${(data.seed_results || [])
            .map(
              (s) =>
                `<div class="seed-cell">seed ${s.seed}: ${s.before_linearizable ? "PASS" : "FAIL"} &rarr; ${s.after_linearizable ? "PASS" : "FAIL"}</div>`
            )
            .join("")}
        </div>`;
      box.classList.remove("hidden");

      if (data.sample_analysis) {
        state.lastSimPayload = data.sample_analysis;
        $("btn-send-to-editor").disabled = false;
        setVerdictBadge($("sim-verdict-badge"), data.sample_analysis.linearizability);
        renderTimeline($("sim-timeline-wrap"), data.sample_analysis, null);
        renderDetails($("sim-detail-content"), null, data.sample_analysis);
      }
    } catch (err) {
      showError(`Repair verification error: ${err.message}`);
    }
  }

  function setupTabs() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab").forEach((b) => {
          const active = b.dataset.tab === target;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
        document.querySelectorAll(".tab-panel").forEach((p) => {
          const active = p.id === `tab-${target}`;
          p.classList.toggle("active", active);
          p.classList.toggle("hidden", !active);
        });
      });
    });
  }

  async function init() {
    setupTabs();
    try {
      const meta = await apiGet("/api/meta");
      state.meta = meta;
      $("version-badge").textContent = `v${meta.version}`;

      $("preset-select").innerHTML = meta.presets
        .map((p) => `<option value="${escapeHtml(p.id)}">[${escapeHtml(p.category)}] ${escapeHtml(p.name)}</option>`)
        .join("");

      $("model-select").innerHTML = meta.models
        .map((m) => `<option value="${escapeHtml(m.name)}">${escapeHtml(m.display_name)}</option>`)
        .join("");

      $("protocol-select").innerHTML = meta.protocols
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
        .join("");

      $("preset-select").addEventListener("change", (e) => loadPreset(e.target.value));
      $("btn-load-preset").addEventListener("click", () => loadPreset($("preset-select").value));
      $("btn-analyze").addEventListener("click", analyzeEditor);
      $("btn-export").addEventListener("click", exportCurrent);
      $("btn-format").addEventListener("click", () => {
        try {
          const parsed = JSON.parse($("history-editor").value);
          $("history-editor").value = JSON.stringify(parsed, null, 2);
          showError("");
        } catch (err) {
          showError(`Not valid JSON: ${err.message}`);
        }
      });

      $("protocol-select").addEventListener("change", (e) => renderProtocolForm(e.target.value));
      $("btn-simulate").addEventListener("click", runSimulation);
      $("btn-verify-repair").addEventListener("click", runRepairVerification);
      $("btn-send-to-editor").addEventListener("click", () => {
        if (!state.lastSimPayload) return;
        document.querySelector('.tab[data-tab="verifier"]').click();
        renderAnalysis(state.lastSimPayload, true);
      });

      renderProtocolForm(meta.protocols[0].id);
      await loadPreset(meta.presets[0].id);
    } catch (err) {
      showError(`Failed to initialize LinProof workbench: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();

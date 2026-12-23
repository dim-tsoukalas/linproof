(() => {
  "use strict";

  const state = {
    meta: null,
    currentAnalysis: null,
    activeProtocol: null,
    activeParams: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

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

  async function copyText(btn, text) {
    try {
      await navigator.clipboard.writeText(text);
      const old = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => { btn.textContent = old; }, 1400);
    } catch {
      showError("Clipboard copy blocked by browser; please copy manually.");
    }
  }

  function initTheme() {
    const saved = localStorage.getItem("linproof-theme") || "light";
    const apply = (t) => {
      document.documentElement.setAttribute("data-theme", t);
      $("btn-theme").textContent = t === "dark" ? "Light mode" : "Dark mode";
      localStorage.setItem("linproof-theme", t);
    };
    apply(saved);
    $("btn-theme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      apply(cur === "dark" ? "light" : "dark");
    });
  }

  async function apiGet(url) {
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    return d;
  }

  async function apiPost(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    return d;
  }

  function renderTimeline(analysis) {
    const container = $("timeline-wrap");
    const inspector = $("op-inspector");
    const ops = analysis.history.operations || [];
    const lin = analysis.linearizability;
    inspector.classList.add("hidden");

    if (!ops.length) {
      container.innerHTML = '<p class="muted">No operations in this trace.</p>';
      return;
    }

    const clients = [];
    for (const op of ops) {
      if (!clients.includes(op.client)) clients.push(op.client);
    }

    const minT = Math.min(...ops.map((o) => o.start));
    const maxEnd = Math.max(...ops.map((o) => (o.end != null ? o.end : o.start + 10)), minT + 10);
    const span = Math.max(maxEnd - minT, 1);

    const padLeft = 64;
    const padRight = 24;
    const padTop = 28;
    const laneH = 44;
    const width = 820;
    const height = padTop + clients.length * laneH + 16;
    const plotW = width - padLeft - padRight;
    const xOf = (t) => padLeft + ((t - minT) / span) * plotW;

    const witnessSet = new Set(lin.minimal_witness_op_ids || []);
    const linPoints = lin.linearization_points || {};
    const parts = [`<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Concurrent timeline">`];

    for (let i = 0; i <= 5; i++) {
      const t = minT + (span * i) / 5;
      const x = xOf(t);
      parts.push(`<line x1="${x}" y1="${padTop - 6}" x2="${x}" y2="${height - 10}" stroke="#94a3b8" stroke-opacity="0.25" stroke-dasharray="3 3" />`);
      parts.push(`<text x="${x}" y="15" fill="#64748b" font-size="11" text-anchor="middle" font-family="monospace">t=${Number(t.toFixed(1))}</text>`);
    }

    clients.forEach((c, idx) => {
      const y = padTop + idx * laneH;
      parts.push(`<text x="10" y="${y + laneH / 2 + 4}" fill="#64748b" font-size="12" font-weight="700" font-family="monospace">${esc(c)}</text>`);
      parts.push(`<line x1="${padLeft}" y1="${y + laneH}" x2="${width - padRight}" y2="${y + laneH}" stroke="#94a3b8" stroke-opacity="0.18" />`);
    });

    ops.forEach((op, idx) => {
      const lane = clients.indexOf(op.client);
      const yc = padTop + lane * laneH + laneH / 2;
      const x1 = xOf(op.start);
      const x2 = op.end != null ? Math.max(xOf(op.end), x1 + 14) : width - padRight;
      const barH = 26;
      const yt = yc - barH / 2;

      let fill = "#dbeafe";
      let stroke = "#3b82f6";
      let textFill = "#1e3a8a";
      let dash = "";
      if (witnessSet.has(op.id)) {
        fill = "#fee2e2";
        stroke = "#dc2626";
        textFill = "#991b1b";
      } else if (op.status === "info") {
        fill = "#f3e8ff";
        stroke = "#9333ea";
        textFill = "#581c87";
        dash = 'stroke-dasharray="4 3"';
      }

      const label = `${op.id}: ${op.label}`;
      const maxChars = Math.max(6, Math.floor((x2 - x1 - 10) / 6.3));
      const shortLbl = label.length > maxChars ? label.slice(0, maxChars - 1) + "…" : label;

      parts.push(`<g class="op-bar" data-idx="${idx}">`);
      parts.push(`<rect x="${x1}" y="${yt}" width="${x2 - x1}" height="${barH}" rx="6" fill="${fill}" stroke="${stroke}" stroke-width="1.5" ${dash} />`);
      parts.push(`<text x="${x1 + 6}" y="${yc + 4}" fill="${textFill}" font-size="11" font-weight="600" font-family="monospace">${esc(shortLbl)}</text>`);

      if (linPoints[op.id] !== undefined) {
        const lx = xOf(linPoints[op.id]);
        parts.push(`<line x1="${lx}" y1="${yt - 3}" x2="${lx}" y2="${yt + barH + 3}" stroke="#16a34a" stroke-width="2" />`);
        parts.push(`<circle cx="${lx}" cy="${yt - 3}" r="3.5" fill="#16a34a" />`);
      }
      parts.push("</g>");
    });

    parts.push("</svg>");
    container.innerHTML = parts.join("");

    container.querySelectorAll(".op-bar").forEach((el) => {
      el.addEventListener("click", () => {
        const op = ops[Number(el.dataset.idx)];
        const lp = linPoints[op.id];
        inspector.innerHTML = `<strong>${esc(op.id)}</strong> (${esc(op.client)}) · ${esc(op.label)} · interval [${op.start}, ${op.end ?? "∞"}]${lp !== undefined ? ` · linearization point t=${lp}` : ""}${witnessSet.has(op.id) ? " · <strong>CONFLICT CORE</strong>" : ""}`;
        inspector.classList.remove("hidden");
      });
    });
  }

  function renderAnalysis(data, updateEditor = true) {
    state.currentAnalysis = data;
    const lin = data.linearizability;
    const hier = data.hierarchy;
    const hero = $("hero-verdict");

    if (lin.linearizable === true) {
      hero.className = "hero hero-ok";
      hero.innerHTML = `
        <div>
          <p class="hero-title">Linearizable — No consistency bug found</p>
          <p class="hero-sub">All ${lin.total_ops} operations fit a valid atomic order inside their real-time intervals (${lin.elapsed_ms} ms).</p>
        </div>`;
    } else if (lin.linearizable === false) {
      const w = (lin.witnesses || [])[0];
      hero.className = "hero hero-fail";
      hero.innerHTML = `
        <div>
          <p class="hero-title">Bug Found: ${esc(w ? w.title : "Non-Linearizable Execution")}</p>
          <p class="hero-sub">${esc(w ? w.explanation : "No valid atomic ordering exists.")}</p>
        </div>`;
    } else {
      hero.className = "hero hero-warn";
      hero.innerHTML = `
        <div>
          <p class="hero-title">Inconclusive (state limit reached)</p>
          <p class="hero-sub">Explored ${lin.total_states_explored} states without finishing.</p>
        </div>`;
    }

    renderTimeline(data);

    $("strongest-label").textContent = hier.strongest_model || "—";
    const tiers = [
      { k: "Linearizability", ok: lin.linearizable === true },
      { k: "Sequential", ok: Boolean(hier.sequential?.satisfied) },
      { k: "Causal", ok: Boolean(hier.causal?.satisfied) },
    ];
    if (hier.session?.applicable) {
      tiers.push({ k: "Read-Your-Writes", ok: Boolean(hier.session.read_your_writes?.satisfied) });
      tiers.push({ k: "Monotonic Reads", ok: Boolean(hier.session.monotonic_reads?.satisfied) });
    }
    $("hierarchy-content").innerHTML = `<div class="tier-row">${tiers
      .map(
        (t) => `
      <div class="tier-pill ${t.ok ? "ok" : "fail"}">
        <div class="tier-k">${esc(t.k)}</div>
        <div class="tier-v">${t.ok ? "Satisfied" : "Violated"}</div>
      </div>`
      )
      .join("")}</div>`;

    if (lin.linearizable === true) {
      const steps = lin.global_linearization || [];
      $("detail-content").innerHTML = `<table class="simple-table">
        <thead><tr><th>#</th><th>Time</th><th>Op</th><th>State</th></tr></thead>
        <tbody>${steps
          .map(
            (s, i) => `
          <tr>
            <td>${i + 1}</td>
            <td class="mono">t=${s.linearization_time}</td>
            <td class="mono">${esc(s.client)} ${esc(s.op_id)}: ${esc(s.label)}</td>
            <td class="mono">${esc(s.state_before)} &rarr; ${esc(s.state_after)}</td>
          </tr>`
          )
          .join("")}</tbody>
      </table>`;
    } else {
      const ws = lin.witnesses || [];
      $("detail-content").innerHTML = ws
        .map(
          (w) => `
        <p><strong>Minimal failing core (${w.minimal_op_ids.length} ops):</strong> <span class="mono">${esc(w.minimal_op_ids.join(", "))}</span></p>
        <p class="muted">${(w.edges || []).map((e) => `${esc(e.source)} → ${esc(e.target)} (${esc(e.label)})`).join(" · ")}</p>`
        )
        .join("") || '<p class="muted">No witness details.</p>';
    }

    if (updateEditor) {
      $("model-select").value = data.history.model || "kv";
      $("history-editor").value = JSON.stringify(data.history, null, 2);
    }
  }

  function setActivePill(selector, attr, val) {
    document.querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
    const match = document.querySelector(`${selector}[${attr}="${CSS.escape(val)}"]`);
    if (match) match.classList.add("active");
  }

  async function loadPreset(id) {
    showError("");
    state.activeProtocol = null;
    $("repair-card").classList.add("hidden");
    $("repair-result").classList.add("hidden");
    $("sim-params-disclosure").classList.add("hidden");
    setActivePill(".pill-btn", "data-preset-id", id);
    const metaP = state.meta.presets.find((p) => p.id === id);
    $("scenario-desc").textContent = metaP ? metaP.description : "";
    try {
      const data = await apiGet(`/api/preset?id=${encodeURIComponent(id)}`);
      renderAnalysis(data, true);
    } catch (err) {
      showError(err.message);
    }
  }

  function renderSimParams(proto) {
    $("sim-params-form").innerHTML = proto.params
      .map((p) => {
        const val = proto.defaults[p.name];
        if (p.type === "bool") {
          return `<label class="param-check"><input type="checkbox" name="${esc(p.name)}" ${val ? "checked" : ""} /> ${esc(p.label)}</label>`;
        }
        return `<label class="param-item">${esc(p.label)}<input type="number" name="${esc(p.name)}" value="${esc(val)}" min="${p.min}" max="${p.max}" /></label>`;
      })
      .join("");
  }

  function readSimParams() {
    const out = {};
    $("sim-params-form").querySelectorAll("input").forEach((inp) => {
      out[inp.name] = inp.type === "checkbox" ? inp.checked : Number(inp.value);
    });
    return out;
  }

  async function runProtocol(id, customParams = null) {
    showError("");
    state.activeProtocol = id;
    $("repair-result").classList.add("hidden");
    setActivePill(".pill-btn.proto", "data-proto-id", id);
    const proto = state.meta.protocols.find((p) => p.id === id);
    $("scenario-desc").textContent = proto ? proto.summary : "";
    if (!customParams && proto) {
      renderSimParams(proto);
      $("sim-params-disclosure").classList.remove("hidden");
    }
    const params = customParams || (proto ? proto.defaults : {});
    state.activeParams = params;
    try {
      const data = await apiPost("/api/simulate", { protocol: id, params });
      renderAnalysis(data, true);
      if (data.recommendation) {
        $("repair-summary").textContent = data.recommendation.summary;
        $("repair-card").classList.remove("hidden");
      } else {
        $("repair-card").classList.add("hidden");
      }
    } catch (err) {
      showError(err.message);
    }
  }

  async function verifyRepair() {
    if (!state.activeProtocol) return;
    showError("");
    try {
      const rv = await apiPost("/api/verify-repair", {
        protocol: state.activeProtocol,
        original_params: state.activeParams || {},
        num_seeds: 10,
      });
      const box = $("repair-result");
      const dots = (rv.seed_results || [])
        .map((s) => `<span class="seed-dot ${s.after_linearizable ? "" : "fail"}" title="Seed ${s.seed}: ${s.before_linearizable ? "PASS" : "FAIL"} → ${s.after_linearizable ? "PASS" : "FAIL"}"></span>`)
        .join("");
      box.innerHTML = `
        <div><strong>Verified across ${rv.num_seeds} random seeds:</strong> Before fix <strong>${rv.before_passed}/${rv.num_seeds}</strong> passed &rarr; After fix <strong>${rv.after_passed}/${rv.num_seeds}</strong> linearizable</div>
        <div class="seed-bar">${dots}</div>`;
      box.classList.remove("hidden");
      if (rv.sample_analysis) {
        renderAnalysis(rv.sample_analysis, true);
      }
    } catch (err) {
      showError(err.message);
    }
  }

  async function verifyRawText(raw, sourceLabel = null) {
    showError("");
    try {
      const model = $("model-select").value;
      let payload = { raw, model };
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          payload = { history: parsed, model: parsed.model || model };
        }
      } catch {}
      const data = await apiPost("/api/analyze", payload);
      if (sourceLabel) {
        state.activeProtocol = null;
        $("repair-card").classList.add("hidden");
        $("repair-result").classList.add("hidden");
        $("sim-params-disclosure").classList.add("hidden");
        document.querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
        $("scenario-desc").textContent = `Loaded trace from ${sourceLabel}.`;
      }
      renderAnalysis(data, Boolean(sourceLabel));
    } catch (err) {
      showError(err.message);
    }
  }

  function setupDropzone() {
    const dz = $("dropzone");
    const fileInp = $("trace-file");
    const handleFile = async (f) => {
      const txt = await f.text();
      await verifyRawText(txt.trim(), f.name);
    };
    dz.addEventListener("click", () => fileInp.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") fileInp.click(); });
    fileInp.addEventListener("change", () => { if (fileInp.files && fileInp.files[0]) handleFile(fileInp.files[0]); });
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        handleFile(e.dataTransfer.files[0]);
      }
    });
  }

  async function init() {
    initTheme();
    setupDropzone();
    try {
      const meta = await apiGet("/api/meta");
      state.meta = meta;

      $("model-select").innerHTML = meta.models
        .map((m) => `<option value="${esc(m.name)}">${esc(m.display_name)}</option>`)
        .join("");

      $("preset-pills").innerHTML = meta.presets
        .map((p) => `<button class="pill-btn" type="button" data-preset-id="${esc(p.id)}">${esc(p.name)}</button>`)
        .join("");
      $("preset-pills").querySelectorAll(".pill-btn").forEach((b) => {
        b.addEventListener("click", () => loadPreset(b.dataset.presetId));
      });

      $("protocol-pills").innerHTML = meta.protocols
        .map((p) => `<button class="pill-btn proto" type="button" data-proto-id="${esc(p.id)}">${esc(p.name)}</button>`)
        .join("");
      $("protocol-pills").querySelectorAll(".pill-btn.proto").forEach((b) => {
        b.addEventListener("click", () => runProtocol(b.dataset.protoId));
      });

      $("btn-rerun-sim").addEventListener("click", () => {
        if (state.activeProtocol) runProtocol(state.activeProtocol, readSimParams());
      });
      $("btn-verify-repair").addEventListener("click", verifyRepair);
      $("btn-verify-custom").addEventListener("click", () => verifyRawText($("history-editor").value.trim()));
      $("btn-copy-trace").addEventListener("click", () => copyText($("btn-copy-trace"), $("history-editor").value));

      $("btn-export").addEventListener("click", async () => {
        if (!state.currentAnalysis) return;
        showError("");
        try {
          const exp = await apiPost("/api/export", {
            history: state.currentAnalysis.history,
            format: $("export-format").value,
          });
          $("history-editor").value = exp.content;
        } catch (err) {
          showError(err.message);
        }
      });

      await loadPreset(meta.presets[0].id);
    } catch (err) {
      showError(`Failed to initialize LinProof: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();

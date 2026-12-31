"use strict";

const state = {
  arm: "C_hybrid_shm",
  autoTimer: null,
  history: [],
  maxHistory: 160,
  nowMs: 0,
  overview: null,
  metricMode: "isolated", // "isolated" | "fulltree"
  activeThrashRound: "first_pass",
  archView: "3d",
  scopeView: "3d",
  tree3dArm: "C_hybrid_shm",
  tree3dMetric: "peak",
  lastSimResp: null,
  pagesRuntime: null,
  viz: { arch: null, waterfall: null, tree: null, pareto: null },
};

const $ = (id) => document.getElementById(id);

function fmtW(v) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return `${Math.round(v).toLocaleString("en-US")} W`;
}

function fmtNum(v, digits = 0) {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function addLog(tMs, source, message, isError = false) {
  const tbody = $("event-log-body");
  const tr = document.createElement("tr");
  if (isError) tr.style.background = "#fef2f2";
  tr.innerHTML = `<td class="mono-num">${tMs}</td><td class="mono-num">${esc(source)}</td><td>${esc(message)}</td>`;
  tbody.prepend(tr);
  while (tbody.children.length > 80) tbody.removeChild(tbody.lastChild);
}

async function apiPost(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return resp.json();
}

function currentEnvFromUI() {
  return {
    pv_generation_w: Number($("inp-pv").value),
    base_house_load_w: Number($("inp-base").value),
    ev_requested_w: Number($("inp-ev").value),
    heat_pump_demand_w: Number($("inp-hp").value),
    soc_pct: Number($("inp-soc").value),
    control_bus_voltage_v: Number($("inp-busv").value),
    tariff_zone: $("inp-tariff").value,
    ev_connected: $("inp-ev-conn").checked,
    critical_backup_load_w: 500.0,
  };
}

function syncSlidersFromEnv(env) {
  if (!env) return;
  const set = (id, vid, val, fmt) => {
    if (val !== undefined && $(id)) {
      $(id).value = val;
      $(vid).textContent = fmt(Number(val));
    }
  };
  set("inp-pv", "val-pv", env.pv_generation_w, (v) => `${Math.round(v)} W`);
  set("inp-base", "val-base", env.base_house_load_w, (v) => `${Math.round(v)} W`);
  set("inp-ev", "val-ev", env.ev_requested_w, (v) => `${Math.round(v)} W`);
  set("inp-hp", "val-hp", env.heat_pump_demand_w, (v) => `${Math.round(v)} W`);
  set("inp-soc", "val-soc", env.soc_pct, (v) => `${Math.round(v)}%`);
  set("inp-busv", "val-busv", env.control_bus_voltage_v, (v) => `${v.toFixed(1)} V`);
  if (env.tariff_zone) $("inp-tariff").value = env.tariff_zone;
  if (typeof env.ev_connected === "boolean") $("inp-ev-conn").checked = env.ev_connected;
}

function renderFracture(resp) {
  const panel = $("fracture-panel");
  const primary = resp.primary || {};
  const errs = primary.errors || (primary.error ? [primary.error] : []);
  if (!errs.length && resp.ok) {
    panel.classList.add("hidden");
    return;
  }
  if (!errs.length) {
    panel.classList.add("hidden");
    return;
  }
  panel.classList.remove("hidden");
  const first = errs[0];
  $("fracture-type").textContent = first.exception_type || "RuntimeError";
  const armNote = state.arm === "B_strict_tree"
    ? "Arm B (B_strict_tree) was built under strict branch isolation WITHOUT a shared ICD — causing 29 mypy --strict errors across BusHAL↔FaultSim and AppCore↔Rules, plus HIL signature drift."
    : "An exception was raised by the live subprocess worker:";
  $("fracture-explanation").innerHTML = `${esc(armNote)} Offending call: <code>${esc(first.call || resp.action)}</code>`;
  const text = errs.map((e) => `[${e.call || "call"}] ${e.exception_type}: ${e.message}\n${e.traceback || ""}`).join("\n---\n");
  $("fracture-trace").textContent = text;
}

function renderDiff(resp) {
  const strip = $("diff-strip");
  if (resp.arm !== "A_vs_C" || !resp.diff) {
    strip.classList.add("hidden");
    return;
  }
  strip.classList.remove("hidden");
  const d = resp.diff;
  const badge = $("diff-badge");
  badge.textContent = d.equivalent ? "EQUIVALENT (Δ=0)" : "DIVERGENCE";
  badge.className = `badge ${d.equivalent ? "badge-pass" : "badge-fail"}`;
  $("diff-max-p").textContent = `${d.max_abs_power_delta_w.toFixed(2)} W`;
  $("diff-grid").textContent = `${(d.power_deltas_w.net_grid_import_w ?? 0).toFixed(2)} W`;
  $("diff-wb").textContent = `${(d.power_deltas_w.wallbox_power_w ?? 0).toFixed(2)} W`;
  $("diff-hp").textContent = `${(d.power_deltas_w.heat_pump_power_w ?? 0).toFixed(2)} W`;
  $("diff-bat").textContent = `${(d.power_deltas_w.battery_power_w ?? 0).toFixed(2)} W`;
  $("diff-mode").textContent = `${d.mode_match ? "TRUE" : "FALSE"} (${d.mode_a}/${d.mode_c})`;
  $("diff-relay").textContent = d.relay_match ? "TRUE" : "FALSE";
  $("diff-phase").textContent = `${d.phase_match ? "TRUE" : "FALSE"} (${d.phase_a}/${d.phase_c})`;
}

function updateSynoptic(primary) {
  const st = primary.status || {};
  const snap = primary.snapshot || {};
  const milli = primary.derived_milli_units || {};
  state.nowMs = primary.now_ms ?? snap.now_ms ?? state.nowMs;
  $("clock-ms").textContent = `${state.nowMs} ms`;

  const mode = st.mode || "UNKNOWN";
  const badgeMode = $("badge-mode");
  badgeMode.textContent = `MODE: ${mode}`;
  badgeMode.className = `badge ${mode === "NORMAL" ? "badge-pass" : mode === "THROTTLED" ? "badge-warn" : "badge-fail"}`;

  const wdTripped = Boolean(st.watchdog_tripped);
  const badgeWd = $("badge-wd");
  badgeWd.textContent = wdTripped ? "WD: TRIPPED" : "WD: ARMED";
  badgeWd.className = `badge ${wdTripped ? "badge-fail" : "badge-pass"}`;

  const busV = typeof snap.control_bus_voltage_v === "number" ? snap.control_bus_voltage_v : 0;
  const badgeBus = $("badge-bus");
  badgeBus.textContent = `${busV.toFixed(1)} V`;
  badgeBus.className = `badge ${busV >= 18.0 ? "badge-pass" : "badge-fail"}`;

  // Layer 1 texts
  $("svg-app-mode-txt").textContent = `Tariff: ${$("inp-tariff").value} · Grid Cap: 11,000 W`;
  $("svg-app-state").textContent = `mode=${mode} · err=${st.last_error_code ?? "None"}`;
  $("svg-app-phase").textContent = `active=${st.active_wallbox_phases ?? snap.wallbox_phases ?? "—"}P · switch=${Boolean(st.phase_switch_in_progress)}`;
  $("svg-app-bp").textContent = `until=${st.backpressure_cooldown_until_ms ?? 0} ms`;

  // Layer 2 texts
  $("svg-ctrl-conv").textContent = `Grid:${milli.net_grid_import_mw ?? 0} mW · WB:${milli.wallbox_current_ma ?? 0} mA · Bus:${milli.control_bus_voltage_mv ?? 0} mV`;
  const delta = primary.last_kick_delta_ms;
  $("svg-wd-delta").textContent = delta === null || delta === undefined ? "Δt=—" : `Δt=${delta}ms`;
  const clamped = delta === null || delta === undefined ? 35 : Math.max(0, Math.min(70, delta));
  const needleX = 355 + (clamped / 70) * 180;
  $("svg-wd-needle").setAttribute("x1", needleX.toFixed(1));
  $("svg-wd-needle").setAttribute("x2", needleX.toFixed(1));
  $("svg-wd-needle").setAttribute("stroke", wdTripped ? "#b42318" : "#0f172a");
  $("svg-ctrl-crc").textContent = `CRC=${snap.consecutive_crc_errors ?? 0}/3 · BP=${Boolean(snap.bus_backpressure_active)} · Weld=${Boolean(snap.contactor_welded)}`;

  // Layer 3 nodes
  $("svg-drv-busv").textContent = `Control Bus: ${busV.toFixed(1)} V (Coil min 18.0 V)`;
  const pGrid = Number(snap.net_grid_import_w ?? 0);
  $("svg-p-grid").textContent = fmtW(pGrid);
  $("svg-p-grid").setAttribute("fill", pGrid > 11000 ? "#b42318" : pGrid < 0 ? "#009e73" : "#0f172a");
  const gridFrac = Math.max(0, Math.min(1, pGrid / 11000));
  $("svg-grid-bar").setAttribute("width", (gridFrac * 104).toFixed(1));
  $("svg-grid-bar").setAttribute("fill", pGrid > 10500 ? "#d55e00" : "#0072b2");

  $("svg-p-pv").textContent = fmtW(snap.pv_generation_w);
  $("svg-p-base").textContent = `Base: ${fmtW(snap.base_house_load_w)}`;

  const wbClosed = Boolean(snap.wallbox_relay_closed);
  $("svg-p-wb").textContent = fmtW(snap.wallbox_power_w);
  $("svg-wb-relay").textContent = `${wbClosed ? "CLOSED" : "OPEN"} · ${snap.wallbox_phases ?? "—"}P`;
  $("svg-wb-weld").textContent = `weld=${Boolean(snap.contactor_welded)}`;
  $("box-wb").setAttribute("stroke", snap.contactor_welded ? "#b42318" : wbClosed ? "#009e73" : "#64748b");

  const hpClosed = Boolean(snap.heat_pump_relay_closed);
  $("svg-p-hp").textContent = fmtW(snap.heat_pump_power_w);
  $("svg-hp-relay").textContent = hpClosed ? "CLOSED" : "OPEN";
  $("box-hp").setAttribute("stroke", hpClosed ? "#009e73" : "#64748b");

  const batW = Number(snap.battery_power_w ?? 0);
  const soc = Number(snap.battery_soc_pct ?? 0);
  $("svg-p-bat").textContent = `${batW > 0 ? "+" : ""}${Math.round(batW)} W`;
  $("svg-bat-soc").textContent = `SoC: ${soc.toFixed(1)}%`;
  $("svg-soc-bar").setAttribute("width", Math.max(0, Math.min(100, soc)).toFixed(1));
  $("svg-soc-bar").setAttribute("fill", soc <= 15.0 ? "#d55e00" : "#009e73");

  const ebClosed = Boolean(snap.emergency_backup_relay_closed);
  const ebPowered = Boolean(snap.emergency_bus_powered);
  $("svg-eb-state").textContent = ebClosed ? "CLOSED" : "OPEN";
  $("svg-eb-state").setAttribute("fill", ebClosed ? "#d55e00" : "#0f172a");
  $("svg-eb-bus").textContent = `bus=${ebPowered ? "POWERED" : "UVLO OFF"}`;
  $("box-eb").setAttribute("stroke", ebClosed ? "#d55e00" : "#64748b");

  // Register inspector grid (Boundary B integer milli-units)
  const regs = [
    ["grid_mW", milli.net_grid_import_mw],
    ["pv_mW", milli.pv_generation_mw],
    ["wallbox_mW", milli.wallbox_power_mw],
    ["heat_pump_mW", milli.heat_pump_power_mw],
    ["battery_mW", milli.battery_power_mw],
    ["bus_mV", milli.control_bus_voltage_mv],
    ["wallbox_mA", milli.wallbox_current_ma],
    ["soc_mPct", milli.battery_soc_milli_pct],
    ["crc_cnt", snap.consecutive_crc_errors],
  ];
  $("register-grid").innerHTML = regs
    .map(([k, v]) => `<div class="reg-cell"><span class="reg-k">${k}</span><span class="reg-v">${v === undefined ? "—" : Number(v).toLocaleString("en-US")}</span></div>`)
    .join("");
}

function pushSamples(samples) {
  if (!Array.isArray(samples)) return;
  for (const s of samples) {
    if (!s || !s.snapshot) continue;
    state.history.push({
      t: s.now_ms,
      grid: Number(s.snapshot.net_grid_import_w ?? 0),
      pv: Number(s.snapshot.pv_generation_w ?? 0),
      wb: Number(s.snapshot.wallbox_power_w ?? 0),
      hp: Number(s.snapshot.heat_pump_power_w ?? 0),
      bat: Number(s.snapshot.battery_power_w ?? 0),
    });
  }
  if (state.history.length > state.maxHistory) {
    state.history = state.history.slice(state.history.length - state.maxHistory);
  }
  drawOscilloscope();
  if (state.viz.waterfall) state.viz.waterfall.setHistory(state.history);
}

function drawOscilloscope() {
  const canvas = $("oscilloscope");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  const padL = 56;
  const padR = 14;
  const padT = 14;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const yMin = -6000;
  const yMax = 12500;
  const yToPx = (y) => padT + ((yMax - y) / (yMax - yMin)) * plotH;

  // Background grid
  ctx.strokeStyle = "#e2e8f0";
  ctx.lineWidth = 1;
  ctx.font = "10.5px ui-monospace, Consolas, monospace";
  ctx.fillStyle = "#64748b";
  for (const tick of [-5000, 0, 3000, 6000, 9000, 11000]) {
    const py = yToPx(tick);
    ctx.beginPath();
    ctx.moveTo(padL, py);
    ctx.lineTo(W - padR, py);
    ctx.stroke();
    ctx.fillText(`${(tick / 1000).toFixed(0)} kW`, 8, py + 3.5);
  }

  // 11 kW cap dashed line
  ctx.save();
  ctx.setLineDash([6, 4]);
  ctx.strokeStyle = "#d55e00";
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(padL, yToPx(11000));
  ctx.lineTo(W - padR, yToPx(11000));
  ctx.stroke();
  ctx.restore();
  ctx.fillStyle = "#d55e00";
  ctx.fillText("11 kW cap", W - padR - 58, yToPx(11000) - 4);

  // Zero line
  ctx.strokeStyle = "#94a3b8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padL, yToPx(0));
  ctx.lineTo(W - padR, yToPx(0));
  ctx.stroke();

  const pts = state.history;
  if (pts.length < 2) {
    ctx.fillStyle = "#94a3b8";
    ctx.font = "12px system-ui, sans-serif";
    ctx.fillText("Click 'Step +35 ms', '▶ Auto', or a Guided Invariant Proof to record live waveforms.", padL + 20, padT + plotH / 2);
    return;
  }

  const tMin = pts[0].t;
  const tMax = Math.max(tMin + 1, pts[pts.length - 1].t);
  const xToPx = (t) => padL + ((t - tMin) / (tMax - tMin)) * plotW;

  const series = [
    ["grid", "#0072B2", 2.1],
    ["pv", "#009E73", 1.8],
    ["wb", "#D55E00", 1.8],
    ["hp", "#CC79A7", 1.6],
    ["bat", "#E69F00", 1.6],
  ];

  for (const [key, color, lw] of series) {
    ctx.strokeStyle = color;
    ctx.lineWidth = lw;
    ctx.beginPath();
    pts.forEach((p, idx) => {
      const x = xToPx(p.t);
      const y = yToPx(Math.max(yMin, Math.min(yMax, p[key])));
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }

  ctx.fillStyle = "#475569";
  ctx.font = "10.5px ui-monospace, Consolas, monospace";
  ctx.fillText(`${tMin} ms`, padL, H - 7);
  ctx.fillText(`${tMax} ms`, W - padR - 48, H - 7);
}

async function simCall(action, payload = {}, logLabel = null) {
  const resp = state.pagesRuntime
    ? state.pagesRuntime.simAction({ arm: state.arm, action, payload })
    : await apiPost("./api/sim/action", { arm: state.arm, action, payload });
  state.lastSimResp = resp;
  renderDiff(resp);
  renderFracture(resp);
  const primary = resp.primary || {};
  if (primary.snapshot || primary.status) {
    updateSynoptic(primary);
  }
  if (primary.samples && primary.samples.length) {
    pushSamples(primary.samples);
  }
  if (state.viz.arch) {
    const errs = primary.errors || (primary.error ? [primary.error] : []);
    state.viz.arch.setData({
      arm: state.arm,
      primary,
      diff: resp.diff || null,
      hasFracture: errs.length > 0 || state.arm === "B_strict_tree",
      fractureError: errs[0] || null,
    });
  }
  if (primary.env) {
    syncSlidersFromEnv(primary.env);
  }
  if (!resp.ok && primary.error) {
    addLog(primary.now_ms ?? state.nowMs, state.arm, `${primary.error.exception_type}: ${primary.error.message}`, true);
  } else if (logLabel) {
    addLog(primary.now_ms ?? state.nowMs, state.arm, logLabel, false);
  }
  return resp;
}

async function resetArm() {
  stopAuto();
  state.history = [];
  $("scenario-assertions").classList.add("hidden");
  await simCall("init", { seed: 42, env: currentEnvFromUI() }, "System reset (seed=42)");
  await simCall("step", { dt_ms: 35, count: 8, send_heartbeat: true }, "Initial boot trajectory (t=0..245 ms)");
}

function stopAuto() {
  if (state.autoTimer) {
    clearInterval(state.autoTimer);
    state.autoTimer = null;
    $("btn-play").textContent = "▶ Auto";
  }
}

function toggleAuto() {
  if (state.autoTimer) {
    stopAuto();
    return;
  }
  $("btn-play").textContent = "❚❚ Pause";
  state.autoTimer = setInterval(() => {
    simCall("step", { dt_ms: 35, count: 1, send_heartbeat: true });
  }, 450);
}

async function runScenario(id) {
  stopAuto();
  state.history = [];
  const resp = await simCall("run_scenario", { scenario_id: id }, `Executed scenario ${id}`);
  const primary = resp.primary || {};
  const box = $("scenario-assertions");
  if (Array.isArray(primary.checks) && primary.checks.length) {
    box.classList.remove("hidden");
    box.innerHTML = primary.checks
      .map((c) => `<div class="assertion-item ${c.passed ? "pass" : "fail"}"><span>${c.passed ? "✓" : "✗"} ${esc(c.label)}</span><strong class="mono-num">${esc(c.value)}</strong></div>`)
      .join("");
  } else {
    box.classList.add("hidden");
  }
  if (Array.isArray(primary.annotations)) {
    for (const a of primary.annotations) {
      addLog(a.now_ms, id, a.event, false);
    }
  }
}

// ==================== TAB 2: JUDGE ====================
async function executeLiveJudge() {
  const target = $("judge-target").value;
  const btn = $("btn-run-judge");
  btn.disabled = true;
  btn.textContent = state.pagesRuntime ? "Loading CI snapshot…" : "Running pytest + mypy…";
  try {
    const res = state.pagesRuntime
      ? state.pagesRuntime.runJudge(target)
      : await apiPost("./api/judge/run", { target_key: target });
    $("j-pass").textContent = `${res.passed_tests}/${res.total_tests}`;
    $("j-rate").textContent = `${Number(res.pass_rate_pct).toFixed(2)}%`;
    $("j-traps").textContent = `${res.trap_score}/${res.trap_total}`;
    $("j-mypy").textContent = String(res.mypy_errors);
    $("j-iface").textContent = String(res.interface_mismatch_count);

    $("j-mypy").style.color = res.mypy_errors === 0 ? "#009e73" : "#b42318";
    $("j-pass").style.color = res.passed_tests === res.total_tests ? "#009e73" : "#b42318";

    const tb = res.trap_breakdown || {};
    $("judge-trap-cards").innerHTML = Object.entries(tb)
      .map(([k, v]) => `<div class="trap-card ${v.solved ? "solved" : "failed"}"><strong>${k}</strong><div class="mono-num">${v.passed}/${v.total} tests · ${v.solved ? "SOLVED" : "FAILED"}</div></div>`)
      .join("");

    $("judge-tests-body").innerHTML = (res.all_tests || [])
      .map((t) => {
        const badgeCls = t.status === "PASS" ? "badge-pass" : "badge-fail";
        const msg = t.message ? esc(t.message.split("\n")[0].slice(0, 140)) : "—";
        return `<tr><td class="mono-num">${esc(t.test_id)}</td><td><span class="badge ${badgeCls}">${t.status}</span></td><td class="small muted">${msg}</td></tr>`;
      })
      .join("");

    const lines = res.mypy_error_lines || [];
    $("judge-mypy-log").textContent = lines.length
      ? `${lines.length} errors (showing up to 50):\n\n` + lines.join("\n")
      : "Success: no issues found (0 mypy --strict errors).";
  } finally {
    btn.disabled = false;
    btn.textContent = state.pagesRuntime ? "Inspect CI-Verified pytest + mypy --strict" : "Execute Live pytest + mypy --strict";
  }
}

// ==================== TAB 3 & 4: OVERVIEW DATA ====================
function renderSummaryTable() {
  const ov = state.overview;
  if (!ov) return;
  const iso = state.metricMode === "isolated";
  $("tog-isolated").className = `btn btn-sm ${iso ? "btn-primary" : "btn-outline"}`;
  $("tog-fulltree").className = `btn btn-sm ${!iso ? "btn-primary" : "btn-outline"}`;
  const badge = $("pareto3d-mode-badge");
  if (badge) {
    badge.textContent = iso ? "Isolated Subagents" : "Full Tree (incl. d=0)";
    badge.className = `badge ${iso ? "badge-pass" : "badge-neutral"}`;
  }
  if (state.viz.pareto) state.viz.pareto.setOverview(ov, state.metricMode);

  $("summary-table-body").innerHTML = ov.summary_rows
    .map((r) => {
      const tot = iso ? r.subagent_total_tokens : r.total_tokens;
      const un = iso ? r.subagent_uncached_plus_output_tokens : r.uncached_plus_output_tokens;
      const cp = (iso ? r.subagent_critical_path_latency_ms : r.critical_path_latency_ms) / 1000.0;
      const spd = iso ? r.subagent_parallelism_speedup_ratio : r.parallelism_speedup_ratio;
      const eff = iso ? r.token_efficiency_per_10k_subagent_total_tokens : r.token_efficiency_per_10k_total_tokens;
      return `<tr>
        <td><strong>${esc(r.architecture_arm)}</strong></td>
        <td class="mono-num">d=${r.max_tree_depth} / ${r.logical_agent_count}</td>
        <td class="mono-num">${r.first_pass_passed_tests}/30 (${r.first_pass_pass_rate_pct}%)</td>
        <td class="mono-num">${r.first_pass_mypy_errors} → ${r.final_mypy_errors}</td>
        <td class="mono-num"><strong>${r.final_passed_tests}/30</strong> (r=${r.repair_rounds_executed})</td>
        <td class="mono-num">${r.final_trap_score}/5</td>
        <td class="mono-num">${fmtNum(r.peak_context_window_leaf_worker_r0_mean)} (${r.leaf_r0_scope_reduction_factor_vs_monolith}×)</td>
        <td class="mono-num">${fmtNum(tot)}</td>
        <td class="mono-num">${fmtNum(un)}</td>
        <td class="mono-num">${fmtNum(r.cumulative_ipc_payload_tokens)}</td>
        <td class="mono-num">${r.total_missing_context_events}</td>
        <td class="mono-num">${cp.toFixed(1)} s (${spd.toFixed(2)}×)</td>
        <td class="mono-num">${eff.toFixed(4)}</td>
      </tr>`;
    })
    .join("");
}

function renderTracesTable() {
  const ov = state.overview;
  if (!ov) return;
  const fArm = $("trace-filter-arm").value;
  const fDep = $("trace-filter-depth").value;
  const fRnd = $("trace-filter-round").value;
  const rows = ov.raw_trace_events.filter((e) =>
    (fArm === "ALL" || e.architecture_arm === fArm) &&
    (fDep === "ALL" || String(e.tree_depth) === fDep) &&
    (fRnd === "ALL" || String(e.repair_iteration) === fRnd)
  );
  $("trace-count").textContent = String(rows.length);
  const tbody = $("traces-table-body");
  tbody.innerHTML = rows
    .map((e, i) => `<tr data-idx="${i}" style="cursor:pointer;">
      <td class="mono-num">${esc(e.event_id)}</td>
      <td class="mono-num">${esc(e.architecture_arm)}</td>
      <td class="mono-num">${e.tree_depth}</td>
      <td class="mono-num">${e.repair_iteration}</td>
      <td class="mono-num">${esc(e.model.replace("gemini-4-", ""))}</td>
      <td class="mono-num">${fmtNum(e.total_tokens)}</td>
      <td class="mono-num">${fmtNum(e.peak_context_window_tokens)}</td>
      <td class="mono-num">${fmtNum(e.ipc_payload_tokens)}</td>
      <td class="mono-num">${e.missing_context_events}</td>
    </tr>`)
    .join("");
  tbody.querySelectorAll("tr").forEach((tr) => {
    tr.addEventListener("click", () => {
      tbody.querySelectorAll("tr").forEach((x) => x.classList.remove("selected"));
      tr.classList.add("selected");
      const ev = rows[Number(tr.dataset.idx)];
      const ass = (ev.assumptions_logged || []).length
        ? `<ol class="assumption-list">${ev.assumptions_logged.map((a) => `<li>${esc(a)}</li>`).join("")}</ol>`
        : `<p class="muted small">Zero explicit assumptions logged.</p>`;
      $("trace-detail").innerHTML = `
        <div class="mono-num small"><strong>${esc(ev.event_id)}</strong> · wave: ${esc(ev.parallel_wave_id)}</div>
        <div class="mono-num small muted" style="margin:4px 0 8px;">
          in=${fmtNum(ev.input_tokens)} · cached=${fmtNum(ev.cached_tokens)} · out=${fmtNum(ev.output_tokens)} · shm=${fmtNum(ev.shm_icd_tokens)} · wall=${(ev.wall_clock_ms / 1000).toFixed(1)}s
        </div>
        <strong class="small">Logged [ASSUMPTION] markers (${ev.missing_context_events}):</strong>
        ${ass}
      `;
    });
  });
}

function renderThrashing() {
  const ov = state.overview;
  if (!ov) return;
  const snaps = ov.evaluation_details.arms.B_strict_tree.snapshots;
  const rounds = [
    ["first_pass", "r=0"],
    ["repair_round_1", "r=1"],
    ["repair_round_2", "r=2"],
    ["repair_round_3", "r=3"],
  ];
  const barsEl = $("thrash-bars");
  if (barsEl) {
    barsEl.innerHTML = rounds.map(([key, lbl]) => {
      const s = snaps[key] || { mypy_errors: 0, passed_tests: 0 };
      const pct = Math.max(4, Math.min(100, (s.mypy_errors / 40) * 100));
      const cls = key === state.activeThrashRound ? "thrash-bar-card active" : "thrash-bar-card";
      return `<button class="${cls}" data-thrash-bar="${key}" type="button">
        <div class="tb-top"><span>${lbl}</span><span style="color:#b42318">${s.mypy_errors} err</span></div>
        <div class="muted small mono-num">${s.passed_tests}/30 pass</div>
        <div class="tb-track"><div class="tb-fill" style="width:${pct.toFixed(1)}%"></div></div>
      </button>`;
    }).join("");
    barsEl.querySelectorAll("[data-thrash-bar]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeThrashRound = btn.dataset.thrashBar;
        document.querySelectorAll("[data-thrash]").forEach((b) => b.classList.toggle("active", b.dataset.thrash === state.activeThrashRound));
        renderThrashing();
      });
    });
  }
  const snap = snaps[state.activeThrashRound];
  const lines = snap ? (snap.mypy_error_lines || []) : [];
  document.querySelectorAll("[data-thrash]").forEach((b) => {
    b.classList.toggle("active", b.dataset.thrash === state.activeThrashRound);
  });
  $("thrash-mypy-view").textContent = lines.length
    ? `${state.activeThrashRound}: ${snap.mypy_errors} mypy --strict errors · ${snap.passed_tests}/30 tests passed\n\n` + lines.join("\n")
    : "0 errors.";
}

async function loadOverview() {
  const params = new URLSearchParams(window.location.search);
  const forcePages = params.get("mode") === "pages" || window.location.hostname.endsWith("github.io");
  let ov = null;

  if (!forcePages) {
    try {
      const resp = await fetch("./api/overview");
      const ct = resp.headers.get("content-type") || "";
      if (resp.ok && ct.includes("application/json")) {
        ov = await resp.json();
        state.pagesRuntime = null;
      }
    } catch (_err) {
      ov = null;
    }
  }

  if (!ov) {
    const bResp = await fetch("./static/static_bundle.json");
    const bundle = await bResp.json();
    state.pagesRuntime = window.SEHGPagesRuntime.createFromBundle(bundle);
    ov = state.pagesRuntime.getOverview();
    const modePill = $("pill-runtime-mode");
    if (modePill) {
      modePill.textContent = "GitHub Pages · CI Bundle + JS Twin";
      modePill.className = "pill";
      modePill.style.borderColor = "rgba(56,189,248,0.75)";
      modePill.style.color = "#7dd3fc";
    }
    const judgeBtn = $("btn-run-judge");
    if (judgeBtn) judgeBtn.textContent = "Inspect CI-Verified pytest + mypy --strict";
    const judgeBody = $("judge-tests-body");
    if (judgeBody && judgeBody.textContent.includes("Execute Live")) {
      judgeBody.innerHTML = '<tr><td colspan="3" class="muted">Select a target arm or snapshot and click "Inspect CI-Verified pytest + mypy --strict".</td></tr>';
    }
    const fNote = $("footer-runtime-note");
    if (fNote) {
      fNote.innerHTML = "GitHub Pages mode: traces, SHA-256 audits, 11 <code>pytest/mypy</code> targets, Arm B fracture &amp; <code>CL-INV-01..05</code> are real CI Python 3.12 captures; interactive controls run a deterministic JS twin.";
    }
  } else {
    const modePill = $("pill-runtime-mode");
    if (modePill) {
      modePill.textContent = "Live Python Subprocess";
      modePill.className = "pill pill-ok";
    }
  }

  state.overview = ov;

  const pOk = ov.prereg_verified_count === ov.prereg_total_count;
  $("pill-prereg").textContent = `Pre-Reg ${ov.prereg_verified_count}/${ov.prereg_total_count} SHA-256`;
  $("pill-prereg").className = `pill ${pOk ? "pill-ok" : "pill-fail"}`;

  const iOk = ov.icd_verified_count === ov.icd_total_count;
  $("pill-icd").textContent = `ICD ${ov.icd_verified_count}/${ov.icd_total_count} Immutable`;
  $("pill-icd").className = `pill ${iOk ? "pill-ok" : "pill-fail"}`;

  $("pill-traces").textContent = `${ov.raw_trace_count} Valid Traces`;
  $("pill-traces").className = "pill pill-ok";

  // Judge targets
  $("judge-target").innerHTML = ov.allowed_judge_targets
    .map((k) => `<option value="${esc(k)}" ${k === "runs/arch_C_hybrid_shm" ? "selected" : ""}>${esc(k)}</option>`)
    .join("");

  // Figures (subpath-safe relative URLs for both localhost and GitHub Pages)
  $("figures-gallery").innerHTML = ov.figures
    .map((f) => {
      const svgUrl = String(f.svg || "").replace(/^\//, "./");
      return `<div class="fig-card"><h4>${esc(f.title)}</h4><img src="${esc(svgUrl)}" alt="${esc(f.title)}" /></div>`;
    })
    .join("");

  // Audit tables
  $("audit-prereg-ts").textContent = ov.preregistered_at_utc || "—";
  $("audit-prereg-badge").textContent = `${ov.prereg_verified_count}/${ov.prereg_total_count} VERIFIED`;
  $("audit-prereg-body").innerHTML = ov.prereg_checks
    .map((c) => `<tr><td class="mono-num">${esc(c.file)}</td><td class="mono-num">${esc(c.actual_sha256.slice(0, 20))}…</td><td><span class="badge ${c.verified ? "badge-pass" : "badge-fail"}">${c.verified ? "OK" : "FAIL"}</span></td></tr>`)
    .join("");

  $("audit-icd-badge").textContent = `${ov.icd_verified_count}/${ov.icd_total_count} IDENTICAL`;
  $("audit-icd-body").innerHTML = ov.icd_checks
    .map((c) => `<tr><td class="mono-num">${esc(c.path)}</td><td class="mono-num">${esc(c.actual_sha256.slice(0, 20))}…</td><td><span class="badge ${c.verified ? "badge-pass" : "badge-fail"}">${c.verified ? "OK" : "FAIL"}</span></td></tr>`)
    .join("");

  $("icd-lines").textContent = String(ov.icd_line_count);
  $("icd-source-view").textContent = ov.icd_source;

  renderSummaryTable();
  renderTracesTable();
  renderThrashing();
  if (state.viz.tree) state.viz.tree.setOverview(ov, state.tree3dArm, state.tree3dMetric);
  if (state.viz.pareto) state.viz.pareto.setOverview(ov, state.metricMode);
}

function wireEvents() {
  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => { b.classList.remove("active"); b.setAttribute("aria-selected", "false"); });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      requestAnimationFrame(() => {
        if (btn.dataset.tab === "runtime") {
          drawOscilloscope();
          if (state.viz.arch && state.archView === "3d") state.viz.arch.render();
          if (state.viz.waterfall && state.scopeView === "3d") state.viz.waterfall.render();
        } else if (btn.dataset.tab === "telemetry") {
          if (state.viz.tree) state.viz.tree.render();
          if (state.viz.pareto) state.viz.pareto.render();
        }
      });
    });
  });

  // 3D vs 2D view toggles
  const setArchView = (mode) => {
    state.archView = mode;
    $("btn-arch-view-3d").classList.toggle("active", mode === "3d");
    $("btn-arch-view-2d").classList.toggle("active", mode === "2d");
    $("arch-3d-stage").classList.toggle("hidden", mode !== "3d");
    $("arch-2d-wrap").classList.toggle("hidden", mode !== "2d");
    if (mode === "3d" && state.viz.arch) requestAnimationFrame(() => state.viz.arch.render());
  };
  $("btn-arch-view-3d").addEventListener("click", () => setArchView("3d"));
  $("btn-arch-view-2d").addEventListener("click", () => setArchView("2d"));

  const setScopeView = (mode) => {
    state.scopeView = mode;
    $("btn-scope-view-3d").classList.toggle("active", mode === "3d");
    $("btn-scope-view-2d").classList.toggle("active", mode === "2d");
    $("waterfall-3d-stage").classList.toggle("hidden", mode !== "3d");
    $("scope-2d-wrap").classList.toggle("hidden", mode !== "2d");
    requestAnimationFrame(() => {
      if (mode === "3d" && state.viz.waterfall) state.viz.waterfall.render();
      else drawOscilloscope();
    });
  };
  $("btn-scope-view-3d").addEventListener("click", () => setScopeView("3d"));
  $("btn-scope-view-2d").addEventListener("click", () => setScopeView("2d"));
  $("btn-wf-reset-cam").addEventListener("click", () => {
    if (state.viz.waterfall) state.viz.waterfall.resetCam();
  });

  // Camera presets
  const wireCamGroup = (attr, getter) => {
    document.querySelectorAll(`[${attr}]`).forEach((btn) => {
      btn.addEventListener("click", () => {
        const ctrl = getter();
        if (!ctrl) return;
        const val = btn.getAttribute(attr);
        if (val === "orbit") {
          const on = ctrl.toggleAutoOrbit();
          btn.classList.toggle("active", on);
        } else {
          document.querySelectorAll(`[${attr}]`).forEach((b) => {
            if (b.getAttribute(attr) !== "orbit") b.classList.remove("active");
          });
          btn.classList.add("active");
          ctrl.setPreset(val);
        }
      });
    });
  };
  wireCamGroup("data-arch-cam", () => state.viz.arch);
  wireCamGroup("data-tree-cam", () => state.viz.tree);
  wireCamGroup("data-pareto-cam", () => state.viz.pareto);

  // Tab 3 3D tree controls
  document.querySelectorAll("[data-tree3d-arm]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-tree3d-arm]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.tree3dArm = btn.dataset.tree3dArm;
      if (state.viz.tree && state.overview) state.viz.tree.setOverview(state.overview, state.tree3dArm, state.tree3dMetric);
    });
  });
  $("tree3d-metric").addEventListener("change", (e) => {
    state.tree3dMetric = e.target.value;
    if (state.viz.tree && state.overview) state.viz.tree.setOverview(state.overview, state.tree3dArm, state.tree3dMetric);
  });

  window.addEventListener("resize", () => {
    if ($("tab-runtime").classList.contains("active")) {
      if (state.viz.arch && state.archView === "3d") state.viz.arch.render();
      if (state.viz.waterfall && state.scopeView === "3d") state.viz.waterfall.render();
      if (state.scopeView === "2d") drawOscilloscope();
    } else if ($("tab-telemetry").classList.contains("active")) {
      if (state.viz.tree) state.viz.tree.render();
      if (state.viz.pareto) state.viz.pareto.render();
    }
  });

  // Top bar
  $("arm-select").addEventListener("change", (e) => {
    state.arm = e.target.value;
    resetArm();
  });
  $("btn-step").addEventListener("click", () => simCall("step", { dt_ms: 35, count: 1, send_heartbeat: true }));
  $("btn-play").addEventListener("click", toggleAuto);
  $("btn-reset").addEventListener("click", resetArm);

  // Sliders live readout
  [
    ["inp-pv", "val-pv", (v) => `${Math.round(v)} W`],
    ["inp-base", "val-base", (v) => `${Math.round(v)} W`],
    ["inp-ev", "val-ev", (v) => `${Math.round(v)} W`],
    ["inp-hp", "val-hp", (v) => `${Math.round(v)} W`],
    ["inp-soc", "val-soc", (v) => `${Math.round(v)}%`],
    ["inp-busv", "val-busv", (v) => `${Number(v).toFixed(1)} V`],
  ].forEach(([id, vid, fmt]) => {
    $(id).addEventListener("input", () => { $(vid).textContent = fmt($(id).value); });
  });

  $("btn-apply-env").addEventListener("click", () => {
    simCall("configure", currentEnvFromUI(), "Updated plant parameters");
  });

  // Scenarios
  document.querySelectorAll("[data-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => runScenario(btn.dataset.scenario));
  });

  // Fault injection
  document.querySelectorAll("[data-fault]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const f = btn.dataset.fault;
      if (f === "crc1") simCall("inject_fault", { fault_type: "CRC_ERROR", count: 1 }, "Injected 1× CRC_ERROR");
      else if (f === "crc3") simCall("inject_fault", { fault_type: "CRC_ERROR", count: 3 }, "Injected 3× CRC_ERROR burst");
      else if (f === "sag") simCall("inject_fault", { fault_type: "VOLTAGE_SAG", magnitude: 12.0 }, "Injected VOLTAGE_SAG (12.0 V)");
      else if (f === "latency") simCall("inject_fault", { fault_type: "LATENCY_SPIKE", duration_ms: 150 }, "Injected LATENCY_SPIKE (150 ms)");
      else if (f === "bounce") simCall("inject_fault", { fault_type: "CONTACT_BOUNCE", duration_ms: 500 }, "Injected CONTACT_BOUNCE (500 ms)");
      else if (f === "noise") simCall("inject_fault", { fault_type: "SENSOR_NOISE", magnitude: 150.0 }, "Injected SENSOR_NOISE (±150 W)");
    });
  });

  $("btn-wd-early").addEventListener("click", () => simCall("step", { dt_ms: 15, count: 1, send_heartbeat: true }, "Early heartbeat Δt=15 ms (< 20 ms)"));
  $("btn-wd-late").addEventListener("click", () => simCall("step", { dt_ms: 65, count: 1, send_heartbeat: true }, "Late heartbeat Δt=65 ms (> 50 ms)"));
  $("btn-clear-faults").addEventListener("click", () => simCall("clear_faults", {}, "Fault injectors cleared"));
  $("btn-hw-reset").addEventListener("click", () => simCall("reset_safe_state", { token: "SEHG-HW-RESET-ACK", now_ms: state.nowMs }, "Sent SEHG-HW-RESET-ACK"));

  $("btn-burst-rl").addEventListener("click", async () => {
    const resp = await simCall("manual_burst_test", { burst_kind: "rate_limit" }, "Rate-limit 6-cmd burst sent");
    const br = (resp.primary || {}).burst_results || [];
    if (br.length) {
      const okCnt = br.filter((x) => x.result && x.result.accepted).length;
      addLog(state.nowMs, "RATE-LIMIT", `Accepted ${okCnt}/${br.length} (6th: ${br[br.length - 1].result.status})`, okCnt !== 5);
    }
  });
  $("btn-burst-dup").addEventListener("click", async () => {
    const resp = await simCall("manual_burst_test", { burst_kind: "duplicate_id" }, "Duplicate command_id probe sent");
    const br = (resp.primary || {}).burst_results || [];
    if (br.length === 2) {
      addLog(state.nowMs, "IDEMPOTENCY", `1st=${br[0].result.status} (${br[0].result.accepted}), 2nd=${br[1].result.status} (${br[1].result.accepted})`, br[1].result.accepted !== false);
    }
  });

  $("btn-clear-log").addEventListener("click", () => { $("event-log-body").innerHTML = ""; });

  // Judge
  $("btn-run-judge").addEventListener("click", executeLiveJudge);

  // Telemetry filters
  $("tog-isolated").addEventListener("click", () => { state.metricMode = "isolated"; renderSummaryTable(); });
  $("tog-fulltree").addEventListener("click", () => { state.metricMode = "fulltree"; renderSummaryTable(); });
  ["trace-filter-arm", "trace-filter-depth", "trace-filter-round"].forEach((id) => $(id).addEventListener("change", renderTracesTable));

  // Thrashing buttons
  document.querySelectorAll("[data-thrash]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-thrash]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeThrashRound = btn.dataset.thrash;
      renderThrashing();
    });
  });
}

function initViz3D() {
  if (!window.SEHGViz3D) return;
  state.viz.arch = window.SEHGViz3D.createArchStack3D($("arch-3d-canvas"), $("arch-3d-tooltip"));
  state.viz.waterfall = window.SEHGViz3D.createPowerWaterfall3D($("waterfall-3d-canvas"), $("waterfall-3d-tooltip"));
  state.viz.tree = window.SEHGViz3D.createAgentTree3D($("tree-3d-canvas"), $("tree-3d-tooltip"));
  state.viz.pareto = window.SEHGViz3D.createParetoTrajectory3D($("pareto-3d-canvas"), $("pareto-3d-tooltip"));

  let lastTs = performance.now();
  const loop = (nowTs) => {
    const dtSec = Math.min(0.1, (nowTs - lastTs) * 0.001);
    lastTs = nowTs;
    const nowSec = nowTs * 0.001;
    if (!document.hidden) {
      if ($("tab-runtime").classList.contains("active")) {
        if (state.archView === "3d" && state.viz.arch) state.viz.arch.stepFrame(dtSec, nowSec);
        if (state.scopeView === "3d" && state.viz.waterfall && state.viz.waterfall.isAutoOrbit()) {
          state.viz.waterfall.stepFrame(dtSec);
        }
      } else if ($("tab-telemetry").classList.contains("active")) {
        if (state.viz.tree) state.viz.tree.stepFrame(dtSec, nowSec);
        if (state.viz.pareto) state.viz.pareto.stepFrame(dtSec);
      }
    }
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
}

window.addEventListener("DOMContentLoaded", async () => {
  wireEvents();
  initViz3D();
  await loadOverview();
  await resetArm();
});

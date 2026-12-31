/* ============================================================================
 * SEHG-Core Zero-CDN Interactive 3D Scientific Visualization Engine
 * Right-handed Z-up perspective projection, Lambertian painter's queue,
 * orbit camera (drag without wheel hijacking), HiDPI scaling & hover HUD.
 * ============================================================================ */
"use strict";

(function () {
  const TAU = Math.PI * 2;

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function hexToRgb(hex) {
    const h = String(hex || "#38bdf8").replace("#", "");
    const n = h.length === 3
      ? parseInt(h[0] + h[0] + h[1] + h[1] + h[2] + h[2], 16)
      : parseInt(h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function shadeRgba(hex, factor, alpha) {
    const [r, g, b] = hexToRgb(hex);
    const rr = clamp(Math.round(r * factor), 0, 255);
    const gg = clamp(Math.round(g * factor), 0, 255);
    const bb = clamp(Math.round(b * factor), 0, 255);
    return `rgba(${rr},${gg},${bb},${alpha})`;
  }

  function fmtInt(v) {
    if (typeof v !== "number" || !Number.isFinite(v)) return "—";
    return Math.round(v).toLocaleString("en-US");
  }

  function fmtW(v) {
    if (typeof v !== "number" || !Number.isFinite(v)) return "—";
    return `${Math.round(v).toLocaleString("en-US")} W`;
  }

  function escHtml(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  function syncCanvas(canvas, cssHeight) {
    if (!canvas || !canvas.parentElement) return null;
    const parentW = canvas.parentElement.clientWidth;
    if (parentW < 60) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const targetW = Math.round(parentW * dpr);
    const targetH = Math.round(cssHeight * dpr);
    if (canvas.style.width !== "100%") canvas.style.width = "100%";
    if (canvas.style.height !== `${cssHeight}px`) canvas.style.height = `${cssHeight}px`;
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, W: parentW, H: cssHeight, dpr };
  }

  function paintStageBg(ctx, W, H, accentRgb) {
    const grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, "#08101e");
    grad.addColorStop(0.55, "#0c172b");
    grad.addColorStop(1, "#091224");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    const glow = ctx.createRadialGradient(W * 0.5, H * 0.44, 20, W * 0.5, H * 0.44, Math.max(W, H) * 0.62);
    const [r, g, b] = accentRgb || [14, 165, 233];
    glow.addColorStop(0, `rgba(${r},${g},${b},0.13)`);
    glow.addColorStop(1, "rgba(8,16,30,0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, W, H);
  }

  class OrbitCamera {
    constructor(canvas, opts, onChange) {
      this.canvas = canvas;
      this.yaw = opts.yaw ?? -0.58;
      this.pitch = opts.pitch ?? 0.44;
      this.zoom = opts.zoom ?? 1.0;
      this.camDist = opts.camDist ?? 7.2;
      this.focal = opts.focal ?? 7.2;
      this.autoOrbit = Boolean(opts.autoOrbit);
      this.defaults = {
        yaw: this.yaw,
        pitch: this.pitch,
        zoom: this.zoom,
      };
      this.dragging = false;
      this._lastX = 0;
      this._lastY = 0;
      this._onChange = onChange || (() => {});
      this._bind();
    }

    _bind() {
      const startDrag = (x, y) => {
        this.dragging = true;
        this._lastX = x;
        this._lastY = y;
      };
      const moveDrag = (x, y) => {
        if (!this.dragging) return;
        const dx = x - this._lastX;
        const dy = y - this._lastY;
        this._lastX = x;
        this._lastY = y;
        this.yaw -= dx * 0.0085;
        this.pitch = clamp(this.pitch + dy * 0.0075, 0.10, 1.38);
        this._onChange();
      };
      const endDrag = () => {
        this.dragging = false;
      };

      this.canvas.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        startDrag(e.clientX, e.clientY);
      });
      window.addEventListener("mousemove", (e) => moveDrag(e.clientX, e.clientY));
      window.addEventListener("mouseup", endDrag);

      this.canvas.addEventListener("touchstart", (e) => {
        if (e.touches.length === 1) {
          startDrag(e.touches[0].clientX, e.touches[0].clientY);
        }
      }, { passive: true });
      this.canvas.addEventListener("touchmove", (e) => {
        if (this.dragging && e.touches.length === 1) {
          moveDrag(e.touches[0].clientX, e.touches[0].clientY);
        }
      }, { passive: true });
      window.addEventListener("touchend", endDrag);
    }

    project(x, y, z, cx, cy, baseScale) {
      const cosY = Math.cos(this.yaw);
      const sinY = Math.sin(this.yaw);
      const cosP = Math.cos(this.pitch);
      const sinP = Math.sin(this.pitch);

      const rx = x * cosY - y * sinY;
      const ry = x * sinY + y * cosY;
      const depth = this.camDist + ry * cosP - z * sinP;
      const up = z * cosP + ry * sinP;
      const s = (this.focal * this.zoom * baseScale) / Math.max(0.85, depth);
      return { x: cx + rx * s, y: cy - up * s, depth, s };
    }

    stepAuto(dtSec) {
      if (this.autoOrbit && !this.dragging) {
        this.yaw += dtSec * 0.24;
        return true;
      }
      return false;
    }

    setAngles(yaw, pitch, zoom) {
      this.yaw = yaw;
      this.pitch = clamp(pitch, 0.10, 1.38);
      if (typeof zoom === "number") this.zoom = zoom;
      this._onChange();
    }
  }

  function attachHover(canvas, tooltipEl, camera, getHits) {
    if (!tooltipEl) return;
    canvas.addEventListener("mousemove", (e) => {
      if (camera.dragging) {
        tooltipEl.classList.add("hidden");
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const hits = getHits() || [];
      let best = null;
      let bestDist = Infinity;
      for (const h of hits) {
        const dx = mx - h.sx;
        const dy = my - h.sy;
        const dist = Math.hypot(dx, dy);
        if (dist <= h.r + 7 && dist < bestDist) {
          best = h;
          bestDist = dist;
        }
      }
      if (!best) {
        tooltipEl.classList.add("hidden");
        return;
      }
      const badgeHtml = best.badge
        ? `<span class="vt-badge" style="border-color:${best.color || "#38bdf8"};color:${best.color || "#bae6fd"}">${escHtml(best.badge)}</span>`
        : "";
      const linesHtml = (best.lines || [])
        .map((ln) => `<div class="vt-line">${escHtml(ln)}</div>`)
        .join("");
      tooltipEl.innerHTML = `<div class="vt-head"><strong style="color:${best.color || "#f8fafc"}">${escHtml(best.title)}</strong>${badgeHtml}</div>${linesHtml}`;
      tooltipEl.classList.remove("hidden");

      const parentW = canvas.parentElement.clientWidth;
      const parentH = canvas.parentElement.clientHeight;
      const tw = tooltipEl.offsetWidth || 230;
      const th = tooltipEl.offsetHeight || 90;
      let left = mx + 14;
      let top = my - th - 10;
      if (left + tw > parentW - 10) left = Math.max(8, mx - tw - 14);
      if (top < 8) top = Math.min(parentH - th - 8, my + 16);
      tooltipEl.style.left = `${left}px`;
      tooltipEl.style.top = `${top}px`;
    });
    canvas.addEventListener("mouseleave", () => tooltipEl.classList.add("hidden"));
  }

  // ---- Painter primitives ----
  function pushQuad(prims, cam, pp, corners, fill, stroke, lineWidth, depthBias) {
    const pts = corners.map((c) => cam.project(c[0], c[1], c[2], pp.cx, pp.cy, pp.scale));
    const depth = (pts[0].depth + pts[1].depth + pts[2].depth + pts[3].depth) * 0.25 + (depthBias || 0);
    prims.push({
      depth,
      draw(ctx) {
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pts[0].y);
        ctx.lineTo(pts[1].x, pts[1].y);
        ctx.lineTo(pts[2].x, pts[2].y);
        ctx.lineTo(pts[3].x, pts[3].y);
        ctx.closePath();
        if (fill) {
          ctx.fillStyle = fill;
          ctx.fill();
        }
        if (stroke) {
          ctx.strokeStyle = stroke;
          ctx.lineWidth = lineWidth || 1;
          ctx.stroke();
        }
      },
    });
  }

  function pushLine(prims, cam, pp, p1, p2, stroke, lineWidth, dash, depthBias) {
    const a = cam.project(p1[0], p1[1], p1[2], pp.cx, pp.cy, pp.scale);
    const b = cam.project(p2[0], p2[1], p2[2], pp.cx, pp.cy, pp.scale);
    prims.push({
      depth: (a.depth + b.depth) * 0.5 + (depthBias || 0),
      draw(ctx) {
        ctx.save();
        if (dash) ctx.setLineDash(dash);
        ctx.strokeStyle = stroke;
        ctx.lineWidth = lineWidth || 1.2;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        ctx.restore();
      },
    });
  }

  function pushBox(prims, cam, pp, opts) {
    const hx = opts.wx * 0.5;
    const hy = opts.wy * 0.5;
    const x0 = opts.x - hx;
    const x1 = opts.x + hx;
    const y0 = opts.y - hy;
    const y1 = opts.y + hy;
    const z0 = opts.z0;
    const z1 = opts.z0 + opts.hz;
    const alpha = opts.alpha ?? 0.88;
    const color = opts.color || "#38bdf8";
    const stroke = opts.stroke !== undefined ? opts.stroke : shadeRgba(color, 1.35, clamp(alpha + 0.1, 0.25, 0.95));
    const lw = opts.lineWidth ?? 0.9;
    const bias = opts.depthBias || 0;

    // 6 faces for complete robustness from any orbit angle
    pushQuad(prims, cam, pp, [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0]], shadeRgba(color, 0.52, alpha), stroke, lw * 0.7, bias);
    pushQuad(prims, cam, pp, [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1]], shadeRgba(color, 0.88, alpha), stroke, lw, bias);
    pushQuad(prims, cam, pp, [[x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]], shadeRgba(color, 0.66, alpha), stroke, lw, bias);
    pushQuad(prims, cam, pp, [[x0, y0, z0], [x0, y1, z0], [x0, y1, z1], [x0, y0, z1]], shadeRgba(color, 0.76, alpha), stroke, lw, bias);
    pushQuad(prims, cam, pp, [[x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1]], shadeRgba(color, 0.68, alpha), stroke, lw, bias);
    pushQuad(prims, cam, pp, [[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], shadeRgba(color, 1.12, clamp(alpha + 0.06, 0, 1)), stroke, lw, bias);
  }

  function pushTextPill(ctx, text, subtext, sx, sy, color, alignRight) {
    ctx.save();
    ctx.font = "700 9.5px ui-monospace, SFMono-Regular, Consolas, monospace";
    const w1 = ctx.measureText(text).width;
    let w2 = 0;
    if (subtext) {
      ctx.font = "500 8.6px ui-monospace, SFMono-Regular, Consolas, monospace";
      w2 = ctx.measureText(subtext).width;
    }
    const padX = 5;
    const bw = Math.max(w1, w2) + padX * 2;
    const bh = subtext ? 23 : 14;
    const bx = alignRight ? sx - bw : sx - bw * 0.5;
    const by = sy - bh * 0.5;

    ctx.fillStyle = "rgba(8, 15, 29, 0.84)";
    ctx.strokeStyle = shadeRgba(color || "#94a3b8", 1.1, 0.55);
    ctx.lineWidth = 0.85;
    ctx.beginPath();
    ctx.roundRect(bx, by, bw, bh, 3.5);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = "#f1f5f9";
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.font = "700 9.5px ui-monospace, SFMono-Regular, Consolas, monospace";
    ctx.fillText(text, bx + padX, by + 2.5);
    if (subtext) {
      ctx.fillStyle = shadeRgba(color || "#cbd5e1", 1.35, 0.95);
      ctx.font = "500 8.5px ui-monospace, SFMono-Regular, Consolas, monospace";
      ctx.fillText(subtext, bx + padX, by + 12.2);
    }
    ctx.restore();
  }

  function pushSphere(prims, cam, pp, opts) {
    const p = cam.project(opts.x, opts.y, opts.z, pp.cx, pp.cy, pp.scale);
    const rPx = clamp((opts.rPx || 10) * (p.s / (pp.scale * 1.0)), 4, 42);
    prims.push({
      depth: p.depth + (opts.depthBias || 0),
      draw(ctx) {
        if (opts.glowColor) {
          const glow = ctx.createRadialGradient(p.x, p.y, rPx * 0.25, p.x, p.y, rPx * 2.1);
          glow.addColorStop(0, shadeRgba(opts.glowColor, 1.1, 0.34));
          glow.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = glow;
          ctx.beginPath();
          ctx.arc(p.x, p.y, rPx * 2.1, 0, TAU);
          ctx.fill();
        }
        const grad = ctx.createRadialGradient(p.x - rPx * 0.33, p.y - rPx * 0.33, rPx * 0.1, p.x, p.y, rPx);
        grad.addColorStop(0, shadeRgba(opts.color, 1.55, 1));
        grad.addColorStop(0.55, shadeRgba(opts.color, 1.0, 0.98));
        grad.addColorStop(1, shadeRgba(opts.color, 0.42, 0.98));
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(p.x, p.y, rPx, 0, TAU);
        ctx.fill();
        ctx.strokeStyle = shadeRgba(opts.color, 1.45, 0.72);
        ctx.lineWidth = 0.9;
        ctx.stroke();

        if (opts.label) {
          pushTextPill(ctx, opts.label, opts.sublabel || "", p.x, p.y - rPx - (opts.sublabel ? 14 : 9), opts.color, false);
        }
      },
    });
    return { sx: p.x, sy: p.y, r: rPx };
  }

  function pushParticle(prims, cam, pp, pos, color, radiusPx) {
    const p = cam.project(pos[0], pos[1], pos[2], pp.cx, pp.cy, pp.scale);
    prims.push({
      depth: p.depth - 0.08,
      draw(ctx) {
        const g = ctx.createRadialGradient(p.x, p.y, 0.4, p.x, p.y, radiusPx * 2.4);
        g.addColorStop(0, shadeRgba(color, 1.55, 0.98));
        g.addColorStop(0.45, shadeRgba(color, 1.1, 0.55));
        g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(p.x, p.y, radiusPx * 2.4, 0, TAU);
        ctx.fill();

        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(1.2, radiusPx * 0.46), 0, TAU);
        ctx.fill();
      },
    });
  }

  function flushPrims(prims, ctx) {
    prims.sort((a, b) => b.depth - a.depth);
    for (let i = 0; i < prims.length; i++) prims[i].draw(ctx);
  }

  // ============================================================================
  // SCENE 1: 3D Cyber-Physical Layered Architecture Stack & Live Energy Flow
  // ============================================================================
  function createArchStack3D(canvas, tooltipEl) {
    const data = {
      arm: "C_hybrid_shm",
      primary: {},
      diff: null,
      hasFracture: false,
      fractureError: null,
    };
    let hits = [];
    let lastTime = performance.now() * 0.001;

    const cam = new OrbitCamera(canvas, { yaw: -0.42, pitch: 0.40, zoom: 1.02, camDist: 7.5, focal: 7.5, autoOrbit: false }, () => render(lastTime));
    attachHover(canvas, tooltipEl, cam, () => hits);

    const presets = {
      iso: [-0.42, 0.40, 1.02],
      front: [0.0, 0.17, 1.08],
      top: [0.0, 1.24, 0.95],
    };

    function render(nowSec) {
      const tSec = typeof nowSec === "number" ? nowSec : performance.now() * 0.001;
      lastTime = tSec;
      const sc = syncCanvas(canvas, 430);
      if (!sc) return;
      const { ctx, W, H } = sc;

      const isFracture = Boolean(data.hasFracture || data.arm === "B_strict_tree");
      const accent = isFracture ? [239, 68, 68] : data.arm === "A_flat" ? [14, 165, 233] : [16, 185, 129];
      paintStageBg(ctx, W, H, accent);

      const pp = { cx: W * 0.555, cy: H * 0.53, scale: Math.min(W, H) * 0.205 };
      const prims = [];
      const newHits = [];

      const primary = data.primary || {};
      const st = primary.status || {};
      const snap = primary.snapshot || {};
      const milli = primary.derived_milli_units || {};

      const mode = st.mode || "NORMAL";
      const wdTripped = Boolean(st.watchdog_tripped);
      const busV = Number(snap.control_bus_voltage_v ?? 24.0);
      const gridW = Number(snap.net_grid_import_w ?? 0);
      const pvW = Number(snap.pv_generation_w ?? 0);
      const baseW = Number(snap.base_house_load_w ?? 0);
      const wbW = Number(snap.wallbox_power_w ?? 0);
      const hpW = Number(snap.heat_pump_power_w ?? 0);
      const batW = Number(snap.battery_power_w ?? 0);
      const soc = Number(snap.battery_soc_pct ?? 50);
      const ebClosed = Boolean(snap.emergency_backup_relay_closed);
      const ebPowered = Boolean(snap.emergency_bus_powered);
      const wbClosed = Boolean(snap.wallbox_relay_closed);
      const hpClosed = Boolean(snap.heat_pump_relay_closed);
      const welded = Boolean(snap.contactor_welded);
      const bpActive = Boolean(snap.bus_backpressure_active);
      const crcErrs = Number(snap.consecutive_crc_errors ?? 0);

      // Subtle reference ground grid at z=-1.45
      for (let gx = -2.8; gx <= 2.81; gx += 0.7) {
        pushLine(prims, cam, pp, [gx, -1.65, -1.45], [gx, 1.65, -1.45], "rgba(100,116,139,0.16)", 0.8);
      }
      for (let gy = -1.65; gy <= 1.66; gy += 0.55) {
        pushLine(prims, cam, pp, [-2.8, gy, -1.45], [2.8, gy, -1.45], "rgba(100,116,139,0.16)", 0.8);
      }

      // Layer 3 Base Slab (Driver HAL & Physical Plant) z=-1.26
      const SLAB_W = 4.90;
      const SLAB_D = 1.95;
      pushBox(prims, cam, pp, { x: 0, y: 0, z0: -1.30, wx: SLAB_W, wy: SLAB_D, hz: 0.08, color: "#1e293b", alpha: 0.72, stroke: "rgba(148,163,184,0.45)", lineWidth: 1.0 });

      // Layer 3 horizontal DC/AC power distribution bus at z=-1.18, y=-0.62
      const busCol = busV < 18 ? "#ef4444" : ebClosed ? "#f59e0b" : "#38bdf8";
      pushLine(prims, cam, pp, [-2.12, -0.58, -1.18], [2.12, -0.58, -1.18], busCol, 2.4);

      // 6 Volumetric Energy Towers
      const towers = [
        {
          id: "Grid PCC", x: -2.02, y: 0.08,
          val: Math.max(0.08, Math.min(1.0, Math.abs(gridW) / 11000)),
          hz: 0.10 + clamp(Math.abs(gridW) / 11000, 0, 1.05) * 0.62,
          color: gridW > 11000 ? "#ef4444" : gridW < 0 ? "#10b981" : "#38bdf8",
          kpi: fmtW(gridW), sub: "cap 11kW",
          lines: [`Power: ${fmtW(gridW)}`, `Register: ${fmtInt(milli.net_grid_import_mw)} mW`, `Grid Cap: ≤ 11,000 W (CL-INV-01)`],
          badge: gridW < 0 ? "EXPORT" : gridW > 10500 ? "NEAR CAP" : "IMPORT",
          capRing: true,
        },
        {
          id: "PV Array", x: -1.21, y: 0.08,
          hz: 0.10 + clamp(pvW / 12000, 0, 1.0) * 0.64,
          color: "#10b981",
          kpi: fmtW(pvW), sub: `Base ${Math.round(baseW)}W`,
          lines: [`PV Generation: ${fmtW(pvW)}`, `Register: ${fmtInt(milli.pv_generation_mw)} mW`, `Base House Load: ${fmtW(baseW)}`],
          badge: "Modbus-RTU",
        },
        {
          id: "EV Wallbox", x: -0.40, y: 0.08,
          hz: 0.10 + clamp(wbW / 11000, 0, 1.0) * 0.62,
          color: welded ? "#ef4444" : wbClosed ? "#f97316" : "#475569",
          kpi: fmtW(wbW), sub: `${wbClosed ? "CLS" : "OPN"}·${snap.wallbox_phases ?? "—"}P`,
          lines: [`Power: ${fmtW(wbW)} (${fmtInt(milli.wallbox_power_mw)} mW)`, `Current: ${fmtInt(milli.wallbox_current_ma)} mA`, `Relay (NO): ${wbClosed ? "CLOSED" : "OPEN"} · ${snap.wallbox_phases ?? "—"}P`, `Contactor Welded: ${welded}`],
          badge: welded ? "WELDED" : wbClosed ? `${snap.wallbox_phases ?? 1}P ON` : "NO OPEN",
        },
        {
          id: "Heat Pump", x: 0.41, y: 0.08,
          hz: 0.10 + clamp(hpW / 6000, 0, 1.0) * 0.56,
          color: hpClosed ? "#e879f9" : "#475569",
          kpi: fmtW(hpW), sub: hpClosed ? "NO CLS" : "NO OPN",
          lines: [`Power: ${fmtW(hpW)} (${fmtInt(milli.heat_pump_power_mw)} mW)`, `Relay (NO): ${hpClosed ? "CLOSED" : "OPEN"}`, `Brownout Behavior: Fail-Open`],
          badge: hpClosed ? "ACTIVE" : "FAIL-OPEN",
        },
        {
          id: "BMS Storage", x: 1.22, y: 0.08,
          hz: 0.10 + clamp(soc / 100, 0, 1.0) * 0.60,
          color: soc <= 15 ? "#f97316" : "#facc15",
          kpi: `${soc.toFixed(0)}%`, sub: `${batW > 0 ? "+" : ""}${Math.round(batW)}W`,
          lines: [`Power: ${batW > 0 ? "+" : ""}${Math.round(batW)} W (${fmtInt(milli.battery_power_mw)} mW)`, `SoC: ${soc.toFixed(1)}% (${fmtInt(milli.battery_soc_milli_pct)} m%)`, `UVLO Cutoff: 15.0%`],
          badge: batW > 10 ? "CHARGE" : batW < -10 ? "DISCHG" : "IDLE",
        },
        {
          id: "Backup (NC)", x: 2.02, y: 0.08,
          hz: ebClosed ? 0.48 : 0.13,
          color: ebClosed ? "#f97316" : "#64748b",
          kpi: ebClosed ? "CLOSED" : "OPEN", sub: ebPowered ? "BUS ON" : "UVLO",
          lines: [`Relay (NC): ${ebClosed ? "CLOSED (ISLAND)" : "OPEN (NORMAL)"}`, `Emergency Bus: ${ebPowered ? "POWERED" : "UVLO OFF"}`, `Control Bus: ${busV.toFixed(1)} V (${fmtInt(milli.control_bus_voltage_mv)} mV)`],
          badge: ebClosed ? "FAIL-CLOSED" : "ARMED",
        },
      ];

      for (const tw of towers) {
        // Plinth base
        pushBox(prims, cam, pp, { x: tw.x, y: tw.y, z0: -1.22, wx: 0.62, wy: 0.72, hz: 0.05, color: "#334155", alpha: 0.85, stroke: "rgba(148,163,184,0.35)" });
        // Energy column
        pushBox(prims, cam, pp, { x: tw.x, y: tw.y, z0: -1.17, wx: 0.46, wy: 0.50, hz: tw.hz, color: tw.color, alpha: 0.82, lineWidth: 1.0 });
        // Tap to Layer 3 bus
        pushLine(prims, cam, pp, [tw.x, -0.58, -1.18], [tw.x, tw.y - 0.25, -1.17], tw.color, 1.8);

        if (tw.capRing) {
          const zCap = -1.17 + 0.72;
          const x0 = tw.x - 0.29, x1 = tw.x + 0.29, y0 = tw.y - 0.31, y1 = tw.y + 0.31;
          pushLine(prims, cam, pp, [x0, y0, zCap], [x1, y0, zCap], "#fb923c", 1.3, [4, 3]);
          pushLine(prims, cam, pp, [x1, y0, zCap], [x1, y1, zCap], "#fb923c", 1.3, [4, 3]);
          pushLine(prims, cam, pp, [x1, y1, zCap], [x0, y1, zCap], "#fb923c", 1.3, [4, 3]);
          pushLine(prims, cam, pp, [x0, y1, zCap], [x0, y0, zCap], "#fb923c", 1.3, [4, 3]);
        }

        const pTop = cam.project(tw.x, tw.y, -1.17 + tw.hz + 0.08, pp.cx, pp.cy, pp.scale);
        newHits.push({ sx: pTop.x, sy: pTop.y, r: 22, title: tw.id, badge: tw.badge, color: tw.color, lines: tw.lines });
        prims.push({
          depth: pTop.depth - 0.14,
          draw(c) {
            pushTextPill(c, `${tw.id.split(" ")[0]}`, `${tw.kpi}`, pTop.x, pTop.y - 8, tw.color, false);
          },
        });
      }

      // Layer 3 animated energy flow particles along bus
      if (!isFracture) {
        for (let i = 0; i < 6; i++) {
          const frac = ((tSec * 0.42 + i / 6) % 1);
          const px = ebClosed ? 1.22 + frac * 0.80 : -2.02 + frac * 4.04;
          pushParticle(prims, cam, pp, [px, -0.58, -1.16], ebClosed ? "#f97316" : "#38bdf8", 3.1);
        }
      }

      // Boundary B Membrane (HAL int Registers) z = -0.34
      const bColor = isFracture ? "#ef4444" : data.arm === "A_flat" ? "#38bdf8" : "#10b981";
      pushQuad(
        prims, cam, pp,
        [[-2.45, -0.95, -0.34], [2.45, -0.95, -0.34], [2.45, 0.95, -0.34], [-2.45, 0.95, -0.34]],
        shadeRgba(bColor, 1.0, isFracture ? 0.16 + 0.06 * Math.sin(tSec * 5.5) : 0.09),
        shadeRgba(bColor, 1.25, isFracture ? 0.92 : 0.55),
        isFracture ? 1.8 : 1.0
      );
      if (isFracture) {
        // Jagged 3D fracture fissure across Boundary B
        const fPts = [[-2.1, -0.25, -0.32], [-1.3, 0.22, -0.32], [-0.5, -0.18, -0.32], [0.25, 0.30, -0.32], [1.05, -0.12, -0.32], [1.95, 0.20, -0.32]];
        for (let i = 0; i < fPts.length - 1; i++) {
          pushLine(prims, cam, pp, fPts[i], fPts[i + 1], "#ff5a5f", 2.4, null, -0.05);
        }
        const fLabelPt = cam.project(0, -0.96, -0.30, pp.cx, pp.cy, pp.scale);
        prims.push({
          depth: fLabelPt.depth - 0.3,
          draw(c) {
            pushTextPill(c, "BOUNDARY B FRACTURE · TypeError", "No shared icd_types.py · 28 HAL err", fLabelPt.x, fLabelPt.y, "#ef4444", false);
          },
        });
      }

      // Layer 2 Slab (Controller & Safety Plane) z = +0.18
      pushBox(prims, cam, pp, { x: 0, y: 0, z0: 0.14, wx: SLAB_W, wy: SLAB_D, hz: 0.06, color: "#064e3b", alpha: 0.36, stroke: "rgba(52,211,153,0.45)", lineWidth: 1.0 });

      const l2Blocks = [
        {
          id: "SI ↔ int Milli-Unit Converter", x: -1.48, y: 0.0, wx: 1.48, wy: 0.88, hz: 0.26,
          color: "#10b981", label: "Milli-Unit Conv.", sub: `${fmtInt(milli.net_grid_import_mw)} mW`,
          badge: "CL-INV-01",
          lines: [`Grid: ${fmtInt(milli.net_grid_import_mw)} mW`, `Wallbox: ${fmtInt(milli.wallbox_current_ma)} mA`, `Control Bus: ${fmtInt(milli.control_bus_voltage_mv)} mV`],
        },
        {
          id: "Windowed Watchdog [20, 50] ms", x: 0.0, y: 0.0, wx: 1.24, wy: 0.88, hz: wdTripped ? 0.38 : 0.26,
          color: wdTripped ? "#ef4444" : "#22c55e", label: "Watchdog [20,50]", sub: wdTripped ? "TRIPPED" : (primary.last_kick_delta_ms == null ? "ARMED" : `Δt=${primary.last_kick_delta_ms}ms`),
          badge: wdTripped ? "SAFE_STATE" : "CL-INV-02",
          lines: [`Window: [20, 50] ms`, `Last Kick Δt: ${primary.last_kick_delta_ms ?? "—"} ms`, `Tripped: ${wdTripped}`],
        },
        {
          id: "Safety Gate & Atomic Rollback", x: 1.48, y: 0.0, wx: 1.48, wy: 0.88, hz: 0.26,
          color: bpActive || welded ? "#f59e0b" : "#14b8a6", label: "Safety Gate", sub: `CRC ${crcErrs}/3 · BP=${bpActive ? 1 : 0}`,
          badge: bpActive ? "BACKPRESSURE" : "CL-INV-04",
          lines: [`CRC Errors: ${crcErrs}/3`, `Backpressure: ${bpActive}`, `Contactor Welded: ${welded}`],
        },
      ];
      for (const b of l2Blocks) {
        pushBox(prims, cam, pp, { x: b.x, y: b.y, z0: 0.20, wx: b.wx, wy: b.wy, hz: b.hz, color: b.color, alpha: 0.78 });
        const pt = cam.project(b.x, b.y, 0.20 + b.hz + 0.08, pp.cx, pp.cy, pp.scale);
        newHits.push({ sx: pt.x, sy: pt.y, r: 26, title: b.id, badge: b.badge, color: b.color, lines: b.lines });
        prims.push({ depth: pt.depth - 0.12, draw: (c) => pushTextPill(c, b.label, b.sub, pt.x, pt.y - 4, b.color, false) });
      }

      // Boundary A Membrane (SI Float) z = +0.76
      const aColor = data.arm === "B_strict_tree" ? "#f59e0b" : data.arm === "A_flat" ? "#38bdf8" : "#10b981";
      pushQuad(
        prims, cam, pp,
        [[-2.45, -0.95, 0.76], [2.45, -0.95, 0.76], [2.45, 0.95, 0.76], [-2.45, 0.95, 0.76]],
        shadeRgba(aColor, 1.0, 0.08),
        shadeRgba(aColor, 1.25, 0.52),
        1.0
      );

      // Layer 1 Slab (Application Plane) z = +1.16
      pushBox(prims, cam, pp, { x: 0, y: 0, z0: 1.12, wx: SLAB_W, wy: SLAB_D, hz: 0.06, color: "#1e3a5f", alpha: 0.42, stroke: "rgba(96,165,250,0.52)", lineWidth: 1.0 });

      const l1Blocks = [
        {
          id: "Priority Queue & Rules", x: -1.72, y: 0.0, wx: 1.08, wy: 0.88, hz: 0.24,
          color: "#38bdf8", label: "Priority Rules", sub: "Crit>Base>HP>EV", badge: "L1 APP",
          lines: ["Order: Critical → Base → HP → EV → Bat", "Grid Cap: 11,000 W"],
        },
        {
          id: "Gateway State Machine", x: -0.57, y: 0.0, wx: 1.08, wy: 0.88, hz: 0.24,
          color: mode === "NORMAL" ? "#0ea5e9" : mode === "THROTTLED" ? "#f59e0b" : "#ef4444", label: "State Machine", sub: `mode=${mode}`, badge: mode,
          lines: [`Mode: ${mode}`, `Last Error: ${st.last_error_code ?? "None"}`],
        },
        {
          id: "1P/3P Phase Interlock", x: 0.57, y: 0.0, wx: 1.08, wy: 0.88, hz: 0.24,
          color: st.phase_switch_in_progress ? "#f97316" : "#60a5fa", label: "1P/3P Interlock", sub: `${st.active_wallbox_phases ?? 1}P · 3000ms`, badge: "CL-INV-05",
          lines: [`Active Phases: ${st.active_wallbox_phases ?? snap.wallbox_phases ?? "—"}P`, `Switch In Progress: ${Boolean(st.phase_switch_in_progress)}`],
        },
        {
          id: "Backpressure Cooldown", x: 1.72, y: 0.0, wx: 1.08, wy: 0.88, hz: 0.24,
          color: Number(st.backpressure_cooldown_until_ms ?? 0) > (primary.now_ms ?? 0) ? "#f59e0b" : "#38bdf8", label: "Cooldown Gate", sub: `until ${st.backpressure_cooldown_until_ms ?? 0}ms`, badge: "CL-INV-04",
          lines: [`Cooldown Until: ${st.backpressure_cooldown_until_ms ?? 0} ms`, `Current Clock: ${primary.now_ms ?? 0} ms`],
        },
      ];
      for (const b of l1Blocks) {
        pushBox(prims, cam, pp, { x: b.x, y: b.y, z0: 1.18, wx: b.wx, wy: b.wy, hz: b.hz, color: b.color, alpha: 0.78 });
        const pt = cam.project(b.x, b.y, 1.18 + b.hz + 0.08, pp.cx, pp.cy, pp.scale);
        newHits.push({ sx: pt.x, sy: pt.y, r: 24, title: b.id, badge: b.badge, color: b.color, lines: b.lines });
        prims.push({ depth: pt.depth - 0.12, draw: (c) => pushTextPill(c, b.label, b.sub, pt.x, pt.y - 4, b.color, false) });
      }

      // Vertical cross-layer IPC / command conduits + animated telemetry pulses
      const conduitsX = [-1.48, 0.0, 1.48];
      for (let i = 0; i < conduitsX.length; i++) {
        const cx3 = conduitsX[i];
        // L1 <-> L2 conduit
        pushLine(prims, cam, pp, [cx3, -0.58, 1.12], [cx3, -0.58, 0.20], shadeRgba(aColor, 1.2, 0.52), 1.3, [3, 3]);
        const f12 = (tSec * 0.55 + i * 0.31) % 1;
        pushParticle(prims, cam, pp, [cx3, -0.58, 1.12 - f12 * 0.92], "#38bdf8", 2.7);
        // L2 <-> L3 conduit
        pushLine(prims, cam, pp, [cx3, -0.58, 0.14], [cx3, -0.58, -1.18], shadeRgba(bColor, 1.2, isFracture ? 0.8 : 0.52), isFracture ? 1.8 : 1.3, isFracture ? [4, 2] : [3, 3]);
        const f23 = (tSec * 0.62 + i * 0.27) % 1;
        if (isFracture) {
          // Stop and flash crimson at Boundary B (-0.34)
          const zStop = 0.14 - Math.min(f23, 0.92) * 0.48;
          pushParticle(prims, cam, pp, [cx3, -0.58, zStop], "#ef4444", 3.4);
        } else {
          // Upward telemetry pulse from L3 to L2
          pushParticle(prims, cam, pp, [cx3, -0.58, -1.18 + f23 * 1.32], "#10b981", 2.6);
        }
      }

      // Layer corner markers (left edge — drawn in foreground margin so never occluded)
      const layerTags = [
        { z: 1.28, text: "L1 · APP", color: "#60a5fa" },
        { z: 0.78, text: "BND A · SI", color: aColor },
        { z: 0.28, text: "L2 · CTRL", color: "#34d399" },
        { z: -0.32, text: isFracture ? "BND B · ERR" : "BND B · HAL", color: bColor },
        { z: -1.12, text: "L3 · PLANT", color: "#94a3b8" },
      ];
      for (const tag of layerTags) {
        const pt = cam.project(-2.60, 0.20, tag.z, pp.cx, pp.cy, pp.scale);
        prims.push({ depth: -10.0, draw: (c) => pushTextPill(c, tag.text, "", Math.max(82, pt.x - 6), pt.y, tag.color, true) });
      }

      flushPrims(prims, ctx);
      hits = newHits;

      // Subtle corner HUD telemetry stamp
      ctx.save();
      ctx.font = "600 10px ui-monospace, SFMono-Regular, Consolas, monospace";
      ctx.fillStyle = "rgba(148,163,184,0.85)";
      const armTag = data.arm === "A_vs_C" ? "LOCKSTEP A ∥ C" : data.arm;
      ctx.fillText(`KERNEL: ${armTag}  ·  t = ${primary.now_ms ?? 0} ms  ·  MODE: ${mode}`, 12, H - 11);
      ctx.restore();
    }

    return {
      setData(next) {
        Object.assign(data, next);
        render(lastTime);
      },
      setPreset(name) {
        const p = presets[name];
        if (p) cam.setAngles(p[0], p[1], p[2]);
      },
      toggleAutoOrbit() {
        cam.autoOrbit = !cam.autoOrbit;
        return cam.autoOrbit;
      },
      stepFrame(dtSec, nowSec) {
        cam.stepAuto(dtSec);
        render(nowSec);
      },
      render,
    };
  }

  // ============================================================================
  // SCENE 2: 3D Multi-Channel Power Waterfall Surface
  // ============================================================================
  function createPowerWaterfall3D(canvas, tooltipEl) {
    let history = [];
    let hits = [];
    const cam = new OrbitCamera(canvas, { yaw: -0.56, pitch: 0.48, zoom: 1.04, camDist: 7.4, focal: 7.4, autoOrbit: false }, render);
    attachHover(canvas, tooltipEl, cam, () => hits);

    const channels = [
      { key: "grid", name: "Grid PCC", color: "#38bdf8", y: -1.40 },
      { key: "pv", name: "PV Array", color: "#10b981", y: -0.70 },
      { key: "wb", name: "EV Wallbox", color: "#f97316", y: 0.00 },
      { key: "hp", name: "Heat Pump", color: "#e879f9", y: 0.70 },
      { key: "bat", name: "Battery", color: "#facc15", y: 1.40 },
    ];

    function render() {
      const sc = syncCanvas(canvas, 265);
      if (!sc) return;
      const { ctx, W, H } = sc;
      paintStageBg(ctx, W, H, [56, 189, 248]);

      const pp = { cx: W * 0.50, cy: H * 0.61, scale: Math.min(W, H) * 0.255 };
      const prims = [];
      const newHits = [];

      const zMin = -6000;
      const zMax = 12500;
      const pToZ = (w) => ((clamp(w, zMin, zMax) - 0) / 12000) * 1.45;
      const zZero = pToZ(0);
      const zCap = pToZ(11000);

      // Base datum plane (0 kW)
      pushQuad(prims, cam, pp, [[-2.4, -1.75, zZero], [2.4, -1.75, zZero], [2.4, 1.75, zZero], [-2.4, 1.75, zZero]], "rgba(15,23,42,0.52)", "rgba(100,116,139,0.35)", 0.9);
      for (const ch of channels) {
        pushLine(prims, cam, pp, [-2.4, ch.y, zZero], [2.4, ch.y, zZero], shadeRgba(ch.color, 1.0, 0.28), 1.0);
      }

      // Vertical Z-axis ticks at back-left corner
      for (const kw of [-5000, 0, 3000, 6000, 9000, 11000]) {
        const zv = pToZ(kw);
        pushLine(prims, cam, pp, [-2.4, 1.75, zv], [2.4, 1.75, zv], kw === 11000 ? "rgba(251,146,60,0.45)" : "rgba(100,116,139,0.18)", 0.8, kw === 11000 ? [4, 3] : null);
        const lp = cam.project(-2.55, 1.75, zv, pp.cx, pp.cy, pp.scale);
        prims.push({
          depth: lp.depth - 0.1,
          draw(c) {
            c.font = "600 9px ui-monospace, Consolas, monospace";
            c.fillStyle = kw === 11000 ? "#fb923c" : "#94a3b8";
            c.textAlign = "right";
            c.fillText(`${kw / 1000}kW`, lp.x, lp.y + 3);
          },
        });
      }

      // 11.0 kW Max Grid Cap ceiling plane over Grid PCC lane (CL-INV-01)
      pushQuad(
        prims, cam, pp,
        [[-2.4, -1.68, zCap], [2.4, -1.68, zCap], [2.4, -1.12, zCap], [-2.4, -1.12, zCap]],
        "rgba(249,115,22,0.12)", "rgba(251,146,60,0.68)", 1.0
      );

      const pts = history.slice(-64);
      if (pts.length >= 2) {
        const tMin = pts[0].t;
        const tMax = Math.max(tMin + 1, pts[pts.length - 1].t);
        const tToX = (t) => -2.32 + ((t - tMin) / (tMax - tMin)) * 4.64;

        for (const ch of channels) {
          for (let i = 0; i < pts.length - 1; i++) {
            const p0 = pts[i];
            const p1 = pts[i + 1];
            const x0 = tToX(p0.t);
            const x1 = tToX(p1.t);
            const z0 = pToZ(p0[ch.key]);
            const z1 = pToZ(p1[ch.key]);
            pushQuad(
              prims, cam, pp,
              [[x0, ch.y, zZero], [x1, ch.y, zZero], [x1, ch.y, z1], [x0, ch.y, z0]],
              shadeRgba(ch.color, 0.95, 0.34),
              null, 0, -ch.y * 0.01
            );
            pushLine(prims, cam, pp, [x0, ch.y, z0], [x1, ch.y, z1], ch.color, 2.0, null, -0.04);
          }

          // Latest front-edge pin + hover target
          const last = pts[pts.length - 1];
          const lx = tToX(last.t);
          const lz = pToZ(last[ch.key]);
          const sp = pushSphere(prims, cam, pp, { x: lx, y: ch.y, z: lz, rPx: 4.5, color: ch.color, glowColor: ch.color, depthBias: -0.1 });
          newHits.push({
            sx: sp.sx, sy: sp.sy, r: 16,
            title: ch.name, badge: `${Math.round(last[ch.key])} W`, color: ch.color,
            lines: [`t = ${last.t} ms`, `Current: ${fmtW(last[ch.key])}`, `Samples: ${pts.length} (window ${tMin}–${tMax} ms)`],
          });
          // Lane label on left
          const lpt = cam.project(-2.35, ch.y, zZero + 0.05, pp.cx, pp.cy, pp.scale);
          prims.push({ depth: lpt.depth - 0.15, draw: (c) => {
            c.font = "700 9px ui-monospace, Consolas, monospace";
            c.fillStyle = shadeRgba(ch.color, 1.25, 0.96);
            c.textAlign = "right";
            c.fillText(ch.name, lpt.x - 4, lpt.y + 3);
          }});
        }

        // Time stamp labels
        const tx0 = cam.project(-2.32, -1.78, zZero, pp.cx, pp.cy, pp.scale);
        const tx1 = cam.project(2.32, -1.78, zZero, pp.cx, pp.cy, pp.scale);
        prims.push({ depth: tx0.depth - 0.2, draw: (c) => { c.font = "600 9px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "left"; c.fillText(`${tMin} ms`, tx0.x, tx0.y + 12); } });
        prims.push({ depth: tx1.depth - 0.2, draw: (c) => { c.font = "600 9px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "right"; c.fillText(`${tMax} ms`, tx1.x, tx1.y + 12); } });
      } else {
        ctx.fillStyle = "#94a3b8";
        ctx.font = "12px system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Waiting for live simulation samples…", W * 0.5, H * 0.5);
      }

      flushPrims(prims, ctx);
      hits = newHits;
    }

    return {
      setHistory(arr) {
        history = Array.isArray(arr) ? arr : [];
        render();
      },
      resetCam() {
        cam.autoOrbit = false;
        cam.setAngles(cam.defaults.yaw, cam.defaults.pitch, cam.defaults.zoom);
      },
      isAutoOrbit() { return cam.autoOrbit; },
      stepFrame(dtSec) {
        if (cam.stepAuto(dtSec)) render();
      },
      render,
    };
  }

  // ============================================================================
  // SCENE 3: 3D OS-Thread Hierarchy, Context Cone & PROT_READ Shared Memory
  // ============================================================================
  function createAgentTree3D(canvas, tooltipEl) {
    let overview = null;
    let armId = "C_hybrid_shm";
    let metricKey = "peak";
    let hits = [];
    let lastTime = performance.now() * 0.001;

    const cam = new OrbitCamera(canvas, { yaw: -0.45, pitch: 0.36, zoom: 1.0, camDist: 7.4, focal: 7.4, autoOrbit: false }, () => render(lastTime));
    attachHover(canvas, tooltipEl, cam, () => hits);

    const presets = {
      iso: [-0.45, 0.36, 1.0],
      front: [0.0, 0.14, 1.05],
      top: [0.0, 1.28, 0.94],
    };

    const TREE_POS = {
      "Agent-A-Monolith": [0.0, 0.0, 0.25],
      "Neon-Master-Orchestrator": [0.0, 0.0, 1.38],
      "Lead-Requirements": [-1.85, 0.35, 0.62],
      "Lead-Architecture": [-0.62, 0.35, 0.62],
      "Lead-Development": [0.62, 0.35, 0.62],
      "Lead-QA-Verification": [1.85, 0.35, 0.62],
      "Arch-Application": [-1.62, -0.18, -0.14],
      "Arch-Controller": [0.0, -0.18, -0.14],
      "Arch-Driver": [1.62, -0.18, -0.14],
      "Worker-App-Core": [-2.05, -0.62, -0.82],
      "Worker-App-Rules": [-1.18, -0.62, -0.82],
      "Worker-Ctrl-Router": [-0.42, -0.62, -0.82],
      "Worker-Ctrl-Watchdog": [0.42, -0.62, -0.82],
      "Worker-Drv-BusHAL": [1.18, -0.62, -0.82],
      "Worker-Drv-FaultSim": [2.05, -0.62, -0.82],
    };

    function aggregateNodes(rows, arm) {
      const map = new Map();
      for (const r of rows) {
        if (r.architecture_arm !== arm) continue;
        const id = r.agent_id;
        if (!map.has(id)) {
          map.set(id, {
            id,
            depth: r.tree_depth,
            model: r.model,
            invocations: 0,
            maxPeak: 0,
            sumTotal: 0,
            sumUncachedOut: 0,
            sumIpc: 0,
            sumAssump: 0,
            shmTokens: 0,
            parents: new Set(),
          });
        }
        const n = map.get(id);
        n.invocations += 1;
        n.maxPeak = Math.max(n.maxPeak, Number(r.peak_context_window_tokens || 0));
        n.sumTotal += Number(r.total_tokens || 0);
        n.sumUncachedOut += Number(r.uncached_plus_output_tokens || 0);
        n.sumIpc += Number(r.ipc_payload_tokens || 0);
        n.sumAssump += Number(r.missing_context_events || 0);
        n.shmTokens = Math.max(n.shmTokens, Number(r.shm_icd_tokens || 0));
        if (r.parent_agent_id) n.parents.add(r.parent_agent_id);
      }
      return map;
    }

    function render(nowSec) {
      const tSec = typeof nowSec === "number" ? nowSec : performance.now() * 0.001;
      lastTime = tSec;
      const sc = syncCanvas(canvas, 390);
      if (!sc) return;
      const { ctx, W, H } = sc;

      const accent = armId === "B_strict_tree" ? [239, 68, 68] : armId === "A_flat" ? [56, 189, 248] : [16, 185, 129];
      paintStageBg(ctx, W, H, accent);

      const pp = { cx: W * 0.54, cy: H * 0.56, scale: Math.min(W, H) * 0.205 };
      const prims = [];
      const newHits = [];

      if (!overview || !Array.isArray(overview.raw_trace_events)) return;
      const nodeMap = aggregateNodes(overview.raw_trace_events, armId);

      // Metric sizing function
      const valOf = (n) => metricKey === "total" ? n.sumTotal : metricKey === "assumptions" ? n.sumAssump : n.maxPeak;
      let maxVal = 1;
      for (const n of nodeMap.values()) maxVal = Math.max(maxVal, valOf(n));
      const radOf = (n) => {
        const frac = clamp(valOf(n) / maxVal, 0, 1);
        return 7.5 + Math.sqrt(frac) * 18.5;
      };

      // Subtle depth rings / reference planes
      if (armId !== "A_flat") {
        const depthPlanes = [
          { z: 1.38, label: "d=0 · Kernel" },
          { z: 0.62, label: "d=1 · Leads" },
          { z: -0.14, label: "d=2 · Archs" },
          { z: -0.82, label: "d=3 · Leaves" },
        ];
        for (const dp of depthPlanes) {
          pushLine(prims, cam, pp, [-2.52, 0.9, dp.z], [2.4, 0.9, dp.z], "rgba(100,116,139,0.22)", 0.8, [3, 4]);
          const pt = cam.project(-2.58, 0.9, dp.z, pp.cx, pp.cy, pp.scale);
          prims.push({ depth: -10.0, draw: (c) => { c.font = "600 8.8px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "right"; c.fillText(dp.label, Math.max(76, pt.x - 4), pt.y + 3); } });
        }
      }

      if (armId === "A_flat") {
        // Monolith pedestal + 3 integrated layers in one shared context
        pushQuad(prims, cam, pp, [[-2.0, -0.95, -0.85], [2.0, -0.95, -0.85], [2.0, 0.95, -0.85], [-2.0, 0.95, -0.85]], "rgba(56,189,248,0.10)", "rgba(56,189,248,0.45)", 1.1);
        const mono = nodeMap.get("Agent-A-Monolith");
        if (mono) {
          const sp = pushSphere(prims, cam, pp, { x: 0, y: 0, z: 0.35, rPx: 34, color: "#0ea5e9", glowColor: "#38bdf8", label: "Agent-A-Monolith (d=0)", sublabel: `peak ${fmtInt(mono.maxPeak)} · ${mono.sumAssump} assump.` });
          newHits.push({ sx: sp.sx, sy: sp.sy, r: 34, title: mono.id, badge: "d=0 · 1 Agent", color: "#38bdf8", lines: [`Peak Window: ${fmtInt(mono.maxPeak)} tok`, `Total Tokens: ${fmtInt(mono.sumTotal)}`, `Uncached+Out: ${fmtInt(mono.sumUncachedOut)}`, `Assumptions: ${mono.sumAssump}`, `Result: 30/30 (r=0)`] });
          for (const [lx, lbl] of [[-1.35, "App"], [0, "Ctrl"], [1.35, "Driver"]]) {
            pushBox(prims, cam, pp, { x: lx, y: 0, z0: -0.85, wx: 0.95, wy: 0.72, hz: 0.24, color: "#0284c7", alpha: 0.72 });
            pushLine(prims, cam, pp, [0, 0, 0.15], [lx, 0, -0.60], "#38bdf8", 1.8);
            const pt = cam.project(lx, 0, -0.45, pp.cx, pp.cy, pp.scale);
            prims.push({ depth: pt.depth - 0.15, draw: (c) => pushTextPill(c, `${lbl} Layer`, "shared ctx", pt.x, pt.y, "#38bdf8", false) });
          }
        }
      } else {
        // Arm B Isolation Walls vs Arm C PROT_READ Shared-Memory Slab
        if (armId === "B_strict_tree") {
          for (const wx of [-0.80, 0.80]) {
            pushQuad(prims, cam, pp, [[wx, -1.05, -1.08], [wx, 0.75, -1.08], [wx, 0.75, 0.22], [wx, -1.05, 0.22]], "rgba(239,68,68,0.13)", "rgba(248,113,113,0.72)", 1.3);
          }
          // Pulsing fracture arcs between leaf siblings
          const pulse = 0.55 + 0.45 * Math.sin(tSec * 5.0);
          pushLine(prims, cam, pp, TREE_POS["Worker-Drv-BusHAL"], TREE_POS["Worker-Drv-FaultSim"], `rgba(255,90,95,${pulse})`, 3.0);
          const fDrv = cam.project(1.615, -0.62, -1.08, pp.cx, pp.cy, pp.scale);
          prims.push({ depth: fDrv.depth - 0.25, draw: (c) => pushTextPill(c, "28 HAL Mismatches", "BusHAL ↔ FaultSim", fDrv.x, fDrv.y + 8, "#ef4444", false) });
          pushLine(prims, cam, pp, TREE_POS["Worker-App-Core"], TREE_POS["Worker-App-Rules"], `rgba(251,146,60,${pulse})`, 2.2);
        } else {
          // Arm C glowing PROT_READ Shared-Memory Slab (icd_types.py)
          pushBox(prims, cam, pp, { x: 0, y: -0.45, z0: -1.42, wx: 4.55, wy: 1.15, hz: 0.11, color: "#10b981", alpha: 0.58, stroke: "#6ee7b7", lineWidth: 1.3 });
          const shmPt = cam.project(0, -1.02, -1.35, pp.cx, pp.cy, pp.scale);
          prims.push({ depth: shmPt.depth - 0.3, draw: (c) => pushTextPill(c, "PROT_READ SHM · icd_types.py (608L · 4,775 tok)", "SHA-256: c089b45ac431… · 4/4 immutable", shmPt.x, shmPt.y + 12, "#10b981", false) });
          // Vertical mmap zero-copy beams into d=2 and d=3 nodes
          for (const n of nodeMap.values()) {
            const p = TREE_POS[n.id];
            if (p && n.depth >= 2) {
              pushLine(prims, cam, pp, [p[0], -0.45, -1.31], [p[0], p[1], p[2]], "rgba(52,211,153,0.45)", 1.25, [3, 3]);
              const frac = (tSec * 0.52 + (p[0] + 2.5) * 0.17) % 1;
              pushParticle(prims, cam, pp, [p[0], -0.45 + frac * (p[1] + 0.45), -1.31 + frac * (p[2] + 1.31)], "#34d399", 2.0);
            }
          }
        }

        // Draw parent-child IPC edges
        const edgeCol = armId === "B_strict_tree" ? "rgba(251,146,60,0.58)" : "rgba(56,189,248,0.52)";
        for (const n of nodeMap.values()) {
          const cp = TREE_POS[n.id];
          if (!cp) continue;
          for (const pid of n.parents) {
            const pp3 = TREE_POS[pid];
            if (pp3) pushLine(prims, cam, pp, pp3, cp, edgeCol, 1.35);
          }
        }

        // Draw all nodes
        for (const n of nodeMap.values()) {
          const p = TREE_POS[n.id];
          if (!p) continue;
          const col = n.depth === 0 ? "#a78bfa" : n.depth === 1 ? "#38bdf8" : n.depth === 2 ? (armId === "B_strict_tree" ? "#f97316" : "#10b981") : (armId === "B_strict_tree" ? "#ef4444" : "#34d399");
          const shortName = n.id.replace("Neon-Master-Orchestrator", "Root Scheduler").replace("Worker-", "W-").replace("Lead-", "L-").replace("Arch-", "A-");
          const r = radOf(n);
          const sp = pushSphere(prims, cam, pp, {
            x: p[0], y: p[1], z: p[2], rPx: r, color: col, glowColor: col,
            label: n.depth <= 1 || r > 15 ? shortName : "",
            sublabel: n.depth === 0 ? `${n.invocations} calls` : "",
          });
          newHits.push({
            sx: sp.sx, sy: sp.sy, r: Math.max(10, r),
            title: n.id, badge: `d=${n.depth} · ${n.invocations}×`, color: col,
            lines: [
              `Model: ${n.model}`,
              `Peak Window: ${fmtInt(n.maxPeak)} tok`,
              `Total Tokens: ${fmtInt(n.sumTotal)}`,
              `IPC Payload: ${fmtInt(n.sumIpc)} tok`,
              `SHM ICD Mount: ${fmtInt(n.shmTokens)} tok`,
              `Assumptions: ${n.sumAssump}`,
            ],
          });
        }
      }

      flushPrims(prims, ctx);
      hits = newHits;
    }

    return {
      setOverview(ov, nextArm, nextMetric) {
        overview = ov;
        if (nextArm) armId = nextArm;
        if (nextMetric) metricKey = nextMetric;
        render(lastTime);
      },
      setPreset(name) {
        const p = presets[name];
        if (p) cam.setAngles(p[0], p[1], p[2]);
      },
      toggleAutoOrbit() {
        cam.autoOrbit = !cam.autoOrbit;
        return cam.autoOrbit;
      },
      stepFrame(dtSec, nowSec) {
        cam.stepAuto(dtSec);
        render(nowSec);
      },
      render,
    };
  }

  // ============================================================================
  // SCENE 4: 3D Repair-Convergence & Compiler-Fracture State Space (r = 0..3)
  // ============================================================================
  function createParetoTrajectory3D(canvas, tooltipEl) {
    let overview = null;
    let metricMode = "isolated";
    let hits = [];
    const cam = new OrbitCamera(canvas, { yaw: -0.62, pitch: 0.38, zoom: 1.0, camDist: 7.4, focal: 7.4, autoOrbit: false }, render);
    attachHover(canvas, tooltipEl, cam, () => hits);

    const presets = {
      iso: [-0.62, 0.38, 1.0],
      tokens: [0.0, 0.14, 1.04],
      rounds: [-1.57, 0.16, 1.02],
    };

    function computeWaypoints(ov, mode) {
      const armsMeta = [
        { id: "A_flat", label: "Arm A · Flat", color: "#38bdf8", snapKeys: ["first_pass"] },
        { id: "B_strict_tree", label: "Arm B · Strict", color: "#ef4444", snapKeys: ["first_pass", "repair_round_1", "repair_round_2", "repair_round_3"] },
        { id: "C_hybrid_shm", label: "Arm C · SHM", color: "#10b981", snapKeys: ["first_pass", "repair_round_1", "repair_round_2"] },
      ];
      const rows = ov.raw_trace_events || [];
      const out = [];
      let maxTok = 1;
      for (const a of armsMeta) {
        const snaps = ov.evaluation_details.arms[a.id].snapshots;
        const pts = [];
        a.snapKeys.forEach((sk, r) => {
          const s = snaps[sk];
          if (!s) return;
          const cumTok = rows
            .filter((ev) => ev.architecture_arm === a.id && ev.repair_iteration <= r && (mode === "fulltree" || a.id === "A_flat" || ev.tree_depth > 0))
            .reduce((acc, ev) => acc + Number(ev.total_tokens || 0), 0);
          maxTok = Math.max(maxTok, cumTok);
          pts.push({
            r,
            snapKey: sk,
            cumTok,
            passRate: Number(s.pass_rate_pct || 0),
            passed: Number(s.passed_tests || 0),
            traps: Number(s.trap_score || 0),
            mypy: Number(s.mypy_errors || 0),
            iface: Number(s.interface_mismatch_count || 0),
          });
        });
        out.push({ ...a, pts });
      }
      return { arms: out, maxTok };
    }

    function render() {
      const sc = syncCanvas(canvas, 390);
      if (!sc) return;
      const { ctx, W, H } = sc;
      paintStageBg(ctx, W, H, [16, 185, 129]);

      const pp = { cx: W * 0.50, cy: H * 0.55, scale: Math.min(W, H) * 0.235 };
      const prims = [];
      const newHits = [];
      if (!overview || !overview.evaluation_details) return;

      const { arms, maxTok } = computeWaypoints(overview, metricMode);
      const tokMaxM = Math.ceil((maxTok / 1e6) * 2) / 2;
      const xOf = (tok) => -2.0 + (tok / (tokMaxM * 1e6)) * 4.0;
      const yOf = (r) => -1.35 + (r / 3.0) * 2.7;
      const zOf = (pct) => -1.0 + (pct / 100.0) * 2.0;

      // Floor plane (0% Pass Rate) + grid
      pushQuad(prims, cam, pp, [[-2.0, -1.35, -1.0], [2.0, -1.35, -1.0], [2.0, 1.35, -1.0], [-2.0, 1.35, -1.0]], "rgba(15,23,42,0.52)", "rgba(100,116,139,0.45)", 0.9);
      for (let r = 0; r <= 3; r++) {
        const y = yOf(r);
        pushLine(prims, cam, pp, [-2.0, y, -1.0], [2.0, y, -1.0], "rgba(100,116,139,0.25)", 0.8);
        const lp = cam.project(-2.15, y, -1.0, pp.cx, pp.cy, pp.scale);
        prims.push({ depth: lp.depth - 0.1, draw: (c) => { c.font = "600 9px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "right"; c.fillText(`r=${r}`, lp.x, lp.y + 3); } });
      }
      const steps = 4;
      for (let i = 0; i <= steps; i++) {
        const tokM = (tokMaxM * i) / steps;
        const x = -2.0 + (i / steps) * 4.0;
        pushLine(prims, cam, pp, [x, -1.35, -1.0], [x, 1.35, -1.0], "rgba(100,116,139,0.22)", 0.8);
        const lp = cam.project(x, -1.48, -1.0, pp.cx, pp.cy, pp.scale);
        prims.push({ depth: lp.depth - 0.1, draw: (c) => { c.font = "600 9px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "center"; c.fillText(`${tokM.toFixed(1)}M`, lp.x, lp.y + 11); } });
      }

      // Translucent emerald 100% Convergence Target Plane
      pushQuad(prims, cam, pp, [[-2.0, -1.35, 1.0], [2.0, -1.35, 1.0], [2.0, 1.35, 1.0], [-2.0, 1.35, 1.0]], "rgba(16,185,129,0.08)", "rgba(52,211,153,0.52)", 1.0);
      const t100 = cam.project(2.0, 1.35, 1.0, pp.cx, pp.cy, pp.scale);
      prims.push({ depth: t100.depth - 0.2, draw: (c) => pushTextPill(c, "100% PASS TARGET", "", t100.x, t100.y - 8, "#10b981", true) });

      // Back vertical axis for Pass Rate
      for (const pct of [0, 50, 100]) {
        const z = zOf(pct);
        pushLine(prims, cam, pp, [-2.0, 1.35, z], [2.0, 1.35, z], "rgba(100,116,139,0.18)", 0.8, [3, 3]);
        const lp = cam.project(-2.12, 1.35, z, pp.cx, pp.cy, pp.scale);
        prims.push({ depth: lp.depth - 0.1, draw: (c) => { c.font = "600 9px ui-monospace, monospace"; c.fillStyle = "#94a3b8"; c.textAlign = "right"; c.fillText(`${pct}%`, lp.x, lp.y + 3); } });
      }

      // Trajectories & mypy fracture columns
      for (const a of arms) {
        for (let i = 0; i < a.pts.length - 1; i++) {
          const p0 = a.pts[i];
          const p1 = a.pts[i + 1];
          pushLine(prims, cam, pp, [xOf(p0.cumTok), yOf(p0.r), zOf(p0.passRate)], [xOf(p1.cumTok), yOf(p1.r), zOf(p1.passRate)], a.color, 2.8, null, -0.05);
        }
        for (const p of a.pts) {
          const x = xOf(p.cumTok);
          const y = yOf(p.r);
          const z = zOf(p.passRate);

          // Drop guide to floor
          pushLine(prims, cam, pp, [x, y, -1.0], [x, y, z], shadeRgba(a.color, 1.0, 0.25), 0.9, [2, 3]);

          // Crimson mypy --strict error bar (vertical spike proportional to error count, max 40)
          if (p.mypy > 0) {
            const hErr = (clamp(p.mypy, 0, 45) / 45) * 1.45;
            pushBox(prims, cam, pp, { x, y, z0: z, wx: 0.12, wy: 0.12, hz: hErr, color: "#ef4444", alpha: 0.72, stroke: "#fca5a5", lineWidth: 0.8 });
            const ep = cam.project(x, y, z + hErr + 0.08, pp.cx, pp.cy, pp.scale);
            prims.push({ depth: ep.depth - 0.18, draw: (c) => pushTextPill(c, `${p.mypy} mypy`, "", ep.x, ep.y, "#ef4444", false) });
          }

          const sp = pushSphere(prims, cam, pp, {
            x, y, z, rPx: 7.5, color: a.color, glowColor: a.color,
            label: "",
          });
          if (a.id === "A_flat" || p.r === a.pts.length - 1) {
            const lbl = `${a.id.split("_")[0]} r=${p.r} (${p.passed}/30)`;
            const dy = p.mypy > 0 ? 18 : -16;
            prims.push({ depth: -9.5, draw: (c) => pushTextPill(c, lbl, "", sp.sx, sp.sy + dy, a.color, false) });
          }
          newHits.push({
            sx: sp.sx, sy: sp.sy, r: 14,
            title: `${a.label} · r=${p.r}`, badge: `${p.passed}/30 (${p.passRate}%)`, color: a.color,
            lines: [
              `Cum. Tokens (${metricMode}): ${fmtInt(p.cumTok)}`,
              `Traps Solved: ${p.traps}/5`,
              `mypy --strict Errors: ${p.mypy}`,
              `Interface Mismatches: ${p.iface}`,
            ],
          });
        }
      }

      flushPrims(prims, ctx);
      hits = newHits;

      ctx.save();
      ctx.font = "600 9.5px ui-monospace, Consolas, monospace";
      ctx.fillStyle = "rgba(148,163,184,0.85)";
      ctx.fillText(`X: Cum. Tokens (${metricMode === "fulltree" ? "Full Tree" : "Isolated Subagents"})  ·  Y: Repair Round  ·  Z: Golden Pass-Rate`, 12, H - 10);
      ctx.restore();
    }

    return {
      setOverview(ov, nextMode) {
        overview = ov;
        if (nextMode) metricMode = nextMode;
        render();
      },
      setPreset(name) {
        const p = presets[name];
        if (p) cam.setAngles(p[0], p[1], p[2]);
      },
      toggleAutoOrbit() {
        cam.autoOrbit = !cam.autoOrbit;
        return cam.autoOrbit;
      },
      stepFrame(dtSec) {
        if (cam.stepAuto(dtSec)) render();
      },
      render,
    };
  }

  window.SEHGViz3D = {
    createArchStack3D,
    createPowerWaterfall3D,
    createAgentTree3D,
    createParetoTrajectory3D,
  };
})();

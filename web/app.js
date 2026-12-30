(() => {
  "use strict";

  const STATE_COLORS = {
    idle: "#1f2937",
    movement: "#334155",
    startup: "#22d3ee",
    active: "#ef4444",
    recovery: "#3b82f6",
    cancelable: "#c084fc",
    hitstun: "#f59e0b",
    blockstun: "#60a5fa",
    hitstop: "#fde047",
    invuln: "#e2e8f0",
    armor: "#a78bfa",
    throw: "#e879f9",
    superflash: "#facc15",
    unknown: "#475569",
  };

  const BOX_COLORS = {
    hit: { stroke: "#ef4444", fill: "rgba(239, 68, 68, 0.28)" },
    hurt: { stroke: "#38bdf8", fill: "rgba(56, 189, 248, 0.16)" },
    push: { stroke: "#fbbf24", fill: "rgba(251, 191, 36, 0.10)" },
    throw: { stroke: "#e879f9", fill: "rgba(232, 121, 249, 0.26)" },
  };

  const state = {
    snapshot: null,
    profile: null,
    filter: "required",
    showBoxes: false,
    layers: { hit: true, hurt: true, push: true, throw: true },
    compact: false,
    obs: false,
    meterLayout: null,
  };

  const $ = (id) => document.getElementById(id);

  // URL param support for OBS Browser Source
  const params = new URLSearchParams(window.location.search);
  if (params.get("transparent") === "1") {
    state.obs = true;
    document.body.classList.add("transparent");
    $("btn-obs").classList.add("active");
  }
  if (params.get("compact") === "1") {
    state.compact = true;
    $("app").classList.add("compact");
    $("btn-compact").classList.add("active");
  }
  if (params.get("boxes") === "1") {
    state.showBoxes = true;
    $("hitbox-panel").classList.remove("hidden");
    $("btn-hitbox").classList.add("active");
  }

  function formatAdv(adv) {
    if (adv === null || adv === undefined) return "—";
    return adv > 0 ? `+${adv}` : `${adv}`;
  }

  function advClass(adv) {
    if (adv === null || adv === undefined) return "";
    if (adv > 0) return "plus";
    if (adv < 0) return "minus";
    return "even";
  }

  // Iconic color-coded emblems for all 52 UMvC3 characters (0-51).
  // Users can also drop custom PNG portraits in web/icons/<id>.png to override.
  const CHAR_EMBLEMS = {
    0: ["CD", "#475569", "#1e293b"],
    1: ["RY", "#f8fafc", "#dc2626"],
    2: ["CL", "#2563eb", "#facc15"],
    3: ["AK", "#7f1d1d", "#ea580c"],
    4: ["CH", "#166534", "#57534e"],
    5: ["WK", "#111827", "#dc2626"],
    6: ["VJ", "#ec4899", "#facc15"],
    7: ["DN", "#b91c1c", "#374151"],
    8: ["TR", "#7e22ce", "#facc15"],
    9: ["FW", "#2563eb", "#92400e"],
    10: ["SP", "#15803d", "#64748b"],
    11: ["AR", "#cbd5e1", "#1d4ed8"],
    12: ["AM", "#f8fafc", "#dc2626"],
    13: ["ZR", "#dc2626", "#facc15"],
    14: ["TB", "#ca8a04", "#991b1b"],
    15: ["MO", "#16a34a", "#581c87"],
    16: ["HK", "#0284c7", "#a855f7"],
    17: ["FE", "#60a5fa", "#f8fafc"],
    18: ["CV", "#b91c1c", "#1f2937"],
    19: ["HG", "#92400e", "#374151"],
    20: ["JL", "#0284c7", "#1e3a8a"],
    21: ["SH", "#dc2626", "#1e3a8a"],
    22: ["VG", "#1d4ed8", "#0f172a"],
    23: ["PW", "#1d4ed8", "#dc2626"],
    24: ["FB", "#b91c1c", "#f59e0b"],
    25: ["NM", "#3f3f46", "#16a34a"],
    26: ["SM", "#dc2626", "#1d4ed8"],
    27: ["CA", "#1d4ed8", "#dc2626"],
    28: ["WV", "#facc15", "#1d4ed8"],
    29: ["MG", "#991b1b", "#7e22ce"],
    30: ["HL", "#16a34a", "#6b21a8"],
    31: ["SL", "#22c55e", "#7c3aed"],
    32: ["TM", "#ea580c", "#1e3a8a"],
    33: ["IM", "#dc2626", "#facc15"],
    34: ["TH", "#475569", "#dc2626"],
    35: ["DD", "#15803d", "#64748b"],
    36: ["PH", "#ea580c", "#facc15"],
    37: ["SG", "#16a34a", "#14532d"],
    38: ["MD", "#7e22ce", "#facc15"],
    39: ["DM", "#ea580c", "#581c87"],
    40: ["DP", "#dc2626", "#111827"],
    41: ["ST", "#f8fafc", "#334155"],
    42: ["SS", "#1d4ed8", "#ea580c"],
    43: ["SN", "#6d28d9", "#ef4444"],
    44: ["X2", "#1f2937", "#facc15"],
    45: ["NV", "#1d4ed8", "#facc15"],
    46: ["RR", "#92400e", "#ea580c"],
    47: ["GR", "#f97316", "#111827"],
    48: ["IF", "#16a34a", "#facc15"],
    49: ["DS", "#b91c1c", "#d97706"],
    50: ["HE", "#6d28d9", "#1e293b"],
    51: ["GL", "#7e22ce", "#2563eb"],
  };
  const customIconMissing = new Set();

  function updateCharIcon(prefix, charId, charName) {
    const el = $(`${prefix}-icon`);
    if (!charName || ["—", "Unknown", "Waiting…", "Uncalibrated", "Menu / Lobby"].includes(charName)) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden");
    if (el.dataset.charId === String(charId)) return;
    el.dataset.charId = String(charId);

    const emblem = CHAR_EMBLEMS[charId] || [charName.slice(0, 2).toUpperCase(), "#475569", "#0f172a"];
    el.style.background = `linear-gradient(135deg, ${emblem[1]}, ${emblem[2]})`;
    el.textContent = emblem[0];
    el.title = `${charName} (#${charId})`;

    if (!customIconMissing.has(charId)) {
      const img = new Image();
      img.alt = charName;
      img.onload = () => {
        if (el.dataset.charId === String(charId)) {
          el.textContent = "";
          el.appendChild(img);
        }
      };
      img.onerror = () => customIconMissing.add(charId);
      img.src = `/icons/${charId}.png`;
    }
  }

  function updateFighterCard(prefix, f) {
    $(`${prefix}-char`).textContent = f.character_name || "—";
    updateCharIcon(prefix, f.character_id, f.character_name);
    const wikiEl = $(`${prefix}-wiki`);
    if (f.character_name && !f.character_name.startsWith("Char #") && !["Unknown", "Waiting…", "Uncalibrated", "Menu / Lobby"].includes(f.character_name)) {
      const cleanName = f.character_name.replace(" (Demo)", "").trim().replaceAll(" ", "_");
      wikiEl.href = `https://wiki.supercombo.gg/w/UMVC3/${encodeURIComponent(cleanName)}`;
      wikiEl.classList.remove("hidden");
    } else {
      wikiEl.classList.add("hidden");
    }
    const chip = $(`${prefix}-state`);
    chip.textContent = f.current_kind.toUpperCase();
    chip.className = `state-chip ${f.current_kind}`;

    const flagsEl = $(`${prefix}-flags`);
    const flags = [];
    if (f.hitstop_frames > 0) flags.push(`STOP ${f.hitstop_frames}`);
    if (f.pushblock_active) flags.push("PB");
    if (f.xfactor_level > 0) flags.push(`XF${f.xfactor_level}`);
    if (f.assist_active) flags.push("AST");
    flagsEl.innerHTML = flags.map((fl) => `<span class="flag-chip">${fl}</span>`).join("");

    const advBox = $(`${prefix}-adv-box`);
    advBox.className = `adv-box ${advClass(f.advantage)}`;
    $(`${prefix}-adv`).textContent = formatAdv(f.advantage);
    const meta = f.advantage_source === "estimated" ? `${f.outcome} · est` : f.outcome;
    const rawNote =
      f.raw_advantage !== null && f.raw_advantage !== undefined && f.raw_advantage !== f.advantage
        ? ` (raw ${formatAdv(f.raw_advantage)})`
        : "";
    $(`${prefix}-outcome`).textContent = `${meta}${rawNote}`;

    $(`${prefix}-startup`).textContent = f.startup !== null && f.startup !== undefined ? `${f.startup}F` : "—";
    $(`${prefix}-active`).textContent = `${f.active}F`;
    $(`${prefix}-recovery`).textContent = `${f.recovery}F`;
    $(`${prefix}-total`).textContent = `${f.total}F`;
    $(`${prefix}-move-hex`).textContent = f.move_id_hex;
    $(`${prefix}-move-name`).textContent = f.move_name;

    let stunText = "0F";
    if (f.hitstun_remaining > 0 || f.hitstun_total > 0) {
      stunText = `HIT ${f.hitstun_remaining}/${f.hitstun_total}F`;
    } else if (f.blockstun_remaining > 0 || f.blockstun_total > 0) {
      stunText = `BLK ${f.blockstun_remaining}/${f.blockstun_total}F`;
    }
    $(`${prefix}-stun`).textContent = stunText;
    $(`${prefix}-gap`).textContent = f.gap !== null && f.gap !== undefined ? `GAP ${f.gap}F` : "";

    const pct = Math.round((f.hsd_factor ?? 1) * 100);
    $(`${prefix}-hsd-fill`).style.width = `${pct}%`;
    $(`${prefix}-hsd-src`).textContent = f.hsd_source === "memory" ? "MEM" : "EST";
    $(`${prefix}-hsd-text`).textContent = `${pct}% · ${f.hsd_stage} · ${f.combo_hits} hits (${(f.combo_timer_frames / 60).toFixed(1)}s)`;
  }

  function renderFrameMeter(snap) {
    const canvas = $("meter-canvas");
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const cssW = Math.max(320, Math.floor(rect.width));
    const cssH = Math.max(76, Math.floor(rect.height));
    if (canvas.width !== cssW * dpr || canvas.height !== cssH * dpr) {
      canvas.width = cssW * dpr;
      canvas.height = cssH * dpr;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const maxCells = 72;
    const labelW = 30;
    const padX = 8;
    const padY = 10;
    const trackW = cssW - labelW - padX * 2;
    const cellW = trackW / maxCells;
    const rowH = 26;
    const gapY = 12;

    state.meterLayout = { labelW, padX, padY, cellW, rowH, gapY, maxCells, p1: snap.p1.timeline, p2: snap.p2.timeline };

    const rows = [
      { label: "P1", color: "#38bdf8", y: padY, samples: snap.p1.timeline },
      { label: "P2", color: "#fb7185", y: padY + rowH + gapY, samples: snap.p2.timeline },
    ];

    // Grid lines every 10 frames
    ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
    ctx.lineWidth = 1;
    for (let i = 0; i <= maxCells; i += 10) {
      const gx = Math.floor(labelW + padX + i * cellW) + 0.5;
      ctx.beginPath();
      ctx.moveTo(gx, 4);
      ctx.lineTo(gx, cssH - 4);
      ctx.stroke();
    }

    for (const row of rows) {
      ctx.fillStyle = row.color;
      ctx.font = "700 11px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.textBaseline = "middle";
      ctx.fillText(row.label, 8, row.y + rowH / 2);

      const samples = row.samples.slice(-maxCells);
      const offset = maxCells - samples.length;
      for (let i = 0; i < maxCells; i++) {
        const x = labelW + padX + i * cellW;
        const sample = i >= offset ? samples[i - offset] : null;
        ctx.fillStyle = sample ? (STATE_COLORS[sample.kind] || "#475569") : "rgba(30, 41, 59, 0.45)";
        ctx.fillRect(x + 1, row.y, Math.max(1, cellW - 2), rowH);

        if (sample && sample.is_hitstop) {
          ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
          ctx.fillRect(x + 1, row.y + rowH - 6, Math.max(1, cellW - 2), 6);
        }
      }
    }
  }

  function renderHitboxes(snap) {
    if (!state.showBoxes) return;
    const canvas = $("hitbox-canvas");
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const cssW = Math.max(320, Math.floor(rect.width));
    const cssH = Math.max(180, Math.floor(rect.height));
    if (canvas.width !== cssW * dpr || canvas.height !== cssH * dpr) {
      canvas.width = cssW * dpr;
      canvas.height = cssH * dpr;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    // Stage floor, ruler ticks & center line (uniform 1:1 aspect ratio so spheres stay exact circles!)
    const floorY = cssH - 28;
    const uniformScale = Math.min(cssW / 4.4, (cssH - 50) / 2.05);
    const toScreenX = (sx) => cssW / 2 + sx * uniformScale;
    const toScreenY = (sy) => floorY - sy * uniformScale;

    ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, floorY);
    ctx.lineTo(cssW, floorY);
    ctx.stroke();

    // Subtle floor tick grid for spacing sense
    ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
    for (let u = -2.0; u <= 2.0; u += 0.5) {
      const gx = toScreenX(u);
      ctx.beginPath();
      ctx.moveTo(gx, floorY - 4);
      ctx.lineTo(gx, floorY + 4);
      ctx.stroke();
    }

    ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(cssW / 2, 8);
    ctx.lineTo(cssW / 2, floorY);
    ctx.stroke();
    ctx.setLineDash([]);

    const allBoxes = [
      ...(snap.p1.boxes || []).map((b) => ({ ...b, side: "P1" })),
      ...(snap.p2.boxes || []).map((b) => ({ ...b, side: "P2" })),
    ];

    const badge = $("box-source-badge");
    const note = $("hitbox-empty-note");
    if (snap.mode === "demo") {
      badge.textContent = "DEMO BOXES";
      badge.className = "pill pill-demo";
      note.classList.add("hidden");
    } else if (allBoxes.length > 0) {
      badge.textContent = "LIVE SPHERES";
      badge.className = "pill pill-live";
      note.classList.add("hidden");
    } else {
      badge.textContent = "UNCONFIGURED";
      badge.className = "pill pill-uncalibrated";
      note.classList.remove("hidden");
    }

    const order = ["push", "hurt", "throw", "hit"];
    for (const kind of order) {
      if (!state.layers[kind]) continue;
      const palette = BOX_COLORS[kind] || BOX_COLORS.hurt;
      for (const box of allBoxes) {
        if (box.kind !== kind) continue;
        if (box.shape === "capsule" && box.r > 0) {
          const x1 = toScreenX(box.cx);
          const y1 = toScreenY(box.cy);
          const x2 = toScreenX(box.cx2);
          const y2 = toScreenY(box.cy2);
          const pr = Math.max(2, box.r * uniformScale);
          ctx.save();
          ctx.lineCap = "round";
          // Outer stroke
          ctx.strokeStyle = palette.stroke;
          ctx.lineWidth = pr * 2 + 2;
          ctx.globalAlpha = 0.85;
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.stroke();
          // Translucent core
          ctx.strokeStyle = palette.fill;
          ctx.lineWidth = Math.max(1, pr * 2 - 2);
          ctx.globalAlpha = 1;
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.stroke();
          ctx.restore();
          ctx.fillStyle = "#ffffff";
          ctx.beginPath();
          ctx.arc(x1, y1, 1.5, 0, Math.PI * 2);
          ctx.arc(x2, y2, 1.5, 0, Math.PI * 2);
          ctx.fill();
        } else if (box.shape === "sphere" && box.r > 0) {
          const cx = toScreenX(box.cx);
          const cy = toScreenY(box.cy);
          const pr = Math.max(2, box.r * uniformScale);
          ctx.fillStyle = palette.fill;
          ctx.strokeStyle = palette.stroke;
          ctx.lineWidth = kind === "hit" ? 2 : 1.25;
          ctx.beginPath();
          ctx.arc(cx, cy, pr, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          if (kind === "hit") {
            ctx.fillStyle = palette.stroke;
            ctx.beginPath();
            ctx.arc(cx, cy, 1.8, 0, Math.PI * 2);
            ctx.fill();
          }
        } else {
          const x = toScreenX(box.x);
          const y = toScreenY(box.y + box.h);
          const w = box.w * uniformScale;
          const h = box.h * uniformScale;
          ctx.fillStyle = palette.fill;
          ctx.strokeStyle = palette.stroke;
          ctx.lineWidth = kind === "hit" ? 2 : 1.25;
          ctx.fillRect(x, y, w, h);
          ctx.strokeRect(x, y, w, h);
        }
      }
    }

    // Distance label if provided by native reader
    const hitWithDist = allBoxes.find((b) => b.kind === "hit" && b.label && b.label.startsWith("dX="));
    if (hitWithDist) {
      ctx.fillStyle = "rgba(226, 232, 240, 0.85)";
      ctx.font = "700 10px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillText(hitWithDist.label, cssW - 76, 16);
    }

    // Fighter origin markers
    for (const [side, f, col] of [["P1", snap.p1, "#38bdf8"], ["P2", snap.p2, "#fb7185"]]) {
      const ox = toScreenX(f.pos_x);
      const oy = toScreenY(f.pos_y);
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(ox, oy, 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = "700 10px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.fillText(side, ox - 7, oy + 14);
    }
  }

  async function promptRenameMove(charId, moveId, currentName, charName) {
    if (!moveId) return;
    const hex = `0x${Number(moveId).toString(16).toUpperCase().padStart(4, "0")}`;
    const suggested = currentName && !currentName.startsWith("Move 0x") ? currentName : "";
    const entered = window.prompt(
      `Label ${charName || `Char #${charId}`} move ${hex} (saved to data/moves.json):`,
      suggested
    );
    if (entered === null) return;
    const res = await fetch("/api/moves", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ character_id: Number(charId), move_id: Number(moveId), name: entered }),
    });
    const out = await res.json();
    if (!out.ok) alert(out.error || "Failed to save move name");
  }

  function renderMoveTape(history) {
    const tbody = $("tape-body");
    tbody.innerHTML = (history || [])
      .slice(0, 12)
      .map((m) => {
        const cls = advClass(m.advantage);
        const advCls = cls ? `adv-${cls}` : "";
        const sideCls = m.side === "P1" ? "side-p1" : "side-p2";
        const gap = m.gap !== null && m.gap !== undefined ? `${m.gap}F` : "—";
        const su = m.startup !== null && m.startup !== undefined ? `${m.startup}` : "—";
        return `<tr class="tape-row" data-cid="${m.character_id ?? 0}" data-mid="${m.move_id ?? 0}" data-mname="${escapeHtml(m.move_name)}" data-cname="${escapeHtml(m.character_name)}" title="Click to name this move ID">
          <td><span class="side-tag ${sideCls}">${m.side}</span></td>
          <td class="mv-col">${escapeHtml(m.move_name)}</td>
          <td>${m.move_id_hex}</td>
          <td>${su}</td>
          <td>${m.active}</td>
          <td>${m.recovery}</td>
          <td>${m.total}</td>
          <td class="${advCls}">${formatAdv(m.advantage)}</td>
          <td>${gap}</td>
          <td>${m.outcome}</td>
          <td>${escapeHtml(m.hsd_label || "—")}</td>
        </tr>`;
      })
      .join("");
    tbody.querySelectorAll("tr.tape-row").forEach((tr) => {
      tr.addEventListener("click", () => {
        promptRenameMove(tr.dataset.cid, tr.dataset.mid, tr.dataset.mname, tr.dataset.cname);
      });
    });
  }

  function escapeHtml(str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function renderSnapshot(snap) {
    state.snapshot = snap;
    const modeBadge = $("mode-badge");
    modeBadge.textContent = snap.paused ? `${snap.mode.toUpperCase()} · PAUSED` : snap.mode.toUpperCase();
    modeBadge.className = `pill pill-${snap.mode}`;
    $("profile-badge").textContent = snap.profile_verified
      ? "NATIVE v1.0.6"
      : `${snap.calibrated_fields}/${snap.total_fields} offsets`;
    $("frame-badge").textContent = `F ${snap.game_frame}`;
    const rbBadge = $("rb-badge");
    if (snap.rollback_events > 0) {
      rbBadge.textContent = `RB ${snap.rollback_events}`;
      rbBadge.classList.remove("hidden");
    } else {
      rbBadge.classList.add("hidden");
    }
    $("status-message").textContent = snap.status_message;
    const uncalBanner = $("uncal-banner");
    if (snap.mode === "uncalibrated") {
      uncalBanner.classList.remove("hidden");
      $("uncal-banner-msg").textContent = snap.status_message;
    } else {
      uncalBanner.classList.add("hidden");
    }
    $("btn-pause").textContent = snap.paused ? "Resume" : "Pause";
    $("btn-pause").classList.toggle("active", snap.paused);

    updateFighterCard("p1", snap.p1);
    updateFighterCard("p2", snap.p2);
    renderFrameMeter(snap);
    renderHitboxes(snap);
    renderMoveTape(snap.move_history);

    if (snap.hitbox_integration && snap.hitbox_integration.recommended_viewers) {
      $("viewer-list").innerHTML = snap.hitbox_integration.recommended_viewers
        .map(
          (v) => `<div class="viewer-card">
            <a href="${escapeHtml(v.url)}" target="_blank" rel="noreferrer">${escapeHtml(v.name)}</a>
            <p>${escapeHtml(v.method)}</p>
          </div>`
        )
        .join("");
    }
  }

  // Hover tooltip on frame meter
  $("meter-canvas").addEventListener("mousemove", (ev) => {
    const lay = state.meterLayout;
    const tip = $("meter-tooltip");
    if (!lay) return;
    const rect = ev.target.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const cellIdx = Math.floor((x - (lay.labelW + lay.padX)) / lay.cellW);
    let samples = null;
    let side = "";
    if (y >= lay.padY && y <= lay.padY + lay.rowH) {
      samples = lay.p1.slice(-lay.maxCells);
      side = "P1";
    } else if (y >= lay.padY + lay.rowH + lay.gapY && y <= lay.padY + lay.rowH * 2 + lay.gapY) {
      samples = lay.p2.slice(-lay.maxCells);
      side = "P2";
    }
    if (!samples || cellIdx < 0 || cellIdx >= lay.maxCells) {
      tip.classList.add("hidden");
      return;
    }
    const offset = lay.maxCells - samples.length;
    const sample = cellIdx >= offset ? samples[cellIdx - offset] : null;
    if (!sample) {
      tip.classList.add("hidden");
      return;
    }
    const hex = `0x${(sample.move_id || 0).toString(16).toUpperCase().padStart(4, "0")}`;
    tip.textContent = `${side} · ${sample.kind.toUpperCase()} · ${hex} · anim ${sample.anim_frame}`;
    tip.style.left = `${Math.min(rect.width - 240, Math.max(8, x + 10))}px`;
    tip.style.top = `${Math.max(4, y - 28)}px`;
    tip.classList.remove("hidden");
  });
  $("meter-canvas").addEventListener("mouseleave", () => $("meter-tooltip").classList.add("hidden"));

  async function postControl(action, extra = {}) {
    await fetch("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...extra }),
    });
  }

  async function loadProfile() {
    const res = await fetch("/api/profile");
    state.profile = await res.json();
    renderProfileFields();
  }

  function renderProfileFields() {
    const p = state.profile;
    if (!p) return;
    const container = $("fields-list");
    const reqSet = new Set(p.required_core_fields || []);
    const entries = Object.entries(p.fields || {}).filter(([name, f]) => {
      if (state.filter === "required") return reqSet.has(name);
      if (state.filter === "configured") return Boolean(f.base_offset);
      return true;
    });
    if (entries.length === 0) {
      container.innerHTML = `<p class="status-sub">No fields match this filter.</p>`;
      return;
    }
    container.innerHTML = entries
      .map(([name, f]) => {
        const offsets = (f.offsets || []).join(", ");
        const vtypes = ["u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64", "f32", "f64", "bool"]
          .map((t) => `<option value="${t}" ${f.value_type === t ? "selected" : ""}>${t}</option>`)
          .join("");
        return `<div class="field-row" data-field="${name}">
          <div class="field-row-top">
            <span class="field-name">${name}${reqSet.has(name) ? " *" : ""}</span>
            <label style="font-size:10px;color:#8b9bb4;display:inline-flex;gap:4px;align-items:center;">
              <input type="checkbox" class="f-verified" ${f.verified ? "checked" : ""} /> Verified
            </label>
          </div>
          <span class="field-desc">${escapeHtml(f.description || "")}</span>
          <div class="field-inputs">
            <input type="text" class="f-base" value="${escapeHtml(f.base_offset || "")}" placeholder="base 0x..." />
            <input type="text" class="f-offsets" value="${escapeHtml(offsets)}" placeholder="offsets: 0x10, 0x24" />
            <select class="f-type">${vtypes}</select>
            <button class="btn btn-sm btn-save-field">Save</button>
          </div>
        </div>`;
      })
      .join("");

    container.querySelectorAll(".btn-save-field").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const row = btn.closest(".field-row");
        const name = row.dataset.field;
        const baseRaw = row.querySelector(".f-base").value.trim();
        const offsRaw = row.querySelector(".f-offsets").value
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        const fieldData = {
          base_offset: baseRaw || null,
          offsets: offsRaw,
          value_type: row.querySelector(".f-type").value,
          verified: row.querySelector(".f-verified").checked,
          description: state.profile.fields[name].description,
        };
        const res = await fetch("/api/profile/field", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name, field: fieldData, save: true }),
        });
        const out = await res.json();
        if (out.ok) {
          state.profile = out.profile;
          btn.textContent = "Saved";
          setTimeout(() => { btn.textContent = "Save"; }, 900);
        } else {
          btn.textContent = "Err";
          alert(out.error || "Save failed");
        }
      });
    });
  }

  // Toolbar bindings
  $("btn-pause").addEventListener("click", () => postControl("toggle_pause"));
  $("btn-step").addEventListener("click", () => postControl("step"));
  $("btn-reset").addEventListener("click", () => postControl("reset"));
  $("p1-move-btn").addEventListener("click", () => {
    const f = state.snapshot && state.snapshot.p1;
    if (f) promptRenameMove(f.character_id, f.move_id, f.move_name, f.character_name);
  });
  $("p2-move-btn").addEventListener("click", () => {
    const f = state.snapshot && state.snapshot.p2;
    if (f) promptRenameMove(f.character_id, f.move_id, f.move_name, f.character_name);
  });
  $("btn-hitbox").addEventListener("click", () => {
    state.showBoxes = !state.showBoxes;
    $("hitbox-panel").classList.toggle("hidden", !state.showBoxes);
    $("btn-hitbox").classList.toggle("active", state.showBoxes);
    if (state.snapshot) renderHitboxes(state.snapshot);
  });
  $("btn-compact").addEventListener("click", () => {
    state.compact = !state.compact;
    $("app").classList.toggle("compact", state.compact);
    $("btn-compact").classList.toggle("active", state.compact);
  });
  $("btn-obs").addEventListener("click", () => {
    state.obs = !state.obs;
    document.body.classList.toggle("transparent", state.obs);
    $("btn-obs").classList.toggle("active", state.obs);
  });
  $("btn-calibrate").addEventListener("click", () => {
    const drawer = $("cal-drawer");
    const open = drawer.classList.contains("hidden");
    drawer.classList.toggle("hidden", !open);
    if (open) loadProfile();
  });
  $("btn-banner-cal").addEventListener("click", () => {
    $("cal-drawer").classList.remove("hidden");
    loadProfile();
  });
  $("btn-close-cal").addEventListener("click", () => $("cal-drawer").classList.add("hidden"));
  $("btn-guide").addEventListener("click", () => $("guide-modal").classList.remove("hidden"));
  $("btn-close-guide").addEventListener("click", () => $("guide-modal").classList.add("hidden"));
  $("guide-modal").addEventListener("click", (e) => {
    if (e.target === $("guide-modal")) $("guide-modal").classList.add("hidden");
  });

  ["hit", "hurt", "push", "throw"].forEach((layer) => {
    $(`layer-${layer}`).addEventListener("change", (e) => {
      state.layers[layer] = e.target.checked;
      if (state.snapshot) renderHitboxes(state.snapshot);
    });
  });

  document.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.filter = btn.dataset.filter;
      renderProfileFields();
    });
  });

  document.querySelectorAll("[data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => postControl("set_mode", { mode: btn.dataset.mode }));
  });

  $("btn-parse-ct").addEventListener("click", async () => {
    const xml = $("ct-xml-input").value.trim();
    if (!xml) return;
    const res = await fetch("/api/ct-import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ xml }),
    });
    const out = await res.json();
    const status = $("ct-status");
    const list = $("ct-results");
    if (!out.ok) {
      status.textContent = out.error || "Parse error";
      list.innerHTML = "";
      return;
    }
    status.textContent = `Parsed ${out.count} entry(ies)`;
    list.innerHTML = out.entries
      .map(
        (e) => `<div class="ct-entry"><strong>${escapeHtml(e.description || "Unnamed")}</strong> · ${escapeHtml(e.module || "base")} ${escapeHtml(e.base_offset || "?")} [${(e.offsets || []).join(", ")}] (${e.value_type})</div>`
      )
      .join("");
  });

  // Keyboard shortcuts
  window.addEventListener("keydown", (ev) => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) return;
    if (ev.code === "Space") { ev.preventDefault(); postControl("toggle_pause"); }
    else if (ev.key === "." || ev.key === ">") postControl("step");
    else if (ev.key.toLowerCase() === "r") postControl("reset");
    else if (ev.key.toLowerCase() === "h") $("btn-hitbox").click();
    else if (ev.key.toLowerCase() === "c") $("btn-compact").click();
    else if (ev.key.toLowerCase() === "t") $("btn-obs").click();
    else if (ev.key.toLowerCase() === "o") $("btn-calibrate").click();
    else if (ev.key === "?") $("guide-modal").classList.toggle("hidden");
    else if (ev.key === "Escape") {
      $("guide-modal").classList.add("hidden");
      $("cal-drawer").classList.add("hidden");
    }
  });

  // Start SSE stream with automatic reconnect
  function connectStream() {
    const es = new EventSource("/api/stream");
    es.onmessage = (ev) => {
      try {
        renderSnapshot(JSON.parse(ev.data));
      } catch (err) {
        console.error("Failed to parse snapshot:", err);
      }
    };
    es.onerror = () => {
      $("status-message").textContent = "Stream disconnected — retrying…";
      es.close();
      setTimeout(connectStream, 1500);
    };
  }

  window.addEventListener("resize", () => {
    if (state.snapshot) {
      renderFrameMeter(state.snapshot);
      renderHitboxes(state.snapshot);
    }
  });

  connectStream();
})();

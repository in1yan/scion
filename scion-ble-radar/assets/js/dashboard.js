"use strict";

/* Live dashboard: SSE updates -> stats, table, graph, details and radar. */
(function () {
  const $ = (id) => document.getElementById(id);
  const radar = new RadarRenderer($("radarCanvas"));

  const state = {
    devices: [],
    stats: {},
    config: { tx_power: -59, path_loss: 2.5, radar_range_m: 30 },
    filter: "ALL",
    search: "",
    selected: null,
    paused: false,
    rssi: {},          // address -> [{t, v}] (last 60 samples)
  };

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[c]);
  }
  function fmtTime(epoch) {
    if (!epoch) return "--:--:--";
    return new Date(epoch * 1000).toLocaleTimeString();
  }
  function fmtUptime(seconds) {
    const s = Math.max(0, Math.floor(Number(seconds) || 0));
    return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
  }
  function setConnection(text, kind) {
    const el = $("connectionIndicator");
    el.textContent = text;
    el.className = "pill " + (kind || "");
  }
  function setError(message) {
    const el = $("errorBanner");
    if (message) {
      el.textContent = "SCANNER: " + message;
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  }
  function num(value, fallback) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  }

  function apply(data) {
    state.devices = Array.isArray(data.devices) ? data.devices : [];
    state.stats = data.stats || {};
    state.scanner = data.scanner || {};
    state.adapter = data.adapter || "unknown";
    if (data.config) state.config = data.config;
    radar.setRange(state.config.radar_range_m);

    for (const device of state.devices) {
      const address = device.address;
      if (!address || device.rssi == null) continue;
      const series = state.rssi[address] || (state.rssi[address] = []);
      const last = series[series.length - 1];
      if (!last || last.v !== device.rssi || last.t !== device.last_seen) {
        series.push({ t: device.last_seen, v: device.rssi });
        if (series.length > 60) series.shift();
      }
    }

    const configInputs = [
      [$("txPowerInput"), state.config.tx_power],
      [$("pathLossInput"), state.config.path_loss],
      [$("rangeInput"), state.config.radar_range_m],
    ];
    for (const [input, value] of configInputs) {
      if (input && document.activeElement !== input) input.value = value;
    }

    render();
    setConnection("LIVE", "");
  }

  function renderStats() {
    const s = state.stats;
    $("stat-active").textContent = s.active_addresses || 0;
    $("stat-history").textContent = s.history_addresses || 0;
    $("stat-total").textContent = s.total_addresses_session || 0;
    $("stat-observations").textContent = s.total_observations || 0;
    $("stat-named").textContent = s.named_devices || 0;
    $("stat-unknown").textContent = s.unknown_devices || 0;
    $("stat-strongest").textContent = s.strongest_rssi == null ? "—" : s.strongest_rssi.toFixed(0);
    $("stat-average").textContent = s.average_rssi == null ? "—" : s.average_rssi.toFixed(1);

    const scanner = state.scanner || {};
    const stateText = scanner.state || "STOPPED";
    $("scannerState").textContent = "SCANNER: " + stateText;
    $("scannerState").className = "pill " + (stateText === "RUNNING" ? "" : stateText === "ERROR" ? "bad" : "warn");
    $("uptimeValue").textContent = "UPTIME " + fmtUptime(scanner.uptime_s);
    $("lastUpdate").textContent = fmtTime(state.ts);
    setError(scanner.error || (state.adapter === "off" ? "Bluetooth adapter is powered off" :
      state.adapter === "unavailable" ? "Bluetooth adapter unavailable - check BlueZ" : ""));
  }

  function renderTable() {
    const query = state.search.trim().toLowerCase();
    const filtered = state.devices.filter((d) => {
      if (query && !String(d.name).toLowerCase().includes(query) &&
          !String(d.address).toLowerCase().includes(query)) return false;
      if (state.filter !== "ALL" && d.status !== state.filter) return false;
      return true;
    });
    const sorted = filtered.slice().sort((a, b) => num(b.rssi, -999) - num(a.rssi, -999));
    const active = sorted.filter((d) => d.active);
    const inactive = sorted.filter((d) => !d.active);

    let html = "";
    function addRows(list, label) {
      if (!list.length) return;
      html += '<tr class="group"><td colspan="6">' + esc(label) + " (" + list.length + ")</td></tr>";
      for (const d of list) {
        const classes = [
          String(d.status || "UNKNOWN").toLowerCase(),
          d.active ? "" : "inactive",
          d.new ? "new-row" : "",
          state.selected === d.address ? "selected" : "",
        ].filter(Boolean).join(" ");
        html += '<tr data-address="' + esc(d.address) + '" class="' + esc(classes) + '">' +
          "<td>" + esc(d.name) + "</td>" +
          "<td>" + esc(d.address) + "</td>" +
          "<td>" + (d.rssi == null ? "—" : d.rssi.toFixed(0) + " dBm") + "</td>" +
          "<td>" + (d.distance == null ? "—" : "~" + d.distance.toFixed(2) + " m") + "</td>" +
          "<td>" + esc(fmtTime(d.last_seen)) + "</td>" +
          '<td><span class="status-' + esc(d.status) + '">' + esc(d.status) + "</span></td></tr>";
      }
    }
    addRows(active, "ACTIVE BLE ADDRESSES");
    addRows(inactive, "INACTIVE / IN HISTORY");
    if (!html) html = '<tr><td colspan="6">No devices match the current filter.</td></tr>';
    $("deviceRows").innerHTML = html;
  }

  function renderDetails() {
    let device = state.devices.find((d) => d.address === state.selected);
    if (!device) device = state.devices.find((d) => d.active && d.rssi != null);
    if (!device) {
      $("deviceDetails").textContent = "Select a device row to inspect its latest advertisement.";
      $("graphLabel").textContent = "select a device";
      return;
    }
    const adv = device.adv || {};
    $("deviceDetails").innerHTML =
      "<div>Name: <b>" + esc(device.name) + "</b></div>" +
      "<div>Address: <b>" + esc(device.address) + "</b></div>" +
      "<div>RSSI (smoothed): <b>" + (device.rssi == null ? "—" : device.rssi.toFixed(1) + " dBm") + "</b></div>" +
      "<div>Distance*: <b>" + (device.distance == null ? "—" : device.distance.toFixed(2) + " m") + "</b></div>" +
      "<div>Status: <b>" + esc(device.status) + "</b> | Active: <b>" + (device.active ? "yes" : "no") + "</b></div>" +
      "<div>First seen: <b>" + esc(fmtTime(device.first_seen)) + "</b> | Last seen: <b>" + esc(fmtTime(device.last_seen)) + "</b></div>" +
      "<div>Advertisements: <b>" + esc(device.observations) + "</b> | Illustrative bearing: <b>" + esc(device.angle) + "&deg;</b></div>" +
      "<div>Adv TX power: <b>" + esc(adv.tx_power == null ? "not advertised" : adv.tx_power + " dBm") +
      "</b> | Services: <b>" + esc(adv.service_count) + "</b> | Manufacturers: <b>" + esc(adv.manufacturer_count) + "</b></div>";
    $("graphLabel").textContent = device.name + " / " + device.address;
  }

  function renderGraph() {
    const canvas = $("rssiGraph");
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(1, rect.width), h = Math.max(1, rect.height);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#030c06";
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = "#0d3418";
    ctx.lineWidth = 1;
    for (let i = 1; i < 4; i++) {
      const y = h * i / 4;
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    }

    let device = state.devices.find((d) => d.address === state.selected);
    if (!device) device = state.devices.find((d) => d.active && d.rssi != null);
    const series = device ? (state.rssi[device.address] || []) : [];
    if (series.length < 2) {
      ctx.fillStyle = "#55705e";
      ctx.font = "10px DejaVu Sans Mono, monospace";
      ctx.fillText("collecting RSSI samples…", 10, h / 2);
      return;
    }
    const values = series.map((p) => p.v);
    const max = Math.max(-30, Math.max.apply(null, values) + 3);
    const min = Math.min(-100, Math.min.apply(null, values) - 3);
    ctx.strokeStyle = "#39ff88";
    ctx.shadowColor = "#39ff88";
    ctx.shadowBlur = 6;
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    series.forEach((p, i) => {
      const x = 6 + (w - 12) * i / Math.max(1, series.length - 1);
      const y = 8 + (h - 16) * (max - p.v) / Math.max(1, max - min);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.shadowBlur = 0;
    ctx.fillStyle = "#55705e";
    ctx.font = "9px DejaVu Sans Mono, monospace";
    ctx.fillText(max.toFixed(0) + " dBm", 6, 11);
    ctx.fillText(min.toFixed(0) + " dBm", 6, h - 4);
  }

  function render() {
    renderStats();
    renderTable();
    renderDetails();
    renderGraph();
    radar.setDevices(state.devices);
  }

  async function post(url, body) {
    try {
      const options = { method: "POST" };
      if (body !== undefined) {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify(body);
      }
      const response = await fetch(url, options);
      return await response.json();
    } catch (error) {
      setError("request failed: " + error.message);
      return {};
    }
  }

  function wireControls() {
    $("btnStart").addEventListener("click", () => post("/api/scan/start"));
    $("btnStop").addEventListener("click", () => post("/api/scan/stop"));
    $("btnClear").addEventListener("click", () => {
      state.rssi = {};
      post("/api/history/clear");
    });
    $("btnPause").addEventListener("click", () => {
      state.paused = !state.paused;
      radar.setPaused(state.paused);
      $("btnPause").textContent = state.paused ? "RESUME RADAR" : "PAUSE RADAR";
    });
    $("btnFullscreen").addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen().catch(() => {});
    });
    $("btnApplyConfig").addEventListener("click", () => post("/api/config", {
      tx_power: num($("txPowerInput").value, -59),
      path_loss: num($("pathLossInput").value, 2.5),
      radar_range_m: num($("rangeInput").value, 30),
    }));
    $("btnCalibrate").addEventListener("click", () => post("/api/calibrate", {
      known_distance_m: num($("calDistanceInput").value, 1),
      measured_rssi: num($("calRssiInput").value, -59),
    }));

    $("searchInput").addEventListener("input", (event) => {
      state.search = event.target.value;
      renderTable();
    });
    document.querySelectorAll("[data-filter]").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll("[data-filter]").forEach((b) => b.classList.remove("active"));
        chip.classList.add("active");
        state.filter = chip.dataset.filter;
        renderTable();
      });
    });
    $("deviceRows").addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-address]");
      if (!row) return;
      state.selected = row.dataset.address;
      renderTable();
      renderDetails();
      renderGraph();
    });
  }

  async function poll() {
    try {
      const response = await fetch("/api/devices", { cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      apply(await response.json());
    } catch (error) {
      setConnection("OFFLINE", "bad");
      setError("dashboard API unavailable: " + error.message);
    }
  }

  function connect() {
    setConnection("CONNECTING", "warn");
    poll();
    setInterval(poll, 500);
  }

  wireControls();
  connect();
})();

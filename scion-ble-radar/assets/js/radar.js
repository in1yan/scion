"use strict";

/* Canvas radar scope. Purely browser-side; receives device snapshots from dashboard.js. */
class RadarRenderer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.devices = [];
    this.range = 30;
    this.paused = false;
    this.sweep = 0;
    this.lastFrame = performance.now();
    this.w = 0;
    this.h = 0;

    this.resize();
    if (window.ResizeObserver) {
      new ResizeObserver(() => this.resize()).observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", () => this.resize());
    }
    requestAnimationFrame((t) => this.frame(t));
  }

  setDevices(devices) { this.devices = Array.isArray(devices) ? devices : []; }
  setRange(range) {
    const value = Number(range);
    if (Number.isFinite(value) && value > 0) this.range = value;
  }
  setPaused(paused) { this.paused = Boolean(paused); }

  resize() {
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.w = Math.max(1, rect.width);
    this.h = Math.max(1, rect.height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  frame(timestamp) {
    const dt = Math.min(0.1, Math.max(0, (timestamp - this.lastFrame) / 1000));
    this.lastFrame = timestamp;
    if (!this.paused) this.sweep = (this.sweep + dt * 90) % 360; // ~4 s rotation
    this.draw();
    requestAnimationFrame((t) => this.frame(t));
  }

  draw() {
    const ctx = this.ctx;
    const w = this.w, h = this.h;
    const cx = w / 2, cy = h / 2;
    const R = Math.max(20, Math.min(w, h) / 2 - 46);
    const rad = (deg) => -deg * Math.PI / 180;

    ctx.fillStyle = "#010503";
    ctx.fillRect(0, 0, w, h);

    // Outer halo and six concentric distance rings.
    ctx.save();
    ctx.shadowColor = "#39ff88";
    ctx.shadowBlur = 12;
    ctx.strokeStyle = "#1c7a34";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.stroke();
    ctx.restore();

    for (let i = 1; i <= 6; i++) {
      const rr = R * i / 6;
      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, Math.PI * 2);
      ctx.strokeStyle = i === 6 ? "#1c7a34" : "#0d3418";
      ctx.lineWidth = i === 6 ? 1.6 : 1;
      ctx.stroke();
      ctx.fillStyle = "#55705e";
      ctx.font = "9px DejaVu Sans Mono, monospace";
      ctx.textAlign = "left";
      ctx.fillText((this.range * i / 6).toFixed(0) + "m", cx + 4, cy - rr + 11);
    }

    // Reference lines and bearing ticks (illustrative reference only).
    ctx.strokeStyle = "#0d3418";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx - R, cy); ctx.lineTo(cx + R, cy);
    ctx.moveTo(cx, cy - R); ctx.lineTo(cx, cy + R);
    ctx.stroke();
    ctx.strokeStyle = "#071d0e";
    const d = R / Math.SQRT2;
    for (const sx of [-1, 1]) for (const sy of [-1, 1]) {
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + sx * d, cy + sy * d); ctx.stroke();
    }
    for (let deg = 0; deg < 360; deg += 30) {
      const a = rad(deg);
      const inner = R - (deg % 90 === 0 ? 15 : 9);
      ctx.strokeStyle = "#1c7a34";
      ctx.beginPath();
      ctx.moveTo(cx + inner * Math.cos(a), cy + inner * Math.sin(a));
      ctx.lineTo(cx + R * Math.cos(a), cy + R * Math.sin(a));
      ctx.stroke();
    }

    // Fading sweep trail: nested wedges ending at the leading edge.
    for (let i = 0; i < 8; i++) {
      const span = (i + 1) * 5;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.arc(cx, cy, R, rad(this.sweep - span), rad(this.sweep), true);
      ctx.closePath();
      ctx.fillStyle = "rgba(57,255,136," + (0.018 + 0.014 * i).toFixed(3) + ")";
      ctx.fill();
    }
    ctx.save();
    ctx.shadowColor = "#39ff88";
    ctx.shadowBlur = 12;
    ctx.strokeStyle = "#7dffab";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + R * Math.cos(rad(this.sweep)), cy + R * Math.sin(rad(this.sweep)));
    ctx.stroke();
    ctx.restore();

    // Targets.
    for (const device of this.devices) {
      const distance = Number(device.distance);
      if (!Number.isFinite(distance)) continue;
      const ratio = Math.min(1, Math.max(0, distance / this.range));
      const rr = Math.max(14, R * Math.pow(ratio, 0.6));
      const angle = Number(device.angle) || 0;
      const a = angle * Math.PI / 180;
      const x = cx + rr * Math.cos(a);
      const y = cy - rr * Math.sin(a);
      const color = device.status === "NEAR" ? "#39ff88"
        : device.status === "MEDIUM" ? "#ffd23f"
        : device.status === "FAR" ? "#ff5a5a" : "#6b8b76";
      const delta = Math.abs(((angle - this.sweep + 180) % 360 + 360) % 360 - 180);
      const ping = delta < 12;

      ctx.save();
      ctx.shadowColor = color;
      ctx.shadowBlur = ping ? 26 : 14;
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x, y, ping ? 6 : 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#ffffff";
      ctx.beginPath(); ctx.arc(x, y, 1.5, 0, Math.PI * 2); ctx.fill();
      ctx.restore();

      const leftSide = x < cx;
      const lx = x + (leftSide ? 10 : -10);
      ctx.textAlign = leftSide ? "left" : "right";
      ctx.font = "10px DejaVu Sans Mono, monospace";
      ctx.fillStyle = color;
      ctx.fillText(String(device.name || "Unknown Device").slice(0, 22), lx, y - 6);
      ctx.font = "9px DejaVu Sans Mono, monospace";
      ctx.fillStyle = "#6b8b76";
      ctx.fillText((device.rssi == null ? "--" : device.rssi.toFixed(0)) + " dBm  ~" +
        distance.toFixed(2) + " m est.", lx, y + 8);
    }

    ctx.fillStyle = "#3cff88";
    ctx.beginPath(); ctx.arc(cx, cy, 3, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#55705e";
    ctx.font = "9px DejaVu Sans Mono, monospace";
    ctx.textAlign = "center";
    ctx.fillText("BEARINGS ILLUSTRATIVE // DISTANCES ESTIMATED", cx, h - 12);
  }
}

window.RadarRenderer = RadarRenderer;

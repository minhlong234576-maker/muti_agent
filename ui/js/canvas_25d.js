/**
 * 2.5D Isometric Office Canvas Renderer.
 * HiDPI-aware (devicePixelRatio + ResizeObserver) and on-demand rAF loop
 * (pauses when idle, hidden, or prefers-reduced-motion).
 */

const AGENTS_META = {
  boss:   { name: 'Apex',   role: 'Sếp Tổng', color: '#f59e0b', gx: 3.5, gy: 0.2 },
  pm:     { name: 'Atlas',  role: 'PM',       color: '#38bdf8', gx: 1.5, gy: 1.5 },
  ux:     { name: 'Pixel',  role: 'UX',      color: '#f472b6', gx: 3.5, gy: 1.5 },
  arch:   { name: 'Nova',   role: 'Arch',    color: '#a78bfa', gx: 5.5, gy: 1.5 },
  be:     { name: 'Cipher', role: 'Backend', color: '#34d399', gx: 1.5, gy: 4.5 },
  fe:     { name: 'Lyra',   role: 'Client',  color: '#fbbf24', gx: 3.5, gy: 4.5 },
  qa:     { name: 'Vega',   role: 'QA/Sec',  color: '#fb7185', gx: 5.5, gy: 4.5 },
  devops: { name: 'Orion',  role: 'DevOps',  color: '#2dd4bf', gx: 3.5, gy: 6.2 },
};

const LOGICAL_W = 1040;
const LOGICAL_H = 620;

export class OfficeCanvas25D {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.statuses = {};
    this.bubbles = {};
    this.packets = [];
    this.dpr = window.devicePixelRatio || 1;
    this._rafId = null;
    this._reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    for (const id of Object.keys(AGENTS_META)) {
      this.statuses[id] = 'idle';
    }

    this._resize();
    if (typeof ResizeObserver !== 'undefined' && canvas.parentElement) {
      this._ro = new ResizeObserver(() => {
        this._resize();
        this.renderOnce();
      });
      this._ro.observe(canvas.parentElement);
    }
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && this._needsAnimation()) {
        this._scheduleLoop();
      }
    });

    this.renderOnce();
  }

  _resize() {
    this.dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    const rect = this.canvas.getBoundingClientRect();
    const cssW = Math.max(320, rect.width || LOGICAL_W);
    const cssH = Math.max(240, rect.height || LOGICAL_H);
    this.canvas.width = Math.round(cssW * this.dpr);
    this.canvas.height = Math.round(cssH * this.dpr);
    this._scale = Math.min(cssW / LOGICAL_W, cssH / LOGICAL_H) * this.dpr;
    this._offsetX = (this.canvas.width - LOGICAL_W * this._scale) / 2;
    this._offsetY = (this.canvas.height - LOGICAL_H * this._scale) / 2;
  }

  _needsAnimation() {
    if (document.hidden || this._reducedMotion) return false;
    const hasActiveAgent = Object.values(this.statuses).some(
      (s) => s === 'running' || s === 'rework' || s === 'waiting_approval'
    );
    const now = performance.now();
    const hasBubbles = Object.values(this.bubbles).some((b) => b.expiresAt > now);
    return hasActiveAgent || this.packets.length > 0 || hasBubbles;
  }

  _scheduleLoop() {
    if (this._rafId !== null) return;
    this._rafId = requestAnimationFrame((now) => {
      this._rafId = null;
      this._drawFrame(now);
      if (this._needsAnimation()) {
        this._scheduleLoop();
      }
    });
  }

  renderOnce() {
    this._drawFrame(performance.now());
    if (this._needsAnimation()) {
      this._scheduleLoop();
    }
  }

  iso(gx, gy) {
    const cx = LOGICAL_W / 2;
    const cy = 110;
    const tileW = 68;
    const tileH = 34;
    return {
      x: cx + (gx - gy) * tileW,
      y: cy + (gx + gy) * tileH,
    };
  }

  setAgentStatus(agentId, status) {
    if (agentId in this.statuses) {
      this.statuses[agentId] = status;
      this.renderOnce();
    }
  }

  showBubble(agentId, text) {
    if (!agentId || !(agentId in AGENTS_META)) return;
    this.bubbles[agentId] = {
      text: text.slice(0, 42),
      expiresAt: performance.now() + 4500,
    };
    this.renderOnce();
  }

  spawnPacket(fromId, toId, label, isBug = false) {
    if (!(fromId in AGENTS_META) || !(toId in AGENTS_META)) return;
    this.packets.push({
      fromId,
      toId,
      label,
      isBug,
      start: performance.now(),
      duration: 1100,
    });
    this.renderOnce();
  }

  _drawFloor() {
    const { ctx } = this;
    for (let x = 0; x < 7; x++) {
      for (let y = 0; y < 7; y++) {
        const p0 = this.iso(x, y);
        const p1 = this.iso(x + 1, y);
        const p2 = this.iso(x + 1, y + 1);
        const p3 = this.iso(x, y + 1);
        ctx.beginPath();
        ctx.moveTo(p0.x, p0.y);
        ctx.lineTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.lineTo(p3.x, p3.y);
        ctx.closePath();
        ctx.fillStyle = (x + y) % 2 === 0 ? '#131d33' : '#16233d';
        ctx.fill();
        ctx.strokeStyle = '#223254';
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
  }

  _drawDesk(gx, gy, color, active) {
    const { ctx } = this;
    const p = this.iso(gx, gy);
    ctx.save();
    ctx.translate(p.x, p.y);
    if (active) {
      ctx.shadowColor = color;
      ctx.shadowBlur = 22;
    }
    ctx.beginPath();
    ctx.moveTo(-34, 2);
    ctx.lineTo(0, 18);
    ctx.lineTo(34, 2);
    ctx.lineTo(34, 10);
    ctx.lineTo(0, 26);
    ctx.lineTo(-34, 10);
    ctx.closePath();
    ctx.fillStyle = '#0f172a';
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(0, -14);
    ctx.lineTo(34, 2);
    ctx.lineTo(0, 18);
    ctx.lineTo(-34, 2);
    ctx.closePath();
    ctx.fillStyle = '#1e293b';
    ctx.fill();
    ctx.strokeStyle = active ? color : '#334155';
    ctx.lineWidth = active ? 2.5 : 1.2;
    ctx.stroke();

    // Tiny glowing monitor + status LED on desk
    ctx.fillStyle = active ? color : '#475569';
    ctx.fillRect(-7, -10, 14, 7);
    ctx.beginPath();
    ctx.arc(16, -2, 3, 0, Math.PI * 2);
    ctx.fillStyle = active ? color : '#334155';
    ctx.fill();
    ctx.restore();
  }

  _drawAgent(id, now) {
    const meta = AGENTS_META[id];
    const status = this.statuses[id];
    const active = status === 'running' || status === 'rework';
    const waiting = status === 'waiting_approval';
    const bob = this._reducedMotion
      ? 0
      : active
        ? Math.sin(now * 0.012) * 4
        : 0;

    this._drawDesk(meta.gx, meta.gy, meta.color, active || waiting);

    const p = this.iso(meta.gx, meta.gy);
    const { ctx } = this;
    ctx.save();
    ctx.translate(p.x, p.y - 16 + bob);

    ctx.beginPath();
    ctx.arc(0, 0, 13, 0, Math.PI * 2);
    ctx.fillStyle = meta.color;
    ctx.fill();
    ctx.strokeStyle = '#0f172a';
    ctx.lineWidth = 2;
    ctx.stroke();

    const bubble = this.bubbles[id];
    if (bubble && bubble.expiresAt > now) {
      const w = Math.min(180, ctx.measureText(bubble.text).width + 16);
      ctx.fillStyle = 'rgba(15, 23, 42, 0.92)';
      ctx.strokeStyle = meta.color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(-w / 2, -46, w, 22, 6);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#f1f5f9';
      ctx.font = '11px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(bubble.text, 0, -31);
    }
    ctx.restore();

    // Draw label & waiting badge in screen-space so text stays legible (>= 11px) on small viewports
    const sx = (p.x * this._scale + this._offsetX) / this.dpr;
    const sy = ((p.y - 16 + bob) * this._scale + this._offsetY) / this.dpr;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.textAlign = 'center';
    ctx.font = '600 11px system-ui, sans-serif';
    ctx.fillStyle = 'rgba(7, 11, 20, 0.78)';
    const labelText = `${meta.name} (${meta.role})`;
    const tw = ctx.measureText(labelText).width + 10;
    const labelY = sy + Math.max(16, 26 * (this._scale / this.dpr));
    ctx.beginPath();
    ctx.roundRect(sx - tw / 2, labelY - 11, tw, 16, 4);
    ctx.fill();
    ctx.fillStyle = '#f8fafc';
    ctx.fillText(labelText, sx, labelY + 1);
    if (waiting) {
      ctx.fillStyle = '#fbbf24';
      ctx.font = '700 11px system-ui, sans-serif';
      ctx.fillText('CẦN DUYỆT', sx, sy - Math.max(14, 18 * (this._scale / this.dpr)));
    }
    ctx.restore();
  }

  _drawPackets(now) {
    const { ctx } = this;
    this.packets = this.packets.filter((pkt) => now - pkt.start < pkt.duration);
    for (const pkt of this.packets) {
      const t = (now - pkt.start) / pkt.duration;
      const from = this.iso(AGENTS_META[pkt.fromId].gx, AGENTS_META[pkt.fromId].gy);
      const to = this.iso(AGENTS_META[pkt.toId].gx, AGENTS_META[pkt.toId].gy);
      const x = from.x + (to.x - from.x) * t;
      const y = from.y + (to.y - from.y) * t - Math.sin(t * Math.PI) * 55 - 16;

      ctx.save();
      ctx.beginPath();
      ctx.arc(x, y, 7, 0, Math.PI * 2);
      ctx.fillStyle = pkt.isBug ? '#fb7185' : '#38bdf8';
      ctx.shadowColor = pkt.isBug ? '#fb7185' : '#38bdf8';
      ctx.shadowBlur = 12;
      ctx.fill();
      ctx.fillStyle = '#f8fafc';
      ctx.font = '600 10px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(pkt.label, x, y - 11);
      ctx.restore();
    }
  }

  _drawFrame(now) {
    const { ctx, canvas } = this;
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.translate(this._offsetX, this._offsetY);
    ctx.scale(this._scale, this._scale);

    this._drawFloor();
    const anyActive = Object.values(this.statuses).some((s) => s === 'running' || s === 'rework');
    this._drawDesk(3.2, 3.0, anyActive ? '#38bdf8' : '#64748b', anyActive);

    const sortedIds = Object.keys(AGENTS_META).sort(
      (a, b) => (AGENTS_META[a].gx + AGENTS_META[a].gy) - (AGENTS_META[b].gx + AGENTS_META[b].gy)
    );
    for (const id of sortedIds) {
      this._drawAgent(id, now);
    }
    this._drawPackets(now);
    ctx.restore();
  }
}

export function mountTrafficChart(canvas, tip, fmtRate, fmtTime) {
  let chartData = [];
  let chartHover = null;
  let windowSeconds = 1800;
  let windowEnd = Date.now() / 1000;

  function chartGeometry(c) {
    const w = c.clientWidth || 640;
    const h = c.clientHeight || 230;
    const padL = 54, padR = 14, padT = 14, padB = 26;
    const n = chartData.length;
    const max = n ? Math.max(10_000, ...chartData.map((d) => Math.max(d.down || 0, d.up || 0))) : 10_000;
    const width = w - padL - padR;
    const windowStart = windowEnd - windowSeconds;
    const xAt = (timestamp) => padL + width * Math.max(0, Math.min(1, (timestamp - windowStart) / windowSeconds));
    const y = (v) => padT + (h - padT - padB) * (1 - Math.min(1, (v || 0) / max));
    return { w, h, padL, padR, padT, padB, max, xAt, y };
  }

  function drawChart(data, hoverIdx = null) {
    const c = canvas;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const g = chartGeometry(c);
    c.width = g.w * dpr;
    c.height = g.h * dpr;
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, g.w, g.h);

    ctx.font = "10px " + getComputedStyle(document.body).fontFamily;
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = g.y(g.max * i / 4);
      ctx.strokeStyle = i === 0 ? "#2a3547" : "#1a2231";
      ctx.beginPath();
      ctx.moveTo(g.padL, y);
      ctx.lineTo(g.w - g.padR, y);
      ctx.stroke();
      ctx.fillStyle = "#6f7b91";
      ctx.fillText(fmtRate(g.max * i / 4).replace("/с", ""), g.padL - 8, y);
    }

    if (data.length < 2) {
      ctx.fillStyle = "#8d99af";
      ctx.font = "13px " + getComputedStyle(document.body).fontFamily;
      ctx.textAlign = "center";
      ctx.fillText("За этот период мало данных", g.w / 2, g.h / 2);
      return;
    }

    ctx.fillStyle = "#6f7b91";
    ctx.font = "10px " + getComputedStyle(document.body).fontFamily;
    ctx.textBaseline = "top";
    const ticks = [windowEnd - windowSeconds, windowEnd - windowSeconds / 2, windowEnd];
    ticks.forEach((timestamp, index) => {
      ctx.textAlign = ["left", "center", "right"][index];
      ctx.fillText(fmtTime(timestamp), g.xAt(timestamp), g.h - 14);
    });

    const segments = [];
    const gap = Math.max(20, windowSeconds / 150);
    for (const sample of data) {
      const segment = segments.at(-1);
      if (segment && sample.ts - segment.at(-1).ts <= gap) segment.push(sample);
      else segments.push([sample]);
    }

    const series = (key, color, topColor) => {
      const grad = ctx.createLinearGradient(0, g.padT, 0, g.h - g.padB);
      grad.addColorStop(0, topColor);
      grad.addColorStop(1, topColor.replace(/[\d.]+\)$/, "0)"));
      for (const segment of segments) {
        ctx.beginPath();
        segment.forEach((sample, index) => {
          const x = g.xAt(sample.ts), y = g.y(sample[key]);
          if (index) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
        });
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.lineTo(g.xAt(segment.at(-1).ts), g.h - g.padB);
        ctx.lineTo(g.xAt(segment[0].ts), g.h - g.padB);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }
    };

    series("down", "#78adff", "rgba(120, 173, 255, .22)");
    series("up", "#46d6a0", "rgba(70, 214, 160, .18)");

    if (hoverIdx != null && data[hoverIdx]) {
      const d = data[hoverIdx];
      const px = g.xAt(d.ts);
      ctx.setLineDash([3, 4]);
      ctx.strokeStyle = "rgba(232, 237, 247, .3)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px, g.padT);
      ctx.lineTo(px, g.h - g.padB);
      ctx.stroke();
      ctx.setLineDash([]);
      [["down", "#4f8cff"], ["up", "#2dd4a7"]].forEach(([key, color]) => {
        ctx.beginPath();
        ctx.fillStyle = color;
        ctx.strokeStyle = "#0a0e15";
        ctx.lineWidth = 2;
        ctx.arc(px, g.y(d[key]), 3.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
    }
  }

  function setupChartHover() {
    const c = canvas;
    if (!c || !tip) return;
    c.addEventListener("mousemove", (ev) => {
      if (chartData.length < 2) return;
      const g = chartGeometry(c);
      const rect = c.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const idx = chartData.reduce((nearest, sample, index) => (
        Math.abs(g.xAt(sample.ts) - px) < Math.abs(g.xAt(chartData[nearest].ts) - px) ? index : nearest
      ), 0);
      chartHover = idx;
      const d = chartData[idx];
      tip.innerHTML = `
        <div class="t-time">${fmtTime(d.ts)}</div>
        <div class="t-row"><i class="dot-key down"></i> скачивание <b>${fmtRate(d.down)}</b></div>
        <div class="t-row"><i class="dot-key up"></i> отдача <b>${fmtRate(d.up)}</b></div>`;
      tip.classList.remove("hidden");
      const wrap = c.parentElement;
      const tipW = tip.offsetWidth || 160;
      const left = Math.min(Math.max(8, g.xAt(d.ts) + 12), wrap.clientWidth - tipW - 8);
      tip.style.left = left + "px";
      tip.style.top = "10px";
      drawChart(chartData, idx);
    });
    c.addEventListener("mouseleave", () => {
      if (tip) tip.classList.add("hidden");
      chartHover = null;
      drawChart(chartData);
    });
  }

  setupChartHover();
  return {
    update(data, minutes) {
      chartData = data;
      windowEnd = Math.max(Date.now() / 1000, data.at(-1)?.ts ?? 0);
      windowSeconds = minutes * 60;
      chartHover = null;
      tip.classList.add("hidden");
      drawChart(chartData);
    },
    resize() { drawChart(chartData, chartHover); },
  };
}

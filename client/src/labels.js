// Greedy label placement for the minimap. Labels are placed in priority order.
// Each one tries spots around its anchor, nearest ring first and 16 directions
// per ring, and takes the first spot that is clear:
// - inside the canvas,
// - not over a placed label or a marker,
// - its connector line crosses no placed label, and it covers no placed connector.
// When nothing is clear it takes the least bad spot. Each label is drawn with
// a connector from its anchor to the nearest point of the label.

const ANGLES = [0, 180, 270, 90, 315, 45, 225, 135, 337.5, 22.5, 202.5, 157.5, 292.5, 247.5, 67.5, 112.5].map(
  (deg) => (deg * Math.PI) / 180,
);

function overlap(a, b) {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  return w > 0 && h > 0 ? w * h : 0;
}

function outside(r, width, height) {
  return r.w * r.h - overlap(r, { x: 0, y: 0, w: width, h: height });
}

// Nearest point of a rectangle to p.
export function nearestPoint(r, [px, py]) {
  return [Math.max(r.x, Math.min(px, r.x + r.w)), Math.max(r.y, Math.min(py, r.y + r.h))];
}

// Whether segment a-b passes through the inside of rectangle r (Liang-Barsky).
function crosses([ax, ay], [bx, by], r, margin = 1) {
  const x0 = r.x + margin;
  const y0 = r.y + margin;
  const x1 = r.x + r.w - margin;
  const y1 = r.y + r.h - margin;
  if (x1 <= x0 || y1 <= y0) return false;
  const dx = bx - ax;
  const dy = by - ay;
  let lo = 0;
  let hi = 1;
  for (const [p, q] of [
    [-dx, ax - x0],
    [dx, x1 - ax],
    [-dy, ay - y0],
    [dy, y1 - ay],
  ]) {
    if (p === 0) {
      if (q < 0) return false;
    } else {
      const t = q / p;
      if (p < 0) lo = Math.max(lo, t);
      else hi = Math.min(hi, t);
      if (lo > hi) return false;
    }
  }
  return true;
}

function candidate([ax, ay], angle, w, h, distance) {
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  const px = ax + c * distance;
  const py = ay + s * distance;
  return { x: px - w / 2 + (c * w) / 2, y: py - h / 2 + (s * h) / 2, w, h };
}

/**
 * items: [{ anchor: [x, y], w, h, radius }] in priority order.
 * obstacles: [{ x, y, w, h }] markers that labels and connectors should avoid.
 * Returns one { x, y, w, h, ring } per item, ring 0 = closest.
 */
export function placeLabels(items, { width, height, obstacles = [], gap = 3, rings = 8 }) {
  const placed = [];
  const connectors = [];
  const choose = (item) => {
    const area = item.w * item.h;
    let best = null;
    for (let ring = 0; ring < rings; ring++) {
      const distance = item.radius + gap + ring * item.h * 0.8;
      for (const angle of ANGLES) {
        const r = candidate(item.anchor, angle, item.w, item.h, distance);
        const end = nearestPoint(r, item.anchor);
        let hits = outside(r, width, height) * 20;
        for (const p of placed) {
          const covered = overlap(r, p);
          hits += (covered ? area * 4 + covered * 10 : 0) + (crosses(item.anchor, end, p) ? area : 0);
        }
        for (const o of obstacles) {
          if (o.owner === item) continue;
          hits += overlap(r, o) * 10 + (crosses(item.anchor, end, o, 0) ? area / 4 : 0);
        }
        for (const [a, b] of connectors) if (crosses(a, b, r)) hits += area / 2;
        if (hits === 0) return { ...r, ring, end };
        const score = hits + ring * area * 0.5; // farther away only when it saves real overlap
        if (!best || score < best.score) best = { ...r, ring, end, score };
      }
    }
    return best;
  };
  return items.map((item) => {
    const spot = choose(item);
    placed.push(spot);
    connectors.push([item.anchor, spot.end]);
    return spot;
  });
}

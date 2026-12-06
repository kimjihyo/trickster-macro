import React, { useEffect, useMemo, useRef, useState } from "react";
import { placeLabels } from "./labels.js";
import { prepare, suggest } from "./suggest.js";
import { Card, Row, Stepper, Switch } from "./ui.jsx";

function Hero({ title }) {
  return (
    <div className="hero">
      <div className="title">{title}</div>
    </div>
  );
}

function headline(view, mode, idle) {
  if (!view?.connected) return "게임 연결 대기";
  if (view.running && view.mode === mode)
    return (
      <>
        {mode === "drill" ? "드릴" : "사냥"} <span className="accent">진행 중</span>
      </>
    );
  return idle;
}

export function DrillTab({ view, hunt, onSpacing, onDefense, onHunt }) {
  const drill = view?.drill ?? {};
  const settings = hunt?.settings;
  const active = view?.running && view?.mode === "drill";
  return (
    <>
      <Hero title={headline(view, "drill", "드릴 준비됨")} />
      <Card>
        <Row label="방어">
          <Switch label="방어" checked={drill.defense ?? true} onChange={onDefense} />
        </Row>
        <Row label="발굴 간격">
          <Stepper
            value={drill.spacing ?? 32}
            min={16}
            max={128}
            step={16}
            unit="px"
            disabled={!view?.connected || active}
            onChange={onSpacing}
          />
        </Row>
      </Card>
      {settings && (
        <FilterCard
          title="주울 아이템"
          all="모든 아이템"
          only={settings.drill_item_filter ?? null}
          placeholder="아이템 이름 (예: 카오스 드릴)"
          source="items"
          onChange={(drill_item_filter) => onHunt({ drill_item_filter })}
        />
      )}
    </>
  );
}

export function HuntTab({ view, hunt, onHunt }) {
  const settings = hunt?.settings;
  const skills = hunt?.skills ?? [];
  return (
    <>
      <Hero title={headline(view, "hunt", "사냥 준비됨")} />
      {settings && (
        <Card>
          <Row label="기본 공격">
            <Switch
              label="기본 공격"
              checked={settings.basic_attack}
              onChange={(v) => onHunt({ basic_attack: v })}
            />
          </Row>
          <Row label="HP 회복약">
            <Stepper
              value={Math.round(settings.hp_percent)}
              min={0}
              max={100}
              step={5}
              unit="%"
              onChange={(v) => onHunt({ hp_percent: v })}
            />
          </Row>
          <Row label="MP 회복약">
            <Stepper
              value={Math.round(settings.mp_percent)}
              min={0}
              max={100}
              step={5}
              unit="%"
              onChange={(v) => onHunt({ mp_percent: v })}
            />
          </Row>
        </Card>
      )}
      {settings && (
        <FilterCard
          title="잡을 몬스터"
          all="모든 몬스터"
          only={settings.monster_filter ?? null}
          placeholder="몬스터 이름 (예: 코라퓨퓨)"
          source="monsters"
          onChange={(monster_filter) => onHunt({ monster_filter })}
        />
      )}
      {settings && (
        <FilterCard
          title="주울 아이템"
          all="모든 아이템"
          only={settings.item_filter ?? null}
          placeholder="아이템 이름 (예: 메로우의 아가미)"
          source="items"
          onChange={(item_filter) => onHunt({ item_filter })}
        />
      )}
      <Card title="스킬">
        {skills.length === 0 && <div className="empty">퀵슬롯에 등록된 스킬이 없어요</div>}
        {skills.map((s) => (
          <div className="row" key={s.id}>
            <div className="slot">F{s.slot}</div>
            <div className="label">
              {s.name}
              <small>Lv.{s.level}</small>
            </div>
            <Switch
              label={s.name}
              checked={s.enabled}
              onChange={(v) => onHunt({ skills: [{ id: s.id, enabled: v }] })}
            />
          </div>
        ))}
      </Card>
    </>
  );
}

// "All" switch; when off, only the names typed here count (exact match, all maps).
// Name lists for autocomplete (tools/import_trickster_db.py), loaded on first use as separate chunks.
// They live with the Python package because the MCP server checks filter names against them too.
const NAME_LISTS = {
  items: () => import("../../src/trickster_helper/data/items.json"),
  monsters: () => import("../../src/trickster_helper/data/monsters.json"),
};
const loadedNames = {};

function useNames(kind) {
  const [names, setNames] = useState(() => (kind ? loadedNames[kind] ?? null : null));
  useEffect(() => {
    if (!kind) return undefined;
    if (loadedNames[kind]) {
      setNames(loadedNames[kind]);
      return undefined;
    }
    let live = true;
    NAME_LISTS[kind]().then((module) => {
      loadedNames[kind] ??= prepare(module.default);
      if (live) setNames(loadedNames[kind]);
    });
    return () => {
      live = false;
    };
  }, [kind]);
  return kind ? names : null;
}

// The typed part of a suggestion in bold (spaces in the name are skipped when matching).
function Highlight({ name, query }) {
  const q = query.replace(/\s+/g, "").toLowerCase();
  const at = [];
  for (let i = 0; i < name.length; i++) if (!/\s/.test(name[i])) at.push(i);
  const found = at.map((i) => name[i]).join("").toLowerCase().indexOf(q);
  if (!q || found < 0) return name;
  const start = at[found];
  const end = at[found + q.length - 1] + 1;
  return (
    <>
      {name.slice(0, start)}
      <b>{name.slice(start, end)}</b>
      {name.slice(end)}
    </>
  );
}

// "All" switch plus a name list. The field suggests up to five names from the DB;
// Tab fills in the first one, a click adds it, Enter adds what is typed.
function FilterCard({ title, all, only, placeholder, source, onChange }) {
  const [text, setText] = useState("");
  const [focused, setFocused] = useState(false);
  const pending = useRef(null); // a Tab completion waiting for the Hangul syllable to finish
  const names = useNames(only != null ? source : null);
  const options = useMemo(() => suggest(names, text, { exclude: only ?? [] }), [names, text, only]);
  const add = (value = text) => {
    const name = value.trim();
    setText("");
    if (name && !only.includes(name)) onChange([...only, name]);
  };
  return (
    <Card title={title}>
      <Row label={all}>
        <Switch label={all} checked={only == null} onChange={(v) => onChange(v ? null : [])} />
      </Row>
      {only != null && (
        <>
          <div className="name-input">
            <input
              value={text}
              maxLength={64}
              placeholder={placeholder}
              aria-label={placeholder}
              aria-autocomplete="list"
              onFocus={() => setFocused(true)}
              onBlur={() => setFocused(false)}
              onChange={(e) => setText(e.target.value)}
              onCompositionEnd={() => {
                const value = pending.current;
                pending.current = null;
                if (value) setTimeout(() => setText(value), 0);
              }}
              onKeyDown={(e) => {
                if (e.key === "Tab" && options.length && options[0] !== text) {
                  e.preventDefault();
                  if (e.nativeEvent.isComposing) pending.current = options[0];
                  else setText(options[0]);
                }
                // Enter while composing Hangul only finishes the syllable.
                if (e.key === "Enter" && !e.nativeEvent.isComposing) add();
                if (e.key === "Escape") setText("");
              }}
            />
            <button className="pill" disabled={!text.trim()} onClick={() => add()}>
              추가
            </button>
          </div>
          {focused && options.length > 0 && (
            <ul className="suggestions" role="listbox" aria-label={`${title} 추천`}>
              {options.map((name, i) => (
                <li
                  key={name}
                  role="option"
                  aria-selected={i === 0}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => add(name)}
                >
                  <span>
                    <Highlight name={name} query={text} />
                  </span>
                  {i === 0 && name !== text && <kbd>Tab</kbd>}
                </li>
              ))}
            </ul>
          )}
          {only.map((name) => (
            <Row key={name} label={name}>
              <button className="pill" aria-label={`${name} 빼기`} onClick={() => onChange(only.filter((n) => n !== name))}>
                빼기
              </button>
            </Row>
          ))}
        </>
      )}
    </Card>
  );
}

// Map preview: walkable tiles, drill route, portals, NPCs, character and hunt route.
export function MapTab({ view, terrain, info }) {
  const canvasRef = useRef(null);
  const baseRef = useRef(null);

  useEffect(() => {
    if (!terrain) {
      baseRef.current = null;
      return;
    }
    const { width, height } = terrain;
    const cells = Uint8Array.from(atob(terrain.cells), (ch) => ch.charCodeAt(0));
    const base = document.createElement("canvas");
    base.width = width;
    base.height = height;
    const ctx = base.getContext("2d");
    const image = ctx.createImageData(width, height);
    for (let i = 0; i < cells.length; i++) {
      if (cells[i] !== 0) continue;
      image.data.set([43, 49, 61, 255], i * 4);
    }
    for (const [x, y] of terrain.targets) {
      if (x >= 0 && y >= 0 && x < width && y < height) image.data.set([49, 130, 246, 255], (y * width + x) * 4);
    }
    ctx.putImageData(image, 0, 0);
    baseRef.current = base;
  }, [terrain]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const base = baseRef.current;
    if (!canvas) return;
    const ratio = window.devicePixelRatio || 1;
    const cssWidth = canvas.clientWidth;
    const cssHeight = base ? Math.min(460, Math.round((cssWidth * base.height) / base.width)) : 240;
    canvas.style.height = `${cssHeight}px`;
    canvas.width = Math.round(cssWidth * ratio);
    canvas.height = Math.round(cssHeight * ratio);
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!base) return;
    const scale = Math.min(canvas.width / base.width, canvas.height / base.height);
    const ox = (canvas.width - base.width * scale) / 2;
    const oy = (canvas.height - base.height * scale) / 2;
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(base, ox, oy, base.width * scale, base.height * scale);
    const at = ([x, y]) => [ox + (x / 16) * scale, oy + (y / 16) * scale];
    const route = view?.mode === "hunt" ? view?.hunt?.route ?? [] : [];
    if (view?.position && route.length) {
      ctx.strokeStyle = "#f0679e";
      ctx.lineWidth = 2 * ratio;
      ctx.setLineDash([4 * ratio, 3 * ratio]);
      ctx.beginPath();
      ctx.moveTo(...at(view.position));
      for (const p of route) ctx.lineTo(...at(p));
      ctx.stroke();
      ctx.setLineDash([]);
    }
    drawPlaces(ctx, info, at, ratio, canvas, view?.position);
    if (view?.position) {
      const [px, py] = at(view.position);
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(px, py, 5.5 * ratio, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#ffcc33";
      ctx.beginPath();
      ctx.arc(px, py, 4 * ratio, 0, Math.PI * 2);
      ctx.fill();
    }
  }, [terrain, info, view?.position, view?.hunt?.route, view?.mode]);

  return (
    <>
      <Hero title={view?.map_name || "미니맵"} />
      <div className="map">
        <canvas ref={canvasRef} style={terrain ? undefined : { display: "none" }} />
        {!terrain && <div className="empty">아직 읽은 지도가 없어요</div>}
      </div>
    </>
  );
}

// Portals (purple, glowing: the drill route is already blue) and NPC dots (red; gray when the name is unknown),
// then their labels placed so that they overlap as little as possible.
function drawPlaces(ctx, info, at, ratio, canvas, player) {
  if (!info) return;
  const obstacles = [];
  const items = [];
  const font = `600 ${11 * ratio}px Pretendard, "Malgun Gothic", sans-serif`;
  const portalFont = `700 ${12 * ratio}px Pretendard, "Malgun Gothic", sans-serif`;
  const padX = 6 * ratio;
  const height = 18 * ratio;

  for (const portal of info.portals) {
    const [l, t] = at(portal.area.slice(0, 2));
    const [r, b] = at(portal.area.slice(2, 4));
    const w = Math.max(r - l, 14 * ratio);
    const h = Math.max(b - t, 14 * ratio);
    const x = (l + r) / 2 - w / 2;
    const y = (t + b) / 2 - h / 2;
    ctx.save();
    ctx.shadowColor = "rgba(167, 122, 255, 1)";
    ctx.shadowBlur = 14 * ratio;
    ctx.fillStyle = "rgba(146, 96, 255, 0.85)";
    ctx.fillRect(x, y, w, h);
    ctx.restore();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2 * ratio;
    ctx.strokeRect(x, y, w, h);
    const text = portal.destination_name ?? "포탈";
    ctx.font = portalFont;
    const item = {
      kind: "portal",
      text,
      anchor: [x + w / 2, y + h / 2],
      radius: Math.min(w, h) / 2,
      w: ctx.measureText(text).width + padX * 2,
      h: height,
    };
    items.push(item);
    obstacles.push({ x, y, w, h, owner: item });
  }
  for (const npc of info.npcs) {
    const [nx, ny] = at(npc.position);
    const radius = 3.5 * ratio;
    ctx.fillStyle = npc.name ? "#f04452" : "#7e7e87";
    ctx.beginPath();
    ctx.arc(nx, ny, radius, 0, Math.PI * 2);
    ctx.fill();
    const dot = { x: nx - radius, y: ny - radius, w: radius * 2, h: radius * 2 };
    obstacles.push(dot);
    if (!npc.name) continue;
    ctx.font = font;
    dot.owner = {
      kind: "npc",
      text: npc.name,
      anchor: [nx, ny],
      radius,
      w: ctx.measureText(npc.name).width + padX * 2,
      h: height,
    };
    items.push(dot.owner);
  }
  if (player) {
    const [px, py] = at(player);
    obstacles.push({ x: px - 6 * ratio, y: py - 6 * ratio, w: 12 * ratio, h: 12 * ratio });
  }

  // The gap leaves room for a short connector even when the label sits next to its dot.
  const spots = placeLabels(items, { width: canvas.width, height: canvas.height, obstacles, gap: 9 * ratio });
  items.forEach((item, i) => {
    const spot = spots[i];
    const portal = item.kind === "portal";
    // Connector: from the marker's edge to the nearest point of the label.
    const [ax, ay] = item.anchor;
    const [cx, cy] = spot.end;
    const length = Math.hypot(cx - ax, cy - ay);
    if (length > item.radius) {
      const sx = ax + ((cx - ax) / length) * item.radius;
      const sy = ay + ((cy - ay) / length) * item.radius;
      ctx.strokeStyle = portal ? "rgba(178, 140, 255, 0.95)" : "rgba(228, 228, 230, 0.7)";
      ctx.lineWidth = 1.2 * ratio;
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.lineTo(cx, cy);
      ctx.stroke();
    }
    ctx.fillStyle = portal ? "#8b5cf6" : "rgba(23, 23, 28, 0.85)";
    ctx.beginPath();
    ctx.roundRect(spot.x, spot.y, spot.w, spot.h, 6 * ratio);
    ctx.fill();
    ctx.font = portal ? portalFont : font;
    ctx.fillStyle = portal ? "#ffffff" : "#e4e4e6";
    ctx.textBaseline = "middle";
    ctx.fillText(item.text, spot.x + padX, spot.y + spot.h / 2 + 0.5 * ratio);
  });
}

const LINE = /^\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d),\d+ (\w+)\s+\[[^\]]*\] (.*)$/;

export function LogTab({ active }) {
  const [lines, setLines] = useState([]);
  useEffect(() => {
    if (!active) return undefined;
    let alive = true;
    const load = async () => {
      const res = await window.helper.api("GET", "/logs?lines=200");
      if (alive && res.status === 200) setLines(res.body.lines);
    };
    load();
    const timer = setInterval(load, 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [active]);

  const rows = [];
  for (const raw of lines) {
    const m = LINE.exec(raw);
    if (m) rows.push({ time: m[1], level: m[2], text: m[3] });
    else if (rows.length && raw.trim()) rows[rows.length - 1].text += `\n${raw}`;
  }
  rows.reverse();

  return (
    <Card>
      {rows.length === 0 && <div className="empty">기록이 없어요</div>}
      {rows.slice(0, 150).map((r, i) => (
        <div
          key={`${r.time}-${i}`}
          className={`log-row ${r.level === "WARNING" ? "warn" : ["ERROR", "CRITICAL"].includes(r.level) ? "error" : ""}`}
        >
          <time>{r.time}</time>
          <p>{r.text.split("\n")[0]}</p>
        </div>
      ))}
    </Card>
  );
}

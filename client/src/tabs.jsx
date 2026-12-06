import React, { useEffect, useRef, useState } from "react";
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
          onChange={(monster_filter) => onHunt({ monster_filter })}
        />
      )}
      {settings && (
        <FilterCard
          title="주울 아이템"
          all="모든 아이템"
          only={settings.item_filter ?? null}
          placeholder="아이템 이름 (예: 메로우의 아가미)"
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
function FilterCard({ title, all, only, placeholder, onChange }) {
  const [text, setText] = useState("");
  const add = () => {
    const name = text.trim();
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
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                // Enter while composing Hangul only finishes the syllable.
                if (e.key === "Enter" && !e.nativeEvent.isComposing) add();
              }}
            />
            <button className="pill" disabled={!text.trim()} onClick={add}>
              추가
            </button>
          </div>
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
    for (const portal of info?.portals ?? []) {
      const [l, t] = at(portal.area.slice(0, 2));
      const [r, b] = at(portal.area.slice(2, 4));
      const w = Math.max(r - l, 4 * ratio);
      const h = Math.max(b - t, 4 * ratio);
      ctx.fillStyle = "rgba(76, 154, 255, 0.35)";
      ctx.strokeStyle = "#4c9aff";
      ctx.lineWidth = 1.5 * ratio;
      ctx.fillRect(l, t, w, h);
      ctx.strokeRect(l, t, w, h);
    }
    for (const npc of info?.npcs ?? []) {
      const [nx, ny] = at(npc.position);
      ctx.fillStyle = npc.name ? "#f04452" : "#7e7e87";
      ctx.beginPath();
      ctx.arc(nx, ny, 3.5 * ratio, 0, Math.PI * 2);
      ctx.fill();
    }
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
      {info && (
        <Card title={`NPC ${info.npcs.length}`}>
          {info.npcs.length === 0 && <div className="empty">이 맵에는 NPC가 없어요</div>}
          {info.npcs.map((npc) => (
            <div className="place" key={npc.spot}>
              <i className={npc.name ? "dot npc" : "dot unknown"} aria-hidden="true" />
              <span className={npc.name ? "" : "muted"}>{npc.name ?? "이름 모름"}</span>
              <small>
                {npc.position[0]}, {npc.position[1]}
              </small>
            </div>
          ))}
        </Card>
      )}
      {info && info.portals.length > 0 && (
        <Card title={`포탈 ${info.portals.length}`}>
          {info.portals.map((portal) => (
            <div className="place" key={portal.area.join(",")}>
              <i className="dot portal" aria-hidden="true" />
              <span className={portal.destination_name ? "" : "muted"}>
                {portal.destination_name ?? "목적지 모름"}
              </span>
              <small>
                {portal.position[0]}, {portal.position[1]}
              </small>
            </div>
          ))}
        </Card>
      )}
    </>
  );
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

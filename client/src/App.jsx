import React, { useCallback, useEffect, useRef, useState } from "react";
import { DrillTab, HuntTab, LogTab, MapTab } from "./tabs.jsx";

const TABS = [
  { id: "drill", label: "자동드릴" },
  { id: "hunt", label: "자동사냥" },
  { id: "map", label: "미니맵" },
  { id: "logs", label: "로그" },
];

const helper = window.helper;


export default function App() {
  const [tab, setTab] = useState("drill");
  const [connection, setConnection] = useState("connecting");
  const [view, setView] = useState(null);
  const [terrain, setTerrain] = useState(null);
  const [mapInfo, setMapInfo] = useState(null);
  const [hunt, setHunt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const [version, setVersion] = useState("");
  const [update, setUpdate] = useState({ state: "idle" });
  const [slowConnect, setSlowConnect] = useState(false);
  const toastTimer = useRef(null);
  const terrainVersion = useRef(0);
  const mapVersion = useRef(0);

  const notify = useCallback((text) => {
    clearTimeout(toastTimer.current);
    setToast(text);
    toastTimer.current = setTimeout(() => setToast(null), 2600);
  }, []);

  const loadTerrain = useCallback(async (version) => {
    const res = await helper.api("GET", "/terrain");
    if (res.status === 200 && res.body.version >= version) {
      terrainVersion.current = res.body.version;
      setTerrain(res.body);
    }
  }, []);

  // NPC dots and portals of the current map; 404 while a new map is being read.
  const loadMap = useCallback(async (version) => {
    const res = await helper.api("GET", "/map");
    if (version < mapVersion.current) return;
    mapVersion.current = version;
    setMapInfo(res.status === 200 ? res.body : null);
  }, []);

  const loadHunt = useCallback(async () => {
    const res = await helper.api("GET", "/hunt");
    if (res.status === 200) setHunt(res.body);
  }, []);

  useEffect(() => {
    helper.version().then(setVersion);
    helper.update().then(setUpdate);
    return helper.onUpdate(setUpdate);
  }, []);

  useEffect(() => {
    if (update.error) notify(update.error);
  }, [update.error, notify]);

  useEffect(() => {
    helper.status().then(setConnection);
    return helper.onEvent(({ type, data }) => {
      if (type === "connection") {
        setConnection(data.status);
        if (data.status === "connected") loadHunt();
      } else if (type === "state") setView(data);
      else if (type === "terrain" && data.version > terrainVersion.current) loadTerrain(data.version);
      else if (type === "map" && data.version > mapVersion.current) loadMap(data.version);
      else if (type === "hunt") loadHunt();
    });
  }, [loadHunt, loadTerrain, loadMap]);

  const command = useCallback(
    async (cmd, value) => {
      setBusy(true);
      try {
        const res = await helper.api("POST", "/command", { cmd, value });
        if (res.status !== 200) notify(res.body?.error || "요청을 처리하지 못했어요");
        return res.status === 200;
      } finally {
        setBusy(false);
      }
    },
    [notify],
  );

  const saveHunt = useCallback(
    async (change) => {
      setHunt((current) =>
        current && {
          settings: { ...current.settings, ...Object.fromEntries(Object.entries(change).filter(([k]) => k !== "skills")) },
          skills: current.skills.map((s) => {
            const hit = change.skills?.find((c) => c.id === s.id);
            return hit ? { ...s, enabled: hit.enabled } : s;
          }),
        },
      );
      const res = await helper.api("PUT", "/hunt", change);
      if (res.status === 200) setHunt(res.body);
      else {
        notify(res.body?.error || "설정을 저장하지 못했어요");
        loadHunt();
      }
    },
    [notify, loadHunt],
  );

  // Show the connecting sheet only when it takes a moment (no flicker).
  useEffect(() => {
    setSlowConnect(false);
    if (connection !== "connecting") return undefined;
    const timer = setTimeout(() => setSlowConnect(true), 600);
    return () => clearTimeout(timer);
  }, [connection]);

  const daemonUp = connection === "connected";
  const gameUp = daemonUp && view?.connected;
  const runningHere = (mode) => view?.running && view?.mode === mode;

  const cta = {
    drill: {
      label: runningHere("drill") ? "자동드릴 정지" : "자동드릴 시작",
      secondary: runningHere("drill"),
      disabled: !gameUp,
      run: () => command("activity", "drill"),
    },
    hunt: {
      label: runningHere("hunt") ? "자동사냥 정지" : "자동사냥 시작",
      secondary: runningHere("hunt"),
      disabled: !gameUp,
      run: () => command("activity", "hunt"),
    },
    map: {
      label: "미니맵 갱신",
      disabled: !gameUp || view?.running,
      run: () => command("prepare", view?.drill?.spacing ?? 32),
    },
    logs: {
      label: "로그 다운로드",
      disabled: !daemonUp,
      run: async () => {
        const res = await helper.saveLogs();
        if (res.ok) notify("로그를 저장했어요");
        else if (!res.canceled) notify(res.error || "로그를 저장하지 못했어요");
      },
    },
  }[tab];

  return (
    <div className="app">
      <div className="titlebar">
        {version && <span className="version">v{version}</span>}
        <button aria-label="최소화" onClick={helper.minimize}>
          <svg width="12" height="12" viewBox="0 0 12 12">
            <path d="M2 6h8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
        </button>
        <button aria-label="닫기" onClick={helper.close}>
          <svg width="12" height="12" viewBox="0 0 12 12">
            <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
        </button>
      </div>

      {update.state !== "idle" && (
        <div className={update.state === "checking" ? "update checking" : "update"}>
          {update.state === "checking" && <i className="spinner" aria-hidden="true" />}
          <span>
            {update.state === "checking" && "업데이트 확인 중"}
            {update.state === "available" && "새로운 업데이트가 있어요"}
            {update.state === "downloading" && `업데이트 받는 중 · ${update.percent ?? 0}%`}
            {update.state === "installing" && "설치 후 다시 시작해요"}
            {update.state !== "checking" && update.version && <small>v{update.version}</small>}
          </span>
          {update.state === "available" && <button onClick={helper.startUpdate}>업데이트하기</button>}
        </div>
      )}

      <nav className="tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            className="tab"
            aria-selected={tab === t.id}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main className="content">
        {tab === "drill" && <DrillTab
            view={view}
            hunt={hunt}
            onSpacing={(v) => command("prepare", v)}
            onDefense={(v) => command("defense", v)}
            onHunt={saveHunt}
          />}
        {tab === "hunt" && <HuntTab view={view} hunt={hunt} onHunt={saveHunt} />}
        {tab === "map" && <MapTab view={view} terrain={terrain} info={view?.connected ? mapInfo : null} />}
        {tab === "logs" && <LogTab active={daemonUp} />}
      </main>

      {toast && <div className="toast">{toast}</div>}

      {connection === "connecting" && slowConnect && (
        <div className="loader" role="progressbar" aria-label="매크로 데몬 연결 중">
          <i className="spinner" aria-hidden="true" />
        </div>
      )}

      {connection === "offline" && (
        <div className="scrim" role="dialog" aria-modal="true" aria-labelledby="offline-title">
          <div className="sheet">
            <h2 id="offline-title">매크로 데몬에 연결할 수 없어요</h2>
            <p>다시 시작하면 관리자 권한을 한 번 물어봐요.</p>
            <div className="sheet-actions">
              <button className="gray" onClick={helper.close}>
                닫기
              </button>
              <button onClick={() => helper.startDaemon()}>다시 시작</button>
            </div>
          </div>
        </div>
      )}

      <div className="cta">
        <button className={cta.secondary ? "secondary" : ""} disabled={cta.disabled || busy} onClick={cta.run}>
          {cta.label}
        </button>
        {(tab === "drill" || tab === "hunt") && <p className="cta-note">게임에서 ESC를 누르면 멈춰요</p>}
      </div>
    </div>
  );
}

// Electron main process: owns the daemon connection (token, SSE) so the
// renderer never sees the token, and starts the daemon elevated when needed.
const { app, BrowserWindow, ipcMain, dialog } = require("electron");
const { autoUpdater } = require("electron-updater");
const { execFile, spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const INFO_FILE = path.join(process.env.LOCALAPPDATA || "", "TricksterHelper", "daemon.json");
const REPO = path.resolve(__dirname, "..", "..");

let win = null;
let info = null; // {port, token, pid}
let stream = null; // AbortController of the running SSE request
let status = "connecting";
let launched = false;

function send(channel, payload) {
  if (win && !win.isDestroyed()) win.webContents.send(channel, payload);
}

function setStatus(next) {
  status = next;
  send("daemon:event", { type: "connection", data: { status } });
}

function readInfo() {
  try {
    return JSON.parse(fs.readFileSync(INFO_FILE, "utf8"));
  } catch {
    return null;
  }
}

async function healthy(candidate) {
  if (!candidate) return false;
  try {
    const res = await fetch(`http://127.0.0.1:${candidate.port}/health`, { signal: AbortSignal.timeout(1500) });
    const body = await res.json();
    return res.ok && body.ok && body.pid === candidate.pid;
  } catch {
    return false;
  }
}

function psQuote(text) {
  return `'${String(text).replace(/'/g, "''")}'`;
}

// The daemon reads game memory, so it runs as administrator: one UAC prompt.
function launchDaemon() {
  let file;
  let args;
  if (app.isPackaged) {
    file = path.join(process.resourcesPath, "TricksterDaemon.exe");
    args = "";
  } else {
    file = process.env.TRICKSTER_PYTHON || "pythonw.exe";
    args = `"${path.join(REPO, "scripts", "helper.pyw")}"`;
  }
  const command =
    `Start-Process -FilePath ${psQuote(file)} -Verb RunAs -WindowStyle Hidden` +
    (args ? ` -ArgumentList ${psQuote(args)}` : "") +
    ` -WorkingDirectory ${psQuote(app.isPackaged ? path.dirname(file) : REPO)}`;
  const child = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", command], {
    windowsHide: true,
    stdio: "ignore",
  });
  child.on("error", () => {});
}

async function connect({ allowLaunch }) {
  // Dev aid: TRICKSTER_FAKE_OFFLINE=1 shows the offline sheet without a daemon.
  if (!app.isPackaged && process.env.TRICKSTER_FAKE_OFFLINE) {
    // TRICKSTER_FAKE_OFFLINE=connecting holds the loader instead.
    setStatus(process.env.TRICKSTER_FAKE_OFFLINE === "connecting" ? "connecting" : "offline");
    return false;
  }
  setStatus("connecting");
  for (let i = 0; i < 120; i++) {
    const candidate = readInfo();
    if (await healthy(candidate)) {
      info = candidate;
      setStatus("connected");
      openStream();
      return true;
    }
    if (allowLaunch && !launched) {
      launched = true;
      launchDaemon();
    }
    if (!allowLaunch && i > 6) break;
    await new Promise((r) => setTimeout(r, 500));
  }
  setStatus("offline");
  return false;
}

// Server-Sent Events from the daemon, relayed to the renderer.
async function openStream() {
  if (stream) stream.abort();
  const controller = new AbortController();
  stream = controller;
  try {
    const res = await fetch(`http://127.0.0.1:${info.port}/events`, {
      headers: { "X-Token": info.token },
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`events ${res.status}`);
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        let type = "message";
        let data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) type = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        if (data) send("daemon:event", { type, data: JSON.parse(data) });
      }
    }
  } catch (err) {
    if (controller.signal.aborted) return;
  }
  if (stream === controller && !controller.signal.aborted) {
    stream = null;
    // Daemon restarted or went away: reconnect quietly, without a new UAC prompt.
    setTimeout(() => connect({ allowLaunch: false }), 1000);
  }
}

async function api(method, route, body) {
  if (!info) return { status: 0, body: { error: "데몬에 연결되지 않았습니다." } };
  try {
    const res = await fetch(`http://127.0.0.1:${info.port}${route}`, {
      method,
      headers: { "X-Token": info.token, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(10000),
    });
    const text = await res.text();
    return { status: res.status, body: text ? JSON.parse(text) : {} };
  } catch (err) {
    return { status: 0, body: { error: String(err.message || err) } };
  }
}

ipcMain.handle("daemon:api", (_e, method, route, body) => api(method, route, body));
ipcMain.handle("daemon:status", () => status);
ipcMain.handle("daemon:start", () => {
  launched = false;
  return connect({ allowLaunch: true });
});
ipcMain.handle("logs:save", async () => {
  if (!info) return { ok: false, error: "데몬에 연결되지 않았습니다." };
  const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
  const { canceled, filePath } = await dialog.showSaveDialog(win, {
    defaultPath: path.join(app.getPath("downloads"), `trickster-logs-${stamp}.zip`),
    filters: [{ name: "ZIP", extensions: ["zip"] }],
  });
  if (canceled || !filePath) return { ok: false, canceled: true };
  try {
    const res = await fetch(`http://127.0.0.1:${info.port}/logs/archive`, {
      headers: { "X-Token": info.token },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    fs.writeFileSync(filePath, Buffer.from(await res.arrayBuffer()));
    return { ok: true, path: filePath };
  } catch (err) {
    return { ok: false, error: String(err.message || err) };
  }
});
// ---- updates: GitHub Releases (latest.yml) through electron-updater ------
// state: idle | checking | available | downloading | installing
let update = { state: "idle" };

function setUpdate(next) {
  update = { ...update, ...next };
  send("update:event", update);
}

const FAKE_UPDATE = !app.isPackaged && process.env.TRICKSTER_FAKE_UPDATE;

// Update checks go to logs/updater.log, so 로그 다운로드 (the daemon zips the
// logs folder) shows why a banner did or did not appear.
const UPDATE_LOG = path.join(process.env.LOCALAPPDATA || "", "TricksterHelper", "logs", "updater.log");
function updateLog(level, ...args) {
  const text = args.map((a) => (a instanceof Error ? a.stack || a.message : String(a))).join(" ");
  const line = `${new Date().toISOString()} ${level} v${app.getVersion()} ${text}
`;
  try {
    fs.mkdirSync(path.dirname(UPDATE_LOG), { recursive: true });
    if (fs.existsSync(UPDATE_LOG) && fs.statSync(UPDATE_LOG).size > 512 * 1024) fs.renameSync(UPDATE_LOG, `${UPDATE_LOG}.1`);
    fs.appendFileSync(UPDATE_LOG, line);
  } catch {
    // logging must never break the app
  }
}

function initUpdater() {
  if (!app.isPackaged) {
    // Dev aid: TRICKSTER_FAKE_UPDATE=1 shows checking, then the banner, without a release.
    if (FAKE_UPDATE) {
      setUpdate({ state: "checking" });
      // TRICKSTER_FAKE_UPDATE=checking stays in the checking state.
      if (FAKE_UPDATE !== "checking")
        setTimeout(() => setUpdate({ state: "available", version: "9999.101.1" }), 1500);
    }
    return;
  }
  autoUpdater.logger = {
    info: (...a) => updateLog("INFO", ...a),
    warn: (...a) => updateLog("WARN", ...a),
    error: (...a) => updateLog("ERROR", ...a),
    debug: () => {},
  };
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = false;
  autoUpdater.on("checking-for-update", () => setUpdate({ state: "checking" }));
  autoUpdater.on("update-not-available", () => setUpdate({ state: "idle" }));
  autoUpdater.on("update-available", (info) => setUpdate({ state: "available", version: info.version }));
  autoUpdater.on("download-progress", (p) => setUpdate({ state: "downloading", percent: Math.round(p.percent) }));
  autoUpdater.on("update-downloaded", () => install());
  autoUpdater.on("error", (err) => {
    updateLog("ERROR", "update error:", err);
    if (update.state === "checking") setUpdate({ state: "idle" });
    if (update.state === "downloading") setUpdate({ state: "available", error: String(err.message || err) });
  });
  let lastCheck = 0;
  // On start and whenever the window gains focus (at most every 5 min, to
  // stay well inside GitHub's rate limits).
  const check = (minGap = 0) => {
    if (update.state !== "idle" || Date.now() - lastCheck < minGap) return;
    lastCheck = Date.now();
    setUpdate({ state: "checking" });
    autoUpdater
      .checkForUpdates()
      .then((result) => {
        if (update.state === "checking" && !result?.isUpdateAvailable) setUpdate({ state: "idle" });
      })
      .catch((err) => {
        updateLog("ERROR", "check failed:", err);
        if (update.state === "checking") setUpdate({ state: "idle" });
      });
  };
  check();
  win.on("focus", () => check(5 * 60 * 1000));
}

// The daemon exe lives in this app's resources folder and stays locked while
// it runs, so stop it before the installer replaces the files. The updated
// client starts a new daemon (one UAC prompt).
async function stopDaemon() {
  const running = info;
  if (!running) return;
  await api("POST", "/command", { cmd: "shutdown" });
  for (let i = 0; i < 20 && (await healthy(running)); i++) await new Promise((r) => setTimeout(r, 250));
  await new Promise((r) => setTimeout(r, 800)); // let the process exit and release its exe
}

// Claude Code / Codex keep TricksterMCP.exe (stdio) running for the whole
// session, which locks the file the installer must replace. It only relays
// requests to the daemon, so ending it loses nothing; after the update the
// MCP client reconnects to the same path (no re-registration).
function stopMcpServers() {
  return new Promise((resolve) => {
    execFile("taskkill", ["/IM", "TricksterMCP.exe", "/F"], { windowsHide: true }, (err) => {
      // exit code 128: none running
      setTimeout(resolve, err ? 0 : 500);
    });
  });
}

async function install() {
  setUpdate({ state: "installing" });
  if (stream) stream.abort();
  await stopDaemon();
  await stopMcpServers();
  autoUpdater.quitAndInstall(true, true);
}

ipcMain.handle("update:get", () => update);
ipcMain.handle("update:start", async () => {
  if (update.state !== "available") return;
  if (FAKE_UPDATE) {
    for (let p = 0; p <= 100; p += 20) {
      setUpdate({ state: "downloading", percent: p });
      await new Promise((r) => setTimeout(r, 300));
    }
    setUpdate({ state: "available", error: "개발 모드에서는 설치하지 않아요" });
    return;
  }
  setUpdate({ state: "downloading", percent: 0, error: null });
  autoUpdater.downloadUpdate().catch((err) => setUpdate({ state: "available", error: String(err.message || err) }));
});
ipcMain.handle("app:version", () => app.getVersion());

ipcMain.on("window:minimize", () => win && win.minimize());
ipcMain.on("window:close", () => win && win.close());

function createWindow() {
  win = new BrowserWindow({
    width: 375,
    height: 812,
    useContentSize: true,
    resizable: false,
    maximizable: false,
    frame: false,
    backgroundColor: "#17171c",
    title: "Trickster Helper",
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
    },
  });
  win.once("ready-to-show", () => win.show());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  if (process.env.VITE_DEV_SERVER_URL) win.loadURL(process.env.VITE_DEV_SERVER_URL);
  else win.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  win.webContents.once("did-finish-load", () => connect({ allowLaunch: true }));
  // Dev aid: TRICKSTER_SHOT=<dir> saves a capture of each tab, then quits.
  if (process.env.TRICKSTER_SHOT && !app.isPackaged) {
    win.webContents.once("did-finish-load", async () => {
      const wait = (ms) => new Promise((r) => setTimeout(r, ms));
      await wait(4000);
      for (const [i, name] of ["drill", "hunt", "map", "logs"].entries()) {
        await win.webContents.executeJavaScript(`document.querySelectorAll('.tab')[${i}].click()`);
        await wait(1200);
        const image = await win.webContents.capturePage();
        fs.writeFileSync(path.join(process.env.TRICKSTER_SHOT, `${name}.png`), image.toPNG());
      }
      app.quit();
    });
  }
}

// A source build must not share the installed app's single-instance lock
// (keyed on userData), or launching one silently focuses the other.
if (!app.isPackaged) app.setPath("userData", `${app.getPath("userData")}-dev`);

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
  app.whenReady().then(() => {
    createWindow();
    initUpdater();
  });
  // Closing the app ends the macro too: stop the daemon, then quit.
  app.on("window-all-closed", async () => {
    if (stream) stream.abort();
    stream = null;
    if (info) await api("POST", "/command", { cmd: "shutdown" });
    app.quit();
  });
}

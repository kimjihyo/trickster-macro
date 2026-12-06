const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("helper", {
  api: (method, route, body) => ipcRenderer.invoke("daemon:api", method, route, body),
  status: () => ipcRenderer.invoke("daemon:status"),
  startDaemon: () => ipcRenderer.invoke("daemon:start"),
  saveLogs: () => ipcRenderer.invoke("logs:save"),
  onEvent: (callback) => {
    const listener = (_e, event) => callback(event);
    ipcRenderer.on("daemon:event", listener);
    return () => ipcRenderer.removeListener("daemon:event", listener);
  },
  version: () => ipcRenderer.invoke("app:version"),
  update: () => ipcRenderer.invoke("update:get"),
  startUpdate: () => ipcRenderer.invoke("update:start"),
  onUpdate: (callback) => {
    const listener = (_e, state) => callback(state);
    ipcRenderer.on("update:event", listener);
    return () => ipcRenderer.removeListener("update:event", listener);
  },
  minimize: () => ipcRenderer.send("window:minimize"),
  close: () => ipcRenderer.send("window:close"),
});

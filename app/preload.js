// The only bridge between the page and the rest of Ghost
"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("ghost", {
  mac: process.platform === "darwin",
  ask: (cmd, args) => ipcRenderer.invoke("ask", cmd, args),
  do: (name, value) => ipcRenderer.invoke("do", name, value),
  on: (listener) => ipcRenderer.on("ghost", (_event, name, data) => listener(name, data)),
});

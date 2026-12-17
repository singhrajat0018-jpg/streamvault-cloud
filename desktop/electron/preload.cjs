const { contextBridge } = require("electron");
contextBridge.exposeInMainWorld("streamvault", {
  platform: process.platform,
  version: "1.0.0",
});

module.exports = {
  version: "4.0",
  title: "Aniimo STL",
  description: "Aniimo gallery shots -> TRELLIS mesh -> printable STL (watertight, scaled to mm).",
  menu: async (kernel, info) => {
    const installed = info.exists("app/env")
    const running = {
      install: info.running("install.js"),
      start: info.running("start.js"),
      update: info.running("update.js"),
      reset: info.running("reset.js"),
    }
    if (running.install) {
      return [{ default: true, icon: "fa-solid fa-plug", text: "Installing", href: "install.js" }]
    }
    if (!installed) {
      return [{ default: true, icon: "fa-solid fa-plug", text: "Install", href: "install.js" }]
    }
    if (running.start) {
      const local = info.local("start.js")
      const items = []
      if (local && local.url) {
        items.push({ default: true, icon: "fa-solid fa-rocket", text: "Open Aniimo STL", href: local.url + "?ts=" + Date.now() })
      }
      items.push({ default: !(local && local.url), icon: "fa-solid fa-terminal", text: "Terminal", href: "start.js" })
      return items
    }
    if (running.update) {
      return [{ default: true, icon: "fa-solid fa-terminal", text: "Updating", href: "update.js" }]
    }
    if (running.reset) {
      return [{ default: true, icon: "fa-solid fa-terminal", text: "Resetting", href: "reset.js" }]
    }
    // ?ts= makes Pinokio run the script anew instead of reopening the last (finished) terminal,
    // e.g. when it jumps to the default item right after Update finishes (same trick as UltraTex-Pinokio)
    return [
      { default: true, icon: "fa-solid fa-power-off", text: "Start", href: "start.js?ts=" + Date.now() },
      { icon: "fa-solid fa-plug", text: "Update", href: "update.js?ts=" + Date.now() },
      { icon: "fa-solid fa-plug", text: "Install", href: "install.js?ts=" + Date.now() },
      { icon: "fa-regular fa-circle-xmark", text: "Reset", href: "reset.js",
        confirm: "Remove the Python env? Downloaded shots, meshes and STL files in app/data are kept." },
    ]
  },
}

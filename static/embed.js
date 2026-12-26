(() => {
  "use strict";
  const script = document.currentScript;
  if (!script || document.querySelector("wvma-chat-widget")) return;
  let api;
  try {
    const sourceOrigin = new URL(script.src, location.href).origin;
    const configured = new URL(script.dataset.api || sourceOrigin, sourceOrigin);
    if (configured.origin !== sourceOrigin || !["https:", "http:"].includes(configured.protocol)) return;
    if (configured.protocol === "http:" && !["localhost", "127.0.0.1", "[::1]"].includes(configured.hostname)) return;
    api = configured.origin;
  } catch { return; }

  const host = document.createElement("wvma-chat-widget");
  const shadow = host.attachShadow({mode: "open"});
  const stylesheet = document.createElement("link");
  stylesheet.rel = "stylesheet";
  stylesheet.href = api + "/static/embed.css";
  const launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "launcher";
  launcher.setAttribute("aria-expanded", "false");
  launcher.setAttribute("aria-controls", "wvma-panel");
  const mark = document.createElement("span");
  mark.className = "launcher-mark";
  mark.setAttribute("aria-hidden", "true");
  mark.textContent = "WV";
  const label = document.createElement("span");
  label.textContent = "Ask WVMA";
  launcher.append(mark, label);
  const panel = document.createElement("section");
  panel.className = "panel";
  panel.id = "wvma-panel";
  panel.setAttribute("aria-label", "WVMA chatbot");
  panel.hidden = true;
  const frame = document.createElement("iframe");
  frame.title = "WVMA chatbot";
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox");
  frame.referrerPolicy = "no-referrer";
  panel.append(frame);
  shadow.append(stylesheet, panel, launcher);
  document.body.append(host);

  let loaded = false;
  function notifyOpen() {
    frame.contentWindow?.postMessage({type:"wvma-init"}, api);
  }
  function setOpen(open) {
    panel.hidden = !open;
    launcher.setAttribute("aria-expanded", String(open));
    label.textContent = open ? "Close chat" : "Ask WVMA";
    if (open && !loaded) {
      loaded = true;
      frame.src = api + "/widget";
      frame.addEventListener("load", notifyOpen);
    } else if (open) {
      notifyOpen();
      frame.focus();
    } else {
      launcher.focus();
    }
  }
  launcher.addEventListener("click", () => setOpen(panel.hidden));
  shadow.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) setOpen(false);
  });
  window.addEventListener("message", (event) => {
    if (event.origin === api && event.source === frame.contentWindow && event.data?.type === "wvma-close") setOpen(false);
  });
})();

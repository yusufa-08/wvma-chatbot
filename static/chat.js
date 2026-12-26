(() => {
  "use strict";
  const body = document.body;
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  const sendButton = document.getElementById("send-button");
  const messages = document.getElementById("messages");
  const intro = document.getElementById("intro");
  const suggestions = document.getElementById("suggestions");
  const status = document.getElementById("chat-status");
  const scroll = document.getElementById("chat-scroll");
  const maxMessage = Number(body.dataset.maxMessage) || 1200;
  const allowedTags = new Set(["p", "div", "span", "strong", "em", "b", "i", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "a", "br"]);
  const dropTags = new Set(["script", "style", "svg", "math", "iframe", "object", "embed", "template", "link", "meta", "base", "form", "input", "button", "audio", "video"]);
  const allowedClasses = new Set(["reply-card", "reply-title", "reply-link", "reply-note", "reply-meta", "place", "place-name", "place-role", "place-address", "prayer-table", "time-row"]);
  const allowedHosts = new Set(["wvmuslim.org", "www.wvmuslim.org", "givebutter.com", "www.givebutter.com", "www.google.com"]);
  let history = [];
  let active = null;
  let generation = 0;
  let parentOrigin = null;
  const embedOrigins = new Set(JSON.parse(body.dataset.embedOrigins || "[]"));

  function safeHref(href) {
    if (typeof href !== "string" || /[\s\u0000-\u001f\u007f\\]/.test(href)) return false;
    if (/^mailto:[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$/i.test(href) || /^tel:\+?[0-9]{7,15}$/i.test(href)) return true;
    try {
      const url = new URL(href);
      if (url.protocol !== "https:" || !allowedHosts.has(url.hostname) || url.username || url.password || (url.port && url.port !== "443")) return false;
      return url.hostname !== "www.google.com" || url.pathname === "/maps" || url.pathname.startsWith("/maps/");
    } catch { return false; }
  }

  // Never insert response HTML through innerHTML. Build only a small, safe
  // vocabulary of DOM nodes, even if a future API response is compromised.
  function appendSafe(node, target) {
    if (node.nodeType === Node.TEXT_NODE) {
      target.appendChild(document.createTextNode(node.textContent));
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const name = node.tagName.toLowerCase();
    if (dropTags.has(name)) return;
    const href = node.getAttribute("href");
    if (!allowedTags.has(name) || (name === "a" && !safeHref(href))) {
      for (const child of node.childNodes) appendSafe(child, target);
      return;
    }
    const el = document.createElement(name);
    for (const value of node.classList) if (allowedClasses.has(value)) el.classList.add(value);
    if (name === "a") {
      el.href = href;
      el.target = "_blank";
      el.rel = "noopener noreferrer";
    }
    for (const child of node.childNodes) appendSafe(child, el);
    target.appendChild(el);
  }

  function addMessage(role, content, isMarkup = false) {
    const row = document.createElement("div");
    row.className = "message " + role;
    const name = document.createElement("span");
    name.className = "message-name";
    name.textContent = role === "user" ? "You" : "WVMA assistant";
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    if (isMarkup) {
      const decoded = new DOMParser().parseFromString(String(content), "text/html");
      for (const node of decoded.body.childNodes) appendSafe(node, bubble);
    } else {
      bubble.textContent = content;
    }
    row.append(name, bubble);
    messages.append(row);
    scroll.scrollTop = scroll.scrollHeight;
    return {row, bubble};
  }

  function resizeInput() {
    input.style.height = "auto";
    input.style.height = Math.min(Math.max(input.scrollHeight, 40), 100) + "px";
  }

  function setBusy(busy) {
    sendButton.disabled = busy;
    for (const button of suggestions.querySelectorAll("button")) button.disabled = busy;
    status.textContent = busy ? "Finding information…" : "";
    form.setAttribute("aria-busy", String(busy));
  }

  function errorText(code) {
    if (code === 429) return "You're sending questions too quickly. Please wait a minute before trying again.";
    if (code === 413) return "This conversation is too long. Clear the chat or shorten your question.";
    if (code === 403) return "This website is not authorized to connect to the chatbot.";
    return "I couldn't connect right now. Please try again or contact WVMA directly.";
  }

  function showError(question, previous, code) {
    const {row, bubble} = addMessage("assistant", errorText(code));
    if (code !== 403 && code !== 413) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "retry";
      retry.textContent = "Try again";
      retry.addEventListener("click", () => {
        if (active) return;
        row.remove();
        sendQuestion(question, {previous, repeat: true});
      }, {once: true});
      bubble.appendChild(retry);
    }
  }

  async function sendQuestion(raw, retry = null) {
    const question = raw.trim();
    if (!question || active || question.length > maxMessage) return;
    for (const item of messages.querySelectorAll(".retry")) item.remove();
    const previous = retry ? retry.previous : history.slice(-12);
    if (!retry) {
      intro.hidden = true;
      suggestions.hidden = true;
      addMessage("user", question);
      history = [...previous, {sender: "user", text: question.slice(0, 1000)}].slice(-12);
    }
    input.value = "";
    resizeInput();
    setBusy(true);
    const current = ++generation;
    const controller = new AbortController();
    active = controller;
    const timeout = setTimeout(() => controller.abort(), 23000);
    try {
      const response = await fetch(body.dataset.askUrl, {
        method: "POST", credentials: "omit", cache: "no-store",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({message: question, history: previous.map(entry => ({sender: entry.sender, text: entry.text.slice(0, 1000)}))}),
        signal: controller.signal
      });
      if (current !== generation) return;
      if (!response.ok) {
        showError(question, previous, response.status);
        return;
      }
      const data = await response.json();
      if (current !== generation) return;
      if (!data || typeof data.reply !== "string" || data.reply.length > 50000) throw new Error("Invalid answer");
      const {bubble} = addMessage("assistant", data.reply, true);
      history = [...previous, {sender:"user", text:question.slice(0,1000)}, {sender:"bot", text:bubble.textContent.trim().slice(0,1000)}].slice(-12);
    } catch (_) {
      if (current === generation) showError(question, previous, 0);
    } finally {
      clearTimeout(timeout);
      if (current === generation) {
        active = null;
        setBusy(false);
        scroll.scrollTop = scroll.scrollHeight;
      }
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    sendQuestion(input.value);
  });
  input.addEventListener("input", resizeInput);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendQuestion(input.value);
    }
  });
  suggestions.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-question]");
    if (button) sendQuestion(button.dataset.question);
  });
  document.getElementById("clear-chat").addEventListener("click", () => {
    generation += 1;
    if (active) active.abort();
    active = null;
    history = [];
    messages.replaceChildren();
    intro.hidden = false;
    suggestions.hidden = false;
    input.value = "";
    resizeInput();
    setBusy(false);
    status.textContent = "Chat cleared.";
    input.focus();
    scroll.scrollTop = 0;
  });

  if (body.dataset.embedded === "true" && window.parent !== window) {
    window.addEventListener("message", (event) => {
      if (event.source === window.parent && embedOrigins.has(event.origin) && event.data?.type === "wvma-init") {
        parentOrigin = event.origin;
        // Shift keyboard focus into the panel on opening.
        input.focus();
      }
    });
    const close = () => { if (parentOrigin) window.parent.postMessage({type:"wvma-close"}, parentOrigin); };
    document.getElementById("close-chat").addEventListener("click", close);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });
  } else if (document.getElementById("close-chat")) {
    document.getElementById("close-chat").hidden = true;
  }
})();

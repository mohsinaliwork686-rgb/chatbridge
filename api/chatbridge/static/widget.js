/*
 * chatbridge website widget. One script tag, no build step, no dependencies:
 *
 *   <script src="https://help.example.com/widget.js" data-title="Quillbrook help" defer></script>
 *
 * Optional attributes: data-title, data-greeting, data-placeholder, data-open ("true" opens the
 * panel on load). The widget talks to the server it was loaded from. It lives in a shadow root,
 * so the page's styles can't reach it and its styles can't leak out.
 *
 * Accessibility: the launcher is a button with a text label and aria-expanded; the panel is a
 * labelled dialog (non-modal); new messages are announced by a polite live region; every control
 * has a visible label or an accessible name and a visible focus ring; Escape closes the panel and
 * returns focus to the launcher. On a narrow screen the panel fills it.
 *
 * Answer text is always inserted as text, never as HTML.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  if (!script || window.__chatbridgeLoaded) return;
  window.__chatbridgeLoaded = true;

  var base = new URL(script.src, document.baseURI).origin;
  var config = {
    title: script.getAttribute("data-title") || "Ask us",
    greeting:
      script.getAttribute("data-greeting") ||
      "Hello! Ask me a question and I'll answer from our documents, with the sources.",
    placeholder: script.getAttribute("data-placeholder") || "Type your question",
    open: script.getAttribute("data-open") === "true",
  };

  var STORAGE_KEY = "chatbridge-session";

  function newSession() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    var bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.prototype.map
      .call(bytes, function (b) {
        return ("0" + b.toString(16)).slice(-2);
      })
      .join("");
  }

  function session() {
    var id = null;
    try {
      id = window.localStorage.getItem(STORAGE_KEY);
    } catch (e) {
      id = null;
    }
    if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
      id = newSession();
      try {
        window.localStorage.setItem(STORAGE_KEY, id);
      } catch (e) {
        /* private window or blocked storage: this page view keeps its own session */
      }
    }
    return id;
  }

  var sessionId = session();

  var css = [
    ":host { all: initial; }",
    ".cb { --accent: #2f6f4e; --accent-ink: #ffffff; --bg: #ffffff; --ink: #1d2320;",
    "  --muted: #55605a; --line: #d7ddd9; --bot: #f1f4f2; --user: #2f6f4e; --user-ink: #ffffff;",
    "  --focus: #1a5fb4; --error: #a4262c;",
    "  font: 15px/1.45 system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; color: var(--ink); }",
    "@media (prefers-color-scheme: dark) { .cb { --accent: #6fcf97; --accent-ink: #0b1f14;",
    "  --bg: #17201b; --ink: #e8eee9; --muted: #a9b5ad; --line: #34413a; --bot: #222d27;",
    "  --user: #6fcf97; --user-ink: #0b1f14; --focus: #8ab4f8; --error: #ff8a8a; } }",
    ".launcher { position: fixed; right: 20px; bottom: 20px; z-index: 2147483000;",
    "  display: inline-flex; align-items: center; gap: 8px; min-height: 48px; padding: 0 18px;",
    "  border: 0; border-radius: 24px; background: var(--accent); color: var(--accent-ink);",
    "  font-family: inherit; font-size: 15px; font-weight: 600; cursor: pointer;",
    "  box-shadow: 0 4px 16px rgba(0,0,0,.2); }",
    ".launcher svg { width: 20px; height: 20px; }",
    "button:focus-visible, input:focus-visible, summary:focus-visible, a:focus-visible {",
    "  outline: 3px solid var(--focus); outline-offset: 2px; }",
    ".panel { position: fixed; right: 20px; bottom: 80px; z-index: 2147483001; width: 380px;",
    "  max-width: calc(100vw - 40px); height: min(600px, calc(100vh - 110px)); display: flex;",
    "  flex-direction: column; background: var(--bg); border: 1px solid var(--line);",
    "  border-radius: 14px; box-shadow: 0 12px 40px rgba(0,0,0,.25); overflow: hidden; }",
    ".panel[hidden] { display: none; }",
    "header { display: flex; align-items: center; justify-content: space-between; gap: 8px;",
    "  padding: 6px 6px 6px 16px; background: var(--accent); color: var(--accent-ink); }",
    "h2 { margin: 0; font-size: 16px; font-weight: 650; }",
    ".close { min-width: 44px; min-height: 44px; border: 0; border-radius: 8px;",
    "  background: transparent; color: inherit; font-family: inherit; font-size: 24px;",
    "  line-height: 1; cursor: pointer; }",
    ".log { flex: 1; overflow-y: auto; margin: 0; padding: 14px; list-style: none;",
    "  display: flex; flex-direction: column; gap: 10px; }",
    ".msg { max-width: 88%; padding: 9px 12px; border-radius: 12px; overflow-wrap: anywhere; }",
    ".msg p { margin: 0 0 6px; white-space: pre-wrap; } .msg p:last-of-type { margin-bottom: 0; }",
    ".bot { align-self: flex-start; background: var(--bot); border-bottom-left-radius: 4px; }",
    ".user { align-self: flex-end; background: var(--user); color: var(--user-ink);",
    "  border-bottom-right-radius: 4px; white-space: pre-wrap; }",
    ".busy { color: var(--muted); font-style: italic; }",
    ".sources { margin: 8px 0 0; padding: 8px 0 0; border-top: 1px solid var(--line);",
    "  font-size: 13px; }",
    ".sources h3 { margin: 0 0 4px; font-size: 12px; text-transform: uppercase;",
    "  letter-spacing: .04em; color: var(--muted); }",
    ".sources ul { margin: 0; padding: 0; list-style: none; }",
    ".sources li { margin: 2px 0; }",
    ".sources a { color: inherit; }",
    "details summary { cursor: pointer; min-height: 24px; }",
    "details blockquote { margin: 4px 0 6px; padding: 4px 8px;",
    "  border-left: 3px solid var(--accent); color: var(--muted); }",
    ".note { margin: 8px 0 0 !important; font-size: 13px; color: var(--muted); }",
    ".actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }",
    ".actions button, .handoff button, .send { min-height: 44px; padding: 0 14px;",
    "  border-radius: 8px; font-family: inherit; font-size: 14px; font-weight: 600; cursor: pointer; }",
    ".primary { border: 0; background: var(--accent); color: var(--accent-ink); }",
    ".secondary { border: 1px solid var(--line); background: var(--bg); color: var(--ink); }",
    ".handoff { margin-top: 10px; display: grid; gap: 6px; }",
    ".handoff label { font-size: 13px; font-weight: 600; }",
    ".handoff input { min-height: 44px; padding: 0 10px; border: 1px solid var(--line);",
    "  border-radius: 8px; background: var(--bg); color: var(--ink); font-family: inherit;",
    "  font-size: 16px; }",
    ".handoff .hint { font-size: 12px; color: var(--muted); margin: 0; }",
    ".handoff .error { font-size: 13px; color: var(--error); margin: 0; }",
    "form.ask { display: flex; gap: 8px; padding: 10px; border-top: 1px solid var(--line); }",
    "form.ask input { flex: 1; min-width: 0; min-height: 44px; padding: 0 12px;",
    "  border: 1px solid var(--line); border-radius: 8px; background: var(--bg);",
    "  color: var(--ink); font-family: inherit; font-size: 16px; }",
    ".send { border: 0; background: var(--accent); color: var(--accent-ink); }",
    ".send:disabled, .primary:disabled { opacity: .6; cursor: progress; }",
    ".footer { margin: 0; padding: 0 12px 8px; font-size: 11px; color: var(--muted); }",
    ".sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;",
    "  overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }",
    "@media (max-width: 520px) { .panel { inset: 0; width: 100vw; max-width: 100vw;",
    "  height: 100vh; height: 100dvh; border-radius: 0; border: 0; }",
    "  .launcher { right: 16px; bottom: 16px; }",
    "  .panel:not([hidden]) ~ .launcher { display: none; }",
    "  form.ask { padding-bottom: max(10px, env(safe-area-inset-bottom)); } }",
    "@media (prefers-reduced-motion: no-preference) { .panel { animation: rise .16s ease-out; } }",
    "@keyframes rise { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; } }",
  ].join("\n");

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === "text") node.textContent = value;
        else if (key === "class") node.className = value;
        else node.setAttribute(key, value === true ? "" : value);
      });
    }
    (children || []).forEach(function (child) {
      if (child) {
        node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
      }
    });
    return node;
  }

  var host = el("div", { id: "chatbridge-widget" });
  var root = host.attachShadow({ mode: "open" });
  root.appendChild(el("style", { text: css }));
  var wrap = el("div", { class: "cb" });
  root.appendChild(wrap);

  var uid = "cb" + Math.random().toString(36).slice(2, 8);
  var titleId = uid + "-title";
  var inputId = uid + "-input";

  var log = el("ol", { class: "log", role: "log", "aria-live": "polite", "aria-label": "Messages" });
  var input = el("input", {
    id: inputId,
    type: "text",
    name: "question",
    autocomplete: "off",
    enterkeyhint: "send",
    maxlength: "2000",
    placeholder: config.placeholder,
  });
  var sendButton = el("button", { class: "send", type: "submit", text: "Send" });
  var form = el("form", { class: "ask", "aria-label": "Ask a question" }, [
    el("label", { class: "sr", for: inputId, text: "Your question" }),
    input,
    sendButton,
  ]);
  var closeButton = el("button", {
    class: "close",
    type: "button",
    "aria-label": "Close " + config.title,
    text: "×",
  });
  var panel = el(
    "section",
    {
      class: "panel",
      role: "dialog",
      "aria-modal": "false",
      "aria-labelledby": titleId,
      hidden: true,
    },
    [
      el("header", null, [el("h2", { id: titleId, text: config.title }), closeButton]),
      log,
      form,
      el("p", {
        class: "footer",
        text: "Answers come from our documents and can be wrong: check the sources.",
      }),
    ]
  );
  var launcher = el("button", {
    class: "launcher",
    type: "button",
    "aria-expanded": "false",
    "aria-haspopup": "dialog",
  });
  var svgNs = "http://www.w3.org/2000/svg";
  var icon = document.createElementNS(svgNs, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-width", "2");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  var bubblePath = document.createElementNS(svgNs, "path");
  bubblePath.setAttribute("d", "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z");
  icon.appendChild(bubblePath);
  launcher.appendChild(icon);
  launcher.appendChild(el("span", { text: config.title }));
  wrap.appendChild(panel);
  wrap.appendChild(launcher);

  var greeted = false;
  var busy = false;

  function open() {
    panel.hidden = false;
    launcher.setAttribute("aria-expanded", "true");
    if (!greeted) {
      greeted = true;
      addBot({ text: config.greeting, sources: [] });
    }
    input.focus();
  }

  function close() {
    panel.hidden = true;
    launcher.setAttribute("aria-expanded", "false");
    launcher.focus();
  }

  launcher.addEventListener("click", function () {
    if (panel.hidden) open();
    else close();
  });
  closeButton.addEventListener("click", close);
  wrap.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !panel.hidden) {
      event.preventDefault();
      close();
    }
  });

  function paragraphs(text) {
    return text.split(/\n{2,}/).map(function (part) {
      return el("p", { text: part });
    });
  }

  function scrollDown() {
    log.scrollTop = log.scrollHeight;
  }

  function addUser(text) {
    log.appendChild(
      el("li", { class: "msg user" }, [el("span", { class: "sr", text: "You: " }), text])
    );
    scrollDown();
  }

  function sourceList(sources) {
    if (!sources || !sources.length) return null;
    var items = sources.map(function (source) {
      var label = source.section ? source.title + " › " + source.section : source.title;
      var name =
        source.url && /^https?:\/\//.test(source.url)
          ? el("a", { href: source.url, target: "_blank", rel: "noopener noreferrer", text: label })
          : label;
      if (!source.snippet) return el("li", null, [name]);
      return el("li", null, [
        el("details", null, [
          el("summary", null, [name]),
          el("blockquote", { text: source.snippet }),
        ]),
      ]);
    });
    return el("div", { class: "sources" }, [
      el("h3", { text: sources.length === 1 ? "Source" : "Sources" }),
      el("ul", null, items),
    ]);
  }

  function unsupportedNote(count) {
    if (!count) return null;
    var text =
      count === 1
        ? "1 sentence in this answer couldn't be checked against the sources."
        : count + " sentences in this answer couldn't be checked against the sources.";
    return el("p", { class: "note", text: text });
  }

  function addBot(reply) {
    var children = [el("span", { class: "sr", text: config.title + ": " })].concat(
      paragraphs(reply.text || "")
    );
    var bubble = el("li", { class: "msg bot" }, children);
    var list = sourceList(reply.sources);
    if (list) bubble.appendChild(list);
    var note = unsupportedNote(reply.unsupported);
    if (note) bubble.appendChild(note);
    if (reply.offer) bubble.appendChild(offer());
    log.appendChild(bubble);
    scrollDown();
    return bubble;
  }

  function offer() {
    var box = el("div");
    var yes = el("button", { class: "primary", type: "button", text: "Pass my question on" });
    var no = el("button", { class: "secondary", type: "button", text: "No thanks" });
    var actions = el("div", { class: "actions" }, [yes, no]);
    box.appendChild(
      el("p", {
        class: "note",
        text: "Would you like me to pass your question to the team? Someone will reply by email.",
      })
    );
    box.appendChild(actions);

    yes.addEventListener("click", function () {
      actions.remove();
      var emailId = uid + "-email-" + Math.random().toString(36).slice(2, 6);
      var hintId = emailId + "-hint";
      var errorId = emailId + "-error";
      var email = el("input", {
        id: emailId,
        type: "email",
        name: "email",
        autocomplete: "email",
        inputmode: "email",
        required: true,
        "aria-describedby": hintId,
      });
      var error = el("p", { class: "error", id: errorId, role: "alert", hidden: true });
      var submit = el("button", {
        class: "primary",
        type: "submit",
        text: "Send my email address",
      });
      var handoff = el("form", { class: "handoff", novalidate: true }, [
        el("label", { for: emailId, text: "Your email address" }),
        email,
        el("p", {
          class: "hint",
          id: hintId,
          text: "We'll use it only to reply to this question.",
        }),
        error,
        submit,
      ]);
      handoff.addEventListener("submit", function (event) {
        event.preventDefault();
        var value = email.value.trim();
        if (!value || !email.checkValidity()) {
          error.textContent = "Please enter an email address, like name@example.com.";
          error.hidden = false;
          email.setAttribute("aria-invalid", "true");
          email.setAttribute("aria-describedby", hintId + " " + errorId);
          email.focus();
          return;
        }
        submit.disabled = true;
        post("/widget/handoff", { session: sessionId, email: value }).then(function (reply) {
          if (reply.kind === "lead") handoff.remove();
          else submit.disabled = false;
          addBot(reply);
        });
      });
      box.appendChild(handoff);
      email.focus();
    });

    no.addEventListener("click", function () {
      actions.remove();
      post("/widget/handoff", { session: sessionId, decline: true }).then(addBot);
    });
    return box;
  }

  function post(path, payload) {
    return fetch(base + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (response) {
        return response
          .json()
          .catch(function () {
            return {};
          })
          .then(function (data) {
            if (data && typeof data.text === "string") return data;
            throw new Error("HTTP " + response.status);
          });
      })
      .catch(function () {
        return {
          kind: "error",
          text: "I couldn't reach the help service. Please try again in a moment.",
          sources: [],
        };
      });
  }

  function ask(text) {
    text = (text || "").trim();
    if (!text || busy) return Promise.resolve(null);
    busy = true;
    sendButton.disabled = true;
    addUser(text);
    var waiting = el("li", { class: "msg bot busy", text: "Looking that up…" });
    log.setAttribute("aria-busy", "true");
    log.appendChild(waiting);
    scrollDown();
    return post("/widget/ask", { session: sessionId, text: text }).then(function (reply) {
      waiting.remove();
      log.removeAttribute("aria-busy");
      busy = false;
      sendButton.disabled = false;
      addBot(reply);
      return reply;
    });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = input.value;
    input.value = "";
    ask(text);
  });

  function mount() {
    document.body.appendChild(host);
    if (config.open) open();
  }

  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount);

  window.chatbridge = { open: open, close: close, ask: ask };
})();

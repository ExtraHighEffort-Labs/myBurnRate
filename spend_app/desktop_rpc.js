// This script is inserted into the two in-memory documents by the Windows host.
(() => {
  "use strict";
  if (window !== window.top || location.href !== "https://myburnrate.invalid/") return;
  const transport = window.chrome.webview;
  const methods = /*METHODS*/[];
  const pending = new Map();
  let nextId = 0;
  const api = Object.create(null);
  for (const method of methods) {
    api[method] = (...args) => new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error("Desktop operation timed out"));
      }, 300000);
      pending.set(id, { resolve, reject, timer });
      try {
        transport.postMessage({ id, method, args });
      } catch (error) {
        clearTimeout(timer);
        pending.delete(id);
        reject(error);
      }
    });
  }
  transport.addEventListener("message", event => {
    const answer = event.data;
    if (!answer || !Number.isSafeInteger(answer.id)) return;
    const call = pending.get(answer.id);
    if (!call) return;
    clearTimeout(call.timer);
    pending.delete(answer.id);
    if (answer.ok === true) call.resolve(answer.result);
    else call.reject(new Error("Desktop operation failed"));
  });
  // Preserve the page's existing Promise-based API without a .NET host object.
  Object.defineProperty(window, "pywebview", {
    value: Object.freeze({ api: Object.freeze(api) }),
    writable: false, configurable: false
  });
  if (api.get_initial_state) {
    document.addEventListener("mousedown", event => {
      if (event.button !== 0 || !event.isTrusted) return;
      const target = event.target;
      if (!target.closest(".pywebview-drag-region") ||
          target.closest("button, input, a, textarea, select, [role=button], [contenteditable]")) return;
      event.preventDefault();
      transport.postMessage({ action: "drag" });
    });
  }
})();

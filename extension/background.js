const HOST = "org.icp.native";

function nativeRequest(payload) {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendNativeMessage(HOST, payload, (response) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, error: chrome.runtime.lastError.message });
        } else {
          resolve(response || { ok: false, error: "no response" });
        }
      });
    } catch (e) {
      resolve({ ok: false, error: String(e) });
    }
  });
}

const FORWARDED = new Set(["ping", "match", "totp"]);

// The token the desktop app issued when this browser was paired (see icp/vault/pairing.py).
function storedToken() {
  return new Promise((resolve) =>
    chrome.storage.local.get("pairingToken", (v) => resolve((v && v.pairingToken) || "")));
}

function browserName() {
  const ua = navigator.userAgent;
  if (/Firefox\//.test(ua)) return "Firefox";
  if (navigator.brave) return "Brave";
  if (/Edg\//.test(ua)) return "Microsoft Edge";
  if (/Vivaldi\//.test(ua)) return "Vivaldi";
  if (/OPR\//.test(ua)) return "Opera";
  return "Chromium";
}

async function pair(code) {
  const r = await nativeRequest({ cmd: "pair", code, browser: browserName() });
  if (r.ok && r.token) await chrome.storage.local.set({ pairingToken: r.token });
  return r.ok ? { ok: true } : r;
}

async function forward(message) {
  const r = await nativeRequest({ ...message, token: await storedToken() });
  if (r && r.needsPairing) await chrome.storage.local.remove("pairingToken");
  return r;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message && message.cmd === "requestPairing") {
    nativeRequest({ cmd: "requestPairing" }).then(sendResponse);
    return true;
  }
  if (message && message.cmd === "pair") {
    pair(String(message.code || "")).then(sendResponse);
    return true;
  }
  if (message && FORWARDED.has(message.cmd)) {
    forward(message).then(sendResponse);
    return true; // async
  }
  sendResponse({ ok: false, error: "unknown message" });
  return false;
});

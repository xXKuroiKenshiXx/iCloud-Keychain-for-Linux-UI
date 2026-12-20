const statusEl = document.getElementById("status");
const listEl = document.getElementById("list");
const subEl = document.getElementById("subcount");

function activeDomain() {
  return new Promise((resolve) => {
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      try {
        resolve(tabs[0] ? new URL(tabs[0].url).hostname : "");
      } catch (_) {
        resolve("");
      }
    });
  });
}

function send(msg) {
  return new Promise((resolve) =>
    chrome.runtime.sendMessage(msg, (r) => resolve(r || { ok: false, error: "no response" })));
}

function activeTabId() {
  return new Promise((resolve) =>
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => resolve(tabs[0] && tabs[0].id)));
}

// Frame 0 only; the content script owns field detection.
async function fillOnPage(cred) {
  const tabId = await activeTabId();
  if (tabId != null) chrome.tabs.sendMessage(tabId, { cmd: "fill", credential: cred }, { frameId: 0 });
}

async function copyCode(cred) {
  const fresh = await send({ cmd: "totp", domain: await activeDomain(), username: cred.username });
  if (fresh.ok) cred.totp = fresh.totp;
  await navigator.clipboard.writeText(cred.totp.code);
}

const tickers = [];
setInterval(() => tickers.forEach((paint) => paint()), 1000);

function codeChip(cred) {
  const el = document.createElement("div");
  el.className = "code";
  el.title = "Copy verification code";
  let copied = 0;
  const paint = () => {
    if (Date.now() < copied) return;
    const left = Math.max(0, Math.round(cred.totp.expires - Date.now() / 1000));
    el.textContent = `${cred.totp.code} ${left}s`;
  };
  paint();
  tickers.push(paint);
  el.addEventListener("click", (e) => {
    e.stopPropagation();
    copyCode(cred).then(() => { copied = Date.now() + 1500; el.textContent = "Copied"; });
  });
  return el;
}

function avatarText(c) {
  const s = (c.username || c.title || c.domain || "?").trim();
  return s.charAt(0) || "?";
}

// Like iCloud Passwords on Windows: the first time, the popup asks for the code the app shows.
function askForCode(message) {
  subEl.textContent = "Not paired";
  const form = document.createElement("form");
  form.className = "pair";
  form.innerHTML =
    `<p>Enter the code iCloud Keychain shows on this computer. If it doesn't appear, open the ` +
    `app's <b>Browsers</b> section and click <b>Show Code</b>.</p>` +
    `<input inputmode="numeric" autocomplete="off" maxlength="6" placeholder="000000" ` +
    `aria-label="Pairing code" required pattern="[0-9]{6}">` +
    `<button type="submit">Pair</button><div class="err"></div>`;
  const input = form.querySelector("input");
  const err = form.querySelector(".err");
  if (message) err.textContent = message;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    const r = await send({ cmd: "pair", code: input.value.trim() });
    if (r.ok) {
      main();
    } else {
      err.textContent = r.error || "Pairing failed.";
      input.select();
    }
  });
  statusEl.replaceChildren(form);
  listEl.innerHTML = "";
  input.focus();
}

async function main() {
  const ping = await send({ cmd: "ping" });
  if (ping.needsPairing) {
    send({ cmd: "requestPairing" });
    askForCode("");
    return;
  }
  if (!ping.ok) {
    subEl.textContent = "Not connected";
    const error = document.createElement("span");
    error.className = "err";
    error.textContent = ping.error || "Unable to contact the host.";
    statusEl.replaceChildren(error);
    return;
  }
  const domain = await activeDomain();
  const resp = await send({ cmd: "match", domain });
  const creds = resp.ok ? resp.credentials : [];

  subEl.textContent = `${ping.count.toLocaleString()} saved logins`;
  const n = creds.length;
  statusEl.textContent = domain
    ? `${n} ${n === 1 ? "login" : "logins"} for ${domain}`
    : `${ping.count} saved | open a site to autofill`;

  listEl.innerHTML = "";
  for (const c of creds) {
    const div = document.createElement("div");
    div.className = "cred";
    div.innerHTML =
      `<div class="avatar"></div>` +
      `<div class="meta"><div class="u"></div><div class="d"></div></div>` +
      `<div class="fill">Fill -></div>`;
    div.querySelector(".avatar").textContent = avatarText(c);
    div.querySelector(".u").textContent = c.username || "(no username)";
    div.querySelector(".d").textContent = c.title || c.domain;
    if (c.totp) div.insertBefore(codeChip(c), div.querySelector(".fill"));
    div.addEventListener("click", () => { fillOnPage(c); window.close(); });
    listEl.appendChild(div);
  }
}

main();

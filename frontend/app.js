// KisanVaani web app: plain JS, no build step. Talks only to the gateway (same origin).
// Identity is sent as X-User-Id / X-User-Role / X-User-District headers; the gateway checks
// them against the database, so switching role here cannot widen what a user may see.
"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  role: "farmer",
  userId: localStorage.getItem("kv.user") || "",
  district: localStorage.getItem("kv.district") || "",
  me: null,
  photo: null,
  audio: null,
  recorder: null,
  // Bumped every time the signed-in user changes. Async work (a /chat call, a queue refresh, a
  // recording) remembers the value it started with and drops its result if it no longer matches,
  // so a slow answer for the previous user can never appear in the next user's chat.
  session: 0,
};

const HINTS = {
  farmer: "Farmers see only their own records.",
  field_officer: "Field officers see farmers in their district.",
  expert: "Experts see a farmer only through an open escalation in their domain.",
};

// ---------- helpers ---------------------------------------------------------------------
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function headers(extra = {}) {
  const h = { ...extra };
  if (state.userId) h["X-User-Id"] = state.userId;
  if (state.role) h["X-User-Role"] = state.role;
  if (state.district) h["X-User-District"] = state.district;
  return h;
}

async function api(path, options = {}) {
  const res = await fetch(path, { ...options, headers: headers(options.headers) });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
  return body;
}

function scrollDown() {
  const main = document.querySelector("main");
  main.scrollTop = main.scrollHeight;
}

// ---------- identity ---------------------------------------------------------------------
function setRole(role) {
  state.role = role;
  document.querySelectorAll(".role").forEach((b) => {
    const on = b.dataset.role === role;
    b.classList.toggle("active", on);
    b.setAttribute("aria-checked", String(on));
  });
  $("user-id").placeholder = role === "farmer" ? "ID e.g. F0001" : "Staff ID e.g. S001";
  $("hint").textContent = HINTS[role];
}

// Switching to a different farmer_id / staff_id starts a clean conversation: the previous
// user's questions and answers (loans, balances, orders) must not stay on screen for the next
// person using the same phone. Nothing is kept in storage, for the same reason.
function resetSession() {
  state.session += 1;
  state.me = null;
  if (state.recorder && state.recorder.state === "recording") state.recorder.stop();   // discarded in onstop
  $("messages").replaceChildren();
  $("text").value = "";
  clearAttachment();
  $("queue-list").replaceChildren();
  $("queue-count").textContent = "";
  showTab("chat");
}

async function signIn() {
  const userId = $("user-id").value.trim();
  if (userId !== state.userId) resetSession();
  state.userId = userId;
  state.district = $("district").value.trim();
  const who = $("who");
  const session = state.session;
  try {
    const me = await api("/me");
    if (session !== state.session) return;        // user switched again while /me was in flight
    state.me = me;
    localStorage.setItem("kv.user", state.userId);
    localStorage.setItem("kv.district", state.district);
    const parts = [me.user_id, me.role.replace("_", " ")];
    if (me.district) parts.push(me.district);
    if (me.domains.length) parts.push(me.domains.join(", "));
    who.textContent = "Signed in: " + parts.join(" · ");
    who.classList.remove("error");
    refreshQueue();
  } catch (err) {
    if (session !== state.session) return;
    state.me = null;
    who.textContent = err.message;
    who.classList.add("error");
  }
}

// ---------- chat rendering ------------------------------------------------------------------
function addUser(text, extras = {}) {
  const li = el("li", "msg user", text || "");
  if (extras.photoUrl) {
    const img = el("img");
    img.src = extras.photoUrl;
    img.alt = "Leaf photo";
    li.appendChild(img);
  }
  if (extras.audioUrl) {
    const a = el("audio");
    a.controls = true;
    a.src = extras.audioUrl;
    li.appendChild(a);
  }
  $("messages").appendChild(li);
  scrollDown();
}

function addBot(resp, extras = {}) {
  const li = el("li", "msg bot " + (resp.action || ""));
  if (extras.transcript) li.appendChild(el("div", "transcript", "Heard: " + extras.transcript));
  li.appendChild(document.createTextNode(resp.answer));
  if (resp.escalation) {
    const e = resp.escalation;
    li.appendChild(el("div", "ticket",
      `Ticket ${e.escalation_id || e.ticket_id} · ${e.domain} · assigned to ${e.assigned_to || "expert team"} · ${e.status}`));
  }
  if (extras.speech && extras.speech.audio_base64) {
    const a = el("audio");
    a.controls = true;
    a.src = `data:${extras.speech.mime || "audio/wav"};base64,${extras.speech.audio_base64}`;
    li.appendChild(a);
  }
  const meta = el("div", "meta");
  meta.appendChild(el("span", "badge action " + resp.action, resp.action.replaceAll("_", " ")));
  (resp.agents || []).forEach((a) => meta.appendChild(el("span", "badge", a)));
  const seen = new Set();
  (resp.sources || []).forEach((s) => {
    const label = s.ref + (s.detail ? ` · ${s.detail}` : "");
    if (seen.has(label)) return;
    seen.add(label);
    const b = el("span", "badge source", s.ref);
    b.title = label;
    meta.appendChild(b);
  });
  li.appendChild(meta);
  $("messages").appendChild(li);
  scrollDown();
  if (resp.escalation) refreshQueue();
}

function addError(message) {
  const li = el("li", "msg bot refuse", message);
  $("messages").appendChild(li);
  scrollDown();
}

// ---------- attachments -------------------------------------------------------------------
function clearAttachment() {
  state.photo = null;
  state.audio = null;
  $("photo").value = "";
  $("attachment").hidden = true;
  $("photo-preview").hidden = true;
  $("rec-preview").hidden = true;
}

function showPhoto(file) {
  clearAttachment();
  state.photo = file;
  $("photo-preview").src = URL.createObjectURL(file);
  $("photo-preview").hidden = false;
  $("attachment").hidden = false;
}

async function toggleMic() {
  const btn = $("mic");
  if (state.recorder && state.recorder.state === "recording") {
    state.recorder.stop();
    return;
  }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    $("hint").textContent = "Recording is not supported in this browser.";
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const session = state.session;
    const chunks = [];
    const rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      btn.setAttribute("aria-pressed", "false");
      if (session !== state.session) return;      // recorded by the previous user: discard
      clearAttachment();
      state.audio = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
      $("rec-preview").src = URL.createObjectURL(state.audio);
      $("rec-preview").hidden = false;
      $("attachment").hidden = false;
      $("hint").textContent = "Recorded. Press Send. (Offline mode: also type what you said.)";
    };
    rec.start();
    state.recorder = rec;
    btn.setAttribute("aria-pressed", "true");
    $("hint").textContent = "Recording… tap the mic again to stop.";
  } catch (err) {
    $("hint").textContent = "Microphone not available: " + err.message;
  }
}

// ---------- send --------------------------------------------------------------------------
async function send(evt) {
  evt.preventDefault();
  if (!state.me) {
    $("who").textContent = "Enter your ID and press Use first.";
    $("who").classList.add("error");
    return;
  }
  const text = $("text").value.trim();
  const language = $("language").value;
  const photo = state.photo;
  const audio = state.audio;
  if (!text && !photo && !audio) return;

  const session = state.session;
  const current = () => session === state.session;
  $("send").disabled = true;
  try {
    if (audio) {
      addUser(text ? `🎤 ${text}` : "🎤", { audioUrl: URL.createObjectURL(audio) });
      const fd = new FormData();
      fd.append("audio", audio, "question.webm");
      fd.append("language", language);
      fd.append("hint", text);
      const out = await api("/voice", { method: "POST", body: fd });
      if (!current()) return;
      if (!out.response) addError(out.transcript.error || "Could not understand the recording.");
      else addBot(out.response, { transcript: out.transcript.text, speech: out.speech });
    } else if (photo) {
      addUser(text, { photoUrl: URL.createObjectURL(photo) });
      const fd = new FormData();
      fd.append("image", photo, photo.name || "leaf.jpg");
      fd.append("text", text);
      fd.append("language", language);
      const resp = await api("/vision", { method: "POST", body: fd });
      if (!current()) return;
      addBot(resp);
    } else {
      addUser(text);
      const resp = await api("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language }),
      });
      if (!current()) return;
      addBot(resp);
    }
    $("text").value = "";
    clearAttachment();
  } catch (err) {
    if (current()) addError(err.message);
  } finally {
    $("send").disabled = false;
  }
}

// ---------- expert queue ------------------------------------------------------------------
async function refreshQueue() {
  const list = $("queue-list");
  list.replaceChildren();
  if (!state.me) {
    list.appendChild(el("li", "empty", "Sign in to see escalations."));
    return;
  }
  const session = state.session;
  try {
    const status = $("queue-status").value;
    const { escalations } = await api(`/escalations?status=${encodeURIComponent(status)}`);
    if (session !== state.session) return;        // queue of the previous user
    $("queue-count").textContent = status === "open" && escalations.length ? escalations.length : "";
    if (!escalations.length) list.appendChild(el("li", "empty", "No escalations."));
    escalations.forEach((e) => list.appendChild(queueItem(e)));
  } catch (err) {
    if (session !== state.session) return;
    list.appendChild(el("li", "empty", err.message));
  }
}

function queueItem(e) {
  const li = el("li", "q-item");
  li.appendChild(el("h3", null, `${e.escalation_id} · ${e.domain} · ${e.status}`));
  li.appendChild(el("div", "q-meta",
    `${e.created_at || ""} · farmer ${e.farmer_id || "-"} · asked by ${e.asked_by} (${e.asked_by_role}) · ` +
    `rule ${e.rule} · ${e.language} · ${e.channel} · assigned ${e.assigned_to || "-"}`));
  li.appendChild(el("p", null, "Q: " + e.question));
  if (e.answer_shown) li.appendChild(el("p", "q-meta", "Told: " + e.answer_shown));
  if (e.resolution) li.appendChild(el("p", null, "Expert: " + e.resolution));
  if (state.me && state.me.role === "expert" && e.status === "open") {
    const form = el("form");
    const ta = el("textarea");
    ta.placeholder = "Advice for the farmer";
    ta.required = true;
    const btn = el("button", null, "Resolve");
    form.append(ta, btn);
    form.addEventListener("submit", async (evt) => {
      evt.preventDefault();
      btn.disabled = true;
      try {
        await api(`/escalations/${encodeURIComponent(e.escalation_id)}/resolve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ resolution: ta.value.trim() }),
        });
        refreshQueue();
      } catch (err) {
        btn.disabled = false;
        alert(err.message);
      }
    });
    li.appendChild(form);
  }
  return li;
}

// ---------- wiring --------------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === name;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", String(on));
  });
  document.querySelectorAll(".panel").forEach((p) => {
    p.hidden = p.id !== name;
    p.classList.toggle("active", p.id === name);
  });
  $("composer").hidden = name !== "chat";
  if (name === "queue") refreshQueue();
}

document.querySelectorAll(".role").forEach((b) => b.addEventListener("click", () => setRole(b.dataset.role)));
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
$("login").addEventListener("submit", (e) => { e.preventDefault(); signIn(); });
$("ask").addEventListener("submit", send);
$("photo").addEventListener("change", (e) => e.target.files[0] && showPhoto(e.target.files[0]));
$("clear-attachment").addEventListener("click", clearAttachment);
$("mic").addEventListener("click", toggleMic);
$("queue-refresh").addEventListener("click", refreshQueue);
$("queue-status").addEventListener("change", refreshQueue);

const savedRole = state.userId.startsWith("F") ? "farmer" : (localStorage.getItem("kv.role") || "farmer");
setRole(savedRole);
document.querySelectorAll(".role").forEach((b) => b.addEventListener("click", () => localStorage.setItem("kv.role", b.dataset.role)));
$("user-id").value = state.userId;
$("district").value = state.district;
if (state.userId) signIn();

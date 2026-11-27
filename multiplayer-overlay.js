import { getRaceSurfaceBounds } from "./js/core/race-surface.js";

const mp$ = (id) => document.getElementById(id);
const mpKeyMap = {
  p1: { whip: "w", spur: "q", block: "a" },
  p2: { whip: "i", spur: "o", block: "l" },
  p3: { whip: "b", spur: "v", block: "c" }
};
let mpSocket = null, mpPlayerId = null, mpRoomCode = null, mpRoomState = null, mpLocalStarted = false, mpFinishedShown = false;
let mpFullHorseRoster = null, mpFurlongRanks = [], mpFurlongProgress = 0, mpSetupInitialized = false;
const mpHorseSizeKey = "horsewhip.raceView.horseSize.v3";
const mpHorseGapKey = "horsewhip.raceView.horseGap";
const mpNameModeKey = "horsewhip.raceView.nameMode.v2";
const mpNameSizeKey = "horsewhip.raceView.nameSize";
const mpCameraViewKey = "horsewhip.raceView.camera";
const mpRaceDefaults = { runnerCount: 12, furlongs: 13, whips: 10, spurs: 3, blocks: 5, aiActions: true };
let mpRaceSettings = { ...mpRaceDefaults };
let mpHorseSizePct = Math.max(50, Math.min(400, mpReadPreference(mpHorseSizeKey, 100)));
let mpHorseGapPx = mpReadPreference(mpHorseGapKey, null);
let mpHorseNameMode = (() => { try { return localStorage.getItem(mpNameModeKey) || "behind"; } catch { return "behind"; } })();
let mpHorseNameSize = Math.max(8, Math.min(22, mpReadPreference(mpNameSizeKey, 12)));
let mpCameraView = (() => { try { return localStorage.getItem(mpCameraViewKey) || "race"; } catch { return "race"; } })();
function mpReadPreference(key, fallback) {
  try {
    const value = localStorage.getItem(key);
    return value === null ? fallback : Number(value);
  } catch { return fallback; }
}
const mpRaceHorseArt = Array.from({ length: 12 }, (_, index) => {
  const image = new Image();
  image.src = `assets/reference-race/horses/Horse${index + 1}.gif`;
  image.onload = mpInstallRaceHorseArt;
  return image;
});

function mpFitMobileTrack() {
  const horses = window.horses;
  const params = window.gameState?.params;
  if (!horses?.length || !params) return;
  const surface = getRaceSurfaceBounds(params.VIEW_H);
  const maxGap = Math.max(6, Math.min(90, Math.floor((surface.bottom - surface.top) / horses.length)));
  const minGap = Math.min(6, maxGap);
  const defaultGap = Math.max(minGap, Math.floor(maxGap * 0.88));
  if (!Number.isFinite(mpHorseGapPx)) mpHorseGapPx = defaultGap;
  mpHorseGapPx = Math.max(minGap, Math.min(maxGap, mpHorseGapPx));

  const sizeInput = mp$("mpHorseSize"), gapInput = mp$("mpHorseGap");
  if (sizeInput) { sizeInput.max = "400"; sizeInput.value = String(mpHorseSizePct); }
  if (gapInput) {
    gapInput.min = String(minGap);
    gapInput.max = String(maxGap);
    gapInput.value = String(mpHorseGapPx);
  }
  if (mp$("mpHorseSizeValue")) mp$("mpHorseSizeValue").textContent = `${mpHorseSizePct}%`;
  if (mp$("mpHorseGapValue")) mp$("mpHorseGapValue").textContent = `${mpHorseGapPx} px`;
  if (mp$("mpNameMode")) mp$("mpNameMode").value = mpHorseNameMode;
  if (mp$("mpNameSize")) mp$("mpNameSize").value = String(mpHorseNameSize);
  if (mp$("mpNameSizeValue")) mp$("mpNameSizeValue").textContent = `${mpHorseNameSize} px`;
  if (mp$("mpCameraView")) mp$("mpCameraView").value = mpCameraView;

  params.laneGap = mpHorseGapPx;
  params.laneOffset = surface.top + mpHorseGapPx / 2;
  horses.forEach((horse, index) => { horse.y = params.laneOffset + index * mpHorseGapPx; });
  mpInstallRaceHorseArt();
}

function mpInstallRaceHorseArt() {
  const horses = window.horses || [];
  const params = window.gameState?.params;
  const canvas = mp$("gameCanvas");
  const canvasHeight = canvas?.getBoundingClientRect().height || params?.VIEW_H || 450;
  const scaleY = canvasHeight / (params?.VIEW_H || 450);
  // Match the reference viewer's 160 x 100 sprite at 100%, preserving GIF aspect ratio.
  const scale = (100 * mpHorseSizePct / 100) / (250 * scaleY);
  horses.forEach((horse, index) => {
    const image = mpRaceHorseArt[index % mpRaceHorseArt.length];
    if (!image.complete || !image.naturalWidth) return;
    horse.sprite = { img: image, frames: 1, runFrames: 1, scale, nativeGif: true, nativeGifDom: true };
  });
}
let mpHorseDomLayer = null;
const mpHorseDomElements = new Map();
function mpRenderRaceHorses() {
  const horses = window.horses || [];
  const params = window.gameState?.params;
  const canvas = mp$("gameCanvas");
  if (!horses.length || !params || !canvas) return;
  if (!mpHorseDomLayer) {
    mpHorseDomLayer = document.createElement("div");
    mpHorseDomLayer.className = "mp-horse-art-layer";
    mpHorseDomLayer.setAttribute("aria-hidden", "true");
    document.body.append(mpHorseDomLayer);
  }
  mpHorseDomLayer.style.display = document.body.classList.contains("mp-active") ? "block" : "none";
  if (mpHorseDomLayer.style.display === "none") return;

  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const scaleX = rect.width / params.VIEW_W;
  const scaleY = rect.height / params.VIEW_H;
  const cameraX = window.gameState.cameraX || 0;
  const labelFont = mpHorseNameSize;

  horses.forEach((horse, index) => {
    const image = mpRaceHorseArt[index % mpRaceHorseArt.length];
    if (!image.complete || !image.naturalWidth) return;
    let elements = mpHorseDomElements.get(horse.name);
    if (!elements) {
      const sprite = document.createElement("img");
      const label = document.createElement("span");
      sprite.className = "mp-horse-art";
      sprite.alt = "";
      sprite.draggable = false;
      label.className = "mp-horse-label";
      const item = document.createElement("div");
      item.className = "mp-horse-item";
      item.append(sprite, label);
      mpHorseDomLayer.append(item);
      elements = { item, sprite, label };
      mpHorseDomElements.set(horse.name, elements);
    }

    const size = Number(horse.sprite?.scale) || (params.laneGap * 0.82 / 250);
    const height = image.naturalHeight * size * scaleY;
    const width = height * image.naturalWidth / image.naturalHeight;
    const centerX = rect.left + (horse.x - cameraX) * scaleX;
    const centerY = rect.top + horse.y * scaleY;
    const left = centerX - width / 2;
    const top = centerY - height / 2;
    elements.item.style.zIndex = String(10 + index);
    if (elements.sprite.getAttribute("src") !== image.src) elements.sprite.src = image.src;
    elements.sprite.style.left = `${left}px`;
    elements.sprite.style.top = `${top}px`;
    elements.sprite.style.width = `${width}px`;
    elements.sprite.style.height = `${height}px`;
    elements.sprite.style.transform = horse.facing === "left" ? "scaleX(-1)" : "none";
    elements.label.textContent = `${index + 1} · ${horse.name}`;
    elements.label.style.display = mpHorseNameMode === "hidden" ? "none" : "block";
    elements.label.style.fontSize = `${labelFont}px`;
    elements.label.style.textAlign = mpHorseNameMode === "behind" ? "right" : "left";
    if (mpHorseNameMode === "above") {
      const labelWidth = Math.max(56, (horse.name || "").length * labelFont * 0.58 + 18);
      elements.label.style.left = `${centerX - labelWidth / 2}px`;
      elements.label.style.top = `${top - labelFont - 4}px`;
    } else if (mpHorseNameMode === "behind") {
      const labelWidth = Math.max(56, (horse.name || "").length * labelFont * 0.58 + 18);
      elements.label.style.left = `${left - labelWidth - 3}px`;
      elements.label.style.top = `${centerY - labelFont / 2}px`;
    } else {
      elements.label.style.left = `${left + width + 3}px`;
      elements.label.style.top = `${centerY - labelFont / 2}px`;
    }
  });
}
window.addEventListener("resize", mpFitMobileTrack, { passive: true });
window.addEventListener("orientationchange", () => setTimeout(mpFitMobileTrack, 150), { passive: true });
const mpMobileLayoutTimer = setInterval(() => {
  if (!window.horses?.length || !window.gameState?.params) return;
  mpFitMobileTrack();
  mpInstallRaceHorseArt();
  clearInterval(mpMobileLayoutTimer);
}, 100);

mp$("mpViewSettings")?.addEventListener("click", () => {
  const panel = mp$("mpVisualSettings");
  const open = panel.classList.toggle("hidden") === false;
  mp$("mpViewSettings").setAttribute("aria-expanded", String(open));
  if (open) { mp$("mpRaceSetup").classList.add("hidden"); mp$("mpSetupToggle").setAttribute("aria-expanded", "false"); mpFitMobileTrack(); }
});
mp$("mpHorseSize")?.addEventListener("input", (event) => {
  mpHorseSizePct = Number(event.target.value);
  try { localStorage.setItem(mpHorseSizeKey, String(mpHorseSizePct)); } catch {}
  mpInstallRaceHorseArt();
  mpFitMobileTrack();
});
mp$("mpHorseGap")?.addEventListener("input", (event) => {
  mpHorseGapPx = Number(event.target.value);
  try { localStorage.setItem(mpHorseGapKey, String(mpHorseGapPx)); } catch {}
  mpFitMobileTrack();
});
mp$("mpNameMode")?.addEventListener("change", (event) => {
  mpHorseNameMode = event.target.value;
  try { localStorage.setItem(mpNameModeKey, mpHorseNameMode); } catch {}
  mpRenderRaceHorses();
});
mp$("mpNameSize")?.addEventListener("input", (event) => {
  mpHorseNameSize = Number(event.target.value);
  try { localStorage.setItem(mpNameSizeKey, String(mpHorseNameSize)); } catch {}
  mpFitMobileTrack();
});
mp$("mpCameraView")?.addEventListener("change", (event) => {
  mpCameraView = event.target.value === "my-horse" ? "my-horse" : "race";
  try { localStorage.setItem(mpCameraViewKey, mpCameraView); } catch {}
  mpApplyCameraView();
});
function mpApplyCameraView() {
  const me = (mpRoomState?.players || []).find((player) => player.id === mpPlayerId);
  window.setMultiplayerCameraFollowHorse?.(mpCameraView === "my-horse" ? me?.horse || "" : "");
}

function mpReadRaceSetup() {
  return {
    runnerCount: Math.max(2, Math.min(12, Number(mp$("mpRunnerCount")?.value) || 12)),
    furlongs: Math.max(5, Math.min(24, Number(mp$("mpFurlongs")?.value) || 13)),
    whips: Math.max(0, Math.min(30, Number(mp$("mpWhipLimit")?.value) || 0)),
    spurs: Math.max(0, Math.min(15, Number(mp$("mpSpurLimit")?.value) || 0)),
    blocks: Math.max(0, Math.min(20, Number(mp$("mpBlockLimit")?.value) || 0)),
    aiActions: !!mp$("mpAiActions")?.checked
  };
}
function mpSetRaceSetupControls(settings, disabled = false, playerCount = 2) {
  mpRaceSettings = { ...mpRaceDefaults, ...settings };
  const count = mp$("mpRunnerCount");
  if (count) {
    count.min = String(Math.max(2, Math.min(12, playerCount)));
    count.value = String(Math.max(Number(count.min), Math.min(12, mpRaceSettings.runnerCount)));
    count.disabled = disabled;
    mp$("mpRunnerCountValue").textContent = count.value;
  }
  for (const [id, key] of [["mpFurlongs", "furlongs"], ["mpWhipLimit", "whips"], ["mpSpurLimit", "spurs"], ["mpBlockLimit", "blocks"]]) {
    const input = mp$(id); if (input) { input.value = String(mpRaceSettings[key]); input.disabled = disabled; }
  }
  const ai = mp$("mpAiActions"); if (ai) { ai.checked = mpRaceSettings.aiActions !== false; ai.disabled = disabled; }
}
function mpSendRaceSetup() {
  if (!mpRoomState?.isHost || mpRoomState.status !== "lobby") return;
  const playerCount = (mpRoomState.players || []).length;
  const setup = mpReadRaceSetup();
  setup.runnerCount = Math.max(playerCount, setup.runnerCount);
  mpSetRaceSetupControls(setup, false, playerCount);
  mpSend("settings", { settings: setup });
}
mp$("mpSetupToggle")?.addEventListener("click", () => {
  const panel = mp$("mpRaceSetup");
  const open = panel.classList.toggle("hidden") === false;
  mp$("mpSetupToggle").setAttribute("aria-expanded", String(open));
  if (open) mp$("mpVisualSettings").classList.add("hidden");
});
["mpRunnerCount"].forEach((id) => mp$(id)?.addEventListener("input", mpSendRaceSetup));
["mpFurlongs", "mpWhipLimit", "mpSpurLimit", "mpBlockLimit", "mpAiActions"].forEach((id) => mp$(id)?.addEventListener("change", mpSendRaceSetup));
mp$("mpStart")?.addEventListener("click", () => mpSend("start", { settings: mpReadRaceSetup() }));
mp$("mpReplay")?.addEventListener("click", () => mpSend("rematch"));
mp$("mpBoardToggle")?.addEventListener("click", () => {
  const board = mp$("mpLeaderboard");
  const open = board.classList.toggle("is-open");
  mp$("mpBoardToggle").setAttribute("aria-expanded", String(open));
});

// Drag the live standings by its heading; keep its last position on this device.
const mpBoardPositionKey = "horsewhip.raceView.standingsPosition";
const mpBoard = mp$("mpLeaderboard");
try {
  const saved = JSON.parse(localStorage.getItem(mpBoardPositionKey) || "null");
  if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
    mpBoard.style.left = `${saved.left}px`;
    mpBoard.style.top = `${saved.top}px`;
    mpBoard.style.right = "auto";
    mpBoard.style.transform = "none";
  }
} catch {}
let mpBoardDrag = null;
mpBoard?.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".mp-board-heading")) return;
  const rect = mpBoard.getBoundingClientRect();
  mpBoardDrag = { id: event.pointerId, dx: event.clientX - rect.left, dy: event.clientY - rect.top };
  mpBoard.classList.add("is-dragging");
  event.preventDefault();
});
window.addEventListener("pointermove", (event) => {
  if (!mpBoardDrag || event.pointerId !== mpBoardDrag.id) return;
  const left = Math.max(0, Math.min(innerWidth - mpBoard.offsetWidth, event.clientX - mpBoardDrag.dx));
  const top = Math.max(0, Math.min(innerHeight - 48, event.clientY - mpBoardDrag.dy));
  mpBoard.style.left = `${left}px`;
  mpBoard.style.top = `${top}px`;
  mpBoard.style.right = "auto";
  mpBoard.style.transform = "none";
});
window.addEventListener("pointerup", (event) => {
  if (!mpBoardDrag || event.pointerId !== mpBoardDrag.id) return;
  mpBoardDrag = null;
  mpBoard.classList.remove("is-dragging");
  try {
    const rect = mpBoard.getBoundingClientRect();
    localStorage.setItem(mpBoardPositionKey, JSON.stringify({ left: rect.left, top: rect.top }));
  } catch {}
});

function mpPopulateHorses() {
  const select = mp$("mpHorse");
  if (!select) return;
  // The game creates its roster as window.horses; HORSE_DATA is not exported.
  const horses = window.HORSE_DATA || window.horses || [];
  if (!horses.length) { setTimeout(mpPopulateHorses, 100); return; }
  const selectedName = select.value;
  select.replaceChildren();
  horses.forEach((horse, index) => {
    const name = horse?.name || horse?.horseName || `Horse ${index + 1}`;
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.append(option);
  });
  if (Array.from(select.options).some((option) => option.value === selectedName)) {
    select.value = selectedName;
  }
}
mpPopulateHorses();

function mpConnect() {
  if (mpSocket && mpSocket.readyState <= WebSocket.OPEN) return;
  mpSocket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`);
  mpSocket.onopen = () => { mp$("mpError").textContent = ""; };
  mpSocket.onmessage = (event) => {
    let message; try { message = JSON.parse(event.data); } catch { return; }
    mpHandle(message);
  };
  mpSocket.onerror = () => { if (!mpRoomCode) mp$("mpError").textContent = "Could not connect to the game server."; };
  mpSocket.onclose = () => {
    if (mpRoomCode) { mp$("mpStatus").textContent = "Connection lost"; mp$("mpActionHint").textContent = "Refresh to reconnect"; }
  };
}
function mpSend(type, extra = {}) {
  if (!mpSocket || mpSocket.readyState !== WebSocket.OPEN) { mp$("mpError").textContent = "Connecting… try again in a moment."; return; }
  mpSocket.send(JSON.stringify({ type, ...extra }));
}
function mpHandle(message) {
  if (message.type === "error") { mp$("mpError").textContent = message.message; mp$("mpActionHint").textContent = message.message; return; }
  if (message.type === "joined") {
    mpPlayerId = message.playerId; mpRoomCode = message.code;
    document.body.classList.add("mp-active");
    document.body.dataset.mpSlot = message.slot;
    mp$("mpRoomCode").textContent = mpRoomCode;
    mp$("mpLobby").classList.add("hidden"); mp$("mpRoomBar").classList.remove("hidden");
    const invite = new URL(location.href); invite.searchParams.set("room", mpRoomCode); history.replaceState({}, "", invite);
    return;
  }
  if (message.type === "state") {
    mpRoomState = message;
    if (message.settings) mpRaceSettings = { ...mpRaceDefaults, ...message.settings };
    mpRenderRoom(message);
  }
  if (message.type === "started") {
    if (message.settings) mpRaceSettings = { ...mpRaceDefaults, ...message.settings };
    mpRoomState = { ...mpRoomState, status: "race", settings: mpRaceSettings };
    mpFurlongRanks = []; mpFurlongProgress = 0; mpFinishedShown = false;
    mpRenderRoom(mpRoomState); mpStartOriginalRace();
  }
  if (message.type === "raceAgain") {
    if (message.settings) mpRaceSettings = { ...mpRaceDefaults, ...message.settings };
    mpRoomState = { ...mpRoomState, status: "lobby", settings: mpRaceSettings };
    mpFurlongRanks = []; mpFurlongProgress = 0; mpFinishedShown = false; mpLocalStarted = false;
    mpSetupInitialized = false;
    if (mpFullHorseRoster && window.horses) window.horses.splice(0, window.horses.length, ...mpFullHorseRoster);
    document.getElementById("resetBtn")?.click();
    mpFitMobileTrack();
    mpRenderLeaderboard();
  }
  if (message.type === "remoteAction" && mpRoomState?.isHost) mpDispatchAction(message.slot, message.action);
  if (message.type === "raceSnapshot") mpApplySnapshot(message.snapshot);
  if (message.type === "roomClosed") { mp$("mpStatus").textContent = message.message || "Room closed"; mp$("mpActionHint").textContent = "Host disconnected"; }
}
function mpRenderRoom(state) {
  const players = state.players || [];
  mp$("mpStatus").textContent = state.status === "lobby" ? "Waiting in lobby" : state.status === "race" ? "Race in progress" : "Race finished";
  mp$("mpRoster").innerHTML = players.map((p) => `<span class="mp-player-pill">${mpEscape(p.name)} · ${mpEscape(p.horse)}${p.id === state.hostId ? " ★" : ""}</span>`).join("");
  mp$("mpStart").classList.toggle("hidden", !state.isHost || state.status !== "lobby");
  mp$("mpStart").disabled = !state.canStart;
  mp$("mpStart").textContent = `Start · ${state.settings?.runnerCount || 12} horses · ${state.settings?.furlongs || 13}f`;
  mp$("mpReplay").classList.toggle("hidden", !state.isHost || state.status !== "finished");
  mp$("mpActions").classList.toggle("hidden", state.status !== "race");
  mp$("mpSetupToggle").classList.toggle("hidden", !state.isHost || state.status !== "lobby");
  const setupPanel = mp$("mpRaceSetup");
  if (!state.isHost || state.status !== "lobby") setupPanel.classList.add("hidden");
  else if (!mpSetupInitialized) {
    setupPanel.classList.remove("hidden");
    mp$("mpSetupToggle").setAttribute("aria-expanded", "true");
    mpSetupInitialized = true;
  }
  mpSetRaceSetupControls(state.settings || mpRaceDefaults, !state.isHost || state.status !== "lobby", players.length);
  mp$("mpLeaderboard").classList.toggle("hidden", !["race", "finished"].includes(state.status));
  const me = players.find((p) => p.id === mpPlayerId);
  if (me) mp$("mpMyHorse").textContent = `${me.horse} · ${me.name}`;
  mpApplyCameraView();
  if (state.status === "lobby") mp$("mpStatus").textContent = state.isHost ? (state.canStart ? "Ready · you are host" : players.length < 2 ? "Invite at least one more player" : "Horse count must include every player") : "Waiting for host to start";
  if (state.status === "finished" && !state.isHost) mp$("mpStatus").textContent = "Race finished · waiting for host";
}
function mpEscape(value) { return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" })[char]); }
function mpJoin(create) {
  mp$("mpError").textContent = "";
  const name = mp$("mpName").value.trim(), horse = mp$("mpHorse").value;
  if (!name) { mp$("mpError").textContent = "Enter your name."; mp$("mpName").focus(); return; }
  mpConnect();
  const join = () => create ? mpSend("create", { name, horse, settings: mpReadRaceSetup() }) : mpSend("join", { name, horse, code: mp$("mpCode").value.trim().toUpperCase() });
  if (mpSocket.readyState === WebSocket.OPEN) join(); else mpSocket.addEventListener("open", join, { once: true });
}
mp$("mpCreate").addEventListener("click", () => mpJoin(true));
mp$("mpJoin").addEventListener("click", () => mpJoin(false));
mp$("mpCode").addEventListener("input", (event) => { event.target.value = event.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""); });
const queryRoom = new URLSearchParams(location.search).get("room"); if (queryRoom) mp$("mpCode").value = queryRoom.toUpperCase();
mp$("mpCopy").addEventListener("click", async () => {
  const url = `${location.origin}/?room=${mpRoomCode}`;
  try { await navigator.clipboard.writeText(url); mp$("mpCopy").textContent = "Copied"; }
  catch { prompt("Copy this invite link", url); }
  setTimeout(() => { mp$("mpCopy").textContent = "Copy invite"; }, 1500);
});
document.querySelectorAll("#mpActions [data-action]").forEach((button) => {
  button.addEventListener("pointerdown", (event) => { event.preventDefault(); mpSend("action", { action: button.dataset.action }); });
  button.addEventListener("contextmenu", (event) => event.preventDefault());
});
document.addEventListener("keydown", (event) => {
  if (!mpRoomCode || !event.isTrusted || mpRoomState?.status !== "race") return;
  const map = mpKeyMap[document.body.dataset.mpSlot]; if (!map) return;
  const key = event.key.toLowerCase(), action = Object.keys(map).find((candidate) => map[candidate] === key);
  if (!action) return;
  event.preventDefault(); event.stopPropagation();
  mpSend("action", { action });
});

async function mpStartOriginalRace() {
  if (mpLocalStarted) return;
  mpLocalStarted = true;
  const ready = await mpWaitFor(() => window.horses?.length && window.playerSystem && document.getElementById("startBtn") && document.getElementById("horseSelection") && document.getElementById("p1HorseSelect"), 20000);
  if (!ready) { mpLocalStarted = false; mp$("mpActionHint").textContent = "Game did not finish loading. Refresh and rejoin."; return; }

  if (!mpFullHorseRoster) mpFullHorseRoster = [...window.horses];
  else window.horses.splice(0, window.horses.length, ...mpFullHorseRoster);
  mpApplyRaceSettings();

  // Keep the existing two-step selection flow, then include the requested AI runners.
  const originalStart = document.getElementById("startBtn");
  originalStart.disabled = false;
  originalStart.click();
  const selectionReady = await mpWaitFor(() => {
    const panel = document.getElementById("horseSelection");
    const select = document.getElementById("p1HorseSelect");
    return panel?.style.display === "block" && select?.options.length > window.horses.length;
  }, 10000);
  if (!selectionReady) { mpLocalStarted = false; mp$("mpActionHint").textContent = "Horse selection did not open. Refresh and rejoin."; return; }

  const players = mpRoomState?.players || [];
  ["p1", "p2", "p3"].forEach((slot) => {
    const player = players.find((entry) => entry.slot === slot);
    const select = document.getElementById(`${slot}HorseSelect`);
    if (!select) return;
    const horseIndex = player ? window.horses.findIndex((horse) => horse.name === player.horse) : -1;
    select.value = horseIndex >= 0 ? String(horseIndex) : "";
  });
  const selectionStart = document.getElementById("confirmSelection");
  if (!selectionStart) { mpLocalStarted = false; mp$("mpActionHint").textContent = "Horse selection Start button was not found."; return; }
  selectionStart.click();
  mpApplyRaceSettings();
  mpLimitRaceRunners();
  mpFitMobileTrack();
  mpUpdateActionCounts();
  if (!mpRoomState?.isHost) setTimeout(() => document.getElementById("pauseBtn")?.click(), 350);
  mp$("mpActionHint").textContent = mpRoomState?.isHost ? "You are hosting the race" : "Live race · touch an action";
}
function mpApplyRaceSettings() {
  const settings = mpRaceSettings;
  const params = window.gameState?.params;
  const startX = Number(params?.START_X) || 50;
  const furlongs = Math.max(5, Math.min(24, Number(settings.furlongs) || 13));
  const finishLine = startX + furlongs * 1000;
  if (params) {
    params.START_X = startX;
    params.PPF = 1000;
    params.finishLine = finishLine;
    params.FURLONGS_TOTAL = furlongs;
    params.worldWidth = Math.max(params.worldWidth || 0, finishLine + 1500);
  }
  if (window.RACE_PARAMS) {
    window.RACE_PARAMS.fl = finishLine;
    window.RACE_PARAMS.furlongs = furlongs;
    window.RACE_PARAMS.ww = Math.max(window.RACE_PARAMS.ww || 0, finishLine + 1500);
  }
  window.setMultiplayerRaceDistance?.(furlongs);
  window.mpAiActionsEnabled = settings.aiActions !== false;
}
function mpLimitRaceRunners() {
  const roster = mpFullHorseRoster || window.horses || [];
  const players = mpRoomState?.players || [];
  const names = new Set(players.map((player) => player.horse));
  const selected = roster.filter((horse) => names.has(horse.name));
  const count = Math.max(players.length, Math.min(roster.length, Number(mpRaceSettings.runnerCount) || 12));
  for (const horse of roster) {
    if (selected.length >= count) break;
    if (!names.has(horse.name)) { selected.push(horse); names.add(horse.name); }
  }
  window.horses.splice(0, window.horses.length, ...selected.slice(0, count));
  window.horses.forEach((horse, index) => { horse.lane = index + 1; });

  const humanHorses = new Set(players.map((player) => player.horse));
  for (const slot of ["p1", "p2", "p3"]) {
    const player = window.playerSystem?.[slot];
    if (!player) continue;
    player.whipsLeft = Number(mpRaceSettings.whips) || 0;
    player.spursLeft = Number(mpRaceSettings.spurs) || 0;
    player.pressuresLeft = Number(mpRaceSettings.blocks) || 0;
    player.cooldown = player.spurCooldown = player.pressureCooldown = 0;
    player.isAI = false;
  }
  window.horses.forEach((horse) => {
    if (humanHorses.has(horse.name)) return;
    horse.whipsLeft = Number(mpRaceSettings.whips) || 0;
    horse.spursLeft = Number(mpRaceSettings.spurs) || 0;
    horse.pressuresLeft = Number(mpRaceSettings.blocks) || 0;
    horse.cooldown = horse.spurCooldown = horse.pressureCooldown = 0;
    horse._aiTimer = 0;
  });
  mpFurlongRanks = [];
  mpFurlongProgress = 0;
}

function mpWaitFor(predicate, timeout) {
  return new Promise((resolve) => {
    const started = Date.now();
    const poll = () => { if (predicate()) resolve(true); else if (Date.now() - started > timeout) resolve(false); else setTimeout(poll, 100); };
    poll();
  });
}
function mpDispatchAction(slot, action) {
  const key = mpKeyMap[slot]?.[action]; if (!key) return;
  window.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  const labels = { whip: "Whip used", spur: "Spur used", block: "Block used" };
  mp$("mpActionHint").textContent = labels[action] || "Action used";
  setTimeout(mpUpdateActionCounts, 50);
}
function mpUpdateActionCounts() {
  const slot = document.body.dataset.mpSlot, player = window.playerSystem?.[slot];
  if (!player) return;
  mp$("mpWhips").textContent = `${player.whipsLeft ?? mpRaceSettings.whips} whips`;
  mp$("mpSpurs").textContent = `${player.spursLeft ?? mpRaceSettings.spurs} spurs`;
  mp$("mpBlocks").textContent = `${player.pressuresLeft ?? mpRaceSettings.blocks} blocks`;
}
function mpApplySnapshot(snapshot) {
  if (!snapshot || mpRoomState?.isHost) return;
  const localHorses = window.horses || [], byName = new Map(localHorses.map((horse) => [horse.name, horse]));
  for (const update of snapshot.horses || []) {
    const horse = byName.get(update.name);
    if (horse) {
      const { x, ...state } = update;
      Object.assign(horse, state);
      if (Number.isFinite(x)) horse.mpTargetX = x;
    }
  }
  mpFitMobileTrack();
  if (window.finishOrder && Array.isArray(snapshot.finishOrder)) {
    window.finishOrder.splice(0, window.finishOrder.length, ...snapshot.finishOrder.map((name) => byName.get(name)).filter(Boolean));
  }
  if (Number.isFinite(snapshot.cameraX) && window.gameState) window.gameState.cameraX = snapshot.cameraX;
  if (Array.isArray(snapshot.furlongRanks)) mpFurlongRanks = snapshot.furlongRanks;
  if (Number.isFinite(snapshot.furlongProgress)) mpFurlongProgress = snapshot.furlongProgress;
  window.raceActive = snapshot.raceActive;
  window.raceFinished = snapshot.raceFinished;
  mpRenderLeaderboard(snapshot);
  for (const [slot, values] of Object.entries(snapshot.players || {})) Object.assign(window.playerSystem?.[slot] || {}, values);
  mpUpdateActionCounts();
  if (snapshot.raceFinished && !mpFinishedShown) { mpFinishedShown = true; window.showResults?.(); window.updateRaceResults?.(); }
}
function mpOrdinal(number) {
  const mod100 = number % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${number}th`;
  return `${number}${({ 1: "st", 2: "nd", 3: "rd" })[number % 10] || "th"}`;
}
function mpRenderLeaderboard(snapshot = null) {
  const host = mpRoomState?.isHost;
  const horses = window.horses || [];
  if (!horses.length || !mp$("mpLeaderboardContent")) return;
  const ranks = snapshot?.furlongRanks || mpFurlongRanks;
  const progress = snapshot?.furlongProgress ?? mpFurlongProgress;
  const finishOrder = snapshot?.finishOrder || (window.finishOrder || []).map((horse) => horse.name);
  const finishPosition = new Map(finishOrder.map((name, index) => [name, index]));
  const order = [...horses].sort((a, b) => {
    const af = finishPosition.has(a.name), bf = finishPosition.has(b.name);
    return af && bf ? finishPosition.get(a.name) - finishPosition.get(b.name) : af ? -1 : bf ? 1 : b.x - a.x;
  });
  const params = window.gameState?.params || {};
  const distance = Number(params.FURLONGS_TOTAL) || mpRaceSettings.furlongs || 13;
  const finish = Number(params.finishLine) || 13000, start = Number(params.START_X) || 50;
  const leaderX = Math.max(start, ...horses.map((horse) => Number(horse.x) || start));
  const liveFurlong = Math.min(distance, Math.floor((leaderX - start) / (finish - start) * distance) + 1);
  const columns = ranks.map((_, index) => `<th>F${index + 1}</th>`).join("");
  const rows = order.map((horse, position) => {
    const history = ranks.map((furlong) => {
      const at = furlong.indexOf(horse.name);
      return `<td>${at < 0 ? "·" : at + 1}</td>`;
    }).join("");
    return `<tr class="${position < 3 ? `mp-rank-${position + 1}` : ""}"><td>${mpOrdinal(position + 1)}</td><td>${mpEscape(horse.name)}</td>${history}<td>${Math.round(Math.max(0, (horse.x - start) / Math.max(1, finish - start) * 100))}%</td></tr>`;
  }).join("");
  const label = window.raceFinished || mpRoomState?.status === "finished" ? `Final · ${distance} furlongs` : `Furlong ${Math.min(distance, liveFurlong)} of ${distance} · ${Math.round((leaderX - start) / Math.max(1, finish - start) * 100)}%`;
  mp$("mpLeaderboardContent").innerHTML = `<div class="mp-board-heading"><b>Live standings</b><span>${label}</span></div><div class="mp-board-scroll"><table><thead><tr><th>Place</th><th>Horse</th>${columns}<th>Progress</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  if (mpRoomState?.status === "race") mp$("mpBoardToggle").textContent = `📊 Furlong ${Math.min(distance, liveFurlong)} of ${distance} · standings`;
  else if (window.raceFinished || mpRoomState?.status === "finished") mp$("mpBoardToggle").textContent = `📊 Final standings · ${distance}f`;
}

function mpTakeSnapshot() {
  if (!mpRoomCode || !mpRoomState?.isHost || mpRoomState.status !== "race" || !Array.isArray(window.horses)) return;
  const horses = window.horses.map((horse) => {
    const fields = ["name", "x", "y", "speed", "step", "animTime", "finished", "finishTime", "whipBoost", "whipTime", "whipFlash", "spurBoost", "spurTime", "spurFlash", "pressureBoost", "pressureTime", "pressureFlash", "animState", "animTimer", "stopped", "animFreeze"];
    return Object.fromEntries(fields.filter((key) => horse[key] !== undefined).map((key) => [key, horse[key]]));
  });
  const players = {};
  for (const slot of ["p1", "p2", "p3"]) {
    const player = window.playerSystem?.[slot]; if (!player) continue;
    players[slot] = { whipsLeft: player.whipsLeft, spursLeft: player.spursLeft, pressuresLeft: player.pressuresLeft, cooldown: player.cooldown, spurCooldown: player.spurCooldown, pressureCooldown: player.pressureCooldown };
  }
  const params = window.gameState?.params || {};
  const startX = Number(params.START_X) || 50;
  const finishLine = Number(params.finishLine) || 13000;
  const furlongs = Number(params.FURLONGS_TOTAL) || mpRaceSettings.furlongs || 13;
  const leaderX = Math.max(startX, ...window.horses.map((horse) => Number(horse.x) || startX));
  mpFurlongProgress = Math.min(furlongs, Math.max(0, Math.floor((leaderX - startX) / (finishLine - startX) * furlongs)));
  while (mpFurlongRanks.length < mpFurlongProgress) {
    const order = [...window.horses].sort((a, b) => b.x - a.x).map((horse) => horse.name);
    mpFurlongRanks.push(order);
  }
  const finishOrder = (window.finishOrder || []).map((horse) => horse.name);
  const snapshot = { horses, players, finishOrder, raceActive: !!window.raceActive, raceFinished: !!window.raceFinished, cameraX: window.gameState?.cameraX || 0, furlongRanks: mpFurlongRanks, furlongProgress: mpFurlongProgress };
  mpRenderLeaderboard(snapshot);
  mpSend("snapshot", { snapshot });
}
setInterval(() => { if (mpRoomState?.isHost) mpTakeSnapshot(); mpUpdateActionCounts(); }, 100);
function mpSmoothRemoteRace() {
  mpRenderRaceHorses();
  if (mpRoomState?.status === "race" && !mpRoomState.isHost) {
    for (const horse of window.horses || []) {
      if (Number.isFinite(horse.mpTargetX)) horse.x += (horse.mpTargetX - horse.x) * 0.22;
    }
  }
  requestAnimationFrame(mpSmoothRemoteRace);
}
requestAnimationFrame(mpSmoothRemoteRace);

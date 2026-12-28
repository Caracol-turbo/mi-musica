/* ============================================================
   Estado
   ============================================================ */
const audio = document.getElementById("audio");

const UNKNOWN_ARTIST = "Artista desconocido";
const NO_ALBUM = "Sin álbum";

let tracks = [];        // todas las pistas del servidor
let queue = [];         // lista sobre la que actúan next/prev
let current = -1;       // índice actual en `queue`
let shuffle = false;
let repeat = 0;         // 0 = no, 1 = lista, 2 = pista

let view = "songs";     // songs | albums | artists | detail
let detail = null;      // { kind: "album"|"artist", key }
let prevView = "songs";

const filters = { artist: "", album: "", q: "" };

/* Letra (LRCLIB vía /api/lyrics) */
const lyrics = { rel: null, status: "idle", lines: null, plain: null, error: "", active: -1 };
const LRC_TIME_RE = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;
let lyricsFollow = true;       // false mientras el usuario hojea la letra a mano
let lyricsFollowTimer = 0;

const $ = (id) => document.getElementById(id);
const els = {
  main: $("main"), list: $("songs-list"), loading: $("loading"), empty: $("empty"),
  noResults: $("no-results"), count: $("count"), musicdir: $("musicdir"), search: $("search"),
  viewSongs: $("view-songs"), viewAlbums: $("view-albums"), viewArtists: $("view-artists"),
  viewDetail: $("view-detail"),
  albumsGrid: $("albums-grid"), artistsGrid: $("artists-grid"),
  hero: $("hero"), heroActions: $("hero-actions"), detailTitle: $("detail-section-title"),
  detailContent: $("detail-content"), btnBack: $("btn-back"),
  filterArtist: $("filter-artist"), filterAlbum: $("filter-album"), filterClear: $("filter-clear"),
  tabs: $("tabs"),
  npTitle: $("np-title"), npArtist: $("np-artist"), npCover: $("np-cover"),
  btnPlay: $("btn-play"), iconPlay: $("icon-play"), iconPause: $("icon-pause"),
  btnPrev: $("btn-prev"), btnNext: $("btn-next"),
  btnShuffle: $("btn-shuffle"), btnRepeat: $("btn-repeat"), repeatBadge: $("repeat-badge"),
  btnMute: $("btn-mute"), iconVol: $("icon-vol"), iconMuted: $("icon-muted"), vol: $("vol"),
  progWrap: $("progress-wrap"), prog: $("progress"), progPlayed: $("progress-played"),
  progBuf: $("progress-buffered"), knob: $("progress-knob"),
  tCur: $("time-current"), tTot: $("time-total"),
  btnLyrics: $("btn-lyrics"), lyricsView: $("lyrics-view"), lyricsBg: $("lyrics-bg"),
  lyricsClose: $("lyrics-close"), lyricsTrack: $("lyrics-track"),
  lyricsScroll: $("lyrics-scroll"), lyricsBody: $("lyrics-body"),
  lpCover: $("lp-cover"), lpTitle: $("lp-title"), lpArtist: $("lp-artist"),
  lpPrev: $("lp-prev"), lpPlay: $("lp-play"), iconLpPlay: $("icon-lp-play"),
  iconLpPause: $("icon-lp-pause"), lpNext: $("lp-next"),
  lpProgress: $("lp-progress"), lpPlayed: $("lp-played"), lpTime: $("lp-time"),
};

/* ============================================================
   Utilidades
   ============================================================ */
function fmt(sec) {
  if (!isFinite(sec) || sec == null) return "0:00";
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
           : `${m}:${String(s).padStart(2, "0")}`;
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const artistOf = (t) => t.artist || UNKNOWN_ARTIST;
const albumOf = (t) => t.album || NO_ALBUM;
const albumKey = (t) => artistOf(t) + "\u0000" + albumOf(t);
// claves con caracteres inválidos en HTML (NUL): codificar al meterlas en atributos
const encKey = (k) => encodeURIComponent(k);
const decKey = (k) => { try { return decodeURIComponent(k); } catch { return k; } };

const PLAY_SVG = `<svg class="play-icon" viewBox="0 0 24 24" fill="currentColor" width="16" height="16"><path d="M8 5v14l11-7z"/></svg>`;
const BIG_PLAY_SVG = `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>`;
const SHUFFLE_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 3h5v5"/><path d="M4 20 21 3"/><path d="M21 16v5h-5"/><path d="m15 15 6 6"/><path d="m4 4 5 5"/></svg>`;

/* ============================================================
   Modelo derivado: álbumes y artistas
   ============================================================ */
function buildAlbums(list) {
  const map = new Map();
  for (const t of list) {
    const key = albumKey(t);
    if (!map.has(key)) {
      map.set(key, {
        key, artist: artistOf(t), album: albumOf(t),
        cover: null, tracks: [], totalDur: 0,
      });
    }
    const a = map.get(key);
    a.tracks.push(t);
    a.totalDur += t.duration || 0;
    if (!a.cover && t.cover) a.cover = t.cover;
  }
  return [...map.values()].sort((x, y) =>
    x.artist.localeCompare(y.artist, "es") || x.album.localeCompare(y.album, "es"));
}

function buildArtists(list) {
  const map = new Map();
  for (const t of list) {
    const name = artistOf(t);
    if (!map.has(name)) map.set(name, { name, cover: null, tracks: [], albumCount: 0 });
    const a = map.get(name);
    a.tracks.push(t);
    if (!a.cover && t.cover) a.cover = t.cover;
  }
  for (const a of map.values()) a.albumCount = buildAlbums(a.tracks).length;
  return [...map.values()].sort((x, y) => x.name.localeCompare(y.name, "es"));
}

function filteredTracks() {
  const q = filters.q.trim().toLowerCase();
  return tracks.filter((t) => {
    if (filters.artist && artistOf(t) !== filters.artist) return false;
    if (filters.album && albumKey(t) !== filters.album) return false;
    if (q && !(t.title + " " + artistOf(t) + " " + albumOf(t)).toLowerCase().includes(q)) return false;
    return true;
  });
}

function hasActiveFilters() {
  return !!(filters.artist || filters.album || filters.q.trim());
}

/* ============================================================
   Carga
   ============================================================ */
async function loadTracks() {
  try {
    const res = await fetch("/api/tracks");
    const data = await res.json();
    tracks = data.tracks || [];
    els.musicdir.textContent = data.musicDir || "";
  } catch (e) {
    els.loading.innerHTML = `<div class="empty-icon">⚠️</div><h2>Error al cargar</h2><p>${esc(e.message)}</p>`;
    return;
  }
  els.loading.classList.add("hidden");
  fillFilterArtist();
  render();
}

function fillFilterArtist() {
  const artists = buildArtists(tracks);
  els.filterArtist.innerHTML =
    `<option value="">Todos los artistas</option>` +
    artists.map((a) => `<option value="${esc(a.name)}">${esc(a.name)} (${a.tracks.length})</option>`).join("");
  els.filterArtist.value = filters.artist;
}

function fillFilterAlbum() {
  const pool = filters.artist
    ? tracks.filter((t) => artistOf(t) === filters.artist)
    : tracks;
  const albums = buildAlbums(pool);
  els.filterAlbum.innerHTML =
    `<option value="">Todos los álbumes</option>` +
    albums.map((a) => `<option value="${encKey(a.key)}">${esc(a.album)} (${a.tracks.length})</option>`).join("");
  els.filterAlbum.classList.toggle("hidden", albums.length < 2 && !filters.album);
  els.filterAlbum.value = filters.album ? encKey(filters.album) : "";
}

/* ============================================================
   Render general
   ============================================================ */
function render() {
  els.viewSongs.classList.toggle("hidden", view !== "songs");
  els.viewAlbums.classList.toggle("hidden", view !== "albums");
  els.viewArtists.classList.toggle("hidden", view !== "artists");
  els.viewDetail.classList.toggle("hidden", view !== "detail");

  els.empty.classList.toggle("hidden", tracks.length > 0);
  const list = filteredTracks();
  els.noResults.classList.toggle("hidden", !(list.length === 0 && hasActiveFilters() && view !== "detail"));
  els.filterClear.classList.toggle("hidden", !hasActiveFilters());

  if (view === "songs") renderSongs(list);
  else if (view === "albums") renderAlbums(list);
  else if (view === "artists") renderArtists(list);
  else if (view === "detail") renderDetail();

  updateCount(list);
}

function updateCount(list) {
  if (view === "songs") {
    els.count.textContent = list.length === tracks.length
      ? `${tracks.length} canciones`
      : `${list.length} / ${tracks.length}`;
  } else if (view === "albums") {
    els.count.textContent = `${buildAlbums(list).length} álbumes`;
  } else if (view === "artists") {
    els.count.textContent = `${buildArtists(list).length} artistas`;
  } else {
    els.count.textContent = "";
  }
}

/* ---------- vista: canciones (agrupada por artista) ---------- */
function renderSongs(list) {
  fillFilterAlbum();
  if (!list.length) { els.list.innerHTML = ""; return; }

  const albums = buildAlbums(list);
  const byArtist = new Map();
  for (const a of albums) {
    if (!byArtist.has(a.artist)) byArtist.set(a.artist, []);
    byArtist.get(a.artist).push(a);
  }

  let html = "";
  let num = 0;
  for (const [artist, als] of byArtist) {
    const cover = als.find((a) => a.cover)?.cover || null;
    html += `<div class="group-header">
      <div class="g-cover">${cover ? `<img loading="lazy" src="${cover}" alt="">` : "♪"}</div>
      <span class="g-title" data-artist="${esc(artist)}" style="cursor:pointer">${esc(artist)}</span>
      <span class="g-sub">${als.length} ${als.length === 1 ? "álbum" : "álbumes"}</span>
    </div>`;
    for (const alb of als) {
      for (const t of alb.tracks) {
        html += trackRow(t, num++);
      }
    }
  }
  els.list.innerHTML = html;
}

function trackRow(t, num) {
  const isActive = current >= 0 && queue[current] && queue[current].id === t.id;
  const sub = [
    `<span class="link" data-goto-artist="${esc(artistOf(t))}">${esc(artistOf(t))}</span>`,
    `<span class="link" data-goto-album="${encKey(albumKey(t))}">${esc(albumOf(t))}</span>`,
  ].join(" · ");
  const thumb = t.cover ? `<img loading="lazy" src="${t.cover}" alt="">` : "♪";
  return `<div class="track ${isActive ? "active" : ""}" data-id="${esc(t.id)}" role="button" tabindex="0">
    <div class="num">${isActive
      ? `<div class="eq ${audio.paused ? "paused" : ""}"><span></span><span></span><span></span></div>`
      : `<span>${t.track ?? num + 1}</span>${PLAY_SVG}`}</div>
    <div class="thumb">${thumb}</div>
    <div class="track-info">
      <div class="track-title">${esc(t.title)}</div>
      <div class="track-artist">${sub}</div>
    </div>
    <div class="track-dur">${t.duration ? fmt(t.duration) : ""}</div>
  </div>`;
}

/* ---------- vista: álbumes ---------- */
function renderAlbums(list) {
  const albums = buildAlbums(list);
  els.albumsGrid.innerHTML = albums.length ? albums.map((a) => `
    <div class="card" data-album="${encKey(a.key)}">
      <div class="card-cover">${a.cover ? `<img loading="lazy" src="${a.cover}" alt="">` : "💿"}</div>
      <div class="card-title">${esc(a.album)}</div>
      <div class="card-sub">${esc(a.artist)} · ${a.tracks.length} ${a.tracks.length === 1 ? "pista" : "pistas"}</div>
      <button class="card-play" data-album-play="${encKey(a.key)}" title="Reproducir" aria-label="Reproducir ${esc(a.album)}">${BIG_PLAY_SVG}</button>
    </div>`).join("") : "";
}

/* ---------- vista: artistas ---------- */
function renderArtists(list) {
  const artists = buildArtists(list);
  els.artistsGrid.innerHTML = artists.length ? artists.map((a) => `
    <div class="card artist-card" data-artist="${esc(a.name)}">
      <div class="card-cover round">${a.cover ? `<img loading="lazy" src="${a.cover}" alt="">` : "🎤"}</div>
      <div class="card-title">${esc(a.name)}</div>
      <div class="card-sub">${a.albumCount} ${a.albumCount === 1 ? "álbum" : "álbumes"} · ${a.tracks.length} canciones</div>
      <button class="card-play" data-artist-play="${esc(a.name)}" title="Reproducir" aria-label="Reproducir ${esc(a.name)}">${BIG_PLAY_SVG}</button>
    </div>`).join("") : "";
}

/* ---------- vista: detalle ---------- */
function renderDetail() {
  const list = filteredTracks();
  if (detail.kind === "album") {
    const albums = buildAlbums(list.length ? list : tracks);
    const alb = albums.find((a) => a.key === detail.key)
      || buildAlbums(tracks).find((a) => a.key === detail.key);
    if (!alb) { back(); return; }
    els.hero.innerHTML = `
      <div class="hero-cover">${alb.cover ? `<img src="${alb.cover}" alt="">` : "💿"}</div>
      <div class="hero-meta">
        <div class="hero-kind">Álbum</div>
        <div class="hero-title">${esc(alb.album)}</div>
        <div class="hero-sub">
          <b class="link" data-goto-artist="${esc(alb.artist)}" style="cursor:pointer">${esc(alb.artist)}</b>
          <span>·</span><span>${alb.tracks.length} ${alb.tracks.length === 1 ? "pista" : "pistas"}</span>
          ${alb.totalDur ? `<span>·</span><span>${fmt(alb.totalDur)}</span>` : ""}
        </div>
      </div>`;
    els.heroActions.innerHTML = `
      <button class="big-play" data-play-album="${encKey(alb.key)}">${BIG_PLAY_SVG} Reproducir</button>
      <button class="big-play ghost" data-shuffle-album="${encKey(alb.key)}">${SHUFFLE_SVG} Aleatorio</button>`;
    els.detailTitle.textContent = "Pistas";
    els.detailContent.innerHTML = alb.tracks.map((t, i) => trackRow(t, i)).join("");
  } else {
    const artists = buildArtists(list.length ? list : tracks);
    const art = artists.find((a) => a.name === detail.key)
      || buildArtists(tracks).find((a) => a.name === detail.key);
    if (!art) { back(); return; }
    const albums = buildAlbums(art.tracks);
    els.hero.innerHTML = `
      <div class="hero-cover round">${art.cover ? `<img src="${art.cover}" alt="">` : "🎤"}</div>
      <div class="hero-meta">
        <div class="hero-kind">Artista</div>
        <div class="hero-title">${esc(art.name)}</div>
        <div class="hero-sub">
          <span>${art.albumCount} ${art.albumCount === 1 ? "álbum" : "álbumes"}</span>
          <span>·</span><span>${art.tracks.length} canciones</span>
        </div>
      </div>`;
    els.heroActions.innerHTML = `
      <button class="big-play" data-play-artist="${esc(art.name)}">${BIG_PLAY_SVG} Reproducir</button>
      <button class="big-play ghost" data-shuffle-artist="${esc(art.name)}">${SHUFFLE_SVG} Aleatorio</button>`;
    els.detailTitle.textContent = "Álbumes";
    els.detailContent.innerHTML = `<div class="grid">${albums.map((a) => `
      <div class="card" data-album="${encKey(a.key)}">
        <div class="card-cover">${a.cover ? `<img loading="lazy" src="${a.cover}" alt="">` : "💿"}</div>
        <div class="card-title">${esc(a.album)}</div>
        <div class="card-sub">${a.tracks.length} ${a.tracks.length === 1 ? "pista" : "pistas"}</div>
        <button class="card-play" data-album-play="${encKey(a.key)}" title="Reproducir">${BIG_PLAY_SVG}</button>
      </div>`).join("")}</div>
      <div class="section-title" style="padding-top:20px">Canciones</div>
      <div>${art.tracks.map((t, i) => trackRow(t, i)).join("")}</div>`;
  }
}

/* ============================================================
   Navegación entre vistas
   ============================================================ */
function setView(v) {
  view = v;
  for (const tab of els.tabs.querySelectorAll(".tab")) {
    tab.classList.toggle("active", tab.dataset.view === v);
  }
  els.main.scrollTop = 0;
  render();
}

function openAlbum(key) {
  prevView = view === "detail" ? prevView : view;
  detail = { kind: "album", key };
  view = "detail";
  for (const tab of els.tabs.querySelectorAll(".tab")) tab.classList.remove("active");
  els.main.scrollTop = 0;
  render();
}

function openArtist(name) {
  prevView = view === "detail" ? prevView : view;
  detail = { kind: "artist", key: name };
  view = "detail";
  for (const tab of els.tabs.querySelectorAll(".tab")) tab.classList.remove("active");
  els.main.scrollTop = 0;
  render();
}

function back() {
  setView(prevView === "detail" ? "songs" : prevView);
}

/* ============================================================
   Reproducción
   ============================================================ */
function playFrom(list, id) {
  const i = list.findIndex((t) => t.id === id);
  if (i < 0) return;
  queue = list;
  playIndex(i);
}

function playIndex(i) {
  if (i < 0 || i >= queue.length) return;
  current = i;
  const t = queue[i];
  audio.src = t.url;
  audio.play().catch(() => {});
  els.npTitle.textContent = t.title;
  els.npArtist.textContent = [artistOf(t) !== UNKNOWN_ARTIST ? artistOf(t) : "", albumOf(t) !== NO_ALBUM ? albumOf(t) : ""].filter(Boolean).join(" · ") || "Artista desconocido";
  els.npCover.innerHTML = t.cover ? `<img src="${t.cover}" alt="">` : "<span>♪</span>";
  document.title = `♪ ${t.title} — ${artistOf(t)}`;
  render();
  scrollActiveIntoView();
  updateMediaSession(t);
  reportNowPlaying(!audio.paused, true);     // Discord: cambio de pista ya
  if (lyricsOpen()) {                        // el panel queda abierto: cargar nueva pista
    els.lyricsTrack.textContent = `${t.title} — ${artistOf(t)}`;
    setLyricsBg(t);
    lyrics.rel = null;
    lyricsFollow = true;
    syncLyricsMini(t);
    loadLyrics(t);
  }
}

function togglePlay() {
  if (current < 0) {
    const list = filteredTracks();
    if (list.length) playFrom(list, list[0].id);
    return;
  }
  if (audio.paused) audio.play(); else audio.pause();
}

function nextIndex(step = 1) {
  if (!queue.length) return -1;
  if (shuffle) {
    if (queue.length === 1) return current;
    let i;
    do { i = Math.floor(Math.random() * queue.length); } while (i === current);
    return i;
  }
  const i = current + step;
  if (i >= queue.length) return repeat >= 1 ? 0 : -1;
  if (i < 0) return 0;
  return i;
}

function next() { const i = nextIndex(1); if (i >= 0) playIndex(i); }
function prev() {
  if (audio.currentTime > 3) { audio.currentTime = 0; return; }
  const i = nextIndex(-1); if (i >= 0) playIndex(i);
}

function shufflePlay(list) {
  if (!list.length) return;
  shuffle = true;
  els.btnShuffle.classList.add("on");
  const first = list[Math.floor(Math.random() * list.length)];
  playFrom(list, first.id);
}

/* ---------- eventos del audio ---------- */
audio.addEventListener("play", () => {
  els.iconPlay.classList.add("hidden");
  els.iconPause.classList.remove("hidden");
  syncEq();
  syncLpIcons();
});
audio.addEventListener("pause", () => {
  els.iconPlay.classList.remove("hidden");
  els.iconPause.classList.add("hidden");
  syncEq();
  syncLpIcons();
});
audio.addEventListener("ended", () => {
  if (repeat === 2) { audio.currentTime = 0; audio.play(); return; }
  const i = nextIndex(1);
  if (i >= 0) playIndex(i);
});
audio.addEventListener("timeupdate", updateProgress);
audio.addEventListener("loadedmetadata", updateProgress);
audio.addEventListener("progress", updateBuffered);
audio.addEventListener("error", () => {
  if (current >= 0 && queue[current]) {
    els.npTitle.textContent = "⚠ Error al reproducir";
    els.npArtist.textContent = queue[current].url;
  }
});

function syncEq() {
  for (const eq of document.querySelectorAll(".eq")) eq.classList.toggle("paused", audio.paused);
}

function updateProgress() {
  const d = audio.duration || 0;
  const c = audio.currentTime || 0;
  const pct = d ? (c / d) * 100 : 0;
  els.progPlayed.style.width = pct + "%";
  els.knob.style.left = pct + "%";
  els.tCur.textContent = fmt(c);
  els.tTot.textContent = fmt(d);
  els.lpPlayed.style.width = (d ? (c / d) * 100 : 0) + "%";
  els.lpTime.textContent = fmt(c);
  updateLyrics();
}

function updateBuffered() {
  try {
    if (audio.buffered.length && audio.duration) {
      const end = audio.buffered.end(audio.buffered.length - 1);
      els.progBuf.style.width = (end / audio.duration) * 100 + "%";
    }
  } catch {}
}

/* ---------- barra de progreso ---------- */
function seekFromEvent(e) {
  const rect = els.prog.getBoundingClientRect();
  const pct = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
  if (audio.duration) {
    audio.currentTime = pct * audio.duration;
    updateProgress();
  }
}
let dragging = false;
els.progWrap.addEventListener("pointerdown", (e) => {
  dragging = true;
  els.progWrap.setPointerCapture(e.pointerId);
  seekFromEvent(e);
});
els.progWrap.addEventListener("pointermove", (e) => { if (dragging) seekFromEvent(e); });
els.progWrap.addEventListener("pointerup", () => { dragging = false; });

/* ---------- volumen ---------- */
function setVol(v) {
  audio.volume = v;
  audio.muted = false;
  els.vol.value = v;
  els.vol.style.setProperty("--vol", (v * 100) + "%");
  const muted = v === 0;
  els.iconVol.classList.toggle("hidden", muted);
  els.iconMuted.classList.toggle("hidden", !muted);
  try { localStorage.setItem("mm-vol", v); } catch {}
}
els.vol.addEventListener("input", () => setVol(parseFloat(els.vol.value)));
els.btnMute.addEventListener("click", () => setVol(audio.volume > 0 ? 0 : 0.9));
try { setVol(parseFloat(localStorage.getItem("mm-vol") ?? "0.9")); } catch { setVol(0.9); }

/* ---------- botones del reproductor ---------- */
els.btnPlay.addEventListener("click", togglePlay);
els.btnNext.addEventListener("click", next);
els.btnPrev.addEventListener("click", prev);
els.btnShuffle.addEventListener("click", () => {
  shuffle = !shuffle;
  els.btnShuffle.classList.toggle("on", shuffle);
});
els.btnRepeat.addEventListener("click", () => {
  repeat = (repeat + 1) % 3;
  els.btnRepeat.classList.toggle("on", repeat > 0);
  els.repeatBadge.textContent = repeat === 2 ? "1" : "";
  els.btnRepeat.title = ["Repetir (R): desactivado", "Repetir (R): toda la lista", "Repetir (R): esta pista"][repeat];
});

/* ---------- letra (LRCLIB) ---------- */
function parseLrc(text) {
  const out = [];
  for (const raw of String(text).split(/\r?\n/)) {
    LRC_TIME_RE.lastIndex = 0;
    const times = [];
    let m;
    while ((m = LRC_TIME_RE.exec(raw)) !== null) {
      const frac = m[3] ? parseInt((m[3] + "00").slice(0, 3), 10) : 0;
      times.push(parseInt(m[1], 10) * 60 + parseInt(m[2], 10) + frac / 1000);
    }
    if (times.length) {
      const txt = raw.replace(LRC_TIME_RE, "").trim();
      for (const t of times) out.push({ t, text: txt });
    }
  }
  out.sort((a, b) => a.t - b.t);
  return out;
}

const lyricsOpen = () => !els.lyricsView.classList.contains("hidden");

function setLyricsBg(t) {
  els.lyricsBg.style.backgroundImage = t && t.cover ? `url("${t.cover}")` : "";
}

function toggleLyrics() {
  if (lyricsOpen()) { closeLyrics(); return; }
  if (current < 0) return;              // no hay nada sonando
  const t = queue[current];
  els.lyricsView.classList.remove("hidden");
  els.btnLyrics.classList.add("on");
  els.lyricsTrack.textContent = `${t.title} — ${artistOf(t)}`;
  setLyricsBg(t);
  lyricsFollow = true;
  syncLyricsMini(t);
  if (lyrics.rel !== t.id) loadLyrics(t);
  else { renderLyrics(); updateLyrics(true); }
}

function closeLyrics() {
  els.lyricsView.classList.add("hidden");
  els.btnLyrics.classList.remove("on");
}

async function loadLyrics(t) {
  lyrics.rel = t.id; lyrics.status = "loading";
  lyrics.lines = null; lyrics.plain = null; lyrics.error = ""; lyrics.active = -1;
  renderLyrics();
  try {
    const res = await fetch(`/api/lyrics/${encodeURIComponent(t.id)}`);
    const j = await res.json();
    if (lyrics.rel !== t.id) return;             // cambió de pista durante la carga
    if (!res.ok || j.error) {
      lyrics.status = "error";
      lyrics.error = j.error || `Error HTTP ${res.status}`;
    } else if (j.miss) lyrics.status = "empty";
    else if (j.synced) {
      const lines = parseLrc(j.synced);
      if (lines.length) { lyrics.lines = lines; lyrics.status = "ready"; }
      else lyrics.status = "empty";
    } else if (j.plain) { lyrics.plain = j.plain; lyrics.status = "ready"; }
    else lyrics.status = "empty";
  } catch (e) {
    if (lyrics.rel !== t.id) return;
    lyrics.status = "error"; lyrics.error = e.message;
  }
  renderLyrics();
  if (lyricsOpen() && lyrics.status === "ready" && lyrics.lines) updateLyrics(true);
}

function renderLyrics() {
  const body = els.lyricsBody;
  if (lyrics.status === "loading") {
    body.className = "lyrics-body";
    body.innerHTML = `<div class="lyrics-state"><div class="spinner"></div><p>Buscando letra…</p></div>`;
    return;
  }
  if (lyrics.status === "error") {
    body.className = "lyrics-body";
    body.innerHTML = `<div class="lyrics-state"><div class="empty-icon">📡</div>
      <p>${esc(lyrics.error || "No se pudo obtener la letra")}</p>
      <button class="lyrics-retry" id="lyrics-retry">Reintentar</button></div>`;
    const btn = $("lyrics-retry");
    if (btn) btn.addEventListener("click", () => {
      const t = queue[current];
      if (t) { lyrics.rel = null; loadLyrics(t); }
    });
    return;
  }
  if (lyrics.status === "empty") {
    body.className = "lyrics-body";
    body.innerHTML = `<div class="lyrics-state"><div class="empty-icon">🎤</div>
      <h2>Sin letra disponible</h2>
      <p>LRCLIB no tiene letra para esta pista (o es instrumental).</p></div>`;
    return;
  }
  if (lyrics.lines) {
    body.className = "lyrics-body synced";
    body.innerHTML = lyrics.lines.map((l, i) =>
      `<div class="lyrics-line" data-t="${l.t}" data-i="${i}">${l.text ? esc(l.text) : "&nbsp;"}</div>`
    ).join("");
  } else if (lyrics.plain) {
    body.className = "lyrics-body";
    body.innerHTML = `<div class="lyrics-plain">${esc(lyrics.plain)}</div>`;
  }
}

function updateLyrics(immediate = false) {
  if (!lyricsOpen() || !lyrics.lines) return;
  const time = audio.currentTime;
  let idx = -1;
  for (let i = 0; i < lyrics.lines.length; i++) {
    if (lyrics.lines[i].t <= time + 0.2) idx = i; else break;
  }
  if (idx === lyrics.active) return;
  const prev = els.lyricsBody.querySelector(".lyrics-line.active");
  if (prev) prev.classList.remove("active");
  lyrics.active = idx;
  if (idx < 0) return;
  const el = els.lyricsBody.children[idx];
  if (!el) return;
  el.classList.add("active");
  if (!lyricsFollow) return;                 // el usuario hojea: resaltar sí, arrastrar no
  // centrado ABSOLUTO: offsetTop relativo a .lyrics-body (position:relative).
  // El scrollBy relativo acumulaba error si había una animación smooth en
  // vuelo o el usuario estaba deslizando: la letra "se subía sola".
  const top = el.offsetTop - els.lyricsScroll.clientHeight / 2 + el.clientHeight / 2;
  els.lyricsScroll.scrollTo({ top: Math.max(0, top), behavior: immediate ? "auto" : "smooth" });
}

els.btnLyrics.addEventListener("click", toggleLyrics);
els.lyricsClose.addEventListener("click", closeLyrics);
els.lyricsBody.addEventListener("click", (e) => {
  const line = e.target.closest(".lyrics-line");
  if (!line) return;
  lyricsFollow = true;                       // al saltar a una línea, seguir de nuevo
  audio.currentTime = parseFloat(line.dataset.t) || 0;
  audio.play().catch(() => {});
});

/* ---------- mini reproductor de la vista de letra ---------- */
function syncLyricsMini(t) {
  els.lpCover.innerHTML = t.cover ? `<img src="${t.cover}" alt="">` : "<span>♪</span>";
  els.lpTitle.textContent = t.title;
  els.lpArtist.textContent = artistOf(t);
  syncLpIcons();
}

function syncLpIcons() {
  const playing = !audio.paused;
  els.iconLpPlay.classList.toggle("hidden", playing);
  els.iconLpPause.classList.toggle("hidden", !playing);
}

// si el usuario hojea la letra (rueda, dedo o barra de scroll), no arrastrar 8 s
function bumpLyricsNoFollow() {
  lyricsFollow = false;
  clearTimeout(lyricsFollowTimer);
  lyricsFollowTimer = setTimeout(() => { lyricsFollow = true; }, 8000);
}
els.lyricsScroll.addEventListener("wheel", bumpLyricsNoFollow, { passive: true });
els.lyricsScroll.addEventListener("touchmove", bumpLyricsNoFollow, { passive: true });
els.lyricsScroll.addEventListener("pointerdown", bumpLyricsNoFollow);

els.lpPlay.addEventListener("click", togglePlay);
els.lpPrev.addEventListener("click", prev);
els.lpNext.addEventListener("click", next);
let lpDragging = false;
const lpPctOf = (e) => {
  const r = els.lpProgress.getBoundingClientRect();
  return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
};
const lpSeekTo = (p) => {
  if (audio.duration) { audio.currentTime = p * audio.duration; updateProgress(); }
};
els.lpProgress.addEventListener("pointerdown", (e) => {
  lpDragging = true;
  els.lpProgress.setPointerCapture(e.pointerId);
  lpSeekTo(lpPctOf(e));
});
els.lpProgress.addEventListener("pointermove", (e) => { if (lpDragging) lpSeekTo(lpPctOf(e)); });
els.lpProgress.addEventListener("pointerup", () => { lpDragging = false; });

/* ---------- clics en el contenido (delegación) ---------- */
document.addEventListener("click", (e) => {
  const el = e.target;

  // filas de canción
  const row = el.closest(".track");
  if (row && row.dataset.id) {
    const id = row.dataset.id;
    const list = view === "detail" ? detailQueue() : filteredTracks();
    if (current >= 0 && queue[current]?.id === id) togglePlay();
    else playFrom(list, id);
    return;
  }

  // enlace a artista / álbum dentro de una fila
  const ga = el.closest("[data-goto-artist]");
  if (ga) { e.stopPropagation(); openArtist(ga.dataset.gotoArtist); return; }
  const gab = el.closest("[data-goto-album]");
  if (gab) { e.stopPropagation(); openAlbum(decKey(gab.dataset.gotoAlbum)); return; }

  // tarjetas
  const cardAlbum = el.closest("[data-album]");
  if (cardAlbum) { openAlbum(decKey(cardAlbum.dataset.album)); return; }
  const cardArtist = el.closest("[data-artist]");
  if (cardArtist && !cardArtist.closest(".group-header")) { openArtist(cardArtist.dataset.artist); return; }
  const ghArtist = el.closest(".group-header [data-artist]");
  if (ghArtist) { openArtist(ghArtist.dataset.artist); return; }

  // botones de acción
  const ap = el.closest("[data-album-play]");
  if (ap) { e.stopPropagation(); const a = findAlbum(decKey(ap.dataset.albumPlay)); if (a) playFrom(a.tracks, a.tracks[0].id); return; }
  const as = el.closest("[data-shuffle-album]");
  if (as) { const a = findAlbum(decKey(as.dataset.shuffleAlbum)); if (a) shufflePlay(a.tracks); return; }
  const arp = el.closest("[data-play-artist]");
  if (arp) { const ar = findArtist(arp.dataset.playArtist); if (ar) playFrom(ar.tracks, ar.tracks[0].id); return; }
  const ars = el.closest("[data-shuffle-artist]");
  if (ars) { const ar = findArtist(ars.dataset.shuffleArtist); if (ar) shufflePlay(ar.tracks); return; }

  // pestañas
  const tab = el.closest(".tab");
  if (tab) { setView(tab.dataset.view); return; }

  // volver
  if (el.closest("#btn-back")) { back(); return; }

  // logo -> canciones
  if (el.closest(".logo")) { filters.artist = ""; filters.album = ""; els.search.value = ""; filters.q = ""; syncFilterUI(); setView("songs"); return; }
});

/* teclas Enter/Espacio sobre filas y tarjetas accesibles */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const row = e.target.closest?.(".track");
  if (row && row.dataset.id) { e.preventDefault(); row.click(); }
});

function detailQueue() {
  const list = filteredTracks();
  if (detail.kind === "album") {
    const a = findAlbum(detail.key);
    return a ? a.tracks : list;
  }
  const ar = findArtist(detail.key);
  return ar ? ar.tracks : list;
}

function findAlbum(key) {
  return buildAlbums(tracks).find((a) => a.key === key) || null;
}
function findArtist(name) {
  return buildArtists(tracks).find((a) => a.name === name) || null;
}

/* ---------- filtros ---------- */
function syncFilterUI() {
  els.filterArtist.value = filters.artist;
  fillFilterAlbum();
  els.filterAlbum.value = filters.album;
}

els.filterArtist.addEventListener("change", () => {
  filters.artist = els.filterArtist.value;
  if (filters.artist) {
    const als = buildAlbums(tracks.filter((t) => artistOf(t) === filters.artist));
    if (!als.some((a) => a.key === filters.album)) filters.album = "";
  } else filters.album = "";
  syncFilterUI();
  render();
});

els.filterAlbum.addEventListener("change", () => {
  filters.album = els.filterAlbum.value ? decKey(els.filterAlbum.value) : "";
  render();
});

els.filterClear.addEventListener("click", () => {
  filters.artist = ""; filters.album = ""; filters.q = "";
  els.search.value = "";
  syncFilterUI();
  render();
});

/* ---------- búsqueda ---------- */
els.search.addEventListener("input", () => {
  filters.q = els.search.value;
  render();
});

/* ---------- teclado global ---------- */
document.addEventListener("keydown", (e) => {
  if (e.target === els.search) {
    if (e.key === "Escape") { els.search.value = ""; filters.q = ""; render(); els.search.blur(); }
    return;
  }
  if (e.target.closest?.("select")) return;
  switch (e.key) {
    case " ": e.preventDefault(); togglePlay(); break;
    case "ArrowRight": e.shiftKey ? next() : (audio.currentTime += 10); break;
    case "ArrowLeft": e.shiftKey ? prev() : (audio.currentTime -= 10); break;
    case "ArrowUp": e.preventDefault(); setVol(Math.min(1, audio.volume + 0.05)); break;
    case "ArrowDown": e.preventDefault(); setVol(Math.max(0, audio.volume - 0.05)); break;
    case "n": case "N": next(); break;
    case "p": case "P": prev(); break;
    case "s": case "S": els.btnShuffle.click(); break;
    case "r": case "R": els.btnRepeat.click(); break;
    case "m": case "M": els.btnMute.click(); break;
    case "l": case "L": toggleLyrics(); break;
    case "Escape":
      if (lyricsOpen()) closeLyrics();
      else if (view === "detail") back();
      break;
    case "/": e.preventDefault(); els.search.focus(); break;
  }
});

/* ---------- MediaSession ---------- */
if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("play", () => audio.play());
  navigator.mediaSession.setActionHandler("pause", () => audio.pause());
  navigator.mediaSession.setActionHandler("previoustrack", prev);
  navigator.mediaSession.setActionHandler("nexttrack", next);
}
function updateMediaSession(t) {
  if (!("mediaSession" in navigator) || !t) return;
  try {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: t.title, artist: artistOf(t), album: albumOf(t) !== NO_ALBUM ? albumOf(t) : "",
    });
  } catch {}
}

function scrollActiveIntoView() {
  const el = document.querySelector(".track.active");
  if (el) el.scrollIntoView({ block: "nearest" });
}

/* ---------- "sonando ahora" → servidor (Discord Rich Presence) ----------
   Informa de lo que suena para que el puente de Discord del PC del usuario
   muestre el status al estilo Spotify, tanto si escucha desde la web como
   desde la app Android. Latido cada 20 s y reporte inmediato en
   play/pausa/cambio de pista/seek. El servidor descarta el reporte si deja
   de recibir latidos (~75 s), así el status se limpia solo al cerrar la
   pestaña o matar el proceso. */
let npLast = 0;
function npPayload(playing) {
  const t = current >= 0 ? queue[current] : null;
  return JSON.stringify({
    source: "web",
    id: t ? t.id : "",
    title: t ? t.title : "",
    artist: t && artistOf(t) !== UNKNOWN_ARTIST ? artistOf(t) : "",
    album: t && albumOf(t) !== NO_ALBUM ? albumOf(t) : "",
    duration: t ? (t.duration || audio.duration || 0) : 0,
    position: audio.currentTime || 0,
    playing: !!playing,
    cover: t && t.cover ? t.cover : "",
  });
}
function reportNowPlaying(playing, force) {
  const now = Date.now();
  if (!force && now - npLast < 1500) return;   // corta ráfagas (seek, etc.)
  npLast = now;
  try {
    fetch("/api/now-playing", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: npPayload(playing),
      keepalive: true,
    }).catch(() => {});
  } catch {}
}
setInterval(() => { if (current >= 0) reportNowPlaying(!audio.paused, true); }, 20000);
audio.addEventListener("play", () => reportNowPlaying(true, true));
audio.addEventListener("pause", () => reportNowPlaying(false, true));
audio.addEventListener("loadedmetadata", () => reportNowPlaying(!audio.paused, true));
audio.addEventListener("seeked", () => reportNowPlaying(!audio.paused, false));
window.addEventListener("pagehide", () => {
  if (current < 0) return;
  try {
    navigator.sendBeacon("/api/now-playing",
      new Blob([npPayload(false)], { type: "application/json" }));
  } catch {}
});

/* ---------- arranque ---------- */
loadTracks();

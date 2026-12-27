/* tube2rtsp WebUI */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const deepCopy = (obj) => JSON.parse(JSON.stringify(obj ?? {}));
  const esc = (value) => String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const S = {
    status: null,
    presets: null,
    modal: null,
    lastSitesSig: '',
    busy: false,
    settingsPopulated: false,
    logLevel: 'INFO',
    logsSig: '',
    mixPos: null,
    offline: false,
  };

  // ------------------------------------------------------------------ Basics
  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch(path, init);
    } catch (e) {
      throw new Error('Keine Verbindung zur App: ' + e.message);
    }
    let data = null;
    const text = await resp.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
    if (!resp.ok) {
      let msg = data && data.detail ? data.detail : (text || `HTTP ${resp.status}`);
      if (typeof msg !== 'string') msg = JSON.stringify(msg);
      throw new Error(msg);
    }
    return data;
  }

  let toastTimer = null;
  function toast(message, isError = false) {
    const el = $('#toast');
    el.textContent = message;
    el.classList.toggle('error', !!isError);
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), isError ? 5200 : 2800);
  }

  function fmtDur(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
  }

  function hostBracket(host) {
    return host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
  }

  function rtspUrl(path) {
    const port = (S.status && S.status.rtsp && S.status.rtsp.port) || 8554;
    return `rtsp://${hostBracket(location.hostname)}:${port}/${path}`;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        let ok = false;
        try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
        document.body.removeChild(ta);
        if (!ok) throw new Error('Kopieren nicht möglich');
      }
      toast('In die Zwischenablage kopiert.');
    } catch (e) {
      toast('Kopieren fehlgeschlagen: ' + e.message, true);
    }
  }

  // ------------------------------------------------------------------ Status -> UI
  async function refreshStatus() {
    if (S.busy) return;
    S.busy = true;
    try {
      const st = await api('/api/status');
      S.status = st;
      S.offline = false;
      if (S.presets && !S.settingsPopulated) {
        populateSettings();
        S.settingsPopulated = true;
      }
      renderTopbar();
      renderMix();
      const sig = JSON.stringify(st.sites.map((s) => [
        s.id, s.name, s.slug, s.adapter, s.enabled, s.base_url, s.sort, s.count_before_switch, s.order, s.config, s.sorts,
      ]));
      if (sig !== S.lastSitesSig) {
        S.lastSitesSig = sig;
        renderSites();
      }
      updateSitesDynamic();
    } catch (e) {
      if (!S.offline) {
        S.offline = true;
        const pill = $('#mtx-pill');
        pill.className = 'pill pill-red';
        pill.innerHTML = '<span class="dot"></span>Verbindung verloren';
      }
    } finally {
      S.busy = false;
    }
  }

  function renderTopbar() {
    const st = S.status;
    if (!st) return;
    const pill = $('#mtx-pill');
    if (st.mediamtx && st.mediamtx.running) {
      pill.className = 'pill pill-green';
      pill.innerHTML = '<span class="dot"></span>MediaMTX online';
    } else {
      pill.className = 'pill pill-red';
      pill.innerHTML = '<span class="dot"></span>MediaMTX offline';
    }
    const ver = $('#app-version');
    if (ver) ver.textContent = st.version ? 'v' + st.version : '';
  }

  function prefetchText(pf) {
    if (!pf) return '';
    let t = pf.detail || 'Wird vorbereitet …';
    if (pf.pct !== null && pf.pct !== undefined) t = `${pf.detail || 'Lädt …'} · ${pf.pct} %`;
    if (pf.title) t += ` – ${pf.site_name ? pf.site_name + ': ' : ''}${pf.title}`;
    return t;
  }

  function renderMix() {
    const st = S.status;
    if (!st) return;
    const mt = st.mix || {};
    const status = mt.status || 'stopped';
    const enabled = st.settings && st.settings.mix_enabled;
    const pill = $('#mix-status-pill');
    let pcls = 'pill-muted';
    let ptext = 'gestoppt';
    if (status === 'playing') { pcls = 'pill-green'; ptext = 'läuft'; }
    else if (status === 'starting') { pcls = 'pill-amber'; ptext = 'startet …'; }
    else if (status === 'error') { pcls = 'pill-red'; ptext = 'Fehler'; }
    else if (status === 'disabled' || enabled === false) { pcls = 'pill-muted'; ptext = 'deaktiviert'; }
    if (status === 'playing' && mt.live === false) { pcls = 'pill-amber'; ptext = 'wartet auf Publisher'; }
    pill.className = 'pill ' + pcls;
    pill.innerHTML = `<span class="dot"></span>${esc(ptext)}${(status === 'playing' && mt.readers) ? ` · ${mt.readers} Zuschauer` : ''}`;

    const urlEl = $('#mix-url');
    urlEl.textContent = rtspUrl('mix');

    const mixRunning = ['playing', 'starting'].includes(status);
    const nextVideoBtn = $('#btn-mix-next-video');
    if (nextVideoBtn) {
      nextVideoBtn.disabled = !(enabled !== false && mixRunning);
      nextVideoBtn.dataset.tip = !mixRunning
        ? 'Nächstes Video – Mix-Kanal läuft gerade nicht'
        : 'Nächstes Video – aktuelles überspringen (Stream bleibt verbunden)';
    }
    const repeatVideoBtn = $('#btn-mix-repeat-video');
    if (repeatVideoBtn) {
      const repeatOn = !!mt.repeat;
      const cur = mt.current;
      const curReal = !!(cur && !cur.system);
      repeatVideoBtn.disabled = !(enabled !== false && mixRunning && (repeatOn || curReal));
      repeatVideoBtn.classList.toggle('btn-primary', repeatOn);
      repeatVideoBtn.classList.toggle('is-active', repeatOn);
      repeatVideoBtn.setAttribute('aria-pressed', repeatOn ? 'true' : 'false');
      repeatVideoBtn.dataset.tip = repeatOn
        ? 'Wiederholen aktiv – aktuelles Video läuft in Schleife (klicken zum Ausschalten)'
        : (curReal
          ? 'Aktuelles Video wiederholen (Loop), bis ausgeschaltet wird'
          : 'Wiederholen – kein laufendes Video aktiv');
    }
    const nextBtn = $('#btn-mix-next-site');
    if (nextBtn) {
      const enabledCount = (st.sites || []).filter((x) => x.enabled).length;
      nextBtn.disabled = !(enabled !== false && enabledCount > 1 && mixRunning);
      nextBtn.title = enabledCount < 2
        ? 'Mindestens zwei aktivierte Seiten nötig'
        : (!mixRunning ? 'Mix-Kanal läuft gerade nicht'
          : 'Sofort zur nächsten aktivierten Seite springen (Stream bleibt verbunden)');
    }
    const restartBtn = $('#btn-mix-restart');
    if (restartBtn) {
      restartBtn.disabled = enabled === false;
      restartBtn.title = '';
    }

    const titleEl = $('#mix-title');
    const badgeEl = $('#mix-site-badge');
    const metaEl = $('#mix-meta');
    const bar = $('#mix-progress-bar');
    const posEl = $('#mix-position');
    const durEl = $('#mix-duration');
    const detailEl = $('#mix-detail');
    const cur = mt.current;

    if (cur) {
      titleEl.textContent = cur.title || '–';
      titleEl.classList.toggle('loading', !!cur.system);
      if (cur.system || !cur.site_name) {
        badgeEl.classList.add('hidden');
      } else {
        badgeEl.classList.remove('hidden');
        badgeEl.textContent = cur.site_name;
      }
      const meta = [];
      if (cur.width && cur.height) meta.push(`${cur.width}×${cur.height}`);
      if (cur.vcodec) meta.push(cur.vcodec + (cur.reencoded ? ' → H.264' : ''));
      if (cur.label && !cur.system) meta.push(`Quelle: ${cur.label}`);
      if (cur.size) meta.push(`${(cur.size / 1048576).toFixed(1)} MB`);
      metaEl.textContent = meta.join(' · ');
      bar.classList.remove('active');
      const dur = Number(cur.duration) || 0;
      const pos = Math.min(dur || 0, Number(cur.position) || 0);
      if (S.mixPos && S.mixPos.key === (cur.title + '|' + cur.started_at)) {
        S.mixPos.posBase = pos;
        S.mixPos.perfBase = performance.now();
      } else {
        S.mixPos = { key: cur.title + '|' + cur.started_at, posBase: pos, perfBase: performance.now(), dur };
      }
      bar.style.width = (dur > 0 ? Math.min(100, (pos / dur) * 100) : 0) + '%';
      posEl.textContent = fmtDur(pos);
      durEl.textContent = fmtDur(dur);
      let det = '';
      if (mt.prefetch) det = 'Nächstes wird vorbereitet: ' + prefetchText(mt.prefetch);
      if (cur.system && mt.detail) det = mt.detail;
      detailEl.textContent = det;
      detailEl.classList.remove('error');
    } else {
      S.mixPos = null;
      const pf = mt.prefetch;
      badgeEl.classList.add('hidden');
      metaEl.textContent = '';
      if (status === 'error') {
        titleEl.textContent = 'Stream-Fehler';
        detailEl.textContent = mt.last_error || mt.detail || 'Unbekannter Fehler';
        detailEl.classList.add('error');
      } else if (status === 'disabled' || enabled === false) {
        titleEl.textContent = 'Mix-Kanal ist deaktiviert';
        detailEl.textContent = 'In den Einstellungen „Mix-Kanal aktiv“ einschalten.';
        detailEl.classList.remove('error');
      } else if (status === 'stopped') {
        titleEl.textContent = 'Mix-Kanal ist gestoppt';
        detailEl.textContent = 'Wird automatisch neu gestartet …';
        detailEl.classList.remove('error');
      } else {
        titleEl.textContent = pf ? 'Lade nächstes Video …' : (mt.detail || 'Starte Stream …');
        detailEl.textContent = prefetchText(pf) || mt.detail || '';
        detailEl.classList.remove('error');
      }
      titleEl.classList.add('loading');
      bar.classList.add('active');
      posEl.textContent = '0:00';
      durEl.textContent = '0:00';
    }

    // Rotation
    const cycleEl = $('#mix-cycle');
    const cyc = mt.cycle;
    if (!st.sites || st.sites.length === 0) {
      cycleEl.innerHTML = '<div class="cycle-text">Keine Seiten angelegt.</div>';
    } else if (!cyc || !cyc.sites || !cyc.sites.length) {
      cycleEl.innerHTML = '<div class="cycle-text">Keine aktive Seite – im Mix werden nur aktivierte Seiten verwendet.</div>';
    } else {
      const chips = cyc.sites.map((s) => `<span class="cycle-chip ${s.id === cyc.current_site_id ? 'current' : ''}" title="${esc(s.name)}">${esc(s.name)}</span>`).join('');
      const idx = cyc.sites.findIndex((s) => s.id === cyc.current_site_id);
      let txt = `Seite ${idx + 1}/${cyc.sites.length}: ${esc(cyc.current_site_name)} · ${cyc.videos_on_site}/${cyc.limit} Videos`;
      if (cyc.videos_on_site >= cyc.limit) txt += ' · Wechsel nach diesem Video';
      cycleEl.innerHTML = `<div class="cycle-chips">${chips}</div><div class="cycle-text">${txt}</div>`;
    }

    // Danach (Warteschlange + vorgeladene Videos in Rotationsreihenfolge)
    const pendEl = $('#mix-pending');
    const items = [];
    const upcoming = Array.isArray(mt.upcoming) ? mt.upcoming : (mt.pending || []);
    upcoming.forEach((p) => {
      let state = '';
      if (p.state === 'preparing') {
        const pct = (p.pct !== null && p.pct !== undefined) ? ` ${p.pct} %` : ' …';
        state = ` <span class="p-state">(lädt${pct})</span>`;
      }
      items.push(`<li><span class="p-site">${esc(p.site_name || '')}</span>${esc(p.title || '')}${state}</li>`);
    });
    if (!items.length && mt.prefetch && mt.prefetch.title) {
      const pf = mt.prefetch;
      const pct = (pf.pct !== null && pf.pct !== undefined) ? ` (${pf.pct} %)` : '';
      items.push(`<li class="pending-prep">wird vorbereitet${pct}: ${esc(pf.site_name ? pf.site_name + ' – ' : '')}${esc(pf.title)}</li>`);
    }
    pendEl.innerHTML = items.length ? items.join('') : '<li class="muted">–</li>';
  }

  function tickMixProgress() {
    if (!S.mixPos || !S.status || !S.status.mix || !S.status.mix.current) return;
    const base = S.mixPos;
    const dur = Number(base.dur) || 0;
    const pos = Math.min(dur || 0, base.posBase + (performance.now() - base.perfBase) / 1000);
    const pct = dur > 0 ? Math.min(100, (pos / dur) * 100) : 0;
    const bar = $('#mix-progress-bar');
    if (bar) bar.style.width = pct + '%';
    const posEl = $('#mix-position');
    if (posEl) posEl.textContent = fmtDur(pos);
  }

  // ------------------------------------------------------------------ Seiten-Liste
  function siteCardHtml(s, idx, total) {
    const ad = (S.presets && S.presets.adapters && S.presets.adapters[s.adapter] && S.presets.adapters[s.adapter].label) || s.adapter;
    const sortOpts = (s.sorts || []).map((o) => `<option value="${esc(o.key)}" ${o.key === s.sort ? 'selected' : ''}>${esc(o.label)}</option>`).join('');
    const rtsp = rtspUrl(s.path);
    const on = !!s.enabled;
    return `
    <article class="card site-card ${on ? '' : 'disabled'}" data-site-id="${esc(s.id)}" data-path="${esc(s.path)}">
      <div class="site-head">
        <div class="site-title">
          <span class="order">#${idx + 1}</span>
          <h3>${esc(s.name)}</h3>
          <span class="badge gray">${esc(ad)}</span>
        </div>
        <div class="site-head-actions">
          <label class="switch" title="${on ? 'Aktiv – im Mix und eigener Kanal' : 'Deaktiviert'}">
            <input type="checkbox" data-change="enabled" ${on ? 'checked' : ''} aria-label="Aktiv">
            <span class="slider"></span>
          </label>
          <button class="icon-btn" type="button" data-action="move-up" title="Nach oben" ${idx === 0 ? 'disabled' : ''}>↑</button>
          <button class="icon-btn" type="button" data-action="move-down" title="Nach unten" ${idx === total - 1 ? 'disabled' : ''}>↓</button>
        </div>
      </div>
      <div class="site-url" title="${esc(s.base_url || '')}">${esc(s.base_url || '–')}</div>
      <div class="site-controls">
        <label>Sortierung
          <select data-change="sort">${sortOpts}</select>
        </label>
        <label title="So viele Videos dieser Seite laufen im Mix, bevor zur nächsten Seite gewechselt wird.">Videos vor Seitenwechsel
          <input type="number" data-change="count" min="1" max="999" step="1" value="${esc(String(s.count_before_switch ?? 3))}">
        </label>
      </div>
      <div class="site-stream">
        <div class="url-row small">
          <code class="js-site-url">${esc(rtsp)}</code>
          <button class="btn btn-small" type="button" data-copy-text="${esc(rtsp)}">Kopieren</button>
        </div>
        <div class="stream-line js-stream-line"><span class="dot"></span><span class="js-stream-text">…</span></div>
        <div class="js-site-now site-now empty">–</div>
        <div class="progress"><div class="progress-bar js-site-bar" style="width:0%"></div></div>
        <div class="progress-meta"><span class="js-site-pos">0:00</span><span class="js-site-dur">0:00</span></div>
        <div class="site-runtime js-runtime"></div>
      </div>
      <div class="site-actions">
        <button class="btn" type="button" data-action="test">Testen</button>
        <button class="btn" type="button" data-action="refresh" title="Liste dieser Seite neu laden (Verlauf bleibt erhalten)">Liste neu laden</button>
        <button class="btn" type="button" data-action="skip" hidden title="Aktuelles Video überspringen – dieser Stream startet neu, Zuschauer ggf. neu verbinden">⏭ Nächstes Video</button>
        <button class="btn btn-danger" type="button" data-action="stop" hidden>Stream stoppen</button>
        <span class="spacer"></span>
        <button class="btn" type="button" data-action="edit">Bearbeiten</button>
        <button class="btn btn-danger" type="button" data-action="delete">Löschen</button>
      </div>
    </article>`;
  }

  function renderSites() {
    const st = S.status;
    const host = $('#sites-list');
    if (!st) return;
    const sites = st.sites || [];
    if (!sites.length) {
      host.innerHTML = `<div class="card empty-state">
        <h3>Noch keine Seiten</h3>
        <p style="margin-top:6px">Lege eine Seite an – als eigene HTML-Seite, per yt-dlp oder über einen eingebauten Adapter.</p>
      </div>`;
      return;
    }
    host.innerHTML = sites.map((s, i) => siteCardHtml(s, i, sites.length)).join('');
  }

  function siteStreamLine(stream, enabled) {
    const status = (stream && stream.status) || 'idle';
    const readers = (stream && stream.readers) || 0;
    const rtxt = readers === 1 ? '1 Zuschauer' : `${readers} Zuschauer`;
    if (!enabled || status === 'disabled') return { cls: '', text: 'deaktiviert' };
    if (status === 'idle') return { cls: '', text: 'On-Demand – startet, sobald ein Client verbindet' };
    if (status === 'starting') return { cls: 'starting', text: 'startet …' };
    if (status === 'playing') return { cls: 'playing', text: readers > 0 ? `läuft · ${rtxt}` : 'läuft · keine Zuschauer' };
    if (status === 'error') return { cls: 'error', text: 'Fehler: ' + ((stream && (stream.last_error || stream.detail)) || 'unbekannt') };
    return { cls: '', text: 'gestoppt' };
  }

  function updateSitesDynamic() {
    const st = S.status;
    if (!st) return;
    (st.sites || []).forEach((s) => {
      const card = document.querySelector(`.site-card[data-site-id="${CSS.escape(s.id)}"]`);
      if (!card) return;
      const stream = s.stream || {};
      const rt = s.runtime || {};
      const url = rtspUrl(s.path);
      const urlEl = $('.js-site-url', card);
      if (urlEl) urlEl.textContent = url;
      const copyBtn = $('[data-copy-text]', card);
      if (copyBtn) copyBtn.dataset.copyText = url;

      const line = siteStreamLine(stream, !!s.enabled);
      const lineEl = $('.js-stream-line', card);
      if (lineEl) {
        lineEl.className = 'stream-line js-stream-line ' + line.cls;
        $('.js-stream-text', lineEl).textContent = line.text;
      }
      const stopBtn = $('[data-action="stop"]', card);
      if (stopBtn) stopBtn.hidden = !(s.enabled && stream.status && !['idle', 'disabled'].includes(stream.status));
      const skipBtn = $('[data-action="skip"]', card);
      if (skipBtn) skipBtn.hidden = !(s.enabled && stream.status && !['idle', 'disabled', 'stopped', 'error'].includes(stream.status));

      const nowEl = $('.js-site-now', card);
      const bar = $('.js-site-bar', card);
      const posEl = $('.js-site-pos', card);
      const durEl = $('.js-site-dur', card);
      const cur = (stream.current && !stream.current.system) ? stream.current : null;
      if (cur) {
        const dur = Number(cur.duration) || 0;
        const pos = Math.min(dur || 0, Number(cur.position) || 0);
        nowEl.textContent = cur.title || '–';
        nowEl.classList.remove('empty');
        bar.style.width = (dur > 0 ? Math.min(100, (pos / dur) * 100) : 0) + '%';
        bar.classList.toggle('active', false);
        posEl.textContent = fmtDur(pos);
        durEl.textContent = fmtDur(dur);
      } else {
        let text = 'Kein aktives Video';
        const waiting = !!(stream.current && stream.current.system);
        if (!s.enabled) text = 'Deaktiviert';
        else if (stream.prefetch) text = prefetchText(stream.prefetch);
        else if (waiting) text = (stream.current.title || 'Warte auf nächstes Video …');
        else if (stream.detail) text = stream.detail;
        else if (stream.status === 'error' && stream.last_error) text = 'Fehler: ' + stream.last_error;
        else if (stream.status === 'idle') text = 'Kein Zuschauer verbunden';
        nowEl.textContent = text;
        nowEl.classList.add('empty');
        bar.style.width = '0%';
        bar.classList.toggle('active', (!!stream.prefetch || waiting) && stream.status !== 'idle' && stream.status !== 'disabled');
        posEl.textContent = '0:00';
        durEl.textContent = '0:00';
      }

      const parts = [];
      parts.push(`Verlauf: ${rt.history_count ?? 0}`);
      parts.push(`Liste: Seite ${rt.next_page ?? 1}`);
      parts.push(`${rt.queued ?? 0} vorgemerkt`);
      if (rt.failed_count) parts.push(`Fehler: ${rt.failed_count}`);
      if (rt.last_refresh_age !== null && rt.last_refresh_age !== undefined) parts.push(`Liste geladen vor ${rt.last_refresh_age}s`);
      const pl = s.preload || {};
      if (pl.enabled && ((pl.ready || 0) > 0 || (pl.preparing || 0) > 0)) {
        let ptxt = `Vorrat: ${pl.ready || 0} bereit`;
        if (pl.preparing) {
          const pr = pl.progress;
          ptxt += `, lädt${pr && pr.pct !== null && pr.pct !== undefined ? ' ' + pr.pct + ' %' : ' …'}`;
        }
        parts.push(ptxt);
      }
      let html = esc(parts.join(' · '));
      if (rt.last_error && stream.status !== 'error') html += `<br><span class="err">${esc(rt.last_error)}</span>`;
      $('.js-runtime', card).innerHTML = html;
    });
  }

  async function saveSite(id, patch, okMessage) {
    try {
      await api('/api/sites/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify(patch) });
      if (okMessage) toast(okMessage);
      S.lastSitesSig = '';
      await refreshStatus();
    } catch (e) {
      toast(e.message, true);
      await refreshStatus();
    }
  }

  async function onSitesClick(e) {
    const copyBtn = e.target.closest('[data-copy-text]');
    if (copyBtn) { copyText(copyBtn.dataset.copyText); return; }
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const card = btn.closest('[data-site-id]');
    if (!card) return;
    const id = card.dataset.siteId;
    const site = (S.status.sites || []).find((s) => s.id === id);
    if (!site) return;
    const action = btn.dataset.action;
    if (action === 'edit') { openEditModal(site); return; }
    if (action === 'test') { await testSite(site); return; }
    if (action === 'delete') {
      if (!window.confirm(`Seite „${site.name}“ wirklich löschen? Der eigene RTSP-Kanal wird entfernt.`)) return;
      try {
        await api('/api/sites/' + encodeURIComponent(id), { method: 'DELETE' });
        toast(`Seite „${site.name}“ gelöscht.`);
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'move-up' || action === 'move-down') {
      const dir = action === 'move-up' ? 'up' : 'down';
      try {
        await api(`/api/sites/${encodeURIComponent(id)}/move?direction=${dir}`, { method: 'POST' });
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'refresh') {
      try {
        await api(`/api/sites/${encodeURIComponent(id)}/refresh`, { method: 'POST' });
        toast(`Liste von „${site.name}“ wird neu geladen.`);
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'stop') {
      try {
        await api('/api/streams/' + encodeURIComponent(site.path) + '/stop', { method: 'POST' });
        toast(`Stream „${site.name}“ gestoppt.`);
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
      return;
    }
    if (action === 'skip') {
      try {
        await api('/api/streams/' + encodeURIComponent(site.path) + '/skip', { method: 'POST' });
        toast(`Nächstes Video – Stream „${site.name}“ startet neu, Zuschauer ggf. neu verbinden.`);
        await refreshStatus();
      } catch (err) { toast(err.message, true); }
    }
  }

  async function onSitesChange(e) {
    const el = e.target.closest('[data-change]');
    if (!el) return;
    const card = el.closest('[data-site-id]');
    if (!card) return;
    const id = card.dataset.siteId;
    const kind = el.dataset.change;
    if (kind === 'enabled') {
      await saveSite(id, { enabled: el.checked }, el.checked ? 'Seite aktiviert.' : 'Seite deaktiviert.');
    } else if (kind === 'sort') {
      await saveSite(id, { sort: el.value }, 'Sortierung gespeichert – Liste wird neu geladen.');
    } else if (kind === 'count') {
      let n = parseInt(el.value, 10);
      if (!Number.isFinite(n)) n = 3;
      n = Math.max(1, Math.min(999, n));
      el.value = String(n);
      await saveSite(id, { count_before_switch: n }, 'Anzahl gespeichert.');
    }
  }

  // ------------------------------------------------------------------ Settings
  function populateSettings() {
    const settings = (S.status && S.status.settings) || {};
    const qualities = (S.presets && S.presets.qualities) || [];
    const sel = $('#set-quality');
    sel.innerHTML = qualities.map((q) => `<option value="${esc(q.value)}" ${q.value === settings.video_quality ? 'selected' : ''}>${esc(q.label)}</option>`).join('');
    $('#set-refresh').value = settings.refresh_interval ?? 600;
    $('#set-history').value = settings.history_size ?? 150;
    $('#set-preload-count').value = settings.preload_count ?? 2;
    $('#set-ondemand-close').value = settings.ondemand_close_after ?? 120;
    $('#set-mix').checked = settings.mix_enabled !== false;
    $('#set-preload').checked = settings.preload_enabled !== false;
    $('#set-reencode').checked = settings.reencode_fallback !== false;
    $('#set-port').textContent = settings.rtsp_port ?? 8554;
  }

  async function onSettingsSubmit(e) {
    e.preventDefault();
    const body = {
      video_quality: $('#set-quality').value,
      refresh_interval: parseInt($('#set-refresh').value, 10) || 600,
      history_size: parseInt($('#set-history').value, 10) || 0,
      preload_count: Math.max(0, Math.min(20, parseInt($('#set-preload-count').value, 10) || 0)),
      ondemand_close_after: Math.max(5, Math.min(3600, parseInt($('#set-ondemand-close').value, 10) || 120)),
      mix_enabled: $('#set-mix').checked,
      preload_enabled: $('#set-preload').checked,
      reencode_fallback: $('#set-reencode').checked,
    };
    try {
      const res = await api('/api/settings', { method: 'PUT', body: JSON.stringify(body) });
      toast('Einstellungen gespeichert.');
      if (S.status) S.status.settings = res.settings;
      S.settingsPopulated = false;
      await refreshStatus();
    } catch (err) { toast(err.message, true); }
  }

  // ------------------------------------------------------------------ Logs
  function renderLogs(logs) {
    const view = $('#logs-view');
    const sig = logs.map((l) => l.ts + l.level + l.msg).join('|');
    if (sig === S.logsSig) return;
    S.logsSig = sig;
    const nearBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 40;
    if (!logs.length) {
      view.innerHTML = '<span class="log-empty">Keine Logzeilen.</span>';
    } else {
      view.innerHTML = logs.map((l) => `<span class="log-line ${esc(l.level)}"><span class="lt">${esc(l.time)}</span>  ${esc(l.level.padEnd(7))} ${esc(l.msg)}</span>`).join('');
    }
    if (nearBottom) view.scrollTop = view.scrollHeight;
  }

  async function loadLogs(quiet = false) {
    try {
      const res = await api('/api/logs?limit=250&level=' + encodeURIComponent(S.logLevel));
      renderLogs(res.logs || []);
    } catch (e) {
      if (!quiet) $('#logs-view').textContent = 'Logs konnten nicht geladen werden: ' + e.message;
    }
  }

  // ------------------------------------------------------------------ Modal: Ergebnis
  let modalTitlePrev = null;
  function openResultModal(title, result) {
    S.modal = { mode: 'result', title, result };
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
  }

  async function testSite(site) {
    openResultModal(`Test: ${site.name}`, { ok: false, items: [], error: 'Teste …' });
    try {
      const res = await api('/api/sites/test', { method: 'POST', body: JSON.stringify(site) });
      if (S.modal && S.modal.mode === 'result') { S.modal.result = res; renderModal(); }
    } catch (e) {
      if (S.modal && S.modal.mode === 'result') { S.modal.result = { ok: false, items: [], error: e.message }; renderModal(); }
    }
  }

  function renderTestResult(r) {
    if (!r) return '';
    const parts = [];
    if (r.pending) {
      parts.push(`<div class="test-head"><span class="badge amber">Test läuft …</span></div>`);
    } else if (r.ok) {
      parts.push(`<div class="test-head"><span class="badge green">Test erfolgreich</span>${r.total ? `<span class="meta">${r.total} Videos auf Seite 1</span>` : ''}</div>`);
    } else if (r.resolve_error && r.items && r.items.length) {
      parts.push(`<div class="test-head"><span class="badge amber">Liste ok, Video-URL fehlgeschlagen</span><span class="meta">${r.total || r.items.length} Videos auf Seite 1</span></div>`);
    } else {
      parts.push(`<div class="test-head"><span class="badge red">Test fehlgeschlagen</span></div>`);
    }
    if (r.error) parts.push(`<div class="test-err">${esc(r.error)}</div>`);
    if (r.resolve_error) parts.push(`<div class="test-err">Video-URL: ${esc(r.resolve_error)}</div>`);
    if (r.resolved) {
      parts.push(`<div><span class="label">Erste Video-URL (${esc(r.resolved.label || r.resolved.mode)})</span><div class="test-url">${esc(r.resolved.url)}</div>${r.resolved.mode === 'ytdlp' ? `<div class="meta">yt-dlp · Format: ${esc(r.resolved.format || 'Standard')}${r.resolved.impersonate ? ' · Impersonation an' : ''}</div>` : ''}</div>`);
    }
    if (r.items && r.items.length) {
      parts.push(`<ol class="test-list">${r.items.slice(0, 8).map((it) => `<li>${esc(it.title)}${it.duration ? `<span class="t-dur">${esc(it.duration)}</span>` : ''}</li>`).join('')}</ol>`);
    }
    return parts.join('');
  }

  // ------------------------------------------------------------------ Modal: Formular
  function adapterOptionsHtml(selected) {
    const order = (S.presets && S.presets.adapter_order) || ['html', 'ytdlp'];
    return order.map((k) => {
      const info = S.presets.adapters[k] || { label: k };
      return `<option value="${esc(k)}" ${k === selected ? 'selected' : ''}>${esc(info.label)}</option>`;
    }).join('');
  }

  function ensureConfigShape(m) {
    if (!m.config || typeof m.config !== 'object') m.config = {};
    if (m.adapter === 'html' || m.adapter === 'ytdlp') {
      if (!Array.isArray(m.config.sorts)) m.config.sorts = [];
    }
    if (m.adapter === 'html') {
      if (!Array.isArray(m.config.patterns)) m.config.patterns = [];
      if (!m.config.resolve_type) m.config.resolve_type = 'regex';
    }
  }

  function applyHtmlTemplate(m, key) {
    const tpl = S.presets && S.presets.html_templates && S.presets.html_templates[key];
    if (!tpl) return;
    m.templateKey = key;
    m.config = deepCopy(tpl.config);
    m.sortIndex = 0;
    m.testResult = null;
    ensureConfigShape(m);
  }

  function newModalState(existing) {
    if (existing) {
      const m = {
        mode: 'edit', siteId: existing.id, name: existing.name || '', slug: existing.slug || '',
        adapter: existing.adapter, base_url: existing.base_url || '', enabled: !!existing.enabled,
        sort: existing.sort || '', count_before_switch: existing.count_before_switch ?? 3,
        config: deepCopy(existing.config || {}), testResult: null, templateKey: 'custom', sortIndex: 0,
      };
      ensureConfigShape(m);
      const sorts = m.config.sorts || [];
      const idx = sorts.findIndex((s) => s.key === m.sort);
      m.sortIndex = idx >= 0 ? idx : 0;
      return m;
    }
    const presets = S.presets || {};
    const order = presets.adapter_order || ['html', 'ytdlp'];
    const adapter = order[0] || 'html';
    const info = (presets.adapters || {})[adapter] || {};
    const m = {
      mode: 'add', siteId: null, name: '', slug: '', adapter,
      base_url: info.builtin ? (info.base_url || '') : '',
      enabled: true, sort: info.builtin ? (info.default_sort || '') : '',
      count_before_switch: 3, config: {}, testResult: null,
      templateKey: 'wptube', sortIndex: 0,
    };
    if (adapter === 'html') {
      applyHtmlTemplate(m, 'wptube');
    } else if (adapter === 'ytdlp') {
      m.config = {
        sorts: [{ key: 'default', label: 'Standard', url: '{base}/page/{page}/', first_url: '{base}/' }],
        format: '', impersonate: '',
      };
      m.sortIndex = 0;
    }
    ensureConfigShape(m);
    return m;
  }

  function openEditModal(site) {
    S.modal = newModalState(site);
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
  }

  function openAddModal() {
    S.modal = newModalState(null);
    renderModal();
    $('#modal-root').classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    const nameInput = $('[data-mfield="name"]');
    if (nameInput) nameInput.focus();
  }

  function closeModal() {
    S.modal = null;
    $('#modal-root').classList.add('hidden');
    document.body.style.overflow = '';
  }

  function mField(label, inputHtml, small) {
    return `<label class="field"><span>${label}</span>${inputHtml}${small ? `<small>${small}</small>` : ''}</label>`;
  }

  function sortRowsHtml(m) {
    const sorts = m.config.sorts || [];
    return sorts.map((s, i) => `
      <div class="row-card">
        <div class="row-top">
          <input class="grow" data-sort-index="${i}" data-sort-field="label" placeholder="Bezeichnung (z. B. Beliebt)" value="${esc(s.label || '')}">
          <input class="w-key" data-sort-index="${i}" data-sort-field="key" placeholder="key" title="Technischer Schlüssel (a-z, 0-9, -)" value="${esc(s.key || '')}">
          <button class="icon-btn row-remove" type="button" data-maction="remove-sort" data-index="${i}" title="Sortierung entfernen" ${sorts.length <= 1 ? 'disabled' : ''}>✕</button>
        </div>
        <input data-sort-index="${i}" data-sort-field="url" placeholder="Listen-URL ab Seite 2, z. B. {base}/page/{page}/?filter=popular" value="${esc(s.url || '')}">
        <input data-sort-index="${i}" data-sort-field="first_url" placeholder="Erste Seite (optional), z. B. {base}/?filter=popular" value="${esc(s.first_url || '')}">
      </div>`).join('');
  }

  function patternRowsHtml(m) {
    const pats = m.config.patterns || [];
    if (!pats.length) return '<div class="muted" style="font-size:.8rem">Noch keine Muster – „+ Muster“ hinzufügen.</div>';
    return pats.map((p, i) => `
      <div class="row-card">
        <div class="row-top">
          <input class="grow" data-pattern-index="${i}" data-pattern-field="label" placeholder="Bezeichnung (z. B. High MP4)" value="${esc(p.label || '')}">
          <select class="w-q" data-pattern-index="${i}" data-pattern-field="quality">
            <option value="high" ${p.quality !== 'low' ? 'selected' : ''}>Qualität: Hoch</option>
            <option value="low" ${p.quality === 'low' ? 'selected' : ''}>Qualität: Niedrig</option>
          </select>
          <button class="icon-btn row-remove" type="button" data-maction="remove-pattern" data-index="${i}" title="Muster entfernen">✕</button>
        </div>
        <textarea data-pattern-index="${i}" data-pattern-field="regex" placeholder="Regex mit Capture-Gruppe für die Video-URL, z. B. &lt;source[^&gt;]+src=&quot;([^&quot;]+)&quot;&gt;">${esc(p.regex || '')}</textarea>
      </div>`).join('');
  }

  function modalFormHtml(m) {
    ensureConfigShape(m);
    const conf = m.config;
    const adapterInfo = (S.presets && S.presets.adapters && S.presets.adapters[m.adapter]) || {};
    const isBuiltin = !!adapterInfo.builtin;
    let sortField;
    if (isBuiltin) {
      const opts = (adapterInfo.sorts || []).map((s) => `<option value="${esc(s.key)}" ${s.key === m.sort ? 'selected' : ''}>${esc(s.label)}</option>`).join('');
      sortField = mField('Sortierung', `<select data-mfield="sort">${opts}</select>`);
    } else {
      const sorts = conf.sorts || [];
      const opts = sorts.map((s, i) => `<option value="${i}" ${i === m.sortIndex ? 'selected' : ''}>${esc(s.label || s.key || ('Sortierung ' + (i + 1)))}</option>`).join('');
      sortField = mField('Sortierung', `<select data-mfield="sortIndex">${opts}</select>`);
    }

    let adapterFields = '';
    if (isBuiltin) {
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head"><div>
            <h4>${esc(adapterInfo.label || m.adapter)}</h4>
            <div class="sub">${esc(adapterInfo.description || '')}</div>
          </div></div>
          <div class="sub">Sortierungen und Video-Erkennung sind eingebaut; die Basis-URL ist i. d. R. unverändert.</div>
        </div>`;
    } else if (m.adapter === 'html') {
      const tpls = (S.presets && S.presets.html_templates) || {};
      const tplOpts = ['<option value="custom">Eigene Konfiguration (nicht ändern)</option>']
        .concat(Object.entries(tpls).map(([k, t]) => `<option value="${esc(k)}" ${m.templateKey === k ? 'selected' : ''}>${esc(t.title)}</option>`)).join('');
      const rt = conf.resolve_type === 'ytdlp' ? 'ytdlp' : 'regex';
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head"><div><h4>Vorlage</h4><div class="sub">Vorlage wählt eine Startkonfiguration – danach ist alles frei anpassbar.</div></div></div>
          <div class="template-row"><select data-mfield="templateKey">${tplOpts}</select></div>
        </div>
        <div class="subcard">
          <div class="subcard-head">
            <div><h4>Sortierungen &amp; Listen-URLs</h4><div class="sub">Platzhalter: <code>{base}</code> = Basis-URL, <code>{page}</code> = Seitennummer (ab 2). „Erste Seite“ optional, falls Seite 1 eine andere URL hat.</div></div>
            <button class="btn btn-small" type="button" data-maction="add-sort">+ Sortierung</button>
          </div>
          <div class="rows">${sortRowsHtml(m)}</div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>Video-Elemente auf der Listenseite (CSS)</h4></div></div>
          <div class="form-row">
            ${mField('Video-Element *', `<input data-mfield="item_selector" value="${esc(conf.item_selector || '')}" placeholder="div.video-block">`)}
            ${mField('Link darin', `<input data-mfield="link_selector" value="${esc(conf.link_selector || '')}" placeholder="a.thumb">`)}
            ${mField('Link-Attribut', `<input data-mfield="link_attr" value="${esc(conf.link_attr || 'href')}" placeholder="href">`)}
            ${mField('Titel (optional)', `<input data-mfield="title_selector" value="${esc(conf.title_selector || '')}" placeholder="span.title">`)}
            ${mField('Dauer (optional)', `<input data-mfield="duration_selector" value="${esc(conf.duration_selector || '')}" placeholder="span.duration">`)}
          </div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>Video-URL auflösen</h4><div class="sub">Auf der Videoseite: per Regex-Muster (schnell, Standard) oder über yt-dlp.</div></div></div>
          <div class="radio-row">
            <label><input type="radio" name="resolve_type" value="regex" data-mradio="resolve_type" ${rt === 'regex' ? 'checked' : ''}> Regex-Muster auf der Videoseite</label>
            <label><input type="radio" name="resolve_type" value="ytdlp" data-mradio="resolve_type" ${rt === 'ytdlp' ? 'checked' : ''}> yt-dlp verwenden</label>
          </div>
          ${rt === 'regex' ? `
            <div class="subcard-head" style="margin-top:4px">
              <div class="sub">Muster werden von oben nach unten probiert; je nach Videoqualität werden Hoch-/Niedrig-Muster bevorzugt.</div>
              <button class="btn btn-small" type="button" data-maction="add-pattern">+ Muster</button>
            </div>
            <div class="rows">${patternRowsHtml(m)}</div>` : `
            <div class="form-row">
              ${mField('yt-dlp Format (optional)', `<input data-mfield="ytdlp_format" value="${esc(conf.ytdlp_format || '')}" placeholder="Standard nach Videoqualität">`, 'Leer = automatisch nach gewählter Videoqualität.')}
            </div>
            <label class="check"><input type="checkbox" data-mfield="ytdlp_impersonate" ${conf.ytdlp_impersonate ? 'checked' : ''}> <span>Browser-Impersonation (Chrome) verwenden – hilft bei Cloudflare-Schutz</span></label>`}
        </div>`;
    } else if (m.adapter === 'ytdlp') {
      adapterFields = `
        <div class="subcard">
          <div class="subcard-head">
            <div><h4>Sortierungen &amp; Listen-URLs</h4><div class="sub">URLs, die yt-dlp als Playlist/Liste versteht. Platzhalter: <code>{base}</code>, <code>{page}</code>.</div></div>
            <button class="btn btn-small" type="button" data-maction="add-sort">+ Sortierung</button>
          </div>
          <div class="rows">${sortRowsHtml(m)}</div>
        </div>
        <div class="subcard">
          <div class="subcard-head"><div><h4>yt-dlp</h4></div></div>
          <div class="form-row">
            ${mField('Format (optional)', `<input data-mfield="format" value="${esc(conf.format || '')}" placeholder="z. B. bestvideo*[height<=1080]+bestaudio/best">`, 'Leer = automatisch nach gewählter Videoqualität.')}
          </div>
          <label class="check"><input type="checkbox" data-mfield="impersonate" ${conf.impersonate ? 'checked' : ''}> <span>Browser-Impersonation (Chrome) verwenden – hilft bei Cloudflare-Schutz</span></label>
        </div>`;
    }

    const basePlaceholder = isBuiltin ? (adapterInfo.base_url || 'https://…') : 'https://example.com';
    const baseHelp = isBuiltin
      ? 'Für diese Seite i. d. R. unverändert.'
      : 'Für relative Links, Referer-Header und Platzhalter {base}.';
    return `
      <div class="form-row">
        ${mField('Name *', `<input data-mfield="name" value="${esc(m.name || '')}" placeholder="z. B. Meine Seite" maxlength="80">`)}
        ${mField('Slug (RTSP-Pfad)', `<input data-mfield="slug" value="${esc(m.slug || '')}" placeholder="auto aus Name" maxlength="31">`, `RTSP-Pfad: <code>site-${esc(m.slug || '…')}</code>`)}
      </div>
      <div class="form-row">
        ${mField('Adapter-Typ', `<select data-mfield="adapter">${adapterOptionsHtml(m.adapter)}</select>`)}
        ${mField('Basis-URL', `<input data-mfield="base_url" value="${esc(m.base_url || '')}" placeholder="${basePlaceholder}">`, baseHelp)}
      </div>
      <div class="form-row three">
        ${sortField}
        ${mField('Videos vor Seitenwechsel (Mix)', `<input type="number" data-mfield="count_before_switch" min="1" max="999" value="${esc(String(m.count_before_switch ?? 3))}">`, 'Nur für den Mix; der eigene Seiten-Stream spielt nur diese Seite.')}
        <div class="field"><span>Aktiv</span><label class="check" style="padding-top:6px"><input type="checkbox" data-mfield="enabled" ${m.enabled ? 'checked' : ''}> <span>Im Mix &amp; als eigener Kanal</span></label></div>
      </div>
      ${adapterFields}
      <div class="test-box ${m.testResult ? 'show' : ''}">${renderTestResult(m.testResult)}</div>`;
  }

  function renderModal() {
    const m = S.modal;
    if (!m) return;
    const root = $('#modal-root');
    const titleEl = $('#modal-title');
    const bodyEl = $('#modal-body');
    const testBtn = $('#modal-test');
    const saveBtn = $('#modal-save');
    const scrollTop = bodyEl.scrollTop;
    if (m.mode === 'result') {
      titleEl.textContent = m.title || 'Test';
      bodyEl.innerHTML = `<div class="test-box show" style="max-height:none">${renderTestResult(m.result)}</div>`;
      testBtn.classList.add('hidden');
      saveBtn.textContent = 'Schließen';
      saveBtn.dataset.mode = 'result';
    } else {
      titleEl.textContent = m.mode === 'edit' ? 'Seite bearbeiten' : 'Neue Seite hinzufügen';
      bodyEl.innerHTML = modalFormHtml(m);
      testBtn.classList.remove('hidden');
      testBtn.textContent = 'Testen';
      saveBtn.textContent = m.mode === 'edit' ? 'Speichern' : 'Anlegen';
      saveBtn.dataset.mode = 'form';
    }
    bodyEl.scrollTop = scrollTop;
    root.classList.remove('hidden');
  }

  function onAdapterChange(m, newAdapter) {
    if (m.adapter === newAdapter) return;
    m.adapter = newAdapter;
    m.testResult = null;
    const adapters = (S.presets && S.presets.adapters) || {};
    const info = adapters[newAdapter] || {};
    const builtinBases = Object.values(adapters).filter((a) => a && a.builtin).map((a) => a.base_url);
    if (info.builtin) {
      m.config = {};
      m.base_url = info.base_url || '';
      m.sort = info.default_sort || ((info.sorts && info.sorts[0] && info.sorts[0].key) || '');
      m.templateKey = 'custom';
    } else if (newAdapter === 'html') {
      if (!m.base_url || builtinBases.includes(m.base_url)) m.base_url = '';
      applyHtmlTemplate(m, 'wptube');
    } else if (newAdapter === 'ytdlp') {
      if (builtinBases.includes(m.base_url)) m.base_url = '';
      m.config = {
        sorts: [{ key: 'default', label: 'Standard', url: '{base}/page/{page}/', first_url: '{base}/' }],
        format: '', impersonate: '',
      };
      m.sortIndex = 0;
    }
    ensureConfigShape(m);
    renderModal();
  }

  function collectDraft(m) {
    ensureConfigShape(m);
    const config = deepCopy(m.config || {});
    let sort = m.sort;
    if (m.adapter === 'html' || m.adapter === 'ytdlp') {
      const sorts = config.sorts || [];
      const idx = Math.max(0, Math.min(parseInt(m.sortIndex, 10) || 0, Math.max(0, sorts.length - 1)));
      sort = (sorts[idx] && sorts[idx].key) || '';
    }
    return {
      name: String(m.name || '').trim(),
      slug: String(m.slug || '').trim(),
      adapter: m.adapter,
      base_url: String(m.base_url || '').trim(),
      enabled: !!m.enabled,
      sort,
      count_before_switch: Math.max(1, Math.min(999, parseInt(m.count_before_switch, 10) || 3)),
      config,
    };
  }

  function handleModalFieldEvent(e) {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const t = e.target;
    if (t.dataset.mfield) {
      const f = t.dataset.mfield;
      if (f === 'adapter') {
        if (e.type === 'change') onAdapterChange(m, t.value);
        return;
      }
      if (f === 'templateKey') {
        if (e.type === 'change' && t.value !== 'custom') {
          applyHtmlTemplate(m, t.value);
          renderModal();
        } else if (e.type === 'change') {
          m.templateKey = 'custom';
        }
        return;
      }
      if (f === 'enabled') { m.enabled = t.checked; return; }
      if (f === 'ytdlp_impersonate') { m.config.ytdlp_impersonate = t.checked; return; }
      if (f === 'impersonate') { m.config.impersonate = t.checked ? 'chrome' : ''; return; }
      if (f === 'sortIndex') { if (e.type === 'change') m.sortIndex = parseInt(t.value, 10) || 0; return; }
      if (f === 'sort') { if (e.type === 'change') m.sort = t.value; return; }
      if (f === 'count_before_switch') { m.count_before_switch = t.value; return; }
      if (['item_selector', 'link_selector', 'link_attr', 'title_selector', 'duration_selector', 'ytdlp_format', 'format'].includes(f)) {
        m.config[f] = t.value;
        return;
      }
      m[f] = t.value;
      return;
    }
    if (t.dataset.mradio) {
      if (e.type === 'change' && t.checked) {
        m.config[t.dataset.mradio] = t.value;
        m.testResult = null;
        renderModal();
      }
      return;
    }
    if (t.dataset.sortIndex !== undefined) {
      const i = parseInt(t.dataset.sortIndex, 10);
      const f = t.dataset.sortField;
      ensureConfigShape(m);
      if (m.config.sorts[i]) m.config.sorts[i][f] = t.value;
      return;
    }
    if (t.dataset.patternIndex !== undefined) {
      const i = parseInt(t.dataset.patternIndex, 10);
      const f = t.dataset.patternField;
      if (m.config.patterns && m.config.patterns[i]) m.config.patterns[i][f] = t.value;
    }
  }

  function handleModalClick(e) {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const b = e.target.closest('[data-maction]');
    if (!b) return;
    ensureConfigShape(m);
    const act = b.dataset.maction;
    if (act === 'add-sort') {
      const sorts = m.config.sorts;
      let n = sorts.length + 1;
      let key;
      do { key = `sort-${n++}`; } while (sorts.some((s) => s.key === key));
      sorts.push({ key, label: 'Neue Sortierung', url: '{base}/page/{page}/', first_url: '' });
      m.testResult = null;
      renderModal();
    } else if (act === 'remove-sort') {
      const i = parseInt(b.dataset.index, 10);
      if (m.config.sorts.length > 1) {
        m.config.sorts.splice(i, 1);
        if (m.sortIndex >= m.config.sorts.length) m.sortIndex = Math.max(0, m.config.sorts.length - 1);
        if (m.sortIndex > i) m.sortIndex -= 1;
        m.testResult = null;
        renderModal();
      }
    } else if (act === 'add-pattern') {
      m.config.patterns.push({ label: `Muster ${m.config.patterns.length + 1}`, quality: 'high', regex: '' });
      m.testResult = null;
      renderModal();
    } else if (act === 'remove-pattern') {
      m.config.patterns.splice(parseInt(b.dataset.index, 10), 1);
      m.testResult = null;
      renderModal();
    }
  }

  async function runModalTest() {
    const m = S.modal;
    if (!m || m.mode === 'result') return;
    const btn = $('#modal-test');
    btn.disabled = true;
    btn.textContent = 'Teste …';
    const draft = collectDraft(m);
    let result;
    try {
      result = await api('/api/sites/test', { method: 'POST', body: JSON.stringify(draft) });
    } catch (e) {
      result = { ok: false, error: e.message, items: [] };
    }
    if (S.modal === m) {
      m.testResult = result;
      renderModal();
      const box = $('.test-box', $('#modal-body'));
      if (box) box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
    btn.disabled = false;
    btn.textContent = 'Testen';
  }

  async function saveModal() {
    const m = S.modal;
    if (!m) return;
    if (m.mode === 'result') { closeModal(); return; }
    const draft = collectDraft(m);
    if (!draft.name) { toast('Bitte einen Namen angeben.', true); $('[data-mfield="name"]')?.focus(); return; }
    if (draft.base_url && !/^https?:\/\//i.test(draft.base_url)) {
      toast('Basis-URL muss mit http:// oder https:// beginnen.', true); return;
    }
    const btn = $('#modal-save');
    btn.disabled = true;
    try {
      if (m.mode === 'edit') {
        await api('/api/sites/' + encodeURIComponent(m.siteId), { method: 'PUT', body: JSON.stringify(draft) });
        toast('Seite gespeichert.');
      } else {
        await api('/api/sites', { method: 'POST', body: JSON.stringify(draft) });
        toast('Seite angelegt.');
      }
      closeModal();
      S.lastSitesSig = '';
      await refreshStatus();
    } catch (e) {
      toast(e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------ Verdrahtung
  function wire() {
    $('#btn-add-site').addEventListener('click', openAddModal);
    $('#sites-list').addEventListener('click', onSitesClick);
    $('#sites-list').addEventListener('change', onSitesChange);
    $('#settings-form').addEventListener('submit', onSettingsSubmit);

    $('#btn-mix-next-video').addEventListener('click', async () => {
      try {
        await api('/api/mix/next-video', { method: 'POST' });
        toast('Nächstes Video – Stream bleibt verbunden.');
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    $('#btn-mix-repeat-video').addEventListener('click', async () => {
      try {
        const current = !!(S.status && S.status.mix && S.status.mix.repeat);
        const res = await api('/api/mix/repeat', { method: 'POST', body: JSON.stringify({ enabled: !current }) });
        toast(res.enabled ? 'Wiederholen eingeschaltet – aktuelles Video läuft in Schleife.' : 'Wiederholen ausgeschaltet – Rotation läuft weiter.');
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    $('#btn-mix-next-site').addEventListener('click', async () => {
      try {
        const res = await api('/api/mix/next-site', { method: 'POST' });
        toast(`Wechsle zu „${res.next_site_name || 'nächste Seite'}“ – Stream bleibt verbunden.`);
        S.lastSitesSig = '';
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    $('#btn-mix-restart').addEventListener('click', async () => {
      try {
        await api('/api/streams/mix/restart', { method: 'POST' });
        toast('Mix-Kanal wird neu gestartet – Zuschauer müssen sich ggf. neu verbinden.');
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    $('#btn-refresh-lists').addEventListener('click', async () => {
      try {
        await api('/api/playlists/refresh', { method: 'POST' });
        toast('Alle Listen werden neu geladen.');
        await refreshStatus();
      } catch (e) { toast(e.message, true); }
    });
    document.addEventListener('click', (e) => {
      const t = e.target.closest('[data-copy-target]');
      if (t) {
        const el = document.getElementById(t.dataset.copyTarget);
        if (el) copyText(el.textContent.trim());
      }
    });

    $('#modal-root').addEventListener('click', (e) => {
      if (e.target.closest('[data-modal-close]') || e.target.classList.contains('modal-backdrop')) { closeModal(); return; }
      handleModalClick(e);
    });
    $('#modal-body').addEventListener('input', handleModalFieldEvent);
    $('#modal-body').addEventListener('change', handleModalFieldEvent);
    $('#modal-save').addEventListener('click', saveModal);
    $('#modal-test').addEventListener('click', runModalTest);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && S.modal) closeModal();
    });

    $('#btn-logs-refresh').addEventListener('click', () => { S.logsSig = ''; loadLogs(); });
    $('#log-level').addEventListener('change', (e) => { S.logLevel = e.target.value; S.logsSig = ''; loadLogs(); });
  }

  async function init() {
    wire();
    try {
      S.presets = await api('/api/presets');
    } catch (e) {
      toast('Voreinstellungen konnten nicht geladen werden: ' + e.message, true);
    }
    await refreshStatus();
    await loadLogs();
    setInterval(refreshStatus, 2000);
    setInterval(tickMixProgress, 250);
    setInterval(() => { if (!document.hidden) loadLogs(true); }, 6000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStatus(); });
  }

  document.addEventListener('DOMContentLoaded', init);
})();

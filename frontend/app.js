/* Polaris globe: deck.gl _GlobeView + MGLB textures from the GDPS server. */
(function () {
  "use strict";

  const { DeckGL, _GlobeView, SolidPolygonLayer, BitmapLayer, GeoJsonLayer, COORDINATE_SYSTEM } = window.deck;
  const base = location.pathname.endsWith("/") ? location.pathname : location.pathname.replace(/[^/]*$/, "");

  const state = {
    meta: null,
    fhours: [0],
    hourIndex: 0,
    playing: false,
    timer: null,
    vectors: {},
    cmap: "jet",
    toggles: { coastlines: true, countries: false, states: true, graticules: false },
    slots: [
      { slot: 0, enabled: true, variable: "TT", opacity: 0.9, canvas: document.createElement("canvas"), grid: null, header: null, version: 0 },
      { slot: 1, enabled: true, variable: "HMX", opacity: 0.55, canvas: document.createElement("canvas"), grid: null, header: null, version: 0 },
    ],
    ws: null,
    deck: null,
    frames: new Map(),
    inflight: new Map(),
  };

  const OCEAN = [[[-180, -89.9], [180, -89.9], [180, 89.9], [-180, 89.9], [-180, -89.9]]];
  const CMAP_STOPS = {
    gray: [[0, [0, 0, 0]], [1, [255, 255, 255]]],
    bwr: [[0, [0, 40, 255]], [0.5, [255, 255, 255]], [1, [220, 20, 30]]],
    jet: [[0, [0, 0, 128]], [0.15, [0, 0, 255]], [0.35, [0, 255, 255]], [0.5, [0, 255, 0]], [0.65, [255, 255, 0]], [0.85, [255, 0, 0]], [1, [128, 0, 0]]],
  };
  const picker = { path: "", families: [], selected: null };

  let prefetchGen = 0;

  function sessionId() {
    const key = "polaris-sid";
    let id = sessionStorage.getItem(key);
    if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
      id = "s" + Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
      sessionStorage.setItem(key, id);
    }
    return id;
  }

  function api(path) {
    return base + path.replace(/^\//, "");
  }

  function sidUrl(path) {
    const url = api(path);
    return url + (url.includes("?") ? "&" : "?") + "sid=" + encodeURIComponent(sessionId());
  }

  function frameKey(variable, fhour) {
    return state.cmap + "|" + variable + "|" + fhour;
  }

  function paintProgress() {
    const span = Math.max(1, state.fhours.length - 1);
    document.getElementById("progress").style.width = (100 * state.hourIndex / span) + "%";
    document.getElementById("valid").textContent = "T+" + String(state.fhours[state.hourIndex] || 0).padStart(3, "0");
  }

  function setStatus(text) {
    document.getElementById("status").textContent = text || "";
  }

  function parseFrame(buffer) {
    const view = new DataView(buffer, 0, 80);
    const magic = String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3));
    if (magic !== "MGLB") throw new Error("bad frame");
    const header = {
      slot: view.getUint16(6, true),
      width: view.getUint16(8, true),
      height: view.getUint16(10, true),
      fhour: view.getInt32(12, true),
      vmin: view.getFloat32(16, true),
      vmax: view.getFloat32(20, true),
      globalMin: view.getFloat32(24, true),
      globalMax: view.getFloat32(28, true),
      globalMean: view.getFloat32(32, true),
      computeMs: view.getFloat32(36, true),
      rgbaBytes: view.getUint32(40, true),
      f32Bytes: view.getUint32(44, true),
    };
    const tag = new TextDecoder().decode(new Uint8Array(buffer, 48, 32));
    const cut = tag.indexOf("\0");
    const parts = (cut === -1 ? tag : tag.slice(0, cut)).split(":");
    header.model = parts[0] || "GDPS";
    header.variable = parts[1] || "";
    header.units = parts[2] || "";
    const rgba = new Uint8ClampedArray(buffer, 80, header.rgbaBytes);
    let grid = null;
    if (header.f32Bytes > 0) {
      grid = new Float32Array(buffer, 80 + header.rgbaBytes, header.f32Bytes / 4);
    }
    return { header, rgba, grid };
  }

  function applyFrame(frame) {
    const slot = state.slots[frame.header.slot] || state.slots[0];
    const canvas = slot.canvas;
    if (canvas.width !== frame.header.width || canvas.height !== frame.header.height) {
      canvas.width = frame.header.width;
      canvas.height = frame.header.height;
    }
    canvas.getContext("2d").putImageData(new ImageData(frame.rgba, frame.header.width, frame.header.height), 0, 0);
    if (frame.grid) slot.grid = frame.grid;
    slot.header = frame.header;
    slot.version += 1;
    if (frame.header.slot === 0) {
      document.getElementById("hud-ms").textContent = frame.header.computeMs.toFixed(0) + " ms";
      document.getElementById("hud-kb").textContent = Math.round((80 + frame.header.rgbaBytes + frame.header.f32Bytes) / 1024) + " KB";
      document.getElementById("hud-stats").textContent =
        frame.header.globalMean.toFixed(1) + " [" + frame.header.globalMin.toFixed(1) + ", " + frame.header.globalMax.toFixed(1) + "] " + frame.header.units;
      document.getElementById("probe-field").textContent = frame.header.model + " · " + frame.header.variable;
      paintLegend();
    }
    render();
  }

  function paintLegend() {
    const header = state.slots[0].header;
    const spec = state.meta && state.meta.variables[state.slots[0].variable];
    const stops = CMAP_STOPS[state.cmap] || CMAP_STOPS.jet;
    const css = stops.map((s) => "rgb(" + s[1][0] + "," + s[1][1] + "," + s[1][2] + ") " + Math.round(s[0] * 100) + "%").join(", ");
    document.getElementById("legend").style.background = "linear-gradient(90deg," + css + ")";
    const vmin = header ? header.vmin : 0;
    const vmax = header ? header.vmax : 1;
    const ticks = [0, 0.5, 1].map((t) => (vmin + t * (vmax - vmin)).toFixed(1));
    document.getElementById("ticks").innerHTML = ticks.map((v) => "<span>" + v + "</span>").join("");
    document.getElementById("formula").textContent = spec
      ? spec.label + " · " + spec.formula + " · " + state.cmap
      : state.cmap;
  }

  function deckSize() {
    const el = document.getElementById("globe");
    return { width: el.clientWidth, height: el.clientHeight };
  }

  function render() {
    if (!state.deck) return;
    const layers = [
      new SolidPolygonLayer({
        id: "ocean",
        data: OCEAN,
        getPolygon: (d) => d,
        getFillColor: [6, 13, 28, 255],
        filled: true,
        stroked: false,
      }),
    ];
    if (state.toggles.countries && state.vectors.countries) {
      layers.push(new GeoJsonLayer({
        id: "countries",
        data: state.vectors.countries,
        filled: true,
        stroked: true,
        getFillColor: [15, 25, 45, 230],
        getLineColor: [71, 85, 105, 110],
        lineWidthMinPixels: 0.7,
      }));
    }
    for (const slot of state.slots) {
      if (slot.enabled && slot.header && slot.canvas.width) {
        layers.push(new BitmapLayer({
          id: "tex-" + slot.slot + "-" + slot.version,
          bounds: [-180, -90, 180, 90],
          image: slot.canvas,
          opacity: slot.opacity,
          _imageCoordinateSystem: COORDINATE_SYSTEM.LNGLAT,
        }));
      }
    }
    const lines = [
      ["coastlines", [186, 210, 230, 180]],
      ["states", [148, 163, 184, 120]],
      ["graticules", [56, 189, 248, 70]],
    ];
    for (const [name, color] of lines) {
      if (state.toggles[name] && state.vectors[name]) {
        layers.push(new GeoJsonLayer({
          id: "line-" + name,
          data: state.vectors[name],
          filled: false,
          stroked: true,
          getLineColor: color,
          lineWidthMinPixels: 1,
        }));
      }
    }
    state.deck.setProps(Object.assign({ layers: layers }, deckSize()));
  }

  function sample(lat, lon) {
    const slot = state.slots[0];
    if (!slot.grid || !slot.header) return null;
    const { width, height } = slot.header;
    let x = lon;
    if (x >= 180) x -= 360;
    if (x < -180) x += 360;
    const dlon = 360 / width;
    const dlat = 180 / (height - 1);
    const col = Math.max(0, Math.min(width - 1, Math.round((x + 180) / dlon)));
    const rowSouth = Math.max(0, Math.min(height - 1, Math.round((lat + 90) / dlat)));
    const row = height - 1 - rowSouth;
    const value = slot.grid[row * width + col];
    return Number.isFinite(value) ? value : null;
  }

  function remember(frame) {
    state.frames.set(frameKey(frame.header.variable, frame.header.fhour), frame);
    return frame;
  }

  function loadFrame(layer) {
    const key = frameKey(layer.variable, layer.fhour);
    if (state.frames.has(key)) return Promise.resolve(state.frames.get(key));
    if (state.inflight.has(key)) return state.inflight.get(key);
    const url = sidUrl("api/grid/binary?variable=" + encodeURIComponent(layer.variable) + "&fhour=" + layer.fhour + "&slot=" + layer.slot + "&include_float=" + layer.include_float + "&cmap=" + encodeURIComponent(state.cmap));
    const pending = fetch(url).then(async (resp) => {
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ error: resp.statusText }));
        throw new Error(err.error || resp.statusText);
      }
      const frame = remember(parseFrame(await resp.arrayBuffer()));
      state.inflight.delete(key);
      return frame;
    }).catch((err) => {
      state.inflight.delete(key);
      throw err;
    });
    state.inflight.set(key, pending);
    return pending;
  }

  function currentLayers() {
    const fhour = state.fhours[state.hourIndex] || 0;
    return state.slots.filter((slot) => slot.enabled).map((slot) => ({
      slot: slot.slot,
      variable: slot.variable,
      fhour: fhour,
      include_float: slot.slot === 0,
      cmap: state.cmap,
    }));
  }

  async function requestLayers() {
    paintProgress();
    const layers = currentLayers();
    const missing = layers.filter((layer) => !state.frames.has(frameKey(layer.variable, layer.fhour)));
    layers.filter((layer) => state.frames.has(frameKey(layer.variable, layer.fhour))).forEach((layer) => {
      applyFrame(state.frames.get(frameKey(layer.variable, layer.fhour)));
    });
    if (!missing.length) return;
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      if (state.pending) state.pending.resolve();
      await new Promise((resolve, reject) => {
        state.pending = { fhour: layers[0] ? layers[0].fhour : 0, left: missing.length, resolve: resolve, reject: reject };
        state.ws.send(JSON.stringify({ action: "request_bundle", sid: sessionId(), fhour: state.pending.fhour, layers: missing }));
      });
      return;
    }
    setStatus("loading " + missing.map((layer) => layer.variable).join(" + ") + "…");
    const frames = await Promise.all(missing.map((layer) => loadFrame(layer)));
    frames.forEach(applyFrame);
    setStatus("");
  }

  function schedulePrefetch() {
    const gen = ++prefetchGen;
    const fhours = state.fhours.slice();
    const variables = state.slots.filter((slot) => slot.enabled).map((slot) => slot.variable);
    fetch(sidUrl("api/precache"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sid: sessionId(), variables: variables, fhours: fhours }),
    }).catch(() => {});
    const walk = async () => {
      for (const fhour of fhours) {
        for (const variable of variables) {
          if (gen !== prefetchGen) return;
          if (state.frames.has(frameKey(variable, fhour))) continue;
          await loadFrame({ variable: variable, fhour: fhour, slot: 0, include_float: false });
        }
      }
    };
    walk().catch(() => {});
  }

  function fillSelect(id, selected) {
    const sel = document.getElementById(id);
    const vars = state.meta.variables || {};
    sel.innerHTML = "";
    Object.keys(vars).forEach((key) => {
      const opt = document.createElement("option");
      opt.value = key;
      opt.textContent = vars[key].label + (vars[key].derived ? " (calculated)" : "") + " (" + vars[key].units + ")";
      sel.appendChild(opt);
    });
    if (vars[selected]) sel.value = selected;
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(proto + "//" + location.host + api("ws/stream"));
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      document.getElementById("hud-protocol").textContent = "WS MGLB";
      ws.send(JSON.stringify({ action: "hello", sid: sessionId() }));
      requestLayers().then(schedulePrefetch).catch((err) => setStatus(err.message));
    };
    ws.onmessage = (ev) => {
      if (!(ev.data instanceof ArrayBuffer)) return;
      const frame = remember(parseFrame(ev.data));
      if (frame.header.fhour === (state.fhours[state.hourIndex] || 0)) applyFrame(frame);
      if (state.pending && frame.header.fhour === state.pending.fhour) {
        state.pending.left -= 1;
        if (state.pending.left <= 0) {
          const done = state.pending;
          state.pending = null;
          done.resolve();
        }
      }
      setStatus("");
    };
    ws.onclose = () => {
      document.getElementById("hud-protocol").textContent = "HTTP";
      if (state.pending) {
        state.pending.reject(new Error("stream closed"));
        state.pending = null;
      }
    };
    state.ws = ws;
  }

  function bind() {
    [0, 1].forEach((i) => {
      document.getElementById("s" + i + "-on").addEventListener("change", (ev) => {
        state.slots[i].enabled = ev.target.checked;
        requestLayers().catch((err) => setStatus(err.message));
      });
      document.getElementById("s" + i + "-var").addEventListener("change", (ev) => {
        state.slots[i].variable = ev.target.value;
        state.frames.clear();
        requestLayers().then(schedulePrefetch).catch((err) => setStatus(err.message));
      });
      document.getElementById("s" + i + "-op").addEventListener("input", (ev) => {
        state.slots[i].opacity = parseFloat(ev.target.value);
        render();
      });
    });
    document.getElementById("cmap").addEventListener("change", (ev) => {
      state.cmap = ev.target.value;
      state.frames.clear();
      paintLegend();
      requestLayers().then(schedulePrefetch).catch((err) => setStatus(err.message));
    });
    [["v-coast", "coastlines"], ["v-countries", "countries"], ["v-states", "states"], ["v-grat", "graticules"]].forEach(([id, key]) => {
      document.getElementById(id).addEventListener("change", (ev) => {
        state.toggles[key] = ev.target.checked;
        render();
      });
    });
    document.getElementById("hour").addEventListener("input", (ev) => {
      state.hourIndex = parseInt(ev.target.value, 10);
      requestLayers().catch((err) => setStatus(err.message));
    });
    document.getElementById("play").addEventListener("click", () => {
      state.playing = !state.playing;
      document.getElementById("play").textContent = state.playing ? "Pause" : "Play";
      if (state.timer) clearTimeout(state.timer);
      const step = () => {
        if (!state.playing) return;
        state.hourIndex = (state.hourIndex + 1) % state.fhours.length;
        document.getElementById("hour").value = String(state.hourIndex);
        requestLayers().then(() => {
          if (state.playing) state.timer = setTimeout(step, 280);
        }).catch((err) => {
          state.playing = false;
          document.getElementById("play").textContent = "Play";
          setStatus(err.message);
        });
      };
      if (state.playing) step();
    });
  }

  function setStep(n) {
    for (let i = 1; i <= 4; i++) {
      const el = document.getElementById("step-" + i);
      el.classList.toggle("on", i === n);
      el.classList.toggle("done", i < n);
    }
  }

  function openModal(id) {
    document.getElementById(id).classList.add("open");
    document.getElementById(id).setAttribute("aria-hidden", "false");
  }

  function closeModal(id) {
    document.getElementById(id).classList.remove("open");
    document.getElementById(id).setAttribute("aria-hidden", "true");
  }

  function applyMeta(meta) {
    state.meta = meta;
    state.fhours = meta.fhours.length ? meta.fhours : [0];
    const tail = (meta.pres_dir || "").split("/").filter(Boolean).slice(-3).join("/");
    document.getElementById("run-label").textContent = meta.cycle + " · " + tail;
    document.getElementById("hour-count").textContent = state.fhours.length + " leads";
    const slider = document.getElementById("hour");
    slider.max = String(state.fhours.length - 1);
    if (state.hourIndex >= state.fhours.length) state.hourIndex = 0;
    slider.value = String(state.hourIndex);
    const keys = Object.keys(meta.variables || {});
    fillSelect("s0-var", state.slots[0].variable);
    fillSelect("s1-var", state.slots[1].variable);
    if (!meta.variables[state.slots[0].variable]) state.slots[0].variable = keys[0] || "TT";
    if (!meta.variables[state.slots[1].variable]) state.slots[1].variable = meta.variables.HMX ? "HMX" : (keys[1] || keys[0] || "TT");
    document.getElementById("s0-var").value = state.slots[0].variable;
    document.getElementById("s1-var").value = state.slots[1].variable;
    paintLegend();
  }

  let productGen = 0;
  let sampleGen = 0;

  async function loadSuites() {
    const resp = await fetch(api("api/fst/suites"));
    const body = await resp.json();
    const sel = document.getElementById("suite-sel");
    sel.innerHTML = "";
    (body.suites || []).forEach((suite) => {
      const opt = document.createElement("option");
      opt.value = suite.id;
      opt.textContent = suite.id + (suite.comment ? " — " + suite.comment : "");
      sel.appendChild(opt);
    });
    setStep(1);
    if (sel.value) await loadProducts();
  }

  async function loadProducts() {
    const gen = ++productGen;
    sampleGen += 1;
    const suite = document.getElementById("suite-sel").value;
    const resp = await fetch(api("api/fst/products?suite=" + encodeURIComponent(suite)));
    const body = await resp.json();
    const sel = document.getElementById("product-sel");
    sel.innerHTML = "";
    (body.products || []).forEach((product) => {
      const opt = document.createElement("option");
      opt.value = product.id;
      opt.textContent = product.id;
      sel.appendChild(opt);
    });
    if (gen !== productGen) return;
    setStep(2);
    if (sel.value) await loadSamples();
  }

  async function loadSamples() {
    const gen = ++sampleGen;
    const suite = document.getElementById("suite-sel").value;
    const product = document.getElementById("product-sel").value;
    const resp = await fetch(api("api/fst/samples?suite=" + encodeURIComponent(suite) + "&product=" + encodeURIComponent(product)));
    const body = await resp.json();
    const sel = document.getElementById("sample-sel");
    sel.innerHTML = "";
    (body.samples || []).forEach((sample) => {
      const opt = document.createElement("option");
      opt.value = sample;
      opt.textContent = sample;
      sel.appendChild(opt);
    });
    if (gen !== sampleGen) return;
    setStep(3);
    document.getElementById("resolve-path").textContent = (body.dirs && body.dirs[0]) || "Select a sample to peek its xarray families.";
  }

  function renderFamilies(families) {
    const host = document.getElementById("family-list");
    host.innerHTML = "";
    picker.selected = null;
    document.getElementById("modal-load").disabled = true;
    if (!families.length) {
      host.innerHTML = "<p class='muted'>No families in this file.</p>";
      return;
    }
    families.forEach((family, index) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "family-card";
      const pills = (family.var_meta || family.vars || []).map((item) => {
        const nom = item.nomvar || item;
        const name = item.long_name || "";
        return "<span class='var-pill'><b>" + nom + "</b>" + name + "</span>";
      }).join("");
      const dims = family.dims && typeof family.dims === "object"
        ? Object.keys(family.dims).map((key) => key + "=" + family.dims[key]).join(" ")
        : "";
      card.innerHTML = "<div class='row'><b>" + (family.vctype || "family") + "</b><span class='muted'>" + dims + "</span></div><div class='var-lines'>" + pills + "</div>";
      if (family.html) {
        const xr = document.createElement("div");
        xr.className = "xr-host";
        xr.innerHTML = family.html;
        card.appendChild(xr);
      }
      card.addEventListener("click", () => {
        host.querySelectorAll(".family-card").forEach((node) => node.classList.remove("selected"));
        card.classList.add("selected");
        picker.selected = family;
        document.getElementById("modal-load").disabled = false;
        setStep(4);
      });
      host.appendChild(card);
      if (index === 0 && (family.vars || []).indexOf("TT") >= 0) card.click();
    });
    setStep(4);
  }

  async function peekSample() {
    const suite = document.getElementById("suite-sel").value;
    const product = document.getElementById("product-sel").value;
    const sample = document.getElementById("sample-sel").value;
    if (!sample) return;
    setStatus("peeking " + sample + "…");
    const resolved = await fetch(api("api/fst/resolve?suite=" + encodeURIComponent(suite) + "&product=" + encodeURIComponent(product) + "&sample=" + encodeURIComponent(sample)));
    const pathBody = await resolved.json();
    if (!resolved.ok) throw new Error(pathBody.error || "resolve failed");
    picker.path = pathBody.path;
    document.getElementById("resolve-path").textContent = pathBody.path;
    const resp = await fetch(api("api/fst/peek"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: pathBody.path }),
    });
    const body = await resp.json();
    if (!resp.ok) throw new Error(body.error || "peek failed");
    picker.families = body.families || [];
    renderFamilies(picker.families);
    setStatus("");
  }

  async function loadFamily() {
    if (!picker.selected || !picker.path) return;
    setStatus("loading dataset…");
    const resp = await fetch(api("api/fst/open"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sid: sessionId(), path: picker.path, var_meta: picker.selected.var_meta || [] }),
    });
    const meta = await resp.json();
    if (!resp.ok) throw new Error(meta.error || "open failed");
    state.frames.clear();
    applyMeta(meta);
    closeModal("dataset-modal");
    await requestLayers();
    schedulePrefetch();
  }

  function bindModals() {
    document.getElementById("btn-dataset").addEventListener("click", () => {
      openModal("dataset-modal");
      if (!document.getElementById("suite-sel").options.length) {
        loadSuites().catch((err) => setStatus(err.message));
      }
    });
    document.getElementById("btn-layers").addEventListener("click", () => {
      const drawer = document.getElementById("layers-drawer");
      const open = !drawer.classList.contains("open");
      drawer.classList.toggle("open", open);
      drawer.setAttribute("aria-hidden", open ? "false" : "true");
    });
    document.getElementById("layers-close").addEventListener("click", () => {
      const drawer = document.getElementById("layers-drawer");
      drawer.classList.remove("open");
      drawer.setAttribute("aria-hidden", "true");
    });
    document.getElementById("modal-close").addEventListener("click", () => closeModal("dataset-modal"));
    document.getElementById("modal-cancel").addEventListener("click", () => closeModal("dataset-modal"));
    document.getElementById("suite-sel").addEventListener("change", () => loadProducts().catch((err) => setStatus(err.message)));
    document.getElementById("product-sel").addEventListener("change", () => loadSamples().catch((err) => setStatus(err.message)));
    document.getElementById("sample-sel").addEventListener("change", () => setStep(3));
    document.getElementById("btn-peek").addEventListener("click", () => peekSample().catch((err) => setStatus(err.message)));
    document.getElementById("modal-load").addEventListener("click", () => loadFamily().catch((err) => setStatus(err.message)));
  }

  async function boot() {
    const globeEl = document.getElementById("globe");
    state.deck = new DeckGL({
      container: globeEl,
      width: globeEl.clientWidth,
      height: globeEl.clientHeight,
      useDevicePixels: true,
      views: new _GlobeView({ id: "globe", resolution: 10 }),
      initialViewState: { longitude: -90, latitude: 40, zoom: 1.2, minZoom: 0.2, maxZoom: 6 },
      controller: true,
      onError: (err) => setStatus(err && err.message ? err.message : String(err)),
      onHover: (info) => {
        if (!info.coordinate) return;
        const lon = info.coordinate[0];
        const lat = info.coordinate[1];
        const value = sample(lat, lon);
        const units = state.slots[0].header ? state.slots[0].header.units : "";
        document.getElementById("probe").textContent = value === null ? "—" : value.toFixed(1) + " " + units;
        document.getElementById("probe-xy").textContent = lat.toFixed(2) + "°, " + lon.toFixed(2) + "°";
      },
      layers: [],
    });
    window.addEventListener("resize", render);
    const resp = await fetch(sidUrl("api/meta"));
    const meta = await resp.json();
    if (!resp.ok) {
      setStatus(meta.error || "metadata failed");
      return;
    }
    applyMeta(meta);
    bind();
    bindModals();
    const names = ["coastlines", "countries", "states", "graticules"];
    await Promise.all(names.map(async (name) => {
      const r = await fetch(api("api/vectors/" + name));
      state.vectors[name] = await r.json();
    }));
    render();
    connectWs();
    setTimeout(() => {
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
        document.getElementById("hud-protocol").textContent = "HTTP";
        requestLayers().then(schedulePrefetch).catch((err) => setStatus(err.message));
      }
    }, 800);
  }

  boot().catch((err) => setStatus(err.message));
})();

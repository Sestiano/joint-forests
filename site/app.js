{
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const num = (n, d = 0) => Number(n).toLocaleString('it-IT', {maximumFractionDigits: d, minimumFractionDigits: d});
const eur = n => n >= 1e6 ? `${num(n / 1e6, 2)} M€` : n >= 1e3 ? `${num(n / 1e3)} mila €` : `${num(n)} €`;
const pct = n => `${num(n, n < 1 ? 2 : 1)}%`;
const km = m => `${num(m / 1000, m < 10000 ? 1 : 0)} km`;
const KIND = {motorway: 'autostrada', trunk: 'superstrada', primary: 'strada principale', secondary: 'strada secondaria', railway: 'ferrovia'};
const LC_COLORS = {'Bosco': '#2f6b3f', 'Arbusteto': '#8aa14b', 'Prateria': '#c9c46a', 'Seminativo': '#e3b55b',
  'Frutteti e vigneti': '#b0558c', 'Urbanizzato': '#8c3b2f', 'Suolo nudo': '#b9ab98', 'Neve e ghiaccio': '#cfdbe3',
  'Acqua': '#4a87b8', 'Zona umida': '#5fa3a0', 'Muschi e licheni': '#a7b39a'};
const SPECIES = [['trees', 'Alberi'], ['shrubs', 'Arbusti'], ['riparian', 'Lungo i corsi d\'acqua'], ['hedgerow', 'Siepi nei coltivi']];
const PROFILE_COLORS = {piccoli_mammiferi: '#7b4f9d', capriolo: '#c8371e', cervo: '#c98a12', orso: '#2f5d8f'};
const BRICK = '#c8371e', GREY = '#8f8678', ALL = 'tutte';
const EMPTY = {type: 'FeatureCollection', features: []};

// The site shows either the national index of the study areas or one area: #<area>/<profile>/<rank>.
let AREA = null, index = null;
const cache = {};
const fetchJSON = url => fetch(url).then(r => { if (!r.ok) throw new Error(`${url} (${r.status})`); return r.json(); });
const load = (name, optional = false) => cache[name] ??= fetchJSON(`data/${AREA}/${name}`)
  .catch(err => { if (optional) return EMPTY; throw err; });
const areaUrl = path => `data/${AREA}/${path}`;
const hashParts = () => decodeURIComponent(location.hash.slice(1)).split('/');

let summary, shared, key, corridors, links, bands, ranked = [], budgetK = 0, active = null;
let after = false, comune = null, map = null, mapReady = false, rankMarkers = [];

boot().catch(err => { $('finding').textContent = `Dati non disponibili: ${err.message}. Eseguire la pipeline.`; });

async function boot() {
  index = await fetchJSON('data/areas.json');
  const open = index.features.map(f => f.properties).filter(p => p.computed && p.public);
  const wanted = hashParts()[0];
  AREA = open.some(p => p.slug === wanted) ? wanted : index.features.length === 1 && open.length ? open[0].slug : null;
  addEventListener('hashchange', () => { if ((hashParts()[0] || null) !== AREA && !(AREA && index.features.length === 1)) location.reload(); else if (AREA) route(); });
  if (!AREA) return initItaly();
  const [s, boundary, patches, rivers, roads, railways, protectedAreas, places, municipalities, natura2000] = await Promise.all([
    load('summary.json'), load('boundary.json'), load('patches.json'),
    ...['rivers', 'roads', 'railways', 'protected', 'places', 'municipalities', 'natura2000'].map(n => load(`${n}.json`, true))]);
  summary = s;
  shared = {boundary, patches, rivers, roads, railways, protected: protectedAreas, places, municipalities, natura2000};
  init();
}

// ---------- national index ----------

function areaStatus(p) {
  if (p.computed && p.public) return ['open', 'Dati completi'];
  if (p.computed) return ['paid', 'Su richiesta'];
  return ['todo', 'Da calcolare'];
}

function initItaly() {
  document.body.classList.add('italy');
  const product = index.product || {};
  document.title = 'Corridoi ecologici in Italia';
  $('title').textContent = 'Corridoi ecologici in Italia';
  $('back').hidden = true;
  if (product.owner) $('credit').innerHTML = `© ${product.year} ${product.owner}. Codice libero (AGPL-3.0)${product.source_url ? ` · <a href="${product.source_url}">sorgente</a>` : ''}; risultati CC BY 4.0, dati OSM ODbL.`;
  $('attribution').textContent = '© ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) · produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 · © OpenStreetMap contributors (ODbL)';
  const props = index.features.map(f => f.properties);
  const def = index.default_profile;
  const done = props.filter(p => p.computed);
  const regions = props.filter(p => p.kind === 'regione'), parks = props.filter(p => p.kind === 'parco');
  const regionsDone = regions.filter(p => p.computed);
  const sum = (list, k) => list.reduce((a, p) => a + (p.profiles?.[def]?.[k] || 0), 0);
  const defName = done[0]?.profiles?.[def]?.name?.toLowerCase() || def;
  $('finding').innerHTML = `Analisi delle reti di bosco per <b>${regions.length}</b> regioni e province autonome e <b>${parks.length}</b> parchi nazionali: dove il bosco è interrotto e quali corridoi conviene realizzare per primi.`;
  $('profile-desc').textContent = `${done.length} aree calcolate finora. Le cifre si riferiscono al profilo «${defName}»; ogni area ha anche gli altri profili di specie. Sulla mappa il verde indica la quota di bosco, il bordo rosso le aree con dati completi, il tratteggio i parchi nazionali.`;
  $('figures').innerHTML = [
    [num(sum(regionsDone, 'forest_ha')), `ettari di bosco nelle ${regionsDone.length} regioni calcolate`],
    [num(sum(regionsDone, 'prioritized')), `corridoi prioritari per ${defName}`],
    [eur(sum(regionsDone, 'total_cost_eur')), 'costo indicativo complessivo'],
    [num(done.length), 'aree calcolate'],
  ].map(([n, label]) => `<div><div class="fig-n">${esc(n)}</div><div class="fig-l">${esc(label)}</div></div>`).join('');
  const item = p => {
    const [cls, label] = areaStatus(p), q = p.profiles?.[def];
    const meta = q ? `${num(q.forest_ha)} ha di bosco (${pct(100 * q.forest_ha / (p.km2 * 100))}) · ${q.prioritized} corridoi · ${eur(q.total_cost_eur)}` : `${num(p.km2)} km²`;
    return `<li data-area="${esc(p.slug)}"><button type="button"><span class="rank"></span><span class="name">${esc(p.name)}</span>
      <span class="cost"><span class="status ${cls}">${label}</span></span><span class="meta">${esc(meta)}</span></button></li>`;
  };
  const caseStudy = props.find(p => p.case_study && p.computed && p.public);
  $('list-title').innerHTML = caseStudy ? `<a class="case" href="#${esc(caseStudy.slug)}"><b>Caso studio</b> · ${esc(caseStudy.title || caseStudy.name)}: mappa completa, schede dei corridoi e dati scaricabili →</a>` : 'Aree';
  $('corridors').outerHTML = `<div id="corridors"><h3>Regioni e province autonome</h3><ol>${regions.map(item).join('')}</ol>
    <h3>Parchi nazionali</h3><ol>${parks.map(item).join('') || '<li class="empty">Nessun parco nel catalogo.</li>'}</ol></div>`;
  $('corridors').addEventListener('click', e => { const li = e.target.closest('li[data-area]'); if (li) openArea(li.dataset.area); });
  initItalyMap();
}

function openArea(slug) {
  const p = index.features.find(f => f.properties.slug === slug)?.properties;
  if (!p) return;
  if (p.computed && p.public) { location.hash = `#${slug}`; return; }
  const def = index.default_profile, product = index.product || {};
  const rows = p.profiles ? Object.values(p.profiles).map(q =>
    `<dt>${esc(q.name)}</dt><dd>${q.prioritized} corridoi · ${esc(eur(q.total_cost_eur))}</dd>`).join('') : '';
  const q = p.profiles?.[def];
  $('sheet').hidden = false;
  $('sheet').innerHTML = `<header><div><h2>${esc(p.name)}</h2><p class="sub">${esc(p.kind === 'parco' ? 'Parco nazionale' : 'Regione')} · ${esc(num(p.km2))} km²</p></div>
      <button type="button" class="close" aria-label="Chiudi la scheda">✕</button></header>
    ${q ? `<h3>Sintesi</h3><dl><dt>Bosco</dt><dd>${esc(num(q.forest_ha))} ha</dd><dt>Macchie</dt><dd>${esc(num(q.patches))}</dd>
      <dt>Bosco connesso equivalente</dt><dd>${esc(num(q.eca_ha))} ha</dd></dl><h3>Corridoi prioritari per specie</h3><dl>${rows}</dl>` : '<p>Quest\'area non è ancora stata calcolata.</p>'}
    <h3>Dati completi</h3>
    <p>Mappa interattiva, schede di ogni corridoio con fascia, punto più stretto, costi, specie da piantare e robustezza, e tutti gli strati in GeoPackage per QGIS: ${p.computed ? 'disponibili su richiesta' : 'calcolabili su richiesta'}${product.owner ? `, contattando ${esc(product.owner)}` : ''}.</p>`;
  $('sheet').querySelector('.close').addEventListener('click', () => { $('sheet').hidden = true; });
}

function initItalyMap() {
  try {
    map = new maplibregl.Map({container: 'map', bounds: [[6.6, 36.6], [18.6, 47.1]], fitBoundsOptions: {padding: 20}, minZoom: 4.5, maxZoom: 11,
      style: {version: 8, sources: {}, layers: [{id: 'bg', type: 'background', paint: {'background-color': '#ebe7df'}}]},
      attributionControl: {customAttribution: ['© OpenStreetMap contributors (ODbL)', '© ESA WorldCover project']}});
  } catch (err) {
    console.error(err);
    $('map').innerHTML = '<p class="map-msg">Mappa non disponibile: questo browser non supporta WebGL o lo ha disattivato. Il pannello funziona comunque.</p>';
    return;
  }
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'top-right');
  map.on('load', () => {
    const def = index.default_profile;
    const data = {...index, features: index.features.map(f => {
      const q = f.properties.profiles?.[def];
      return {...f, properties: {slug: f.properties.slug, kind: f.properties.kind, status: areaStatus(f.properties)[0],
        share: q ? q.forest_ha / (f.properties.km2 * 100) : -1}};
    })};
    map.addSource('areas', {type: 'geojson', data});
    map.addLayer({id: 'regions', type: 'fill', source: 'areas', filter: ['==', ['get', 'kind'], 'regione'],
      paint: {'fill-color': ['case', ['<', ['get', 'share'], 0], '#d9d4cb',
        ['interpolate', ['linear'], ['get', 'share'], 0.1, '#e3dcc0', 0.35, '#8fae74', 0.6, '#2f6b3f']], 'fill-opacity': 0.85}});
    map.addLayer({id: 'regions-line', type: 'line', source: 'areas', filter: ['==', ['get', 'kind'], 'regione'],
      paint: {'line-color': '#ffffff', 'line-width': 1.2}});
    map.addLayer({id: 'open-line', type: 'line', source: 'areas', filter: ['==', ['get', 'status'], 'open'],
      paint: {'line-color': BRICK, 'line-width': 3}});
    map.addLayer({id: 'parks', type: 'line', source: 'areas', filter: ['==', ['get', 'kind'], 'parco'],
      paint: {'line-color': '#1d2620', 'line-width': 1.4, 'line-dasharray': [2, 1.5]}});
    map.addLayer({id: 'parks-hit', type: 'fill', source: 'areas', filter: ['==', ['get', 'kind'], 'parco'], paint: {'fill-opacity': 0}});
    map.on('click', e => {  // a park lies inside a region: the park wins
      const [hit] = map.queryRenderedFeatures(e.point, {layers: ['parks-hit']}).concat(map.queryRenderedFeatures(e.point, {layers: ['regions']}));
      if (hit) openArea(hit.properties.slug);
    });
    map.on('mousemove', e => {
      map.getCanvas().style.cursor = map.queryRenderedFeatures(e.point, {layers: ['parks-hit', 'regions']}).length ? 'pointer' : '';
    });
  });
}

// ---------- setup and routing ----------

function init() {
  const area = summary.config.area, product = summary.config.product;
  document.title = area.title;
  $('title').textContent = area.title;
  $('attribution').textContent = summary.attribution.join(' · ');
  if (product) $('credit').innerHTML = `© ${product.year} ${product.owner}. Codice libero (AGPL-3.0)${product.source_url ? ` · <a href="${product.source_url}">sorgente</a>` : ''}; risultati CC BY 4.0, dati OSM ODbL.`;
  $('back').hidden = index.features.length < 2;
  const tabs = Object.entries(summary.profiles).map(([k, p]) => [k, p.name]).concat([[ALL, 'Più specie']]);
  $('profiles').innerHTML = tabs.map(([k, name]) =>
    `<button type="button" data-key="${esc(k)}" aria-pressed="false">${k !== ALL ? `<i style="background:${PROFILE_COLORS[k] || BRICK}"></i>` : ''}${esc(name)}</button>`).join('');
  $('profiles').addEventListener('click', e => { const b = e.target.closest('button'); if (b) go(b.dataset.key); });
  $('corridors').addEventListener('click', e => {
    const li = e.target.closest('li[data-idx], li[data-go]');
    if (!li) return;
    if (li.dataset.go) go(...li.dataset.go.split('/'));
    else select(Number(li.dataset.idx));
  });
  $('budget').addEventListener('input', () => setBudget(Number($('budget').value)));
  $('network').addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    after = b.dataset.mode === 'after';
    $('network').querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    if (mapReady) showLinks();
  });
  const names = shared.municipalities.features.map(f => f.properties.name).filter(Boolean).sort((a, b) => a.localeCompare(b, 'it'));
  $('comuni').innerHTML = names.map(n => `<option value="${esc(n)}">`).join('');
  $('search').hidden = !names.length;
  $('comune').addEventListener('change', () => setComune($('comune').value.trim()));
  $('comune').addEventListener('keydown', e => { if (e.key === 'Enter') setComune($('comune').value.trim()); });
  if (summary.download) $('download').href = /^https?:/.test(summary.download) ? summary.download : areaUrl(summary.download); else $('download').hidden = true;
  document.querySelectorAll('.legend input').forEach(box => box.addEventListener('change', () => {
    const ids = {patches: ['patches'], links: ['links'], corridors: ['corridors', 'corridors-casing', 'corridors-hit', 'corridor-active', 'bands', 'band-active', 'pinch'],
      protected: ['protected-fill', 'protected-line'], natura2000: ['natura-fill', 'natura-line']}[box.dataset.layer];
    if (mapReady) ids.forEach(id => map.setLayoutProperty(id, 'visibility', box.checked ? 'visible' : 'none'));
    if (box.dataset.layer === 'corridors') rankMarkers.forEach(m => { m.getElement().hidden = !box.checked; });
  }));
  $('natura-key').hidden = !shared.natura2000.features.length;
  $('report').href = `rapporto.html#${AREA}`;
  $('sim-open').addEventListener('click', () => startSimulator());
  initMap();
  route();
}

function go(k, rank) {
  const hash = `#${AREA}/${k}${rank ? `/${rank}` : ''}`;
  if (location.hash !== hash) location.hash = hash; else route();
}

async function route() {
  const [, k, rank] = hashParts();
  if (k === ALL) return showAll();
  const profile = k in summary.profiles ? k : summary.default_profile in summary.profiles ? summary.default_profile : Object.keys(summary.profiles)[0];
  if (profile !== key || !corridors) await setProfile(profile);
  const f = ranked.find(x => String(x.properties.rank) === rank);
  if (f) select(f.properties.idx, false); else closeSheet(false);
}

const setHash = () => history.replaceState(null, '', `#${AREA}/${key}${active != null && corridors.features[active].properties.rank ? `/${corridors.features[active].properties.rank}` : ''}`);

// ---------- one species ----------

async function setProfile(k) {
  key = k;
  markTab();
  document.body.classList.remove('all');
  const p = summary.profiles[k], s = p.stats;
  $('profile-desc').textContent = `${p.description} Distanza mediana di dispersione ${num(p.median_dispersal_m / 1000, 1)} km, macchie di almeno ${num(p.min_patch_ha)} ha.`;
  const [l, c, b] = await Promise.all([load(`${k}/links.json`), load(`${k}/corridors.json`), load(`${k}/bands.json`, true)]);
  if (key !== k) return;  // another tab was chosen meanwhile
  links = l;
  corridors = c;
  bands = b;
  corridors.features.forEach((f, i) => { f.properties.idx = i; });
  ranked = corridors.features.filter(f => f.properties.rank != null).sort((a, b) => a.properties.rank - b.properties.rank);

  const big = s.largest_patches_ha || [];
  const share = big.length ? 100 * big.reduce((a, b) => a + b, 0) / s.patch_area_ha : 0;
  const last = ranked.at(-1)?.properties;
  $('finding').innerHTML = ranked.length
    ? `Con <b>${esc(eur(last.cum_cost_eur))}</b> si realizzano tutti i ${ranked.length} corridoi proposti e la connettività del bosco cresce del <b>${esc(pct(last.cum_gain_pct))}</b>. ${big.length === 2 ? 'Le due macchie più grandi raccolgono' : 'La macchia più grande raccoglie'} il ${esc(pct(share))} del bosco.`
    : `Per questa specie i boschi risultano già collegati: ${num(s.functional_links)} collegamenti su ${num(s.links)} funzionano e nessun intervento supera la soglia minima di guadagno.`;
  const coverage = s.reference_forest_ha ? ` (${pct(100 * s.forest_ha / s.reference_forest_ha)} ${summary.config.data.reference_forest_label || 'del dato ufficiale'})` : '';
  $('figures').innerHTML = [
    [num(s.forest_ha), `ettari di bosco${coverage}`],
    [num(s.patches), `macchie di almeno ${num(p.min_patch_ha)} ha`],
    [`${num(s.functional_links)} su ${num(s.links)}`, 'collegamenti con probabilità di passaggio ≥ 50%'],
    [num(s.eca_ha), 'ettari di bosco connesso equivalente (ECA)'],
  ].map(([n, label]) => `<div><div class="fig-n">${esc(n)}</div><div class="fig-l">${esc(label)}</div></div>`).join('');

  const max = last ? last.cum_cost_eur : 0;
  $('budget').max = Math.max(max, 1);
  $('budget').value = ranked.length ? ranked[Math.min(4, ranked.length - 1)].properties.cum_cost_eur : 0;
  closeSheet(false);
  setBudget(Number($('budget').value));
  renderComune();
  if (mapReady) showProfileOnMap();
}

function markTab() {
  document.querySelectorAll('#profiles button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.key === key)));
}

function title(c) {
  const m = c.municipalities || [];
  if (!m.length) return `Corridoio ${c.rank ?? ''}`;
  return m.length > 2 ? `${m.slice(0, 2).join(' – ')} e altri ${m.length - 2}` : m.join(' – ');
}

const speciesNames = keys => keys.map(k => summary.profiles[k]?.name).filter(Boolean);
const robustLabel = r => r == null || !summary.robustness_runs ? '' : `${Math.round(r * summary.robustness_runs)}/${summary.robustness_runs}`;

function renderList() {
  const shown = comune ? ranked.filter(f => (f.properties.municipalities || []).includes(comune)) : ranked;
  $('list-title').textContent = comune ? `Corridoi che toccano ${comune}` : 'Corridoi in ordine di priorità';
  $('corridors').innerHTML = shown.map(f => {
    const q = f.properties;
    const badges = [
      q.robustness != null ? `<span class="badge" title="Proposto in ${esc(robustLabel(q.robustness))} scenari con resistenze variate">${esc(robustLabel(q.robustness))}</span>` : '',
      ...(q.shared_with || []).map(k => `<span class="dot" style="background:${PROFILE_COLORS[k] || GREY}" title="Utile anche per ${esc(summary.profiles[k]?.name)}"></span>`),
    ].join('');
    return `<li data-idx="${q.idx}"><button type="button">
      <span class="rank">${q.rank}</span><span class="name">${esc(title(q))}</span><span class="cost">${esc(eur(q.cost_eur))}</span>
      <span class="meta">${esc(km(q.length_m))} · ${q.crossings.length} attraversamenti · +${esc(pct(q.gain_pct))}${badges ? ` <span class="badges">${badges}</span>` : ''}</span>
    </button></li>`;
  }).join('') || `<li class="empty">${comune ? `Nessun corridoio proposto per questa specie tocca ${esc(comune)}.` : 'Nessun corridoio migliora la connettività per questa specie con i parametri attuali.'}</li>`;
  markList();
}

function markList() {
  document.querySelectorAll('#corridors li[data-idx]').forEach(li => {
    const r = corridors.features[li.dataset.idx]?.properties.rank;
    li.classList.toggle('in', r <= budgetK);
    li.classList.toggle('out', r > budgetK);
    li.classList.toggle('active', Number(li.dataset.idx) === active);
  });
}

function setBudget(budget) {
  budgetK = ranked.filter(f => f.properties.cum_cost_eur <= budget).length;
  $('budget-out').textContent = eur(budget);
  const last = budgetK ? ranked[budgetK - 1].properties : null;
  const s = summary.profiles[key].stats, gain = last ? last.cum_gain_pct : 0;
  $('budget-result').textContent = budgetK
    ? `${budgetK} corridoi per ${eur(last.cum_cost_eur)}: il bosco connesso equivalente passa da ${num(s.eca_ha)} a ${num(s.eca_ha * Math.sqrt(1 + gain / 100))} ettari (+${pct(gain)} di connettività).`
    : ranked.length ? 'Il budget non copre ancora il primo corridoio.' : '';
  $('budget-box').hidden = !ranked.length;
  renderList();
  if (mapReady) showBudgetOnMap();
}

// ---------- municipalities ----------

function setComune(name) {
  const f = shared.municipalities.features.find(x => x.properties.name.toLowerCase() === name.toLowerCase());
  comune = f ? f.properties.name : null;
  $('comune').value = comune || '';
  renderComune();
  if (key !== ALL) renderList();
  if (mapReady) {
    map.setFilter('comune-line', ['==', ['get', 'name'], comune ?? '']);
    map.setFilter('comune-fill', ['==', ['get', 'name'], comune ?? '']);
    if (f) map.fitBounds(bbox(f.geometry), {padding: 60, maxZoom: 13});
  }
}

function renderComune() {
  const f = comune && shared.municipalities.features.find(x => x.properties.name === comune);
  $('comune-card').hidden = !f;
  if (!f) return;
  const q = f.properties;
  const count = key === ALL ? null : ranked.filter(x => (x.properties.municipalities || []).includes(comune)).length;
  const species = q.species && typeof q.species === 'string' ? JSON.parse(q.species) : q.species;
  const plants = species?.trees ? `<div class="plants">Quota media ${esc(num(q.elevation_m))} m, fascia ${esc(q.belt)}. Alberi adatti: ${species.trees.map(s => `<i>${esc(s)}</i>`).join(', ')}${species.shrubs ? `; arbusti: ${species.shrubs.map(s => `<i>${esc(s)}</i>`).join(', ')}` : ''}.</div>` : '';
  $('comune-card').innerHTML = `<div><b>${esc(q.name)}</b> · ${esc(num(q.area_km2, 1))} km² · bosco ${esc(num(q.forest_ha))} ha (${esc(pct(q.forest_pct))})${count != null ? ` · ${count} ${count === 1 ? 'corridoio' : 'corridoi'} per ${esc(summary.profiles[key].name.toLowerCase())}` : ''}${plants}</div>
    <button type="button" aria-label="Togli il filtro per comune">✕</button>`;
  $('comune-card').querySelector('button').addEventListener('click', () => setComune(''));
}

// ---------- all species ----------

async function showAll() {
  key = ALL;
  markTab();
  document.body.classList.add('all');
  closeSheet(false);
  const keys = Object.keys(summary.profiles);
  const all = await Promise.all(keys.map(k => load(`${k}/corridors.json`)));
  if (key !== ALL) return;
  const items = keys.flatMap((k, i) => all[i].features.filter(f => f.properties.rank != null)
    .map(f => ({k, f, q: f.properties, id: `${k}/${f.properties.rank}`})));
  // corridors of different species whose bands overlap form one group, shown once
  const parent = Object.fromEntries(items.map(x => [x.id, x.id]));
  const find = id => parent[id] === id ? id : (parent[id] = find(parent[id]));
  items.forEach(x => (x.q.matches || []).forEach(([k, r]) => { if (`${k}/${r}` in parent) parent[find(`${k}/${r}`)] = find(x.id); }));
  const groups = Object.values(items.reduce((acc, x) => ((acc[find(x.id)] ??= []).push(x), acc), {}))
    .map(members => ({members, species: [...new Set(members.map(m => m.k))]}));
  items.forEach(x => { x.n = groups.find(g => g.members.includes(x)).species.length; });
  const multi = groups.filter(g => g.species.length > 1)
    .map(g => ({...g, lead: g.members.reduce((a, b) => (b.q.gain_pct > a.q.gain_pct ? b : a))}))
    .sort((a, b) => b.species.length - a.species.length || b.lead.q.gain_pct - a.lead.q.gain_pct);
  $('profile-desc').textContent = 'Corridoi proposti per più specie: le fasce di percorso di specie diverse si sovrappongono per almeno un quarto.';
  $('finding').innerHTML = multi.length
    ? `<b>${multi.length}</b> tratti servono a più di una specie: sono i primi da considerare quando il budget è unico.`
    : 'Nessun corridoio è condiviso tra specie diverse con i parametri attuali.';
  $('figures').innerHTML = keys.map(k => `<div><div class="fig-n"><i class="sw" style="background:${PROFILE_COLORS[k] || GREY}"></i>${summary.profiles[k].stats.prioritized}</div><div class="fig-l">corridoi per ${esc(summary.profiles[k].name.toLowerCase())}</div></div>`).join('');
  $('list-title').textContent = 'Corridoi utili a più specie';
  $('corridors').innerHTML = multi.map(({lead, species, members}, i) => `<li data-go="${esc(lead.k)}/${lead.q.rank}"><button type="button">
      <span class="rank">${i + 1}</span><span class="name">${esc(title(lead.q))}</span><span class="cost">${esc(eur(lead.q.cost_eur))}</span>
      <span class="meta"><span class="badges">${species.map(s => `<span class="dot" style="background:${PROFILE_COLORS[s] || GREY}"></span>`).join('')}</span> ${esc(speciesNames(species).join(', '))} · ${members.map(m => `n. ${m.q.rank} ${esc(summary.profiles[m.k].name.toLowerCase())}`).join(', ')}</span>
    </button></li>`).join('') || '<li class="empty">Nessun corridoio condiviso.</li>';
  renderComune();
  if (mapReady) {
    map.getSource('all').setData({type: 'FeatureCollection', features: items.map(({k, f, n}) => ({...f, properties: {...f.properties, profile: k, color: PROFILE_COLORS[k] || GREY, n}}))});
    ['links', 'corridors', 'corridors-casing', 'corridors-hit', 'corridor-active', 'bands', 'band-active', 'pinch'].forEach(id => map.setLayoutProperty(id, 'visibility', 'none'));
    ['all-casing', 'all'].forEach(id => map.setLayoutProperty(id, 'visibility', 'visible'));
    map.setFilter('patches', null);
    clearRankMarkers();
  }
}

// ---------- corridor sheet ----------

function select(idx, updateHash = true) {
  active = idx;
  const f = corridors.features[idx], c = f.properties;
  const p = summary.profiles[key];
  const theta = Math.LN2 / p.median_dispersal_m;
  const pNow = Math.exp(-theta * c.d_current), pNew = Math.exp(-theta * c.d_new);
  const lc = Object.entries(c.landcover_pct || {}).sort((a, b) => b[1] - a[1]);
  const crossings = c.crossings.map(x => `${KIND[x.kind] || x.kind}${x.name ? ' ' + x.name : ''}`);
  const z = c.elevation_m;
  const sub = [`fascia ${c.belt}`, z ? `quota ${num(z.min)}–${num(z.max)} m` : '', `${num(c.length_m / 1000, 2)} km`].filter(Boolean).join(' · ');
  const species = SPECIES.filter(([k]) => c.species?.[k]).map(([k, label]) =>
    `<p><b>${label}:</b> ${c.species[k].map(s => `<i>${esc(s)}</i>`).join(', ')}</p>`).join('');
  const report = c.text ? `<h3>Relazione</h3><div class="report">${c.text.split(/\n+/).map(t =>
    `<p>${esc(t).replace(/\*([^*]+)\*/g, '<i>$1</i>')}</p>`).join('')}<small>Testo scritto da un modello linguistico aperto${summary.texts_model ? ` (${esc(summary.texts_model.split('/').pop().split(':')[0])})` : ''} a partire solo dai dati di questa scheda: verificarlo prima dell'uso.</small></div>` : '';
  const n = c.narrowest;
  const others = speciesNames(c.shared_with || []);
  $('sheet').hidden = false;
  $('sheet').innerHTML = `
    <header><div><h2>${c.rank ? `${c.rank}. ` : ''}${esc(title(c))}</h2><p class="sub">${esc(sub)}</p></div>
      <button type="button" class="close" aria-label="Chiudi la scheda">✕</button></header>
    ${others.length || c.robustness != null ? `<p class="tags">${others.length ? `<span>Utile anche per ${esc(others.join(', ').toLowerCase())}</span>` : ''}${c.robustness != null ? `<span>Proposto in ${esc(robustLabel(c.robustness))} scenari con resistenze variate del ±${num(100 * summary.config.robustness.spread)}%</span>` : ''}</p>` : ''}
    <h3>Intervento</h3>
    <dl>
      <dt>Da piantare</dt><dd>${esc(num(c.reforest_ha, 1))} ha</dd>
      <dt>Tratto urbanizzato</dt><dd>${esc(num(c.urban_m))} m</dd>
      <dt>Attraversamenti</dt><dd>${crossings.length ? esc(crossings.join('; ')) : 'nessuno'}</dd>
      ${n ? `<dt>Punto più stretto</dt><dd>${esc(num(n.width_m))} m di larghezza, a ${esc(km(n.pos_m))} dall'inizio</dd>
      <dt>Fascia di percorsi alternativi</dt><dd>${esc(num(c.band_ha, 1))} ha</dd>` : ''}
      <dt>Aree protette vicine</dt><dd>${c.protected_areas?.length ? esc(c.protected_areas.join('; ')) : 'nessuna'}</dd>
    </dl>
    ${profileChart(c)}
    <h3>Costi indicativi</h3>
    <dl>
      <dt>Piantagione</dt><dd>${esc(eur(c.planting_eur))}</dd>
      <dt>Passaggi per la fauna</dt><dd>${esc(eur(c.crossing_eur))}</dd>
      <dt class="total">Totale</dt><dd class="total">${esc(eur(c.cost_eur))}</dd>
    </dl>
    <h3>Effetto per ${esc(p.name.toLowerCase())}</h3>
    <dl>
      <dt>Probabilità di passaggio</dt><dd>${esc(pct(100 * pNow))} → ${esc(pct(100 * pNew))}</dd>
      <dt>Guadagno di connettività</dt><dd>+${esc(pct(c.gain_pct))}</dd>
      <dt>Bosco connesso equivalente</dt><dd>+${esc(num(c.eca_gain_ha))} ha</dd>
    </dl>
    <h3>Uso del suolo lungo il percorso</h3>
    <div class="bar">${lc.map(([k, v]) => `<span style="width:${Number(v)}%;background:${LC_COLORS[k] || GREY}" title="${esc(k)}"></span>`).join('')}</div>
    <div class="chips">${lc.map(([k, v]) => `<span><i style="background:${LC_COLORS[k] || GREY}"></i>${esc(k)} ${esc(num(v))}%</span>`).join('')}</div>
    ${naturaSection(c)}
    <h3>Specie native consigliate</h3>
    <div class="species">${species}<p><small>Liste indicative per la fascia altitudinale, da verificare sulla ${esc(summary.config.planting.reference || 'cartografia forestale locale')}.</small></p></div>
    ${report}
    <div class="actions">
      <button type="button" data-act="link">Copia link</button>
      <button type="button" data-act="copy">Copia scheda</button>
      <button type="button" data-act="geojson">GeoJSON</button>
      <button type="button" data-act="print">Stampa</button>
    </div>`;
  const sheet = $('sheet');
  sheet.querySelector('.close').addEventListener('click', () => closeSheet());
  sheet.querySelector('[data-act=copy]').addEventListener('click', e => copyText(sheetText(c, sub, crossings, pNow, pNew), e.target, 'Copiata'));
  sheet.querySelector('[data-act=link]').addEventListener('click', e => copyText(location.href, e.target, 'Link copiato'));
  sheet.querySelector('[data-act=geojson]').addEventListener('click', e => downloadCorridor(f, e.target));
  sheet.querySelector('[data-act=print]').addEventListener('click', e => {
    try { window.print(); } catch (err) { e.target.textContent = 'Stampa non disponibile qui'; }
  });
  sheet.scrollTop = 0;
  if (updateHash) setHash();
  markList();
  if (mapReady) {
    highlight();
    const wide = sheet.offsetLeft > 0 && window.innerWidth > 860;
    const band = bands.features.find(x => x.properties.rank === c.rank);
    map.fitBounds(bbox(band ? {type: 'FeatureCollection', features: [f, band]} : f.geometry),
      {padding: {top: 80, bottom: 80, left: 80, right: wide ? 480 : 80}, maxZoom: 13.5});
  }
}

function profileChart(c) {
  const pts = c.profile || [];
  if (pts.length < 2) return '';
  const W = 400, H = 120, L = 40, R = 8, T = 10, B = 22;
  const dmax = pts.at(-1)[0] || 1;
  let zmin = Math.min(...pts.map(p => p[1])), zmax = Math.max(...pts.map(p => p[1]));
  const padZ = Math.max((zmax - zmin) * 0.15, 20);
  zmin -= padZ; zmax += padZ;
  const x = d => L + (W - L - R) * d / dmax, y = z => T + (H - T - B) * (1 - (z - zmin) / (zmax - zmin));
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join('');
  const area = `${line}L${x(dmax).toFixed(1)},${H - B}L${L},${H - B}Z`;
  const ticks = c.crossings.map(k => `<g><line x1="${x(k.pos_m)}" x2="${x(k.pos_m)}" y1="${T}" y2="${H - B}" class="cross"/><title>${esc(KIND[k.kind] || k.kind)}${k.name ? ' ' + esc(k.name) : ''}</title></g>`).join('');
  const pinch = c.narrowest ? `<g><circle cx="${x(c.narrowest.pos_m)}" cy="${H - B}" r="4.5" class="pinch"/><title>Punto più stretto: ${num(c.narrowest.width_m)} m</title></g>` : '';
  return `<h3>Profilo altimetrico</h3>
    <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Quota lungo il corridoio, da ${num(pts[0][1])} a ${num(pts.at(-1)[1])} m">
      <path d="${area}" class="fill"/><path d="${line}" class="line"/>${ticks}${pinch}
      <text x="${L - 6}" y="${y(zmax - padZ) + 4}" text-anchor="end">${num(zmax - padZ)} m</text>
      <text x="${L - 6}" y="${y(zmin + padZ) + 4}" text-anchor="end">${num(zmin + padZ)} m</text>
      <text x="${L}" y="${H - 6}">0</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${esc(km(dmax))}</text>
    </svg>
    <p class="chart-key"><span class="k-cross"></span>attraversamenti${c.narrowest ? ' · <span class="k-pinch"></span>punto più stretto' : ''}</p>`;
}

function sheetText(c, sub, crossings, pNow, pNew) {
  return [`${c.rank}. ${title(c)} — ${summary.profiles[key].name}`, sub,
    `Da piantare: ${num(c.reforest_ha, 1)} ha; attraversamenti: ${crossings.join('; ') || 'nessuno'}`,
    c.narrowest ? `Punto più stretto: ${num(c.narrowest.width_m)} m, a ${km(c.narrowest.pos_m)} dall'inizio` : '',
    `Costo indicativo: ${eur(c.cost_eur)} (piantagione ${eur(c.planting_eur)}, passaggi ${eur(c.crossing_eur)})`,
    `Probabilità di passaggio: ${pct(100 * pNow)} → ${pct(100 * pNew)}; guadagno di connettività +${pct(c.gain_pct)}`,
    ...SPECIES.filter(([k]) => c.species?.[k]).map(([k, label]) => `${label}: ${c.species[k].join(', ')}`),
    c.protected_areas?.length ? `Aree protette vicine: ${c.protected_areas.join('; ')}` : '',
    c.text ? `\n${c.text.replace(/\*/g, '')}` : '', location.href].filter(Boolean).join('\n');
}

function copyText(text, button, done) {
  navigator.clipboard.writeText(text)
    .then(() => { button.textContent = done; button.classList.add('ok'); })
    .catch(() => { button.textContent = 'Copia non riuscita'; });
}

function downloadCorridor(f, button) {
  const c = f.properties;
  const band = bands.features.find(x => x.properties.rank === c.rank);
  const props = {...c, profile: key};
  delete props.idx;
  const features = [{type: 'Feature', properties: {...props, part: 'percorso'}, geometry: f.geometry}];
  if (band) features.push({type: 'Feature', properties: {rank: c.rank, part: 'fascia', area_ha: band.properties.area_ha}, geometry: band.geometry});
  if (c.narrowest) features.push({type: 'Feature', properties: {rank: c.rank, part: 'punto più stretto', width_m: c.narrowest.width_m},
    geometry: {type: 'Point', coordinates: [c.narrowest.lon, c.narrowest.lat]}});
  try {
    const url = URL.createObjectURL(new Blob([JSON.stringify({type: 'FeatureCollection', features})], {type: 'application/geo+json'}));
    const a = Object.assign(document.createElement('a'), {href: url, download: `corridoio-${key}-${c.rank}.geojson`});
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (err) { button.textContent = 'Download non disponibile qui'; }
}

function closeSheet(updateHash = true) {
  $('sheet').hidden = true;
  active = null;
  if (updateHash && key !== ALL) setHash();
  if (corridors && key !== ALL) markList();
  if (mapReady) highlight();
}

function naturaSection(c) {
  const sites = typeof c.natura2000 === 'string' ? JSON.parse(c.natura2000) : c.natura2000;
  if (!sites?.length) return '';
  const kind = {A: 'ZPS', B: 'SIC/ZSC', C: 'SIC/ZSC e ZPS'};
  return `<h3>Siti Natura 2000 vicini</h3><div class="natura">${sites.map(s => `<p><b>${esc(s.name)}</b> <small>${esc(s.code)}${kind[s.type] ? ' · ' + kind[s.type] : ''}</small>${s.habitats?.length ? `<br>${s.habitats.map(h => `${esc(h[0])} ${esc(h[1])}`).join('; ')}` : ''}</p>`).join('')}
    <p><small>Habitat principali dichiarati nei formulari dei siti (EEA). Gli habitat forestali (codici 9xxx) indicano le specie più coerenti da piantare vicino al sito.</small></p></div>`;
}

// ---------- corridor simulator ----------
// The user picks two patches on the map and describes the ground to restore; the browser computes the
// new connectivity exactly as the pipeline does for one improved link (all-pairs update of the network).

let sim = null;

async function startSimulator() {
  const net = await load(`${key}/network.json`, true);
  if (!net.dist) { $('sim').innerHTML = '<p>Il simulatore non è disponibile per questa specie: la rete ha troppe macchie.</p>'; $('sim').hidden = false; return; }
  closeSheet(false);
  sim = {net, picks: []};
  $('sim').hidden = false;
  $('sim').innerHTML = '<p><b>Simula un corridoio.</b> Clicca sulla mappa il bordo della prima macchia di bosco, poi quello della seconda.</p><button type="button" id="sim-cancel">Annulla</button>';
  $('sim-cancel').addEventListener('click', stopSimulator);
  if (mapReady) map.getCanvas().style.cursor = 'crosshair';
}

function stopSimulator() {
  sim = null;
  $('sim').hidden = true;
  if (mapReady) { map.getSource('sim').setData(EMPTY); map.getCanvas().style.cursor = ''; }
}

function simClick(e) {
  if (!sim || sim.picks.length >= 2) return false;
  const [f] = map.queryRenderedFeatures(e.point, {layers: ['patches']});
  const idx = f ? sim.net.ids[f.properties.id] ?? -1 : -1;
  if (idx < 0) { $('sim').querySelector('p').innerHTML = '<b>Simula un corridoio.</b> Qui non c\'è una macchia di bosco abbastanza grande per questa specie: clicca dentro una macchia verde.'; return true; }
  if (sim.picks.length && sim.picks[0].idx === idx) return true;
  sim.picks.push({idx, lngLat: [e.lngLat.lng, e.lngLat.lat]});
  map.getSource('sim').setData({type: 'FeatureCollection', features: [
    ...sim.picks.map(p => ({type: 'Feature', properties: {}, geometry: {type: 'Point', coordinates: p.lngLat}})),
    ...(sim.picks.length === 2 ? [{type: 'Feature', properties: {}, geometry: {type: 'LineString', coordinates: sim.picks.map(p => p.lngLat)}}] : [])]});
  if (sim.picks.length === 2) simForm();
  return true;
}

function metres([lon1, lat1], [lon2, lat2]) {
  const r = Math.PI / 180, a = Math.sin((lat2 - lat1) * r / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin((lon2 - lon1) * r / 2) ** 2;
  return 2 * 6371008.8 * Math.asin(Math.sqrt(a));
}

function simForm() {
  const r = summary.config.restoration;
  const names = {20: 'Arbusteto', 30: 'Prateria', 40: 'Seminativo', 60: 'Suolo nudo', 200: 'Frutteti e vigneti'};
  const kinds = Object.keys(r.crossing_cost);
  $('sim').innerHTML = `<p><b>Corridoio simulato</b> di ${esc(km(metres(sim.picks[0].lngLat, sim.picks[1].lngLat)))} in linea d'aria.</p>
    <label>Terreno da riforestare <select id="sim-ground">${Object.keys(r.cost_per_ha).map(k => `<option value="${k}"${k === '40' ? ' selected' : ''}>${esc(names[k] || k)} (${esc(eur(r.cost_per_ha[k]))}/ha)</option>`).join('')}</select></label>
    <div class="sim-cross">${kinds.map(k => `<label>${esc(KIND[k] || k)} <input type="number" min="0" max="9" value="0" data-kind="${k}"></label>`).join('')}</div>
    <div id="sim-out"></div><button type="button" id="sim-cancel">Chiudi</button>`;
  $('sim').querySelectorAll('select, input').forEach(el => el.addEventListener('input', simCompute));
  $('sim-cancel').addEventListener('click', stopSimulator);
  simCompute();
}

function simCompute() {
  const {net, picks: [p, q]} = sim, r = summary.config.restoration;
  const len = metres(p.lngLat, q.lngLat), u = p.idx, v = q.idx, n = net.areas.length, theta = net.theta;
  const crossings = [...$('sim').querySelectorAll('input[data-kind]')].map(el => [el.dataset.kind, Math.max(0, Number(el.value) || 0)]);
  const cost = len * r.corridor_width_m / 1e4 * r.cost_per_ha[$('sim-ground').value] + crossings.reduce((a, [k, m]) => a + m * r.crossing_cost[k], 0);
  const dNew = len;  // restored to forest (resistance 1) along the line; crossings are assumed passable once built
  const D = (i, j) => (i === j ? 0 : net.dist[i][j] < 0 ? Infinity : net.dist[i][j]);
  let pc0 = 0, pc1 = 0;
  for (let i = 0; i < n; i++) {
    const ai = net.areas[i], diu = D(i, u), div = D(i, v);
    for (let j = 0; j < n; j++) {
      const d = D(i, j), aa = ai * net.areas[j];
      pc0 += aa * Math.exp(-theta * d);
      pc1 += aa * Math.exp(-theta * Math.min(d, diu + dNew + D(v, j), div + dNew + D(u, j)));
    }
  }
  const gain = 100 * (pc1 - pc0) / pc0, before = Math.exp(-theta * D(u, v)), after = Math.exp(-theta * Math.min(D(u, v), dNew));
  const best = ranked[0]?.properties, ratio = best && cost > 0 ? (gain / cost) / (best.gain_pct / best.cost_eur) : null;
  $('sim-out').innerHTML = `<dl><dt>Costo indicativo</dt><dd>${esc(eur(cost))}</dd>
    <dt>Probabilità di passaggio</dt><dd>${esc(pct(100 * before))} → ${esc(pct(100 * after))}</dd>
    <dt>Guadagno di connettività</dt><dd>+${esc(pct(gain))}</dd>
    <dt>Bosco connesso equivalente</dt><dd>+${esc(num(Math.sqrt(pc1) - Math.sqrt(pc0)))} ha</dd></dl>
    ${ratio != null ? `<p class="result">Per ogni euro rende ${ratio >= 1 ? `${esc(num(ratio, 1))} volte` : `il ${esc(pct(100 * ratio))}`} rispetto al corridoio n. 1 proposto.</p>` : ''}
    <p><small>Stima semplificata: linea retta riforestata con la larghezza standard dei corridoi; per un progetto serve il calcolo completo.</small></p>`;
}

// ---------- map ----------

function initMap() {
  try {
    map = new maplibregl.Map({
      container: 'map', bounds: bbox(shared.boundary), fitBoundsOptions: {padding: 30}, minZoom: 6.5, maxZoom: 15,
      style: {version: 8, sources: {}, layers: [{id: 'bg', type: 'background', paint: {'background-color': '#ebe7df'}}]},
      attributionControl: {customAttribution: summary.attribution},
    });
  } catch (err) {  // no map library or no WebGL: the side panel still works
    map = null;
    console.error(err);
    $('map').innerHTML = '<p class="map-msg">Mappa non disponibile: questo browser non supporta WebGL o lo ha disattivato. Il pannello e le schede funzionano comunque.</p>';
    return;
  }
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'top-right');
  map.addControl(new maplibregl.ScaleControl({unit: 'metric'}), 'bottom-right');
  map.on('load', () => {
    if (summary.basemap) {
      map.addSource('basemap', {type: 'image', url: areaUrl(summary.basemap.url), coordinates: summary.basemap.coordinates});
      map.addLayer({id: 'basemap', type: 'raster', source: 'basemap', paint: {'raster-fade-duration': 0}});
    }
    if (summary.tiles) {  // sharper tiles over the overview image; tile URLs must be absolute
      const base = location.href.split('#')[0].replace(/[^/]*$/, '');
      map.addSource('tiles', {type: 'raster', tiles: [base + areaUrl(summary.tiles.url)], tileSize: 256,
        minzoom: summary.tiles.minzoom, maxzoom: summary.tiles.maxzoom, bounds: bbox(shared.boundary).flat()});
      map.addLayer({id: 'tiles', type: 'raster', source: 'tiles', paint: {'raster-fade-duration': 150}});
    }
    for (const [id, data] of Object.entries(shared)) if (id !== 'places') map.addSource(id, {type: 'geojson', data});
    for (const id of ['links', 'corridors', 'bands', 'pinch', 'all']) map.addSource(id, {type: 'geojson', data: EMPTY});
    const add = layer => map.addLayer(layer);
    add({id: 'protected-fill', type: 'fill', source: 'protected', paint: {'fill-color': '#3d6b2a', 'fill-opacity': 0.06}});
    add({id: 'protected-line', type: 'line', source: 'protected', paint: {'line-color': '#3d6b2a', 'line-width': 1.2, 'line-dasharray': [3, 2], 'line-opacity': 0.7}});
    add({id: 'natura-fill', type: 'fill', source: 'natura2000', paint: {'fill-color': '#6b4fa0', 'fill-opacity': 0.08}});
    add({id: 'natura-line', type: 'line', source: 'natura2000', paint: {'line-color': '#6b4fa0', 'line-width': 1.2, 'line-opacity': 0.8}});
    add({id: 'rivers', type: 'line', source: 'rivers', paint: {'line-color': '#3f7fb5', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.8, 13, 2.5]}});
    add({id: 'railways', type: 'line', source: 'railways', paint: {'line-color': '#3a3a3a', 'line-width': 1.2, 'line-dasharray': [4, 2]}});
    add({id: 'roads-minor', type: 'line', source: 'roads', filter: ['in', ['get', 'highway'], ['literal', ['primary', 'secondary']]],
      paint: {'line-color': '#ffffff', 'line-opacity': 0.85, 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.5, 13, 2.5]}});
    add({id: 'roads-major', type: 'line', source: 'roads', filter: ['in', ['get', 'highway'], ['literal', ['motorway', 'trunk']]],
      paint: {'line-color': '#e08a3c', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 1.5, 13, 4]}});
    add({id: 'comuni', type: 'line', source: 'municipalities', minzoom: 10, paint: {'line-color': '#5b665e', 'line-width': 0.7, 'line-opacity': 0.6}});
    add({id: 'patches', type: 'fill', source: 'patches', paint: {'fill-color': '#1f5c35', 'fill-opacity': 0.26}});
    add({id: 'comune-fill', type: 'fill', source: 'municipalities', filter: ['==', ['get', 'name'], ''], paint: {'fill-color': '#ffd23f', 'fill-opacity': 0.12}});
    add({id: 'comune-line', type: 'line', source: 'municipalities', filter: ['==', ['get', 'name'], ''], paint: {'line-color': '#1d2620', 'line-width': 2.5}});
    add({id: 'boundary', type: 'line', source: 'boundary', paint: {'line-color': '#1d2620', 'line-width': 1.8, 'line-dasharray': [4, 2]}});
    add({id: 'links', type: 'line', source: 'links', layout: {'line-cap': 'round'},
      paint: {'line-color': ['interpolate', ['linear'], ['get', 'shown_p'], 0, '#d8cdbb', 0.5, '#7f9a63', 1, '#164a2a'],
        'line-width': ['interpolate', ['linear'], ['get', 'shown_p'], 0, 1, 1, 4]}});
    add({id: 'bands', type: 'fill', source: 'bands', paint: {'fill-color': BRICK, 'fill-opacity': 0.16}});
    add({id: 'band-active', type: 'fill', source: 'bands', filter: ['==', ['get', 'rank'], -1], paint: {'fill-color': '#ffd23f', 'fill-opacity': 0.45}});
    add({id: 'corridor-active', type: 'line', source: 'corridors', filter: ['==', ['get', 'idx'], -1],
      layout: {'line-cap': 'round'}, paint: {'line-color': '#ffd23f', 'line-width': 14, 'line-opacity': 0.9}});
    add({id: 'corridors-casing', type: 'line', source: 'corridors', layout: {'line-cap': 'round'},
      paint: {'line-color': '#ffffff', 'line-width': ['case', ['==', ['get', 'rank'], null], 4, 8]}});
    add({id: 'corridors', type: 'line', source: 'corridors', layout: {'line-cap': 'round'},
      paint: {'line-color': GREY, 'line-width': ['case', ['==', ['get', 'rank'], null], 2, 5]}});
    add({id: 'corridors-hit', type: 'line', source: 'corridors', paint: {'line-color': '#000', 'line-opacity': 0, 'line-width': 18}});
    add({id: 'pinch', type: 'circle', source: 'pinch', paint: {'circle-radius': 6, 'circle-color': '#1d2620', 'circle-stroke-color': '#ffd23f', 'circle-stroke-width': 2.5}});
    add({id: 'all-casing', type: 'line', source: 'all', layout: {'line-cap': 'round', visibility: 'none'},
      paint: {'line-color': '#ffffff', 'line-width': ['+', 4, ['*', 2, ['get', 'n']]]}});
    add({id: 'all', type: 'line', source: 'all', layout: {'line-cap': 'round', visibility: 'none'},
      paint: {'line-color': ['get', 'color'], 'line-width': ['+', 1, ['*', 2, ['get', 'n']]]}});
    map.addSource('sim', {type: 'geojson', data: EMPTY});
    add({id: 'sim-line', type: 'line', source: 'sim', filter: ['==', ['geometry-type'], 'LineString'], paint: {'line-color': '#1d2620', 'line-width': 4, 'line-dasharray': [1.5, 1]}});
    add({id: 'sim-points', type: 'circle', source: 'sim', filter: ['==', ['geometry-type'], 'Point'], paint: {'circle-radius': 6, 'circle-color': '#ffd23f', 'circle-stroke-color': '#1d2620', 'circle-stroke-width': 2}});
    map.on('click', e => { simClick(e); });
    map.on('click', 'corridors-hit', e => { if (!sim) select(e.features[0].properties.idx); });
    map.on('click', 'all', e => go(e.features[0].properties.profile, e.features[0].properties.rank));
    for (const id of ['corridors-hit', 'all']) {
      map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
      map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
    }
    addPlaces();
    mapReady = true;
    if (comune) setComune(comune);
    if (key === ALL) showAll(); else if (corridors) showProfileOnMap();
  });
}

function showProfileOnMap() {
  ['links', 'corridors', 'corridors-casing', 'corridors-hit', 'corridor-active', 'bands', 'band-active', 'pinch'].forEach(id => {
    const box = document.querySelector(`.legend input[data-layer=${id === 'links' ? 'links' : 'corridors'}]`);
    map.setLayoutProperty(id, 'visibility', box.checked ? 'visible' : 'none');
  });
  ['all-casing', 'all'].forEach(id => map.setLayoutProperty(id, 'visibility', 'none'));
  map.getSource('corridors').setData(corridors);
  map.getSource('bands').setData(bands);
  map.setFilter('patches', ['>=', ['get', 'area_ha'], summary.profiles[key].min_patch_ha]);
  showBudgetOnMap();
}

function showBudgetOnMap() {
  if (key === ALL || !corridors) return;
  map.setPaintProperty('corridors', 'line-color', ['case', ['<=', ['coalesce', ['get', 'rank'], 1e9], budgetK], BRICK, GREY]);
  map.setFilter('bands', ['<=', ['get', 'rank'], budgetK]);
  map.getSource('pinch').setData({type: 'FeatureCollection', features: ranked.slice(0, budgetK)
    .filter(f => f.properties.narrowest)
    .map(f => ({type: 'Feature', properties: {rank: f.properties.rank}, geometry: {type: 'Point', coordinates: [f.properties.narrowest.lon, f.properties.narrowest.lat]}}))});
  showLinks();
  clearRankMarkers();
  const visible = document.querySelector('.legend input[data-layer=corridors]').checked;
  rankMarkers = ranked.slice(0, budgetK).map(f => {
    const coords = f.geometry.coordinates;
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'rank-marker';
    el.textContent = f.properties.rank;
    el.setAttribute('aria-label', `Corridoio ${f.properties.rank}: ${title(f.properties)}`);
    el.hidden = !visible;
    el.addEventListener('click', e => { e.stopPropagation(); select(f.properties.idx); });
    return new maplibregl.Marker({element: el}).setLngLat(coords[Math.floor(coords.length / 2)]).addTo(map);
  });
  highlight();
}

function clearRankMarkers() {
  rankMarkers.forEach(m => m.remove());
  rankMarkers = [];
}

function showLinks() {
  if (!links || key === ALL) return;
  const theta = Math.LN2 / summary.profiles[key].median_dispersal_m;
  const improved = new Map(after ? ranked.slice(0, budgetK).map(f => [`${f.properties.a}-${f.properties.b}`, Math.exp(-theta * f.properties.d_new)]) : []);
  map.getSource('links').setData({type: 'FeatureCollection', features: links.features.map(f => {
    const p = improved.get(`${f.properties.a}-${f.properties.b}`) ?? f.properties.p;
    return {...f, properties: {...f.properties, shown_p: p}};
  })});
}

function highlight() {
  const c = active != null && key !== ALL ? corridors.features[active].properties : null;
  map.setFilter('corridor-active', ['==', ['get', 'idx'], c ? c.idx : -1]);
  map.setFilter('band-active', ['==', ['get', 'rank'], c?.rank ?? -1]);
  rankMarkers.forEach(m => m.getElement().classList.toggle('active', c != null && m.getElement().textContent === String(c.rank)));
}

function addPlaces() {
  const order = {city: 0, town: 1, village: 2};
  const markers = shared.places.features.filter(f => f.properties.name && f.geometry)
    .sort((a, b) => order[a.properties.place] - order[b.properties.place])
    .map(f => {
      const el = document.createElement('div');
      el.className = `place ${f.properties.place}`;
      el.textContent = f.properties.name;
      return {kind: f.properties.place, marker: new maplibregl.Marker({element: el}).setLngLat(f.geometry.coordinates).addTo(map)};
    });
  const minZoom = {city: 0, town: 9, village: 11};
  const update = () => {
    const z = map.getZoom();
    markers.forEach(({kind, marker}) => { marker.getElement().style.display = z >= (minZoom[kind] ?? 11) ? '' : 'none'; });
  };
  map.on('zoomend', update);
  update();
}

function bbox(geojson) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  const walk = c => {
    if (typeof c[0] === 'number') { w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]); }
    else c.forEach(walk);
  };
  const geoms = geojson.features ? geojson.features.map(f => f.geometry) : [geojson];
  geoms.filter(Boolean).forEach(g => walk(g.coordinates));
  return [[w, s], [e, n]];
}
}

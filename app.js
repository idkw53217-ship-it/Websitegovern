// PROJECT TRACE - Main Application JavaScript
/*
╔═══════════════════════════════════════════════════════════════════════════════╗
║ PROJECT TRACE - Web UI (app.js)                                              ║
║                                                                              ║
║ ARCHITECTURE:                                                                ║
║   WebSocket (ws://localhost:8765) ──▶ [this script] ──▶ DOM updates          ║
║   HTTP API  (http://localhost:8000/api) ──▶ device list, health             ║
║                                                                              ║
║ STATE OBJECT (S):                                                            ║
║   S.project     - Project metadata (name, location, contractor, etc.)       ║
║   S.cam         - Camera configuration                                       ║
║   S.ui          - UI preferences (compact mode)                              ║
║   S.sensors     - Device registry {device_id: {online, ip, rssi, heap...}}  ║
║   S.events      - All historical events (max 500)                           ║
║   S.liveRecs    - Current live feed for UI display                          ║
║   S.approved    - BOQ approved materials                                     ║
║   S.obs         - CCTV observations                                          ║
║   S.timeline    - Timeline events                                            ║
║                                                                              ║
║ KEY ENTRY POINTS:                                                            ║
║   - init()              - DOMContentLoaded, loads state, starts WS          ║
║   - connectWS()         - WebSocket connection lifecycle                    ║
║   - handleWSMessage()   - Routes: ready, event, device_list, heartbeat      ║
║   - renderDashboard()   - Dashboard page renderer                           ║
║   - renderSensors()     - Sensors page renderer                             ║
║   - renderMaterials()   - Materials page renderer                           ║
║   - confirmClearFeed()  - 5-second countdown confirmation dialog            ║
║   - executeClearFeed()  - Clears S.liveRecs + S.events, re-renders          ║
║                                                                              ║
║ WEBSOCKET MESSAGE FORMAT (from Python):                                      ║
║   {type:"ready", firmware, version, timestamp, device_id, device_type}      ║
║   {type:"event", event_type:"OBJECT_DETECTED|OBJECT_LEFT", event_id,       ║
║    timestamp, device_id, device_type, material, weight_kg, distance_cm,     ║
║    simulated, present_ms}                                                    ║
║   {type:"device_list"|"heartbeat", devices:{...}}                           ║
║                                                                              ║
║ PORT CONFIG (MUST MATCH Python):                                             ║
║   WS_URL = 'ws://localhost:8765'                                            ║
║   HTTP_API = 'http://localhost:8000/api'                                    ║
╚═══════════════════════════════════════════════════════════════════════════════╝
*/
const $ = (s, e = document) => e.querySelector(s);
const $$ = (s, e = document) => Array.from(e.querySelectorAll(s));
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtDateTime = ms => { const d = new Date(ms); return d.toLocaleString([], {dateStyle:'short',timeStyle:'medium'}); };
const fmtDuration = s => { s = Math.max(0, s); return s < 60 ? s.toFixed(1)+'s' : Math.floor(s/60)+'m '+Math.round(s%60)+'s'; };

const STATE_KEY = 'projectTrace.v3';
let S = {
  project: {name:"Barangay Public School Building, Phase 1",location:"Sample Municipality, Sample Province",contractor:"Sample Builders Corp.",duration:"180 calendar days",status:"Ongoing",monitoring:"Active: prerecorded footage review"},
  cam: {id:"CAM-01",name:"Storage and Walkway Camera",loc:"Site perimeter (demo)",src:"Prerecorded CCTV file",streamPort:81},
  ui: {compact:false},
  sensors: {},
  events: [],
  liveRecs: [],
  approved: [
    {id:"m1",name:"Cement",qty:500,unit:"bags",spec:"Portland cement, 40 kg bag",ref:"BOQ Item 101",link:""},
    {id:"m2",name:"Reinforcing Steel Bars",qty:200,unit:"pieces",spec:"12 mm deformed bars",ref:"BOQ Item 102",link:""},
    {id:"m3",name:"Sand",qty:20,unit:"m3",spec:"Washed sand",ref:"BOQ Item 103",link:""},
    {id:"m4",name:"Gravel",qty:15,unit:"m3",spec:"3/4 in. gravel",ref:"BOQ Item 104",link:""}
  ],
  obs: [
    {id:"o1",desc:"Bagged construction material -- type unconfirmed",qty:"Several stacks",t:55,cam:"CAM-01",conf:"Low: identity unconfirmed",cls:"NEEDS VERIFICATION",insp:"Pending",identity:"",rem:"",date:""},
    {id:"o2",desc:"White-wrapped bundles -- contents unconfirmed",qty:"Several bundles",t:60,cam:"CAM-01",conf:"Low: contents unconfirmed",cls:"NEEDS VERIFICATION",insp:"Pending",identity:"",rem:"",date:""},
    {id:"o3",desc:"Long construction pieces -- material type unconfirmed",qty:"Multiple pieces",t:60,cam:"CAM-01",conf:"Low: material unconfirmed",cls:"NEEDS VERIFICATION",insp:"Pending",identity:"",rem:"",date:""},
    {id:"o4",desc:"Wooden pallets or timber -- visually observed",qty:"Multiple stacks",t:60,cam:"CAM-01",conf:"Medium",cls:"OBSERVED",insp:"Pending",identity:"",rem:"",date:""},
    {id:"o5",desc:"Orange-wrapped packages -- contents unconfirmed",qty:"Several packages",t:60,cam:"CAM-01",conf:"Low: contents unconfirmed",cls:"NEEDS VERIFICATION",insp:"Pending",identity:"",rem:"",date:""}
  ],
  timeline: [
    {id:"e1",t:6,cat:"Personnel",desc:"One construction personnel detection",obs:"One person visible in frame",status:"Logged",ppl:1,mat:[]},
    {id:"e2",t:25,cat:"Personnel",desc:"Two personnel detected in the walkway",obs:"Two people visible in the walkway",status:"Logged",ppl:2,mat:[]},
    {id:"e3",t:30,cat:"Personnel",desc:"Personnel movement detected",obs:"Movement of personnel in frame",status:"Logged",ppl:null,mat:[]},
    {id:"e4",t:47,cat:"Personnel",desc:"Personnel leave the camera's field of view",obs:"No personnel visible after this point",status:"Logged",ppl:0,mat:[]},
    {id:"e5",t:55,cat:"Material",desc:"Construction material storage area observed",obs:"Storage area with bagged materials in view",status:"Verification required",ppl:null,mat:["o1"]},
    {id:"e6",t:60,cat:"Material",desc:"Multiple material stacks visually observed",obs:"Several stacks, bundles and pieces; identities unconfirmed",status:"Verification required",ppl:null,mat:["o2","o3","o4","o5"]},
    {id:"e7",t:65,cat:"Personnel",desc:"Personnel detected near storage area",obs:"Personnel visible near the storage area",status:"Logged",ppl:null,mat:[]},
    {id:"e8",t:75,cat:"Site",desc:"Building exterior and construction area observed",obs:"Building exterior and surrounding construction area in view",status:"Logged",ppl:null,mat:[]}
  ]
};

// Guard flag: prevents re-entrant rendering loops that cause UI flicker
let _rendering = false;

let page = 'dashboard';
let ws = null;
let wsReconnectTimer = null;
const WS_URL = 'ws://localhost:8765';
const HTTP_API = 'http://localhost:8000/api';

const IC = {
  dashboard: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/></svg>',
  sensors: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="17" r="1.6"/><path d="M8.5 13.5a5 5 0 0 1 7 0M5.5 10.5a9 9 0 0 1 13 0M2.5 7.5a13 13 0 0 1 19 0"/></svg>',
  materials: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/></svg>',
  settings: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>',
  detection: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/></svg>',
  cleared: '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 6L9 17l-5-5"/></svg>',
  about: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>'
};

const PAGES = {
  dashboard: ['Dashboard','dashboard','Monitoring Overview','Real-time sensor feed and project summary'],
  sensors: ['Sensors','sensors','Sensor Devices','Manage ESP32/ESP8266/Arduino sensors'],
  materials: ['Materials','materials','Material Compliance','BOQ vs sensor detections vs CCTV observations'],
  settings: ['Settings','settings','Project Settings','Project, camera, and interface configuration'],
  about: ['About TRACE','about','About PROJECT TRACE','Transparent Reporting and Assessment of Construction Execution']
};

function load() {
  try {
    const j = JSON.parse(localStorage.getItem(STATE_KEY));
    if (j && j.project && j.cam && j.ui) {
      S = {...S, ...j, ui: {...S.ui, ...(j.ui||{})}, sensors: {...S.sensors, ...(j.sensors||{})}};
    }
  } catch(e) {}
  applyUI();
}

function save() {
  try { localStorage.setItem(STATE_KEY, JSON.stringify(S)); } catch(e) {}
}

function applyUI() {
  document.body.classList.toggle('compact', S.ui.compact);
  $('#setCompact').checked = S.ui.compact;
  $('#setProjectName').value = S.project.name;
  $('#setLocation').value = S.project.location;
  $('#setContractor').value = S.project.contractor;
  $('#setDuration').value = S.project.duration;
  $('#setStatus').value = S.project.status;
  $('#setMonitoring').value = S.project.monitoring;
  $('#setCamId').value = S.cam.id;
  $('#setCamName').value = S.cam.name;
  $('#setCamLoc').value = S.cam.loc;
  $('#setCamSrc').value = S.cam.src;
  $('#setCamStreamPort').value = S.cam.streamPort || 81;
  
  if ($('#camSourceDisplay')) {
    $('#camSourceDisplay').textContent = S.cam.src + ' (' + S.cam.name + ')';
  }
}

function renderNav() {
  $('#nav').innerHTML = Object.entries(PAGES).map(([k, p]) =>
    '<button class="nav-btn ' + (k===page?'active':'') + '" data-page="' + k + '">' + IC[k] + '<span class="nav-label">' + p[0] + '</span></button>'
  ).join('');
  $$('.nav-btn').forEach(b => b.onclick = () => goPage(b.dataset.page));
}

function goPage(k) {
  page = k;
  $$('.page').forEach(p => p.hidden = true);
  $('#page-' + k).hidden = false;
  $('#pageTitle').textContent = PAGES[k][2];
  $('#pageSubtitle').textContent = PAGES[k][3];
  $$('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.page === k));
  renderPage(k);
  window.scrollTo(0, 0);
  $('#sidebar').classList.remove('open');
}

function renderPage(k) {
  switch(k) {
    case 'dashboard': renderDashboard(); break;
    case 'sensors': renderSensors(); break;
    case 'materials': renderMaterials(); break;
    case 'settings': break;
    case 'about': break;
  }
  updateSidebarDevices();
}

function renderDashboard() {
  const detections = S.events.filter(e => e.event_type === 'OBJECT_DETECTED').length;
  const presentNow = S.liveRecs.filter(r => r.status === 'Present' && r.event_type === 'OBJECT_DETECTED').length;
  const devicesOnline = Object.values(S.sensors).filter(d => d.online).length;
  const totalDevices = Object.keys(S.sensors).length;
  
  $('#dashboardStats').innerHTML = '<div class="stat-card"><div class="label">Total Detections</div><div class="value">' + detections + '</div></div><div class="stat-card"><div class="label">Present Now</div><div class="value">' + presentNow + '<span class="unit">' + (presentNow?'\u2022':'') + '</span></div></div><div class="stat-card"><div class="label">Events in Feed</div><div class="value">' + S.liveRecs.filter(r => r.event_type === 'OBJECT_DETECTED').length + '</div></div><div class="stat-card"><div class="label">Devices Online</div><div class="value">' + devicesOnline + ' / ' + totalDevices + '</div></div>';
  $('#projectMeta').textContent = S.project.name + ' \u00b7 ' + S.cam.id + ' \u00b7 ' + S.project.status;
  
  // Filter out cleared events - only show detections in recent table
  const recent = [...S.events].filter(e => e.event_type === 'OBJECT_DETECTED').reverse().slice(0, 10);
  if (recent.length) {
    $('#recentEmpty').style.display = 'none';
    $('#recentTableBody').innerHTML = recent.map(e => '<tr><td class="mono">' + fmtDateTime(e.received_at) + '</td><td><span class="badge ' + (e.device_type==='arduino'?'info':e.device_type==='esp32'?'violet':'muted') + '">' + esc(e.device_id||'Unknown') + '</span></td><td><span class="badge ok">' + esc(e.event_type) + '</span></td><td class="mono">' + (e.distance_cm?.toFixed(1)??'--') + ' cm</td><td>' + esc(e.material??'--') + '</td><td class="mono">' + (e.weight_kg?.toFixed(3)??'--') + ' kg</td></tr>').join('');
  } else {
    $('#recentEmpty').style.display = 'block';
    $('#recentTableBody').innerHTML = '';
  }
  renderLiveFeed();
}

function renderLiveFeed() {
  const feed = $('#liveFeed');
  // Use S.events (full history) instead of S.liveRecs (current state)
  // this ensures detections stay in the feed even after object leaves
  const detections = [...S.events].filter(e => e.event_type === 'OBJECT_DETECTED').reverse().slice(0, 5);
  
  if (!detections.length) {
    feed.innerHTML = '<div class="empty-state" style="padding:24px"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/><path d="M12 7v5l4 2"/></svg><p>No detections yet. Wave your hand in front of the sensor.</p></div>';
    return;
  }
  
  feed.innerHTML = detections.map(r => 
    '<div class="live-event detection"><div class="icon">' + IC.detection + '</div>' +
    '<div class="content"><div class="header"><span class="time">' + fmtDateTime(r.received_at) + '</span>' +
    '<span class="type">DETECTION</span>' +
    '<span class="badge ' + (r.device_type==='arduino'?'info':r.device_type==='esp32'?'violet':'muted') + '">' + esc(r.device_id) + '</span></div>' +
    '<div class="desc">' + esc(r.material?'Material: '+r.material:'Object detected') + '</div>' +
    '<div class="meta">' + 
    (r.distance_cm?'<span>\uD83D\uDCCF '+r.distance_cm.toFixed(1)+' cm</span>':'') + 
    (r.weight_kg?'<span>\u2696 '+r.weight_kg.toFixed(3)+' kg</span>':'') + 
    '</div></div></div>'
  ).join('');
}

function renderSensors() {
  const grid = $('#deviceGrid');
  const devices = Object.entries(S.sensors);
  if (!devices.length) {
    grid.innerHTML = '<div class="empty-state" style="padding:32px;grid-column:1/-1"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg><p>No devices registered yet. ESP32/ESP8266 devices will appear here when they send their first heartbeat.</p></div>';
    return;
  }
  grid.innerHTML = devices.map(([id,d]) => '<div class="device-card"><div class="device-card-header"><span class="device-card-name">' + esc(id) + '</span><span class="device-card-status ' + (d.online?'online':'') + '"><span class="dot"></span><span>' + (d.online?'Online':'Offline') + '</span></span></div><div class="device-card-meta"><span>IP: ' + (d.ip||'--') + '</span><span>Events: ' + (d.events_sent||0) + '</span><span>RSSI: ' + (d.rssi??'--') + ' dBm</span><span>Heap: ' + (d.free_heap?(d.free_heap/1024).toFixed(1)+' KB':'--') + '</span><span>FW: ' + (d.firmware||'--') + ' v' + (d.version||'--') + '</span><span>Last seen: ' + (d.last_seen?fmtDateTime(new Date(d.last_seen).getTime()):'Never') + '</span></div><div class="device-card-actions"><button class="btn sm" onclick="viewDevice(\'' + esc(id) + '\')"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>Details</button></div></div>').join('');
  renderSensorLiveFeed();
}

function renderSensorLiveFeed() {
  const feed = $('#sensorLiveFeed');
  // Filter out cleared events - only show detections
  const live = [...S.liveRecs].filter(r => r.event_type === 'OBJECT_DETECTED').reverse().slice(0, 30);
  if (!live.length) {
    feed.innerHTML = '<div class="empty-state" style="padding:24px"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg><p>No live events. Connect to WebSocket and wait for sensor detections.</p></div>';
    return;
  }
  feed.innerHTML = live.map(r => '<div class="live-event detection"><div class="icon">' + IC.detection + '</div><div class="content"><div class="header"><span class="time">' + fmtDateTime(r.received_at) + '</span><span class="type">' + esc(r.event_type) + '</span><span class="badge ' + (r.device_type==='arduino'?'info':r.device_type==='esp32'?'violet':'muted') + '">' + esc(r.device_id) + '</span></div><div class="desc">' + esc(r.material?'Material: '+r.material:'Object detected') + '</div><div class="meta">' + (r.distance_cm?'<span>\uD83D\uDCCF '+r.distance_cm.toFixed(1)+' cm</span>':'') + (r.weight_kg?'<span>\u2696 '+r.weight_kg.toFixed(3)+' kg</span>':'') + '</div></div></div>').join('');
}

function renderMaterials() {
  const approvedBody = $('#approvedTableBody');
  if (S.approved.length) {
    $('#approvedEmpty').style.display = 'none';
    approvedBody.innerHTML = S.approved.map(m => {
      const linked = S.obs.find(o => o.id === m.link);
      return '<tr><td class="mono">' + esc(m.ref) + '</td><td><strong>' + esc(m.name) + '</strong></td><td class="mono">' + esc(m.qty) + ' ' + esc(m.unit) + '</td><td>' + esc(m.unit) + '</td><td>' + esc(m.spec) + '</td><td>' + (linked?'<span class="badge info">' + esc(linked.desc.split(' -- ')[0]) + '</span>':'<span class="badge muted">Not linked</span>') + '</td></tr>';
    }).join('');
  } else {
    $('#approvedEmpty').style.display = 'block';
    approvedBody.innerHTML = '';
  }
  const sensorBody = $('#sensorMaterialsTableBody');
  const sensorEvents = S.events.filter(e => e.event_type === 'OBJECT_DETECTED').reverse().slice(0, 50);
  if (sensorEvents.length) {
    $('#sensorMaterialsEmpty').style.display = 'none';
    sensorBody.innerHTML = sensorEvents.map(e => '<tr><td class="mono">' + fmtDateTime(e.received_at) + '</td><td><span class="badge ' + (e.device_type==='arduino'?'info':e.device_type==='esp32'?'violet':'muted') + '">' + esc(e.device_id) + '</span></td><td><span class="badge ok">' + esc(e.event_type) + '</span></td><td class="mono">' + (e.distance_cm?.toFixed(1)??'--') + '</td><td><span class="badge warn">' + esc(e.material??'--') + '</span></td><td class="mono">' + (e.weight_kg?.toFixed(3)??'--') + '</td><td><span class="badge ' + (e.status==='Present'?'warn':'ok') + '">' + esc(e.status||'Present') + '</span></td></tr>').join('');
  } else {
    $('#sensorMaterialsEmpty').style.display = 'block';
    sensorBody.innerHTML = '';
  }
  const verifyBody = $('#verifyTableBody');
  const needsVerify = S.obs.filter(o => o.cls === 'NEEDS VERIFICATION' && o.insp !== 'Rejected Observation');
  verifyBody.innerHTML = needsVerify.length ? needsVerify.map(o => '<tr><td><strong>' + esc(o.desc.split(' -- ')[0]) + '</strong></td><td>' + esc(o.conf) + '</td><td>On-site inspection required to confirm identity and quantity</td></tr>').join('') : '<tr><td colspan="3" class="muted" style="text-align:center;padding:20px">All observations verified or no pending items</td></tr>';
}

function updateSidebarDevices() {
  const container = $('#deviceStatus');
  const devices = Object.entries(S.sensors);
  if (!devices.length) {
    container.innerHTML = '<div class="empty-state" style="padding:12px"><p style="margin:0;font-size:11px">No devices connected yet</p></div>';
    return;
  }
  container.innerHTML = devices.map(([id,d]) => '<div class="device-row"><span class="device-indicator ' + (d.online?'online':'') + '"></span><div class="device-info"><span class="device-name">' + esc(id) + '</span><span class="device-meta">' + (d.online?'\u2022 Online':'\u25CB Offline') + ' \u00b7 ' + (d.events_sent||0) + ' events \u00b7 ' + (d.rssi??'--') + ' dBm</span></div></div>').join('');
}

function connectWS() {
  if (ws && ws.readyState === WebSocket.OPEN) return;
  ws = new WebSocket(WS_URL);
  ws.onopen = () => { updateWSStatus(true); console.log('[WS] Connected to', WS_URL); };
  ws.onmessage = (event) => {
    try { const msg = JSON.parse(event.data); handleWSMessage(msg); }
    catch(e) { console.warn('[WS] Invalid message:', event.data); }
  };
  ws.onclose = () => { updateWSStatus(false); console.log('[WS] Disconnected'); scheduleWSReconnect(); };
  ws.onerror = (err) => console.error('[WS] Error:', err);
}

function disconnectWS() {
  if (ws) { ws.close(); ws = null; }
  if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
  updateWSStatus(false);
  S.liveRecs = [];
  renderPage(page);
}

function scheduleWSReconnect() {
  if (wsReconnectTimer) return;
  wsReconnectTimer = setTimeout(() => { wsReconnectTimer = null; if (!ws || ws.readyState !== WebSocket.OPEN) connectWS(); }, 3000);
}

function updateWSStatus(connected) {
  const pill = $('#wsStatus');
  pill.classList.toggle('live', connected);
  pill.classList.toggle('warning', !connected);
  pill.querySelector('.dot').style.background = connected ? 'var(--green)' : 'var(--slate)';
  pill.querySelector('span:last-child').textContent = connected ? 'Live' : 'Disconnected';
  $('#wsConnectBtn').hidden = connected;
  $('#wsDisconnectBtn').hidden = !connected;
  $('#noWsAlert').style.display = connected ? 'none' : 'flex';
  renderPage(page);
}

function handleWSMessage(msg) {
  // Auto-register device as online if we see activity from it
  if (msg.device_id) {
    if (!S.sensors[msg.device_id]) {
      S.sensors[msg.device_id] = { online: true, last_seen: new Date().toISOString(), device_type: msg.device_type || 'arduino' };
    } else {
      S.sensors[msg.device_id].online = true;
      S.sensors[msg.device_id].last_seen = new Date().toISOString();
      if (msg.device_type) S.sensors[msg.device_id].device_type = msg.device_type;
    }
  }

  if (msg.type === 'ready') {
    S.liveRecs = [];
    console.log('[WS] Arduino ready:', msg.firmware, msg.version);
  } else if (msg.type === 'event') {
    const existingIdx = S.liveRecs.findIndex(r => r.id === msg.event_id);
    const record = {
      id: msg.event_id,
      device_id: msg.device_id || 'unknown',
      device_type: msg.device_type || 'arduino',
      event_type: msg.event_type,
      seq: msg.event_id,
      distance_cm: msg.distance_cm,
      material: msg.material,
      weight_kg: msg.weight_kg,
      simulated: msg.simulated ?? true,
      present_ms: msg.present_ms,
      status: msg.event_type === 'OBJECT_DETECTED' ? 'Present' : 'Exited',
      received_at: msg.timestamp || new Date().toISOString()
    };
    if (existingIdx >= 0) S.liveRecs[existingIdx] = record;
    else S.liveRecs.push(record);
    S.liveRecs.sort((a,b) => a.id - b.id);
    S.events.push({...record});
    if (S.events.length > 500) S.events = S.events.slice(-500);
    renderPage(page);
  } else if (msg.type === 'device_list' || msg.type === 'heartbeat') {
    if (msg.devices) {
      Object.entries(msg.devices).forEach(([id,d]) => { S.sensors[id] = {...d, online: true, last_seen: new Date().toISOString()}; });
    } else if (msg.device_id) {
      S.sensors[msg.device_id] = {...S.sensors[msg.device_id], ...msg, online: true, last_seen: new Date().toISOString()};
    }
    updateSidebarDevices();
    renderPage(page);
    autoDetectCamera(); // Update camera view whenever device list changes
  }
}

// Camera source state: 'live' or 'recorded'
let currentCamSource = 'recorded'; // default to recorded since no ESP32-CAM

function switchCamSource(source) {
  currentCamSource = source;
  
  // Update tab buttons
  $$('.cam-tab-btn').forEach(btn => {
    const isActive = btn.dataset.source === source;
    btn.style.background = isActive ? 'var(--meas)' : 'none';
    btn.style.color = isActive ? '#04221e' : 'var(--dim)';
  });
  
  // Update display based on source
  const streamImg = $('#esp32Stream');
  const recordedVideo = $('#recordedVideo');
  const placeholder = $('#camPlaceholder');
  const badge = $('#camStatusBadge');
  
  // Hide all first
  streamImg.style.display = 'none';
  recordedVideo.style.display = 'none';
  recordedVideo.pause();
  placeholder.style.display = 'none';
  
  if (source === 'live') {
    // Try to show live ESP32-CAM stream
    const esp32Cam = Object.keys(S.sensors).find(id => id.includes('ESP32'));
    if (esp32Cam) {
      updateCameraStream(esp32Cam);
    } else {
      // No ESP32-CAM found, show placeholder
      placeholder.style.display = 'flex';
      badge.textContent = 'No ESP32-CAM';
      badge.className = 'badge warn';
    }
  } else if (source === 'recorded') {
    // Show recorded video
    recordedVideo.style.display = 'block';
    recordedVideo.currentTime = 0;
    recordedVideo.play().catch(() => {}); // Autoplay may be blocked
    badge.textContent = 'Recorded';
    badge.className = 'badge info';
  }
}

function updateCameraStream(sensorId) {
  const sensor = S.sensors[sensorId];
  const streamImg = $('#esp32Stream');
  const placeholder = $('#camPlaceholder');
  const badge = $('#camStatusBadge');
  const recordedVideo = $('#recordedVideo');
  
  // Only update live stream if currently viewing live
  if (currentCamSource !== 'live') return;
  
  if (sensor && sensor.ip && sensor.device_type === 'esp32') {
    // Use configurable stream port from camera settings (default 81)
    const streamPort = S.cam.streamPort || 81;
    const streamUrl = `http://${sensor.ip}:${streamPort}/stream`;
    streamImg.src = streamUrl;
    streamImg.style.display = 'block';
    recordedVideo.style.display = 'none';
    recordedVideo.pause();
    placeholder.style.display = 'none';
    badge.textContent = 'Live';
    badge.className = 'badge ok';
  } else {
    streamImg.style.display = 'none';
    recordedVideo.style.display = 'none';
    placeholder.style.display = 'flex';
    badge.textContent = 'Offline';
    badge.className = 'badge bad';
  }
}

function autoDetectCamera() {
    const esp32Cam = Object.keys(S.sensors).find(id => id.includes('ESP32'));
    if (esp32Cam) updateCameraStream(esp32Cam);
}

async function refreshDevices() {
  try {
    const res = await fetch(HTTP_API + '/devices');
    const data = await res.json();
    if (data.devices) {
      Object.entries(data.devices).forEach(([id,d]) => { S.sensors[id] = {...d, online: true, last_seen: d.last_seen ? new Date(d.last_seen).getTime() : Date.now()}; });
      updateSidebarDevices();
      renderPage(page);
    }
  } catch(e) { console.error('[HTTP] Failed to fetch devices:', e); }
}

function viewDevice(id) {
  const d = S.sensors[id];
  if (!d) return;
  $('#dialogTitle').textContent = 'Device: ' + id;
  $('#dialogBody').innerHTML = '<div style="display:grid;gap:12px"><div><label>Status</label><div><span class="badge ' + (d.online?'ok':'bad') + '">' + (d.online?'Online':'Offline') + '</span></div></div><div><label>IP Address</label><div class="mono">' + esc(d.ip||'--') + '</div></div><div><label>Events Sent</label><div class="mono">' + (d.events_sent||0) + '</div></div><div><label>RSSI</label><div class="mono">' + (d.rssi??'--') + ' dBm</div></div><div><label>Free Heap</label><div class="mono">' + (d.free_heap?(d.free_heap/1024).toFixed(1)+' KB':'--') + '</div></div><div><label>Firmware</label><div>' + esc(d.firmware||'--') + ' v' + esc(d.version||'--') + '</div></div><div><label>Uptime</label><div class="mono">' + (d.uptime_ms?fmtDuration(d.uptime_ms/1000):'--') + '</div></div><div><label>Last Seen</label><div>' + (d.last_seen?fmtDateTime(new Date(d.last_seen).getTime()):'Never') + '</div></div></div>';
  $('#dialogConfirm').hidden = true;
  $('#dialog').classList.add('open');
}

function closeDialog() { $('#dialog').classList.remove('open'); }

let clearFeedCountdown = null;
let clearFeedTarget = null;

function confirmClearFeed(target) {
  clearFeedTarget = target; // 'dashboard' or 'sensors'
  $('#dialogTitle').textContent = 'Clear Live Feed?';
  $('#dialogBody').innerHTML = `
    <p style="margin-bottom:16px">This will permanently delete all <strong>live feed events</strong> and <strong>recent detections</strong> from the UI.</p>
    <p>CSV log file on disk will <strong>NOT</strong> be affected.</p>
    <div id="countdownDisplay" style="font-size:28px;font-weight:700;text-align:center;color:var(--bad);font-family:var(--mono);margin:16px 0">5</div>
    <p class="muted" style="text-align:center;font-size:12px">Click "Cancel" or wait 5 seconds to auto-cancel</p>
  `;
  $('#dialogConfirm').hidden = false;
  $('#dialogConfirm').textContent = 'Delete Now';
  $('#dialogConfirm').className = 'btn primary';
  $('#dialogConfirm').onclick = () => executeClearFeed();
  $('#dialog').classList.add('open');
  
  // Start 5-second countdown
  let seconds = 5;
  const countdownEl = $('#countdownDisplay');
  if (!countdownEl) return;
  clearFeedCountdown = setInterval(() => {
    seconds--;
    if (countdownEl) countdownEl.textContent = seconds;
    if (seconds <= 0) {
      clearInterval(clearFeedCountdown);
      closeDialog();
    }
  }, 1000);
}

function executeClearFeed() {
  clearInterval(clearFeedCountdown);
  closeDialog();
  
  // Clear live records and events
  S.liveRecs = [];
  S.events = [];
  
  // Re-render current page
  renderPage(page);
  
  // Show brief confirmation
  const msg = clearFeedTarget === 'dashboard' ? 'Dashboard feed cleared' : 'Sensor feed cleared';
  console.log('[UI]', msg);
}

function saveSettings() {
  S.project.name = $('#setProjectName').value;
  S.project.location = $('#setLocation').value;
  S.project.contractor = $('#setContractor').value;
  S.project.duration = $('#setDuration').value;
  S.project.status = $('#setStatus').value;
  S.project.monitoring = $('#setMonitoring').value;
  S.cam.id = $('#setCamId').value;
  S.cam.name = $('#setCamName').value;
  S.cam.loc = $('#setCamLoc').value;
  S.cam.src = $('#setCamSrc').value;
  S.cam.streamPort = parseInt($('#setCamStreamPort').value) || 81;
  save();
  renderDashboard();
  alert('Settings saved to browser storage.');
}

function resetSettings() {
  if (!confirm('Reset all settings to defaults?')) return;
  S.project = {name:"Barangay Public School Building, Phase 1",location:"Sample Municipality, Sample Province",contractor:"Sample Builders Corp.",duration:"180 calendar days",status:"Ongoing",monitoring:"Active: prerecorded footage review"};
  S.cam = {id:"CAM-01",name:"Storage and Walkway Camera",loc:"Site perimeter (demo)",src:"Prerecorded CCTV file",streamPort:81};
  save();
  applyUI();
  renderDashboard();
}

function toggleCompact() {
  S.ui.compact = $('#setCompact').checked;
  applyUI();
  save();
}

function exportCSV() {
  const rows = [['Section','Source','Time','Item','Detail','Status']];
  S.events.forEach(e => rows.push([e.event_type==='detection'?'Sensor Detection':'Sensor Exit','Sensor',fmtDateTime(e.received_at),e.device_id,'dist '+(e.distance_cm?.toFixed(1))+'cm'+(e.material?', mat '+e.material:'')+(e.weight_kg?', wt '+e.weight_kg.toFixed(3)+'kg':''),e.status]));
  S.obs.forEach(o => rows.push(['CCTV Observation','CCTV',o.t+'s',o.desc,o.qty+' | '+o.conf+' | '+(o.identity||'')+' | '+(o.rem||''),o.cls]));
  S.approved.forEach(m => rows.push(['BOQ Approved','BOQ','',m.name,m.qty+' '+m.unit+' ('+m.spec+')','Linked: '+(m.link?S.obs.find(x=>x.id===m.link)?.desc:'None')]));
  const csv = rows.map(r => r.map(c => '"'+String(c??'').replace(/"/g,'""')+'"').join(',')).join('\n');
  $('#dialogTitle').textContent = 'Export Report (CSV)';
  $('#dialogBody').innerHTML = '<textarea class="input" rows="12" readonly style="font-family:var(--font-mono);font-size:11px">' + esc(csv) + '</textarea>';
  $('#dialogConfirm').hidden = false;
  $('#dialogConfirm').onclick = () => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], {type:'text/csv'})); a.download = 'project_trace_report.csv'; a.click(); closeDialog(); };
  $('#dialog').classList.add('open');
}

function init() {
  load();
  renderNav();
  goPage('dashboard');
  // Initialize camera source to recorded (default)
  switchCamSource('recorded');
  setTimeout(connectWS, 500);
  setInterval(() => { if (ws?.readyState === WebSocket.OPEN) refreshDevices(); }, 30000);
}

document.addEventListener('DOMContentLoaded', init);
$('#menuToggle').onclick = () => {
  const isMobile = window.innerWidth <= 900;
  $('#sidebar').classList.toggle(isMobile ? 'open' : 'collapsed');
  $('#menuToggle').classList.toggle('collapsed');
};
document.addEventListener('click', e => { 
  if (!e.target.closest('#sidebar') && !e.target.closest('#menuToggle')) {
     // Close sidebar on mobile when clicking outside
     if (window.innerWidth <= 900) {
       $('#sidebar').classList.remove('open');
       $('#menuToggle').classList.remove('collapsed');
     }
  } 
});

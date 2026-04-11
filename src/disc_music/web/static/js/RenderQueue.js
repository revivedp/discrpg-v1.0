const socket = window.socket || io();
window.socket = socket;

const tracksEl = document.getElementById('tracks');
const repeatBtn = document.getElementById('repeat-btn');
const layerTargetEl = document.getElementById('layer-target');

const layerNowEls = {
  music: document.getElementById('layer-now-music'),
  amb1: document.getElementById('layer-now-amb1'),
  amb2: document.getElementById('layer-now-amb2'),
  sfx: document.getElementById('layer-now-sfx'),
};

const layerVolEls = {
  music: document.getElementById('layer-vol-music'),
  amb1: document.getElementById('layer-vol-amb1'),
  amb2: document.getElementById('layer-vol-amb2'),
  sfx: document.getElementById('layer-vol-sfx'),
};

const layerOutEls = {
  music: document.getElementById('layer-out-music'),
  amb1: document.getElementById('layer-out-amb1'),
  amb2: document.getElementById('layer-out-amb2'),
  sfx: document.getElementById('layer-out-sfx'),
};

const layerStopBtns = Array.from(document.querySelectorAll('.layer-btn.stop'));
const layerLoopBtns = Array.from(document.querySelectorAll('.layer-btn.loop'));

let addPending = false;
let addTimeout = null;
let latestItems = [];
let latestLayerState = null;

function clampPercent(v, fallback){
  const n = parseInt(v, 10);
  if(Number.isNaN(n)) return fallback;
  return Math.max(0, Math.min(100, n));
}

function getTargetLayer(){
  const v = (layerTargetEl && layerTargetEl.value) || 'music';
  return (v === 'music' || v === 'amb1' || v === 'amb2' || v === 'sfx') ? v : 'music';
}

function t(key, fallback){
  try{
    if(typeof window.__t === 'function') return window.__t(key) || fallback;
  }catch(e){}
  return fallback;
}

function createTrackItem(item){
  const li = document.createElement('li');
  li.dataset.id = item.id;
  const title = document.createElement('span');
  title.className = 'tracks-title';
  title.textContent = item.title;
  const actions = document.createElement('span');
  actions.className = 'q-actions';

  const playBtn = document.createElement('button');
  playBtn.type='button'; playBtn.className='tracks-btn play'; playBtn.title=t('tracks.playTitle', 'Play'); playBtn.textContent='▶';
  playBtn.addEventListener('click', e=>{
    e.stopPropagation();
    socket.emit('layer_play', { layer: getTargetLayer(), id: item.id });
  });

  const delBtn = document.createElement('button');
  delBtn.type='button'; delBtn.className='tracks-btn del'; delBtn.title=t('tracks.deleteTitle', 'Delete'); delBtn.textContent='✕';
  delBtn.addEventListener('click', e=>{
    e.stopPropagation();
    socket.emit('track_delete', { id: item.id });
  });

  actions.append(playBtn, delBtn);
  li.append(title, actions);
  return li;
}

function renderTracks(items){
  if(!tracksEl) return;
  latestItems = items || [];
  tracksEl.innerHTML = '';
  latestItems.forEach(it=>tracksEl.appendChild(createTrackItem(it)));
  if(addPending){
    enableAdd();
    addPending = false;
  }
}

function requestInitialState(){
  socket.emit('flask_request_tracks');
  socket.emit('request_layer_state');
}

socket.on('connect', requestInitialState);
socket.on('bot_tracks_update', data => renderTracks((data&&data.tracks)||[]));

function reflectLayerVolume(layer, v){
  const slider = layerVolEls[layer];
  const out = layerOutEls[layer];
  if(slider){ slider.value = v; }
  if(out){ out.textContent = v + '%'; }
}

function reflectLayerNow(layer, text){
  const el = layerNowEls[layer];
  if(el) el.textContent = text;
}

function applyLayerState(state){
  if(!state || typeof state !== 'object' || !state.layers) return;
  latestLayerState = state;
  const layers = state.layers;

  (['music','amb1','amb2','sfx']).forEach(layer=>{
    const st = layers[layer] || {};
    const vol = clampPercent(st.volume, layerVolEls[layer] ? layerVolEls[layer].value : 100);
    reflectLayerVolume(layer, vol);

    if(layer === 'sfx'){
      const rawCount = parseInt(st.count, 10);
      const count = Number.isNaN(rawCount) ? 0 : Math.max(0, rawCount);
      reflectLayerNow('sfx', st.playing ? ('(' + count + ')') : '—');
      return;
    }

    const title = st.playing ? (st.title || st.id || '—') : '—';
    reflectLayerNow(layer, title);
  });

  // Loop buttons (amb1/amb2)
  layerLoopBtns.forEach(btn=>{
    const layer = btn.dataset.layer;
    const st = layers[layer] || {};
    btn.classList.toggle('loop-active', !!st.loop);
  });
}

socket.on('layer_state', data=> applyLayerState(data));

// If we're already connected by the time this script loads, request immediately.
if(socket.connected) requestInitialState();

// Layer controls
const layerVolumeThrottle = {};
Object.entries(layerVolEls).forEach(([layer, slider])=>{
  const out = layerOutEls[layer];
  if(!slider || !out) return;
  slider.addEventListener('input', ()=>{
    const val = clampPercent(slider.value, 100);
    slider.value = val;
    out.textContent = val + '%';

    if(layerVolumeThrottle[layer]) return;
    layerVolumeThrottle[layer] = setTimeout(()=> layerVolumeThrottle[layer] = null, 120);
    socket.emit('layer_set_volume', { layer, volume: val });
  });
});

layerStopBtns.forEach(btn=>{
  btn.addEventListener('click', ()=>{
    const layer = btn.dataset.layer;
    if(!layer) return;
    socket.emit('layer_stop', { layer });
  });
});

layerLoopBtns.forEach(btn=>{
  btn.addEventListener('click', ()=>{
    const layer = btn.dataset.layer;
    if(!layer) return;
    const next = !btn.classList.contains('loop-active');
    btn.classList.toggle('loop-active', next);
    socket.emit('layer_set_loop', { layer, loop: next });
  });
});

if(repeatBtn){
  repeatBtn.addEventListener('click', ()=>{
    const active = repeatBtn.classList.toggle('repeat-active');
    socket.emit('set_repeat', { repeat: active });
  });
}
socket.on('repeat_state', data=>{
  if(!repeatBtn) return;
  repeatBtn.classList.toggle('repeat-active', !!(data&&data.repeat));
});

/* Add track control */
const addForm = document.getElementById('add-form');
const addInput = document.getElementById('music_link');
const addBtn = document.getElementById('add-submit');

function disableAdd(){
  if(addBtn){ addBtn.disabled = true; addBtn.textContent=t('tracks.adding', 'Downloading...'); }
  if(addInput){ addInput.disabled = true; }
}
function enableAdd(){
  if(addBtn){
    addBtn.disabled = false;
    addBtn.textContent = t('player.addTrack', 'Add track');
  }
  if(addInput){ addInput.disabled = false; addInput.value=''; }
  if(addTimeout){ clearTimeout(addTimeout); addTimeout=null; }
}

document.addEventListener('app-language-changed', ()=>{
  renderTracks(latestItems);
  if(!addPending) enableAdd();
  // Titles for play/delete are rerendered; layer buttons use data-i18n-title.
});

if(addForm && addInput && addBtn){
  addForm.addEventListener('submit', e=>{
    e.preventDefault();
    const link = (addInput.value||'').trim();
    if(!link) return;
    disableAdd();
    addPending = true;
    socket.emit('track_add_request', { music_link: link });
    // fallback timeout (20s)
    addTimeout = setTimeout(()=>{
      if(addPending){
        enableAdd();
        addPending = false;
      }
    }, 20000);
  });
}
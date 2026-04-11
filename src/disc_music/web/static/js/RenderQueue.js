const socket = window.socket || io();
window.socket = socket;

const tracksEl = document.getElementById('tracks');
const repeatBtn = document.getElementById('repeat-btn');

let addPending = false;
let addTimeout = null;
let latestItems = [];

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
    socket.emit('track_play', { id: item.id });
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

socket.on('connect', ()=> socket.emit('flask_request_tracks'));
socket.on('bot_tracks_update', data => renderTracks((data&&data.tracks)||[]));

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
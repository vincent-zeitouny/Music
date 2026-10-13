const el = id => document.getElementById(id);
const audio = el('audio');
let state = null, offline = false, view = 'library', selectedPlaylist = null;
let saved = new Map(), current = null, queue = [], playVersion = 0, blobUrl = null, registering = false, uploading = false;
let dbPromise, noticeTimer, installPrompt;
let profileOpen = false, avatarChoice = 'vinyl', avatarFile = null;
let cropImage = null, cropVersion = 0, cropDrag = null;
let uploadCategory = 'song', uploadGenre = '';
const accountEvents = typeof BroadcastChannel === 'function' ? new BroadcastChannel('still-account') : null;
if(accountEvents) accountEvents.onmessage = event => { if(event.data === 'logout') { showAuth(); notify('Signed out in another tab.'); } };
function notify(text) { el('notice').textContent = text; clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { el('notice').textContent = ''; }, 10000); }
function database() {
  if (!dbPromise) dbPromise = new Promise((resolve,reject) => {
    const request = indexedDB.open('still-offline-v1',1);
    request.onupgradeneeded = () => request.result.createObjectStore('data');
    request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
  });
  return dbPromise;
}
async function store(action,key,value) {
  const db = await database();
  return new Promise((resolve,reject) => {
    const tx = db.transaction('data',action === 'get' || action === 'getAllKeys' ? 'readonly' : 'readwrite');
    const os = tx.objectStore('data');
    const request = action === 'put' ? os.put(value,key) : action === 'clear' || action === 'getAllKeys' ? os[action]() : os[action](key);
    tx.oncomplete = () => resolve(request.result); tx.onerror = () => reject(tx.error); tx.onabort = () => reject(tx.error || new Error('Storage was interrupted.'));
  });
}
async function api(path, options={}) {
  let response;
  try {
    response = await fetch('/api'+path,{credentials:'same-origin',cache:'no-store',...options,headers:options.body instanceof FormData ? {} : {'Content-Type':'application/json',...options.headers},signal:AbortSignal.timeout(path === '/tracks' ? 180000 : 12000)});
  } catch { const error = new Error('Cannot connect. Saved songs are available in Offline mode.'); error.network = true; throw error; }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) { const error = new Error(data.error || 'Something went wrong. Please try again.'); error.status = response.status; throw error; }
  return data;
}
const post = (path,value={}) => api(path,{method:'POST',body:JSON.stringify(value)});
const remove = path => api(path,{method:'DELETE'});
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  document.querySelectorAll('.swatch').forEach(button => button.setAttribute('aria-pressed',String(button.dataset.theme === theme)));
}
async function cacheState() {
  try { await store('put','state:'+state.user.id,state); await store('put','last',state.user.id); }
  catch { notify('Your account works online, but this browser could not save offline data.'); }
}
async function readSaved() {
  saved = new Map(); if (!state) return;
  try {
    const prefix = 'audio:'+state.user.id+':';
    for (const key of await store('getAllKeys')) if (String(key).startsWith(prefix)) {
      const item = await store('get',key); if (item?.blob) saved.set(item.track.id,item.track);
    }
  } catch { /* Online playback remains available without local storage. */ }
}
function setConnection() { el('connection').textContent = offline ? 'Offline listening' : 'Connected'; }
function showAuth() {
  el('admin-link').hidden=true;clearCrop(); avatarFile=null;
  setAuthMode(false); el('password').value='';
  state = null; saved.clear(); stop(); el('app').hidden = true; el('auth').hidden = false; el('logout').hidden = true;
  el('profile').hidden = true; el('profile-button').hidden = true; profileOpen = false;
  el('connection').textContent = offline ? 'Connection needed' : 'Welcome'; applyTheme('orchid');
}
function stop() { playVersion++; audio.pause(); audio.removeAttribute('src'); audio.load(); if (blobUrl) URL.revokeObjectURL(blobUrl); blobUrl = null; current = null; }
async function sync() {
  try {
    const fresh = await api('/state');
    if (state?.user.id === fresh.user.id && state.user.avatar === fresh.user.avatar) fresh.user.avatarData = state.user.avatarData;
    if (/^[a-f0-9]{32}\.png$/.test(fresh.user.avatar) && !fresh.user.avatarData) {
      try { const photo = await fetch('/api/profiles/'+fresh.user.id+'/avatar'); if(photo.ok) fresh.user.avatarData = await blobData(await photo.blob()); } catch { /* A missing picture does not block sign-in. */ }
    }
    const pending = await store('get','theme:'+fresh.user.id).catch(() => null);
    if (pending) { await post('/theme',{theme:pending}); fresh.user.theme = pending; await store('delete','theme:'+fresh.user.id); }
    if (state && state.user.id !== fresh.user.id) stop();
    state = fresh; offline = false; await cacheState(); await readSaved();
    // Remove stale saved copies after server-side access is revoked or tracks are deleted.
    const accessible = new Set([...state.tracks,...state.shared.flatMap(p => p.tracks)].map(t => t.id));
    for (const id of saved.keys()) if (!accessible.has(id)) { await store('delete','audio:'+state.user.id+':'+id); saved.delete(id); }
    if (current && !accessible.has(current.id)) stop();
    render();
  } catch (error) {
    if (error.network) {
      offline = true;
      if (!state) { const id = await store('get','last').catch(() => null); state = id ? await store('get','state:'+id).catch(() => null) : null; }
      if (state) { await readSaved(); view = 'offline'; selectedPlaylist = null; render(); notify('Offline mode: play the songs saved on this device.'); }
      else { showAuth(); notify('Connect once to sign in and save music before listening offline.'); }
    } else if (error.status === 401) { await store('delete','last').catch(() => {}); showAuth(); }
    else throw error;
  }
}
function button(text, handler, className='') {
  const node = document.createElement('button'); node.textContent = text; node.className = className;
  node.onclick = async () => { node.disabled = true; try { await handler(); } catch(error) { notify(error.message); } finally { node.disabled = false; } }; return node;
}
function empty(parent,title,description) {
  const node = document.createElement('div'); node.className = 'empty'; const heading = document.createElement('strong'); heading.textContent = title; node.append(heading,description); parent.append(node);
}
function online() { if (offline) { notify('Reconnect to upload, sync, or change who you share with.'); return false; } return true; }
async function change(path,value,method='POST') { if (!online()) return; await (method === 'DELETE' ? remove(path) : post(path,value)); await sync(); }
function chooseView(name,pid=null) { view=name; selectedPlaylist=pid; render(); }
function visibleTracks() {
  if (view === 'offline') return [...saved.values()];
  if (view === 'dj') return state.tracks.filter(track => track.category === 'mix');
  if (view === 'playlist') return state.playlists.find(p => p.id === selectedPlaylist)?.tracks || [];
  if (view === 'shared') return state.shared.find(p => p.id === selectedPlaylist)?.tracks || [];
  return state.tracks;
}
function render() {
  if (!state) return;
  if (profileOpen) return;
  if (state.user.profile_complete === 0) {
    if (offline) { showAuth(); notify('Connect to finish choosing your username before listening offline.'); }
    else openProfile(true);
    return;
  }
  el('profile').hidden = true; el('profile-button').hidden = false;
  el('admin-link').hidden = offline || !state.user.is_admin;
  el('header-avatar').src = avatarSource(state.user); el('profile-name').textContent = '@'+state.user.username;
  el('auth').hidden = true; el('app').hidden = false; el('logout').hidden = false; setConnection(); applyTheme(state.user.theme);
  el('greeting').textContent = '@'+state.user.username+' · YOUR LISTENING ROOM';
  el('library-count').textContent = state.tracks.length; el('offline-count').textContent = saved.size;
  el('mix-count').textContent = state.tracks.filter(track => track.category === 'mix').length;
  el('upload-mix').disabled = offline || uploading;
  el('upload').disabled = offline || uploading; el('refresh').disabled = false;
  el('theme-note').textContent = offline ? 'Changes sync when you reconnect.' : 'Saved to your account.';
  el('storage').textContent = `${(state.tracks.reduce((n,t)=>n+t.size,0)/1048576).toFixed(1)} MB of 500 MB used · ${saved.size} saved offline`;
  document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active',b.dataset.view === view));
  el('playlist-nav').replaceChildren();
  state.playlists.forEach(p => el('playlist-nav').append(button('≋ '+p.name,() => chooseView('playlist',p.id),'playlist-nav'+(selectedPlaylist===p.id ? ' active':''))));
  const playlist = state.playlists.find(p => p.id === selectedPlaylist);
  const shared = state.shared.find(p => p.id === selectedPlaylist);
  if (view === 'playlist' && !playlist || view === 'shared' && !shared) { view='library'; selectedPlaylist=null; }
  el('view-title').textContent = view === 'playlist' ? playlist.name : view === 'shared' ? shared.name : {library:'My library',dj:'DJ Mixes',offline:'Saved offline',friends:'Friends & sharing'}[view];
  el('view-kicker').textContent = view === 'shared' ? 'A MIX FROM @'+shared.username : 'ALL YOUR FAVORITES, TOGETHER';
  el('view-description').textContent = view === 'offline' ? 'Ready to play without internet on this device. Browser storage can be cleared; keep your originals.' : view === 'friends' ? 'Connect by username. Accept a request, then share a playlist.' : view === 'playlist' ? 'Add songs from My library using the playlist menu on each track.' : view === 'shared' ? 'A friend shared these songs with you. Save favorites to take them offline.' : 'Choose audio files from your device. Uploads are also saved offline when space is available.';
  el('friends-panel').hidden = view !== 'friends'; el('track-list').hidden = view === 'friends';
  el('mix-upload').hidden = view !== 'dj';
  if (view === 'dj') el('view-description').textContent = 'Your sets, sessions, and long-form mixes. Upload once, then take them offline.';
  el('playlist-actions').hidden = view !== 'playlist';
  if (view === 'playlist') renderSharing(playlist);
  if (view === 'friends') renderFriends(); else renderTracks();
}
function renderTracks() {
  const list = el('track-list'); list.replaceChildren(); const tracks = visibleTracks();
  if (!tracks.length) { empty(list,view === 'dj' ? 'Your booth is ready.' : view === 'offline' ? 'Make room for a little offline joy.' : 'Your next favorite belongs here.',view === 'dj' ? 'Upload your first mix above. Your mixes can be added to playlists and shared with friends.' : view === 'offline' ? 'Tap Save offline on a song in your library.' : view === 'library' ? 'Use Upload music to choose one or several audio files. MP3, WAV, OGG, FLAC, or M4A · up to 50 MB each.' : 'Add a song to this playlist from My library.'); return; }
  tracks.forEach(track => {
    const row = document.createElement('div'); row.className = 'track'+(current?.id===track.id ? ' active':'');
    const playButton = button('',() => playTrack(track,tracks),'track-play'); playButton.setAttribute('aria-label','Play '+track.title);
    const icon = document.createElement('span'); icon.className='track-icon'; icon.textContent = current?.id===track.id && !audio.paused ? 'Ⅱ':'▶';
    const meta = document.createElement('span'); const title = document.createElement('span'); title.className='track-title'; title.textContent=track.title;
    const info = document.createElement('span'); info.className='track-meta'; info.textContent = `${track.category === 'mix' ? 'DJ MIX · ' : ''}${track.genre ? track.genre+' · ' : ''}${(track.size/1048576).toFixed(1)} MB · ${saved.has(track.id) ? 'Available offline':'Online'}`;
    meta.append(title,info); playButton.append(icon,meta); row.append(playButton);
    const actions = document.createElement('div'); actions.className='track-actions';
    actions.append(button(saved.has(track.id) ? '✓ Saved · remove' : '↓ Save offline',async () => {
      if (saved.has(track.id)) { await store('delete','audio:'+state.user.id+':'+track.id); saved.delete(track.id); render(); }
      else await saveOffline(track);
    },saved.has(track.id) ? 'saved':''));
    if (state.tracks.some(t=>t.id===track.id)) {
      if (state.playlists.length && (view === 'library' || view === 'dj')) {
        const select=document.createElement('select'); select.setAttribute('aria-label','Add '+track.title+' to playlist');
        const blank=document.createElement('option'); blank.value=''; blank.textContent='＋ Add to playlist'; select.append(blank);
        state.playlists.forEach(p=>{const option=document.createElement('option'); option.value=p.id; option.textContent=p.name; select.append(option);});
        select.disabled=offline; select.onchange=async()=>{if (!select.value) return; try { await change('/playlists/'+select.value+'/tracks',{track_id:track.id}); notify('Song added to playlist.'); } catch(error){notify(error.message);} }; actions.append(select);
      }
      if (view === 'playlist') actions.append(button('Remove',()=>change('/playlists/'+selectedPlaylist+'/tracks/'+track.id,null,'DELETE')));
      else actions.append(button('Delete',async()=>{if(!online() || !confirm('Delete “'+track.title+'” from your library and shared playlists?'))return; await remove('/tracks/'+track.id); await store('delete','audio:'+state.user.id+':'+track.id).catch(()=>{}); if(current?.id===track.id)stop(); await sync();},'danger'));
    }
    row.append(actions); list.append(row);
  });
}
async function saveOffline(track, file=null) {
  const userId=state.user.id;
  if (!file && !online()) return;
  notify('Saving “'+track.title+'” for offline listening…');
  let blob=file;
  if(!blob){const response=await fetch('/api/tracks/'+track.id+'/audio',{credentials:'same-origin',cache:'no-store'}); if(!response.ok)throw new Error('Could not save this song. Refresh and try again.'); blob=await response.blob();}
  if(state?.user.id!==userId)return;
  try { await store('put','audio:'+userId+':'+track.id,{track,blob}); }
  catch { throw new Error('Not enough browser storage to save this song. Free space or remove another offline song. Your upload is still online.'); }
  saved.set(track.id,track); await cacheState(); render();
  if(navigator.storage?.persist) navigator.storage.persist().catch(()=>{});
  notify('Saved offline: '+track.title);
}
async function playTrack(track,tracks) {
  if(current?.id===track.id && audio.getAttribute('src')){
    if(audio.paused) await audio.play(); else audio.pause();
    renderTracks(); return;
  }
  const version=++playVersion; audio.pause();
  const local=await store('get','audio:'+state.user.id+':'+track.id).catch(()=>null);
  if(version!==playVersion)return;
  if(offline&&!local){notify('This song has not been saved on this device.');return;}
  if(blobUrl)URL.revokeObjectURL(blobUrl); blobUrl=null;
  if(local){blobUrl=URL.createObjectURL(local.blob);audio.src=blobUrl;}else audio.src='/api/tracks/'+track.id+'/audio';
  current=track;queue=tracks.slice();el('track-title').textContent=track.title;el('track-source').textContent=local?'Playing from this device':'Streaming your music';
  try{await audio.play();el('play-status').textContent=local?'No signal needed. Just your music.':'Save this song to listen without internet.';}catch(error){if(error.name!=='AbortError')notify('Press play in the player. If it still fails, this browser may not support the file.');}
  renderTracks();
}
async function advance(direction){if(!current||!queue.length)return;const i=queue.findIndex(t=>t.id===current.id);await playTrack(queue[(i+direction+queue.length)%queue.length],queue);}
function renderSharing(playlist) {
  const accepted=state.friends.filter(f=>f.accepted); const select=el('share-friend'); select.replaceChildren();
  accepted.forEach(friend=>{const option=document.createElement('option');option.value=friend.id;option.textContent='@'+friend.username;select.append(option);});
  if(!accepted.length){const option=document.createElement('option');option.textContent='Add a friend first';select.append(option);}
  el('share').disabled=offline||!accepted.length;el('share-list').replaceChildren();
  accepted.filter(f=>playlist.shared_with.includes(f.id)).forEach(friend=>{const row=document.createElement('div');row.className='share-row';row.append('Shared with @'+friend.username,button('Stop sharing',()=>change('/playlists/'+playlist.id+'/share/'+friend.id,null,'DELETE')));el('share-list').append(row);});
}
function renderFriends(){
  const list=el('friend-list');list.replaceChildren();
  if(!state.friends.length)empty(list,'Good music is better together.','Send a friend request with their username.');
  state.friends.forEach(friend=>{
    const row=document.createElement('div');row.className='person';const name=document.createElement('div');name.className='person-name';const photo=document.createElement('img');photo.className='person-avatar';photo.alt='';photo.src=avatarSource(friend);photo.onerror=()=>{photo.onerror=null;photo.src=defaultAvatar('vinyl');};name.append(photo,'@'+friend.username+' ');const label=document.createElement('small');label.textContent=friend.accepted?'Friend':friend.sender===state.user.id?'Request sent':'Wants to be your friend';name.append(label);
    const actions=document.createElement('div');if(!friend.accepted&&friend.recipient===state.user.id)actions.append(button('Accept',()=>change('/friends/'+friend.id+'/accept')));
    actions.append(button(friend.accepted?'Remove friend':'Cancel / decline',()=>change('/friends/'+friend.id,null,'DELETE')));row.append(name,actions);list.append(row);
  });
  el('shared-list').replaceChildren();if(!state.shared.length)empty(el('shared-list'),'A mix from a friend will land here.','Shared playlists appear after your friend chooses Share playlist.');
  state.shared.forEach(p=>el('shared-list').append(button(p.name+' · from @'+p.username,()=>chooseView('shared',p.id),'playlist-nav')));
}
function setAuthMode(create=false) {
  registering=create;
  el('auth-error').textContent='';
  el('auth-title').textContent=create?'Make yourself at home.':'Welcome back.';
  el('auth-description').textContent=create?'Start with your email. Choose your username and photo next.':'Sign in to find your personal music collection.';
  el('auth-submit').textContent=create?'Create account →':'Sign in →';
  el('auth-toggle').textContent=create?'Already have an account? Sign in':'New here? Create an account';
  el('password').autocomplete=create?'new-password':'current-password';
  el('password').minLength=create?10:1;
  el('password').placeholder=create?'At least 10 characters':'Your password';
  el('password-hint').textContent=create?'Create a password with 10–128 characters.':'Use the password you created for Still.';
  el('password').type='password';el('password-toggle').textContent='Show';
  el('password-toggle').setAttribute('aria-label','Show password');el('password-toggle').setAttribute('aria-pressed','false');
  el('email').type=create?'email':'text';
  el('email-hint').textContent=create?'Gmail and other email addresses are welcome. Your email stays private.':'Use your email. Older accounts can still use their original username.';
}
el('auth-toggle').onclick=()=>setAuthMode(!registering);
el('password-toggle').onclick=()=>{
  const show=el('password').type==='password';el('password').type=show?'text':'password';
  el('password-toggle').textContent=show?'Hide':'Show';el('password-toggle').setAttribute('aria-label',show?'Hide password':'Show password');el('password-toggle').setAttribute('aria-pressed',String(show));
};
el('auth-form').onsubmit=async event=>{
  event.preventDefault();if(el('auth-submit').disabled)return;
  const create=registering;
  el('auth-submit').disabled=true;el('auth-toggle').disabled=true;el('auth-error').textContent='';
  el('auth-submit').textContent=create?'Creating account…':'Signing in…';
  try{await post(create?'/register':'/login',{email:el('email').value.trim(),password:el('password').value});el('password').value='';view='library';selectedPlaylist=null;await sync();}
  catch(error){el('auth-error').textContent=error.message;}
  finally{el('auth-submit').disabled=false;el('auth-toggle').disabled=false;el('auth-submit').textContent=registering?'Create account →':'Sign in →';}
};
el('logout').onclick=async()=>{
  if(uploading){notify('Wait for uploads to finish before signing out.');return;}
  let pending=false;try{await post('/logout');}catch(error){if(!error.network){notify(error.message);return;}pending=true;}
  await store('clear').catch(()=>{});if(pending)await store('put','pendingLogout',true).catch(()=>{});accountEvents?.postMessage('logout');showAuth();notify(pending?'Device signed out and offline music cleared. Server sign-out will finish when you reconnect.':'Signed out. Offline music has been cleared from this device.');
};
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>chooseView(b.dataset.view));
document.querySelectorAll('.swatch').forEach(b=>b.onclick=async()=>{if(!state)return;const theme=b.dataset.theme;try{if(!offline)await post('/theme',{theme});else await store('put','theme:'+state.user.id,theme);state.user.theme=theme;applyTheme(theme);await cacheState();}catch(error){notify(error.message);}});
el('refresh').onclick=()=>sync().catch(error=>notify(error.message));
el('upload').onclick=()=>{if(online()){uploadCategory='song';uploadGenre='';el('files').click();}};
el('upload-mix').onclick=()=>{if(online()){uploadCategory='mix';uploadGenre=el('mix-genre').value.trim();el('files').click();}};
el('files').onchange=async event=>{
  const files=[...event.target.files];event.target.value='';if(!files.length||!online())return;uploading=true;render();let uploaded=0;const failures=[];
  const category=uploadCategory,genre=uploadGenre;const maxMB=category==='mix'?250:50;
  for(const file of files){try{if(file.size>maxMB*1048576)throw new Error('File exceeds '+maxMB+' MB');notify('Uploading '+file.name+'…');const form=new FormData();form.append('file',file);form.append('category',category);form.append('genre',genre);const track=await api('/tracks',{method:'POST',body:form});uploaded++;await sync();try{await saveOffline(track,file);}catch(error){failures.push(file.name+': '+error.message);}}catch(error){failures.push(file.name+': '+error.message);}}
  uploading=false;render();notify(`${uploaded} upload(s) complete.`+(failures.length?' '+failures.join(' '):' Saved on this device for offline listening.'));
};
el('playlist-form').onsubmit=async event=>{event.preventDefault();if(!online())return;try{const result=await post('/playlists',{name:el('playlist-name').value});el('playlist-name').value='';await sync();chooseView('playlist',result.id);}catch(error){notify(error.message);}};
el('friend-form').onsubmit=async event=>{event.preventDefault();if(!online())return;try{await change('/friends',{username:el('friend-username').value});el('friend-username').value='';notify('Friend request sent.');}catch(error){notify(error.message);}};
el('share').onclick=async()=>{try{await change('/playlists/'+selectedPlaylist+'/share',{friend_id:el('share-friend').value});notify('Playlist shared with your friend.');}catch(error){notify(error.message);}};
el('delete-playlist').onclick=async()=>{if(!online()||!confirm('Delete this playlist? Songs stay in your library.'))return;try{await remove('/playlists/'+selectedPlaylist);view='library';selectedPlaylist=null;await sync();}catch(error){notify(error.message);}};
el('previous').onclick=()=>advance(-1).catch(error=>notify(error.message));el('next').onclick=()=>advance(1).catch(error=>notify(error.message));
el('repeat').onclick=()=>{audio.loop=!audio.loop;el('repeat').setAttribute('aria-pressed',String(audio.loop));};
audio.onended=()=>advance(1).catch(error=>notify(error.message));audio.onerror=()=>{if(current)notify('This song could not play. Reconnect or try another supported audio file.');};
window.addEventListener('offline',()=>{offline=true;if(state)render();});
window.addEventListener('online',()=>boot().catch(error=>notify(error.message)));
window.addEventListener('beforeinstallprompt',event=>{event.preventDefault();installPrompt=event;el('install').hidden=false;});
el('install').onclick=async()=>{if(installPrompt){await installPrompt.prompt();installPrompt=null;el('install').hidden=true;}};
async function boot(){
  const pending=await store('get','pendingLogout').catch(()=>false);
  if(pending){try{await post('/logout');await store('delete','pendingLogout');}catch{offline=true;showAuth();notify('Reconnect to finish signing out before using another account.');el('auth-submit').disabled=true;return;}}
  el('auth-submit').disabled=false;await sync();
}
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>notify('Offline app installation is unavailable. Use localhost or an HTTPS address.'));
boot().catch(error=>{showAuth();notify(error.message);});
async function loadProviders(){
  try{const providers=await api('/auth/providers');el('google-login').disabled=!providers.google;el('apple-login').disabled=!providers.apple;el('social-note').textContent=providers.google&&providers.apple?'Choose a sign-in method. Apple sign-in also works on iPhone and iPad.':!providers.google&&!providers.apple?'Google and Apple sign-in are not enabled on this site yet. You can use your email below.':'One sign-in provider is not enabled yet. You can also use your email.';}
  catch{el('social-note').textContent='Connect to use Google or Apple sign-in.';}
}
el('google-login').onclick=()=>{location.href='/api/oauth/google/start';};
el('apple-login').onclick=()=>{location.href='/api/oauth/apple/start';};
const authError=new URLSearchParams(location.search).get('auth_error');
if(authError){notify(authError==='not_configured'?'This sign-in provider is not configured yet.':authError==='cancelled'?'Sign-in was cancelled. You can try again.':'Sign-in could not be completed. Please start again.');history.replaceState({},'',location.pathname);}
loadProviders();
function blobData(blob){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(reader.error);reader.readAsDataURL(blob);});}
function defaultAvatar(preset){
  const options={vinyl:['#c5a6ef','♫'],headphones:['#98d5eb','♬'],sun:['#ffce8c','☀'],cat:['#f3b4ce','🐱']};
  const [color,symbol]=options[preset]||options.vinyl;
  return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="50" fill="${color}"/><circle cx="50" cy="50" r="37" fill="#2b223c"/><text x="50" y="64" font-family="Arial,sans-serif" font-size="40" text-anchor="middle" fill="${color}">${symbol}</text></svg>`);
}
function avatarSource(user){
  if(/^[a-f0-9]{32}\.png$/.test(user.avatar||''))return user.avatarData||('/api/profiles/'+user.id+'/avatar?v='+user.avatar);
  return defaultAvatar(user.avatar);
}
function openProfile(onboarding=false){
  if(!state)return;
  if(offline){notify('Reconnect to choose or edit your profile.');return;}
  profileOpen=true;el('auth').hidden=true;el('app').hidden=true;el('profile').hidden=false;el('logout').hidden=false;
  el('profile-title').textContent=onboarding?'Choose your identity.':'Make it feel like you.';
  el('profile-cancel').hidden=onboarding;el('profile-error').textContent='';
  el('profile-username').value=onboarding?'':state.user.username;
  clearCrop();avatarChoice=state.user.avatar||'vinyl';avatarFile=null;el('avatar-file').value='';
  el('avatar-preview').src=avatarSource(state.user);applyTheme(state.user.theme);setConnection();
  document.querySelectorAll('[data-avatar]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.avatar===avatarChoice)));
}
el('profile-button').onclick=()=>openProfile(false);
el('profile-cancel').onclick=()=>{clearCrop();avatarFile=null;profileOpen=false;render();};
document.querySelectorAll('[data-avatar]').forEach(b=>b.onclick=()=>{
  clearCrop();avatarChoice=b.dataset.avatar;avatarFile=null;el('avatar-file').value='';el('avatar-preview').src=defaultAvatar(avatarChoice);
  document.querySelectorAll('[data-avatar]').forEach(item=>item.setAttribute('aria-pressed',String(item===b)));
});
function clearCrop(){cropVersion++;cropImage=null;cropDrag=null;el('avatar-cropper').hidden=true;}
function cropBounds(){
  const size=Math.min(cropImage.naturalWidth,cropImage.naturalHeight)/Number(el('crop-zoom').value);
  return {size,x:(cropImage.naturalWidth-size)*Number(el('crop-x').value)/100,y:(cropImage.naturalHeight-size)*Number(el('crop-y').value)/100};
}
function drawCrop(){
  if(!cropImage)return;
  const {size,x,y}=cropBounds(),canvas=el('crop-canvas');
  const context=canvas.getContext('2d');context.fillStyle='#ffffff';context.fillRect(0,0,512,512);
  context.drawImage(cropImage,x,y,size,size,0,0,512,512);
  el('avatar-preview').src=canvas.toDataURL('image/png');
}
function resetCrop(){el('crop-zoom').value=1;el('crop-x').value=50;el('crop-y').value=50;drawCrop();}
['crop-zoom','crop-x','crop-y'].forEach(id=>el(id).oninput=drawCrop);
el('crop-reset').onclick=resetCrop;
el('crop-cancel').onclick=()=>{clearCrop();avatarFile=null;el('avatar-file').value='';el('avatar-preview').src=avatarSource({...state.user,avatar:avatarChoice});};
el('crop-canvas').onpointerdown=event=>{
  if(!cropImage)return;
  const bounds=cropBounds();cropDrag={id:event.pointerId,x:event.clientX,y:event.clientY,sourceX:bounds.x,sourceY:bounds.y};
  event.currentTarget.setPointerCapture(event.pointerId);
};
el('crop-canvas').onpointermove=event=>{
  if(!cropDrag||cropDrag.id!==event.pointerId||!cropImage)return;
  const {size}=cropBounds(),scale=size/event.currentTarget.getBoundingClientRect().width;
  const dx=cropImage.naturalWidth-size,dy=cropImage.naturalHeight-size;
  el('crop-x').value=dx?Math.max(0,Math.min(100,(cropDrag.sourceX-(event.clientX-cropDrag.x)*scale)/dx*100)):50;
  el('crop-y').value=dy?Math.max(0,Math.min(100,(cropDrag.sourceY-(event.clientY-cropDrag.y)*scale)/dy*100)):50;
  drawCrop();
};
el('crop-canvas').onpointerup=el('crop-canvas').onpointercancel=()=>{cropDrag=null;};
el('avatar-file').onchange=async event=>{
  const file=event.target.files[0];if(!file)return;
  const version=++cropVersion;
  if(file.size>5*1048576||!['image/jpeg','image/png','image/webp'].includes(file.type)){el('profile-error').textContent='Choose a JPEG, PNG, or WebP photo, 5 MB or smaller.';event.target.value='';return;}
  el('profile-save').disabled=true;
  try{
    const image=new Image();image.src=await blobData(file);await image.decode();
    if(version!==cropVersion)return;
    if(image.naturalWidth*image.naturalHeight>20000000)throw new Error('Choose a photo smaller than 20 megapixels.');
    cropImage=image;avatarFile=file;el('avatar-cropper').hidden=false;resetCrop();el('profile-error').textContent='';
    document.querySelectorAll('[data-avatar]').forEach(b=>b.setAttribute('aria-pressed','false'));
  }catch(error){if(version===cropVersion)el('profile-error').textContent=error.message==='Choose a photo smaller than 20 megapixels.'?error.message:'Could not read this photo. Please choose another.';}
  finally{el('profile-save').disabled=false;}
};
el('profile-form').onsubmit=async event=>{
  event.preventDefault();if(!online())return;el('profile-save').disabled=true;el('profile-error').textContent='';
  try{
    const value={username:el('profile-username').value.trim()};if(!avatarFile)value.avatar=avatarChoice;
    await post('/profile',value);
    if(avatarFile){const form=new FormData();const cropped=await new Promise(resolve=>el('crop-canvas').toBlob(resolve,'image/png'));if(!cropped)throw new Error('Could not crop your photo. Please try again.');form.append('file',cropped,'avatar.png');await api('/profile/avatar',{method:'POST',body:form});}
    profileOpen=false;await sync();notify('Your profile is ready. Welcome, @'+state.user.username+'.');
  }catch(error){el('profile-error').textContent=error.message;}
  finally{el('profile-save').disabled=false;}
};

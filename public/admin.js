const byId = id => document.getElementById(id);
let page = 1, query = '', loading = false, detailVersion = 0;
const size = bytes => (bytes / 1048576).toFixed(1) + ' MB';
async function request(path,options={}) {
  const response = await fetch('/api/admin'+path,{credentials:'same-origin',cache:'no-store',...options,signal:AbortSignal.timeout(15000)});
  const data = await response.json();
  if (!response.ok) {
    if (response.status===401 || response.status===403) {
      byId('admin-content').hidden=true;byId('admin-users').replaceChildren();byId('admin-detail').hidden=true;detailVersion++;
    }
    throw new Error(response.status===401?'Sign in with your administrator account using Back to music.':data.error || 'Could not load admin data.');
  }
  return data;
}
function status(error){byId('admin-status').textContent=error.message || 'Cannot connect. Reconnect and reload this page.';}
function cell(row,value){const node=document.createElement('td');node.textContent=value;row.append(node);return node;}
async function details(user){
  const version=++detailVersion;
  byId('admin-detail').hidden=true;
  try{
    const data=await request('/users/'+encodeURIComponent(user.id));if(version!==detailVersion)return;
    byId('admin-detail-title').textContent='@'+data.user.username;
    byId('admin-detail-note').textContent='Theme: '+data.user.theme+' · '+(data.user.email || 'Provider or legacy account');
    for(const [id,items,format] of [['admin-tracks',data.tracks,t=>t.title+' · '+t.category+(t.genre?' · '+t.genre:'')+' · '+size(t.size)],['admin-playlists',data.playlists,p=>p.name+' · '+p.tracks+' tracks']]){
      byId(id).replaceChildren();for(const item of items){const li=document.createElement('li');li.textContent=format(item);byId(id).append(li);}
      if(!items.length){const li=document.createElement('li');li.textContent='None yet.';byId(id).append(li);}
    }
    byId('admin-detail').hidden=false;byId('admin-detail').scrollIntoView({behavior:'smooth'});
  }catch(error){status(error);}
}
async function manage(user,action,control){
  let payload,method,path='/users/'+encodeURIComponent(user.id);
  if(action==='Delete'){
    const answer=prompt('Permanently delete @'+user.username+' and their uploaded audio, profile, playlists, and friendships? This cannot be undone. Type their exact username to confirm.');
    if(answer===null)return;
    if(answer!==user.username){status(new Error('Username did not match. Nothing was deleted.'));return;}
    payload={username:answer};method='DELETE';
  }else{
    if(!confirm(action+' @'+user.username+'? '+(action==='Block'?'They will be signed out and cannot sign in until unblocked.':'They will be able to sign in again.')))return;
    payload={blocked:action==='Block'};method='POST';path+='/block';
  }
  control.disabled=true;
  try{await request(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});detailVersion++;byId('admin-detail').hidden=true;await load();}
  catch(error){status(error);}finally{control.disabled=false;}
}
async function load(){
  if(loading)return;loading=true;byId('admin-prev').disabled=true;byId('admin-next').disabled=true;
  try{
    const [stats,data]=await Promise.all([request('/overview'),request('/users?q='+encodeURIComponent(query)+'&page='+page)]);
    byId('admin-stats').replaceChildren();
    for(const [label,value] of [['Users',stats.users],['Songs',stats.tracks-stats.mixes],['DJ mixes',stats.mixes],['Audio storage',size(stats.bytes)],['Playlists',stats.playlists],['Playlist shares',stats.shares],['Friendships',stats.friendships]]){
      const card=document.createElement('div'),number=document.createElement('strong'),caption=document.createElement('span');card.className='admin-stat';number.textContent=value;caption.textContent=label;card.append(number,caption);byId('admin-stats').append(card);
    }
    byId('admin-users').replaceChildren();
    for(const user of data.users){const row=document.createElement('tr');cell(row,'@'+user.username);cell(row,user.email||'Provider / legacy');cell(row,user.is_admin?'Admin':'Member');cell(row,(user.tracks-user.mixes)+' / '+user.mixes);cell(row,size(user.bytes));cell(row,user.playlists);cell(row,user.blocked?'Blocked':user.profile_complete?'Ready':'Setup pending');const button=document.createElement('button');button.textContent='View';button.setAttribute('aria-label','View '+user.username);button.onclick=()=>details(user);const actions=cell(row,'');actions.append(button);if(user.id!==data.current_user){for(const action of [user.blocked?'Unblock':'Block','Delete']){const control=document.createElement('button');control.textContent=action;control.setAttribute('aria-label',action+' '+user.username);control.onclick=()=>manage(user,action,control);actions.append(control);}}byId('admin-users').append(row);}
    byId('admin-count').textContent=data.total+' matching users';byId('admin-page').textContent='Page '+page+' of '+Math.max(1,Math.ceil(data.total/25));byId('admin-prev').disabled=page<=1;byId('admin-next').disabled=page*25>=data.total;
    byId('admin-content').hidden=false;byId('admin-status').textContent='Manage users · Blocking signs the user out. Deletion is permanent.';
  }catch(error){status(error);}finally{loading=false;}
}
byId('admin-search').onsubmit=event=>{event.preventDefault();if(loading)return;query=byId('admin-query').value.trim();page=1;load();};
byId('admin-prev').onclick=()=>{if(!loading){page--;load();}};
byId('admin-next').onclick=()=>{if(!loading){page++;load();}};
byId('admin-close').onclick=()=>{detailVersion++;byId('admin-detail').hidden=true;};
if(typeof BroadcastChannel==='function'){const channel=new BroadcastChannel('still-account');channel.onmessage=event=>{if(event.data==='logout')location.replace('/');};}
window.addEventListener('pagehide',()=>{byId('admin-content').hidden=true;});
window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
load();

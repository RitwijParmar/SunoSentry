import {workspaceKey,configuration,brand,settings,welcome} from './workspace-ui.mjs'
import {Voice,draw} from './voice-engine.mjs'
import {Handoff} from './room-client.mjs'
const $=id=>document.getElementById(id)
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const icon=id=>`<svg aria-hidden="true"><use href="#${id}"/></svg>`
const button=(id,label,css='light',symbol='')=>`<button data-action="${esc(id)}" class="${css}">${symbol?icon(symbol):''}${label}</button>`
const view=location.pathname==='/settings'?'settings':location.pathname==='/lab'?'lab':location.pathname==='/dispatch'?'dispatch':location.pathname==='/ops'?'ops':'caller'
const cache=sessionStorage
const link=new URLSearchParams(location.hash.slice(1))
if(view==='dispatch'&&link.has('id')&&link.has('key')&&[link.get('id'),link.get('key')].every(s=>/^[A-Za-z0-9_-]{32}$/.test(s))){
  cache.invite=JSON.stringify({id:link.get('id'),key:link.get('key')})
  history.replaceState(null,'','/dispatch')
}
const read=name=>JSON.parse(cache.getItem(name)||'null')
const invite=read('invite')
let access=view==='dispatch'?invite:read('call')
let state,staff=cache.staff,inbox,working=false,historyIndex=0,runTimer,started=Date.now(),messageKey=''
const config=await configuration().catch(()=>null)
if(!config){$('error').hidden=false;$('error').textContent='Could not load your workspace. Reload to try again.';throw Error('Workspace unavailable')}
brand(config)
if(config.mode==='personal')staff=workspaceKey
const isStaff=()=>view==='dispatch'&&staff&&!invite
const key=()=>isStaff()?staff:access?.key
const path=()=>'/v1/calls/'+encodeURIComponent(access.id)
const wsUrl=()=>location.origin.replace(/^http/,'ws')+path()
function alertUser(message=''){
  $('error').hidden=!message
  $('error').textContent=message
}
async function send(url,data,secret,signal,bytes=false){
  const response=await fetch(url,{method:data?'POST':'GET',signal,cache:'no-store',
    headers:{...(secret?{Authorization:'Bearer '+secret}:{}),...(data?{'Content-Type':'application/json'}:{}),...(url==='/v1/calls'?{'X-Workspace-Key':workspaceKey}:{})},
    body:data?JSON.stringify(data):undefined})
  if(!response.ok){
    const info=await response.json().catch(()=>({}))
    throw Object.assign(Error(typeof info.detail==='string'?info.detail:'Request failed. Please try again.'),{status:response.status})
  }
  return bytes?response.arrayBuffer():response.json()
}
const api=(route='',data)=>send(path()+route,data,key())
const timing=(kind,ms)=>state&&api('/timing',{kind,duration_ms:Math.max(0,Math.round(ms)),version:state.version}).catch(()=>{})
const editable=()=>!state||['draft','intake'].includes(state.status)
const friendly={
  intake:'Listening',draft:'Review needed',queued:'In queue',accepted:'Accepted',connected:'Connected',
  timed_out:'No answer',declined:'Declined',resolved:'Resolved',ended:'Ended',callback_requested:'Callback requested',acknowledged:'Callback accepted'
}
const status=s=>s?.audio_verified&&s.status==='connected'?'Two-way audio':friendly[s?.status]||'Not started'
const hhmm=ms=>[Math.floor(ms/60000),Math.floor(ms/1000)%60].map(x=>String(x).padStart(2,'0')).join(':')
const room=new Handoff(api,s=>{if(s)sync(s);else render()},alertUser)
let chain=Promise.resolve()
const voice=new Voice(
  (signal,part)=>send(path()+'/speech?part='+part+'&version='+state.version,null,key(),signal,true),
  phase=>{$('phase').textContent=phase==='Speaking'?(state?.profile?.agent||config.profile.agent)+' is speaking':phase;controls()},
  (text,type)=>{
    $('partial').textContent=text
    if(type==='final'){
      const version=state?.version, epoch=voice.epoch
      chain=chain.then(async()=>{
        if(!editable())return
        if(version!==state?.version&&/^(yes|confirm|send)/i.test(text)){
          $('partial').textContent='The proposal changed. Please confirm the current one again.'
          return
        }
        await execute(()=>turn(text,epoch))
      })
    }
  },alertUser,timing)
function sync(next){
  if(state&&next.id===state.id&&next.version<state.version)return
  state=next
  if((view==='caller'||(view==='dispatch'&&invite))&&next.profile)brand({...config,profile:next.profile,version:next.revision})
  if(view==='dispatch'&&invite)$('activeProfile').textContent='Private request · v'+(next.revision||0)
  if(view==='caller'&&access?.key){
    const past=(read('recent')||[]).filter(row=>row.id!==access.id&&Date.now()-row.at<3600000)
    cache.recent=JSON.stringify([{id:access.id,key:access.key,at:next.events[0].at*1000,issue:next.brief?.issue||next.draft?.issue||'Intake',status:next.status},...past].slice(0,20))
  }
  if(next.events?.length)started=next.events[0].at*1000
  if(room.joined&&!['accepted','connected'].includes(state.status))room.leave(false)
  if(voice.running&&!editable()&&state.status!=='queued')voice.stop()
  render()
}
async function create(){
  const call=await send('/v1/calls',{})
  access={id:call.id,key:call.caller,operator:call.dispatcher}
  cache.call=JSON.stringify(access)
  started=Date.now()
  sync(await api())
}
async function execute(fn){
  if(working)return
  working=true;alertUser()
  try{await fn()}
  catch(e){alertUser(e.message);if(e.status===409)await refresh()}
  finally{working=false;$('composer').querySelector('button').disabled=false}
}
async function turn(text,epoch){
  const begin=performance.now()
  if(!state)await create()
  if(!editable())return
  if(epoch===undefined){voice.cancel();epoch=voice.epoch}
  $('composer').querySelector('button').disabled=true
  $('partial').textContent=text+' · Checking…'
  const version=state.version
  try{
    const next=await api('/turns',{version,text,request_id:crypto.randomUUID()})
    if(!['intake','draft'].includes(next.status))voice.muteInput()
    sync(next)
    awaitReply(begin,epoch)
  }finally{$('partial').textContent=''}
}
function awaitReply(begin,epoch){
  if(voice.running&&epoch===voice.epoch)voice.say(begin,epoch,!editable())
  else if(!editable())voice.stop()
}
const handoffLink=()=>location.origin+'/dispatch#'+new URLSearchParams({id:access.id,key:access.operator})
function controls(){
  if(view!=='caller')return
  $('controls').innerHTML=editable()?
    (voice.running?button('stop','Stop mic','end','mic'):button('speak',state?'Turn on mic':'Start voice call','','mic')):
    ['connected','accepted'].includes(state.status)?mediaBtn():
    ['declined','timed_out'].includes(state.status)?button('retry','Try again','','phone'):
    ['resolved','ended'].includes(state.status)?button('reset','New call',''):
    button('end','End call','end','phone')
}
function mediaBtn(){
  return room.joined?button('leave','Leave audio','end','phone'):button('join','Join audio','','phone')
}
function render(){
  if(view==='lab'||view==='settings')return
  if(view==='dispatch')return dispatch()
  if(view==='ops')return replay()
  controls()
  const s=state?.status, draft=state?.draft,profile=state?.profile||config.profile
  const stage=['resolved','ended'].includes(s)?3:['accepted','connected','acknowledged'].includes(s)?2:!editable()?1:0
  $('progress').innerHTML=['Intake','In queue','Handoff','Closed'].map((label,i)=>`<div class="step ${i===stage?'on':i<stage?'done':''}"><span>${i<stage?'✓':i+1}</span>${label}</div>`).join('')
  $('progress').hidden=!state
  $('progress').querySelector('.on')?.setAttribute('aria-current','step')
  $('elapsed').hidden=!state
  $('activeProfile').title=state&&state.revision!==config.version?'This request retains its original settings.':'Workspace revision'
  $('eyebrow').textContent=state?'Request '+state.id.slice(0,7).toUpperCase()+' · '+profile.name:'Report an issue by voice or message. You can switch at any time.'
  $('state').textContent=s === 'intake' ? 'In progress':status(state)
  $('actions').innerHTML=state?button('reset','New request')+
    (editable()?button('end','End call','end'):''):'<a class="btn light" href="/settings">'+icon('sliders')+'Configure desk</a>'
  const turns=state?.turns||[{role:'agent',text:welcome(profile)}]
  const mk=JSON.stringify(turns)
  if(mk!==messageKey){
    messageKey=mk
    $('messages').innerHTML=turns.map(t=>`<b class="${t.role==='agent'?'':'mine'}">${t.role==='agent'?esc(profile.agent)+' · AI assistant':'You'}</b><p class="${t.role==='agent'?'':'mine'}">${esc(t.text)}</p>`).join('')
    $('messages').scrollTop=$('messages').scrollHeight
  }
  $('composer').hidden=!editable()
  $('choices').innerHTML=editable()&&!draft?'<small>Quick requests</small>'+button('water','Water leak','light','drop')+button('heat','No heat','light','heat')+button('locked','Locked out','light','lock')+button('human','Ask for a person','light','person'):''
  if(draft){
    $('proposal').innerHTML=`<div class="box"><h3>${esc(draft.issue)} ${draft.location?'· '+esc(draft.location):''}</h3><p>${esc(draft.window)} · Proposed only</p>${button('confirm','Send for review','')} ${button('correct','Change')}</div>`
  }else $('proposal').innerHTML=''
  if(editable()){
    $('prompt').textContent=draft?'Does that sound right?':'Talk to '+profile.agent
    $('tip').textContent=draft?'Say “yes” to send for review, or tell me what to change.':'Describe the issue in your own words. You can interrupt me or make a correction.'
    return
  }
  const info={
    queued:'Waiting for a dispatcher to accept. No appointment has been booked.',
    accepted:'Both sides need to join audio. Headphones help prevent echo.',
    connected:state.audio_verified?'Both browsers detected incoming sound.':'Waiting for sound from each side.',
    timed_out:'No one joined in time. Retry or request a callback.',
    declined:'The dispatcher declined this transfer. Try again or request a callback.',
    callback_requested:'Follow-up added to the queue. This workspace does not place phone calls.',
    acknowledged:'The dispatcher accepted your follow-up request.',
    resolved:'The dispatcher closed this request.',
    ended:'The microphone is off. You can review it in Call history.'
  }
  $('prompt').textContent=status(state)
  $('tip').textContent=info[s]
  if(!profile.follow_up&&['declined','timed_out'].includes(s))$('tip').textContent='You can try reaching the team again.'
  if(!voice.running)$('phase').textContent=room.joined?'Human audio':'Mic off'
  const privateLink=access.operator?`<a class="btn" target="_blank" rel="noopener" href="${esc(handoffLink())}">Open dispatch ${icon('arrow')}</a> ${button('copy','Copy link')}`:''
  if(!['ended','resolved'].includes(s)){
    $('proposal').innerHTML=`<div class="box"><h3>${esc(state.brief?.reason)}</h3><p>${access.operator?'Share the private link with your dispatcher. It grants access to this request only.':'Staff have a structured brief, not your transcript.'}</p><div class="buttons">${privateLink}
    ${['timed_out','declined','queued','accepted'].includes(s)&&profile.follow_up?button('callback','Request follow-up'):''}
    ${['connected','accepted'].includes(s)?button('end','End call','end'):''}</div></div>`
  }
}

let filterTeam='',filterStage=''
const recentCalls=()=>(read('recent')||[]).filter(x=>Date.now()-x.at<3600000)
if(view==='ops'&&!access)access=recentCalls()[0]
function visibleRequests(){
  return (inbox?.items||[]).filter(x=>(!filterTeam||filterTeam===x.brief?.team)&&(!filterStage||filterStage===x.status))
}
function clocks(){
  for(const el of document.querySelectorAll('[data-deadline]')){
    const seconds=Math.max(0,Math.ceil(Number(el.dataset.deadline)-Date.now()/1000))
    el.textContent=seconds?hhmm(seconds*1000)+' left':'Expiring'
    el.classList.toggle('rush',seconds<20)
  }
}
function dispatch(){
  $('actions').innerHTML=invite?button('logout','Close request'):config.mode==='shared'&&key()?button('logout','Sign out'):''
  if(!key()){
    $('dispatch').innerHTML=`<article class="panel empty"><h2>Dispatcher access</h2>
    <p>Open a private request link or sign in with a staff access key.</p>
    <form id="login" class="login"><input aria-label="Operator key" type="password" autocomplete="off" placeholder="Staff access key" required><button>Sign in</button></form></article>`
    return
  }
  const list=isStaff()?visibleRequests():state?[state]:[]
  const all=inbox?.items||list
  const teams=[...new Set([...all.map(r=>r.brief?.team),filterTeam].filter(Boolean))]
  const select=(id,label,options,value)=>`<select id="${id}" aria-label="${label}"><option value="">${label}</option>${options.map(x=>`<option value="${esc(x)}" ${x===value?'selected':''}>${esc(friendly[x]||x)}</option>`).join('')}</select>`
  const filters=isStaff()?`<div class="filters">${select('teamFilter','All teams',teams,filterTeam)}${select('stageFilter','All statuses',['queued','accepted','connected','callback_requested','acknowledged'],filterStage)}</div>`:''
  $('count').hidden=false
  $('count').textContent=all.length
  const s=state?.status,b=state?.brief
  const details=b?`<div class="row"><span class="eyebrow">Handoff brief</span><span class="tag">${status(state)}</span></div>
  <h2>${esc(b.issue==='human'?'Direct assistance':b.issue)}</h2>
  <dl><dt>Queue</dt><dd>${esc(b.team)} · ${esc(b.priority)}</dd>
  <dt>Assignment</dt><dd>${esc(state.owner||'Unassigned')}</dd>
  <dt>Reason</dt><dd>${esc(b.reason)}</dd><dt>Location</dt><dd>${esc(b.location||'Ask caller')}</dd><dt>Window</dt><dd>${esc(b.window||'None proposed')}</dd>
  <dt>Policy</dt><dd>${esc(b.policy||'Manual review required')}</dd><dt>Evidence</dt><dd>${b.evidence?.length===2?'2 signed checks':'Direct escalation'}</dd></dl>
  <p>${s==='connected'?(state.audio_verified?'Incoming sound reported on both sides.':'Waiting for both sides to receive sound.'):s==='accepted'?'Join the caller before the claim expires.':s==='callback_requested'?'Follow-up requested. No phone number was collected.':'The private caller transcript is not shared.'}</p>
  <div class="buttons">${s==='queued'?button('accept','Accept request','','phone')+button('decline','Decline','end'):''}
  ${['connected','accepted'].includes(s)?mediaBtn():''}
  ${s==='callback_requested'?button('acknowledge','Accept follow-up',''):''}
  ${s==='acknowledged'||(s==='connected'&&state.audio_verified)?button('resolve','Mark resolved'):''}</div>`:
  `<div class="empty">${icon('inbox')}<h2>${filterTeam||filterStage?'No matching requests':'Your queue is clear'}</h2><p>${filterTeam||filterStage?'Change a filter to see more requests.':'Confirmed requests and direct transfers appear here automatically.'}</p><a class="btn light" href="/desk">Open voice desk</a></div>`
  const markup=`<div class="totals panel">${[['Waiting',['queued']],['In progress',['accepted','connected']],['Follow-up',['callback_requested','acknowledged']]].map(([label,states])=>`<div><small>${label}</small><strong>${all.filter(x=>states.includes(x.status)).length}</strong></div>`).join('')}</div>
  <section class="queue"><article class="panel"><div class="row"><h2>Inbox · ${list.length}</h2><small>${esc(inbox?.operator||'Private request')}</small></div>
  ${filters}
  ${list.map(x=>button('select:'+x.id,`<span class="row"><strong>${esc(x.brief?.issue==='human'?'Direct assistance':x.brief?.issue||'Intake')}</strong>${x.deadline&&['queued','accepted'].includes(x.status)?`<time data-deadline="${x.deadline}"></time>`:''}</span><small>${esc(x.brief?.team)} · ${esc(x.brief?.priority)} · ${esc(status(x))}</small>`,'item '+(x.id===state?.id?'chosen':''))).join('')||'<p>No waiting calls</p>'}
  </article><article class="panel detail">${details}</article></section>`
  if(messageKey!==markup&&!document.activeElement?.matches('.filters select:focus-visible')){$('dispatch').innerHTML=markup;messageKey=markup}
  clocks()
}
const eventName={
 'handoff.resolved':'Request resolved','call.started':'Call opened','intake.routed':'Triage decision','mcp.completed':'Tool check','proposal.created':'Window proposed',
 'proposal.withdrawn':'Proposal replaced','proposal.confirmed':'Consent received','handoff.queued':'Waiting for dispatcher',
 'handoff.accepted':'Dispatcher accepted','handoff.connected':'Transport connected','media.energy':'Incoming sound',
 'media.bidirectional':'Two-way audio reported','media.disconnected':'Participant left','voice.first_playback':'Reply playback started',
 'voice.barge_in':'Reply interrupted','voice.asr_final':'Speech endpoint','handoff.timed_out':'Transfer timed out'
}
function replay(){
  if(!state){
    $('ops').innerHTML='<article class="panel empty"><h2>No call in this tab</h2><p>Start a request to inspect its decisions, tool evidence and audio timings.</p><a class="btn" href="/desk">Start a call</a></article>'
    return
  }
  const past=recentCalls()
  const picker=`<div class="historyPick"><label for="past">Request</label><select id="past">${past.map(x=>`<option value="${esc(x.id)}" ${x.id===state.id?'selected':''}>${new Date(x.at).toLocaleTimeString()} · ${esc(x.issue)} · ${esc(x.id.slice(0,6))}</option>`).join('')}</select></div>`
  const log=state.events
  const checks=log.filter(e=>e.event==="mcp.completed"), passed=checks.filter(e=>e.ok).length
  const chosen=log[historyIndex]
  const elapsed=e=>'+'+Math.max(0,e.at-log[0].at).toFixed(2)+'s'
  const name=e=>eventName[e.event]||e.event.replaceAll(/[._]/g,' ')
  $('actions').innerHTML=button('play',runTimer?'Pause':'Play trace','','play')+button('export','Export JSON')
  $('ops').innerHTML=picker+`<section class="grid"><article class="panel"><div class="row"><h2>Decision timeline</h2><small>${log.length} events</small></div><div class="box" style="margin-top:15px">${passed}/${checks.length} tool checks passed · ${log.filter(e=>e.event==="voice.barge_in").length} interruptions · ${esc(status(state))}</div>
  <div class="log">${log.map((e,i)=>button('event:'+i,`<time>${elapsed(e)}</time> ${esc(name(e))} ${esc(e.tool||'')}`,i===historyIndex?'active':'')).join('')}</div></article>
  <article class="panel detail"><div class="row"><small>Event ${historyIndex+1} of ${log.length}</small><span class="tag">${elapsed(chosen)}</span></div>
  <input aria-label="Timeline position" id="scrub" type="range" min="0" max="${log.length-1}" value="${historyIndex}">
  <h2>${esc(name(chosen))}</h2>
  <div>${chosen.duration_ms!=null?'Duration · '+chosen.duration_ms+' ms':''}
  <p>${chosen.source==='browser-reported'?'Measured by the browser, not a server guarantee.':chosen.proof?'Signed read-only tool result. The schedule is illustrative; no slot was reserved.':'Server event · transcript excluded.'}</p></div>
  <details open><summary>Event data</summary><pre>${esc(JSON.stringify(chosen,null,2))}</pre></details></article></section>`
  const active=document.querySelector('.log .active')
  active.parentNode.scrollTop=active.offsetTop-active.parentNode.offsetTop-150
}
async function refresh(){
  if(isStaff()){
    inbox=await send('/v1/inbox',null,staff)
    const visible=visibleRequests()
    if(!visible.some(x=>x.id===access?.id)){
      if(room.joined)room.leave()
      access=visible.length?{id:visible[0].id}:null
      state=null
    }
  }
  if(!access){render();return}
  const target=access.id
  try{
    const next=await api()
    if(target!==access?.id)return
    if(next.role!==(view==='dispatch'?'dispatcher':'caller'))throw Error('Open a valid call link.')
    if(!state||next.version!==state.version||view==='dispatch')sync(next)
  }catch(e){
    if(e.status===404||e.status===403){
      if(!isStaff())cache.removeItem(view==='dispatch'?'invite':'call')
      if(view==='dispatch'&&!isStaff())cache.removeItem('staff')
      access=state=null;render()
    }
    throw e
  }
}

async function action(id){
  if(id==='speak'){
    if(!state)await create()
    try{await voice.start(wsUrl(),key())}catch{voice.fail('Microphone unavailable. Check permissions or type your issue.')}
  }else if(id==='stop')voice.stop()
  else if(id==='reset'){
    voice.stop();room.leave(false)
    if(state&&!['ended','resolved','callback_requested','acknowledged'].includes(state.status))
      await api('/caller/end',{version:state.version,request_id:crypto.randomUUID()})
    cache.removeItem('call');location.replace('/desk')
  }else if(id==='copy'){
    await navigator.clipboard.writeText(handoffLink())
    document.querySelector('[data-action="copy"]').textContent='Copied'
  }else if(id==='correct'){
    voice.cancel();$('text').focus();$('text').placeholder='For example: actually, in the bathroom'
  }else if(id==='confirm'){
    voice.stop()
    sync(await api('/confirm',{version:state.version,request_id:crypto.randomUUID(),draft_id:state.draft.id}))
  }else if(['end','retry','callback'].includes(id)){
    voice.stop();room.leave(false)
    sync(await api('/caller/'+id,{version:state.version,request_id:crypto.randomUUID()}))
  }else if(['accept','decline','acknowledge','resolve'].includes(id)){
    sync(await api('/dispatcher/'+id,{}))
  }else if(id==='join'){
    voice.stop();await room.join(wsUrl(),key(),state.role)
  }else if(id==='leave')room.leave()
  else if(id==='logout'){
    room.leave();cache.removeItem('invite');cache.removeItem('staff');location.replace('/dispatch')
  }else if(id.startsWith('select:')&&isStaff()&&!room.joined){
    access={id:id.slice(7)};await refresh()
  }else if(id.startsWith('event:')){historyIndex=Number(id.slice(6));replay()}
  else if(id==='play'){
    if(runTimer){clearInterval(runTimer);runTimer=null}
    else{
      if(historyIndex===state.events.length-1)historyIndex=0
      runTimer=setInterval(()=>{
        if(historyIndex<state.events.length-1)historyIndex++
        if(historyIndex>=state.events.length-1){clearInterval(runTimer);runTimer=null}
        replay()
      },1200)
    }
    replay()
  }else if(id==='export'){
    const el=document.createElement('a')
    el.href=URL.createObjectURL(new Blob([JSON.stringify(state.events,null,2)],{type:'application/json'}))
    el.download='sunosentry-events.json';el.click();setTimeout(()=>URL.revokeObjectURL(el.href),1000)
  }else{
    const example={water:'Water is leaking under my kitchen sink.',heat:'The heating stopped.',locked:'I am locked out.',human:'Can I speak to a dispatcher?'}[id]
    if(example)await turn(example)
  }
}
document.addEventListener('click',e=>{
  const id=e.target.closest('[data-action]')?.dataset.action
  if(id)execute(()=>action(id))
})
document.addEventListener('change',e=>{
  if(['teamFilter','stageFilter'].includes(e.target.id)){
    if(room.joined){messageKey='';dispatch();alertUser('Leave audio before switching queues.');return}
    filterTeam=$('teamFilter').value;filterStage=$('stageFilter').value
    e.target.blur();messageKey='';execute(refresh)
  }
  if(e.target.id==='past'){
    clearInterval(runTimer);runTimer=null;historyIndex=0
    access=recentCalls().find(x=>x.id===e.target.value);state=null;execute(refresh)
  }
  if(e.target.id==='scrub'){historyIndex=Number(e.target.value);replay()}})
document.addEventListener('submit',e=>{
  if(!['composer','login'].includes(e.target.id))return
  e.preventDefault()
  if(e.target.id==='login'){
    execute(async()=>{
      const secret=e.target.querySelector('input').value.trim()
      inbox=await send('/v1/inbox',null,secret)
      cache.staff=staff=secret;await refresh()
    })
  }else if(e.target.id==='composer'&&$('text').value.trim()&&!working){
    const text=$('text').value.trim()
    execute(async()=>{await turn(text);$('text').value=''})
  }
})
window.addEventListener('pagehide',()=>{voice.stop();room.leave()})
for(const tab of ['caller','ops','dispatch','lab','settings'])$(tab).hidden=tab!==view
document.querySelector(`nav a[href="/${view==='caller'?'desk':view}"]`).setAttribute('aria-current','page')
$('sectionTitle').textContent=({caller:'Voice desk',ops:'Call history',lab:'Voice lab',dispatch:'Dispatch',settings:'Settings'})[view]
document.title=$('sectionTitle').textContent+' · SunoSentry'
$('crumb').textContent=['lab','settings'].includes(view)?'Management':'Operations'
if(view==='settings'){
  $('title').textContent='Workspace settings'
  $('eyebrow').textContent='Manage your assistant, routing rules and response targets.'
  settings(config,esc)
}else if(view==='lab'){
  $('eyebrow').textContent='Recorded model comparison'
  $('title').textContent='Voice lab'
  const {lab}=await import('./voice-lab.mjs')
  await lab($('lab'),esc)
}else if(view==='caller'){
  draw($('orb'),voice)
  setInterval(()=>{if(state&&!['ended','resolved'].includes(state.status))$('elapsed').textContent=hhmm(Date.now()-started)},500)
}else{
  $('eyebrow').textContent=view==='ops'?'Review decisions, tool results and audio events from this tab.':'Manage incoming transfers and follow-up requests.'
  $('title').textContent=view==='ops'?'Call history':'Dispatch inbox'
}
if(view==='dispatch')setInterval(clocks,1000)
async function health(){
  try{
    const h=await send('/health')
    const ready=h.voice&&h.models.speech_in==='ready'&&h.models.speech_out==='ready'
    $('health').textContent=!h.voice?'Text only':ready?'Voice ready':Object.values(h.models).includes('failed')?'Voice limited':'Warming up'
    $('healthDot').classList.toggle('ok',ready)
    if(!ready&&h.voice)setTimeout(health,6000)
  }catch{$('health').textContent='Status unavailable'}
}
health()
render()
if(!['lab','settings'].includes(view))try{await refresh()}catch(e){alertUser(e.message)}
if(['caller','dispatch'].includes(view))setInterval(()=>{
  if(!working&&(isStaff()||state&&!editable()&&!['ended','resolved'].includes(state.status)||invite))refresh().catch(e=>alertUser(e.message))
},1500)

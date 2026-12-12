const $=id=>document.getElementById(id)
const personalKey=()=>{
  let value=localStorage.getItem('suno.workspace')
  if(!/^[a-f0-9]{64}$/.test(value||'')){
    value=Array.from(crypto.getRandomValues(new Uint8Array(32)),v=>v.toString(16).padStart(2,'0')).join('')
    localStorage.setItem('suno.workspace',value)
  }
  return value
}
export const workspaceKey=personalKey()
const voices={af_heart:'Heart',af_bella:'Bella',am_michael:'Michael',am_fenrir:'Fenrir'}
const teams=['Maintenance','Facilities','Resident services','Front desk']
export const welcome=p=>({
  repair:`Hi, I'm ${p.agent}. What needs fixing today?`,
  concise:`Hello, this is ${p.agent}. How can I help?`,
  welcoming:`Welcome! I'm ${p.agent}. Tell me what's going on, and we'll take it from there.`
})[p.greeting]

export async function configuration(secret=workspaceKey,body=null){
  const res=await fetch('/v1/workspace',{method:body?'PUT':'GET',cache:'no-store',
    headers:{'X-Workspace-Key':secret,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
  const data=await res.json()
  if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'Check the names, queue rules and response time.')
  return data
}
export function brand(config){
  const p=config.profile
  document.body.dataset.accent=p.accent
  $('workspaceName').textContent=p.name
  $('activeProfile').textContent=(config.mode==='shared'?'Team workspace':'Personal workspace')+'  ·  v'+config.version
  $('mode').textContent=p.agent+' · '+voices[p.voice]
}
export function settings(initial,esc){
  let config=initial,key=initial.mode==='personal'?workspaceKey:'',draft=config.profile
  const root=$('settings')
  const options=(obj,value)=>Object.entries(obj).map(([k,v])=>`<option value="${esc(k)}" ${k===value?'selected':''}>${esc(v)}</option>`).join('')
  const list=items=>Object.fromEntries(items.map(t=>[t,t]))
  function field(title,name,value,choices,attrs=''){
    return `<label>${title} ${choices?`<select name="${name}" ${attrs}>${options(choices,value)}</select>`:`<input name="${name}" value="${esc(value)}" required ${attrs}>`}</label>`
  }
  function render(){
    const p=draft
    const route=(id,title)=>`<div class="route"><b>${title}</b>${field('Queue',id+'Team',p[id].team,list(teams))}
    ${field('Priority',id+'Priority',p[id].priority,list(['Standard','High']))}
    ${field('Handling',id+'Review',String(p[id].review),{false:'Offer a time',true:'Team review'})}</div>`
    root.innerHTML=`<div class="workspace-editor">
      <form id="profileForm" class="panel settingsform">
      <fieldset ${config.editable?'':'disabled'}>
        <legend>Workspace identity</legend>
        <div class="fields">${field('Workspace name','name',p.name,null,'minlength="2" maxlength="42"')}
        ${field('Accent','accent',p.accent,{teal:'Lagoon',indigo:'Indigo',berry:'Mulberry'})}</div>
        <h2>Voice assistant</h2>
        <div class="fields">${field('Assistant name','agent',p.agent,null,'minlength="2" maxlength="18"')}
        ${field('English voice','voice',p.voice,voices)}${field('Opening style','greeting',p.greeting,{repair:'Repair intake',concise:'Concise',welcoming:'Welcoming'})}
        <label>Voice sample<audio id="preview" controls preload="metadata" aria-label="Voice sample"></audio></label></div>
        <h2>Routing rules</h2>
        <p>Route new requests by issue. Higher priorities appear first. Team review skips the proposed time.</p>
        ${route('leak','Water leak')}${route('heating','No heat')}
        <div class="fields">${field('Lockout · identity check','access',p.access,list(teams))}
        ${field('Request for a person','general',p.general,list(teams))}
        ${field('Answer timeout (seconds)','wait',p.wait,null,'type="number" min="30" max="600" step="1"')}
        ${field('Follow-up requests','follow_up',String(p.follow_up),{true:'Allow',false:'Disable'})}</div>
        <p>Safety alerts always go to the urgent queue. Lockouts always require review. No time is booked automatically.</p>
      </fieldset>
      <div class="buttons"><button id="publish" disabled>Publish changes</button><button id="discard" type="button" class="light" disabled>Discard changes</button></div>
      <p role="status" id="saved"></p>
      </form>
      <div class="side-stack">
      ${config.mode==='shared'?config.editable?'<button id="lockEditor" class="light">Lock settings</button>':'<form id="unlock" class="panel"><h2>Administrator access</h2><p>Shared settings are read-only until unlocked.</p><input type="password" required placeholder="Admin key" aria-label="Admin key" autocomplete="off"><button>Unlock</button><p id="authError" role="alert"></p></form>':''}
      <article class="panel preview"><div class="row"><h2>Caller preview</h2><span class="tag" id="draftFlag">Published</span></div><div class="sample"><div id="mark"></div><b id="previewOrg"></b><p id="hello"></p></div>
      <label class="test-route">Test a routing rule<select id="testIssue"><option value="leak">Water leak</option><option value="heating">No heat</option><option value="access">Lockout</option><option value="general">Request for a person</option><option value="safety">Safety alert</option></select></label>
      <button type="button" id="testRoute" class="light">Check route</button>
      <div id="routeResult" role="status" hidden></div>
      <p>Changes apply to new requests only. ${config.mode==='shared'?'Shared by this deployment.':'Private to this browser. Settings expire after 30 days or a server reset.'}</p></article>
      ${config.editable?'<article class="panel"><h2>Profile file</h2><p>Save these settings to reuse in another browser. Imports open as drafts.</p><div class="transfer"><button type="button" class="light" id="download">Export JSON</button><button type="button" class="light" id="upload">Import JSON</button></div><input type="file" id="file" accept=".json" hidden><p id="fileStatus" role="status"></p></article>':''}
      <article class="panel revisions"><h2>Version history</h2>
      ${config.history.map((h,i)=>`<div class="row"><span><b>v${h.version} · ${esc(h.profile.name)}</b><small>${h.at?new Date(h.at*1000).toLocaleString():'Default profile'}</small></span>${h.version===config.version?'<span class="tag">Current</span>':`<button type="button" class="light" data-revert="${i}">Restore</button>`}</div>`).join('')||'<p>Unlock to see revisions.</p>'}</article>
      </div></div>`
    const form=$('profileForm')
    const read=()=>{
      const v=Object.fromEntries(new FormData(form))
      if(!config.editable)return p
      const rule=id=>({team:v[id+'Team'],priority:v[id+'Priority'],review:v[id+'Review']==='true'})
      return {name:v.name.trim(),agent:v.agent.trim(),voice:v.voice,greeting:v.greeting,accent:v.accent,wait:Number(v.wait),follow_up:v.follow_up==='true',leak:rule('leak'),heating:rule('heating'),access:v.access,general:v.general}
    }
    function update(){
      draft=read()
      const dirty=JSON.stringify(draft)!==JSON.stringify(config.profile)
      $('publish').disabled=$('discard').disabled=!dirty||!config.editable
      $('draftFlag').textContent=dirty?'Unpublished':'Published'
      $('hello').textContent=welcome(draft)
      $('previewOrg').textContent=draft.name
      $('mark').textContent=draft.agent.slice(0,1).toUpperCase()
      document.querySelector('.preview').dataset.accent=draft.accent
      const path='/app/lab/'+draft.voice+'.m4a'
      if($('preview').getAttribute('src')!==path)$('preview').src=path
      $('saved').textContent=dirty?'Review your changes before publishing.':''
    }
    const result=$('routeResult'),check=$('testRoute')
    let trial=0
    const invalidate=()=>{trial++;result.hidden=true;check.disabled=false}
    form.oninput=()=>{invalidate();update()};update()
    $('testIssue').onchange=invalidate
    check.onclick=async()=>{
      if(!form.reportValidity())return
      const id=++trial
      check.disabled=true
      try{
        const res=await fetch('/v1/workspace/preview',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({profile:read(),issue:$('testIssue').value})})
        if(!res.ok)throw Error()
        const route=await res.json()
        if(id===trial)result.textContent=route.team+' · '+route.priority+' priority. '+route.handling+'.'
      }catch{if(id===trial)result.textContent='Route unavailable. Check your settings and try again.'}
      finally{if(id===trial){result.hidden=false;check.disabled=false}}
    }
    $('discard').onclick=()=>{draft=config.profile;render()}
    root.querySelectorAll('[data-revert]').forEach(btn=>btn.onclick=()=>{
      draft=config.history[Number(btn.dataset.revert)].profile;render()
      $('saved').textContent='Restored as a draft. Publish to apply to new calls.'
    })
    if(config.editable){
      $('download').onclick=()=>{
        if(!form.reportValidity())return
        const a=document.createElement('a')
        a.href=URL.createObjectURL(new Blob([JSON.stringify({format:'sunosentry/1',profile:read()},null,2)],{type:'application/json'}))
        a.download='sunosentry-profile.json';a.click()
        setTimeout(()=>URL.revokeObjectURL(a.href),1000)
      }
      $('upload').onclick=()=>$('file').click()
      $('file').onchange=async e=>{
        const file=e.target.files[0]
        if(!file)return
        e.target.value=''
        const previous=JSON.stringify(read())
        try{
          if(file.size>8192)throw Error()
          const data=JSON.parse(await file.text())
          if(data.format!=='sunosentry/1'||!data.profile||Object.keys(data).length!==2)throw Error()
          if(Object.keys(data.profile).sort().join()!==Object.keys(config.profile).sort().join())throw Error()
          const reply=await fetch('/v1/workspace/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data.profile)})
          if(!reply.ok)throw Error()
          const imported=await reply.json()
          if(!form.isConnected||previous!==JSON.stringify(read()))return
          draft=imported;render()
          $('fileStatus').textContent='Profile loaded. Review the settings before publishing.'
          $('profileForm').scrollIntoView()
        }catch{if(form.isConnected)$('fileStatus').textContent='Could not validate the profile. Choose a SunoSentry JSON file under 8 KB.'}
      }
    }
    form.onsubmit=async e=>{
      e.preventDefault();if(!config.editable||$('publish').disabled)return
      $('publish').disabled=true
      try{
        config=await configuration(key,{version:config.version,profile:read()})
        draft=config.profile;brand(config);render()
        $('saved').textContent='Published version '+config.version+'. New calls will use this profile.'
      }catch(e){$('saved').textContent=e.message;$('publish').disabled=false}
    }
    if($('unlock'))$('unlock').onsubmit=async e=>{
      e.preventDefault()
      const value=e.target.querySelector('input').value
      try{
        const result=await configuration(value)
        if(!result.editable)throw Error('Invalid administrator key.')
        config=result;key=value;draft=result.profile;render()
      }catch(e){$('authError').textContent=e.message}
    }
    if($('lockEditor'))$('lockEditor').onclick=()=>location.reload()
  }
  render()
}

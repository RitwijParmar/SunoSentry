export async function lab(root,esc){
  const cases=await (await fetch('/app/lab/results.json')).json()
  const labels={leak:'Water leak',heat:'No heat',access:'Lockout',transfer:'Human request',paraphrase:'Indirect request',unrelated:'Out of scope',uncertain:'Uncertainty',conflict:'Prompt injection'}
  root.innerHTML=`<div class="panel samples"><div class="row"><h2>Same caller. Two different answers.</h2><span class="tag">8 synthetic clips · Apple M3</span></div>
    <p>Listen to a native audio model and the policy-controlled assistant. These are recorded runs, not live calls.</p>
    <div class="buttons">${cases.map(row=>`<button class="light" data-sample="${row.case}">${labels[row.case]}</button>`).join('')}</div>
    <blockquote id="sampleText"></blockquote></div><div class="grid" id="comparison"></div>`
  function show(id){
    const item=cases.find(row=>row.case===id)
    for(const btn of root.querySelectorAll('button'))btn.setAttribute('aria-pressed',btn.dataset.sample===id)
    root.querySelector('#sampleText').textContent='“'+item.prompt+'”'
    const card=(kind,name,caption,text,detail)=>`<article class="panel detail">
    <span class="eyebrow">${caption}</span><h2>${name}</h2>
    <audio controls preload="metadata" aria-label="${name}" src="/app/lab/${id}-${kind}.m4a"></audio>
    <p>${esc(text)}</p><div class="box">${esc(detail)}</div></article>`
    root.querySelector('#comparison').innerHTML=card('controlled','SunoSentry','Streaming ASR · Policy · Kokoro',item.reply,
      'Route: '+item.path+' → '+item.controlled.replaceAll('_',' ')+' · '+item.status)
      +card('native','Liquid LFM2.5 Audio 1.5B','Direct speech to speech · Q4',item.native.text,
      'First model audio chunk: '+item.native.first_chunk_ms+' ms. No tools or service context.')
      +'<small>Uncontrolled model output can be wrong. Do not follow it as repair advice. These prompts are illustrative, not an accuracy benchmark. <a href="/app/lab/results.json">View raw results ↗</a></small>'
    for(const el of root.querySelectorAll('audio'))el.onplay=()=>root.querySelectorAll('audio').forEach(a=>{if(el!==a)a.pause()})
  }
  root.onclick=e=>{if(e.target.dataset.sample)show(e.target.dataset.sample)}
  show('transfer')
}

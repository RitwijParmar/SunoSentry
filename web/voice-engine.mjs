export class Voice {
  constructor(api, phase, onText, onError, timing) {
    Object.assign(this,{api,phase,onText,onError,timing})
    this.epoch=0
    this.level=0
  }
  async start(url,secret) {
    this.running=true
    this.phase('Starting microphone')
    this.ctx=new AudioContext({sampleRate:16000})
    await this.ctx.resume()
    this.stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}})
    if(!this.running){this.stop();return}
    await this.ctx.audioWorklet.addModule('/app/mic-worklet.mjs')
    const ws=this.ws=new WebSocket(url+'/listen')
    const mic=this.ctx.createMediaStreamSource(this.stream)
    const node=this.node=new AudioWorkletNode(this.ctx,'voice-capture')
    let noise=.003,loud=0,quiet=0,onset=0
    node.port.onmessage=({data})=>{
      if(ws.readyState!==1)return
      if(ws.bufferedAmount>64000){this.fail('Network too slow for audio. Reconnect or type.');return}
      ws.send(data)
      const rms=Math.sqrt(data.reduce((s,v)=>s+v*v,0)/data.length)/32768
      if(!loud && !this.play)noise=.96*noise+.04*Math.min(.015,rms)
      this.level=Math.min(1,rms*13)
      if(rms>Math.max(.016,noise*3)){
        if(!loud)onset=performance.now()
        ++loud;quiet=0;this.lastSpeech=performance.now()
        if(loud===2){
          const speaking=!!this.play
          this.cancel()
          if(speaking)this.timing('barge_in',performance.now()-onset)
          this.phase('Listening')
        }
      }else if(++quiet>=3)loud=0
    }
    ws.onopen=()=>ws.send(secret)
    ws.onmessage=({data})=>{
      const msg=JSON.parse(data)
      if(msg.type==='ready'){
        mic.connect(node).connect(this.ctx.destination)
        this.phase('Listening');this.say(performance.now(),this.epoch)
      }else if(msg.type==='busy')this.fail('Voice channels are busy. You can still type.')
      else{
        if(msg.type==='final'){
          this.timing('asr_final',performance.now()-(this.lastSpeech||performance.now()))
          this.cancel()
        }
        this.onText(msg.text,msg.type)
      }
    }
    ws.onclose=()=>{if(this.ws===ws)this.fail('Mic session ended. Start again or type your message.')}
  }
  fail(message){this.stop();this.onError(message)}
  cancel(){
    this.epoch++
    this.abort?.abort()
    if(this.play){this.play.stop();this.play=null}
  }
  async say(start,epoch,finish=false){
    if(epoch!==this.epoch||!this.running)return
    this.phase('Preparing reply')
    this.abort=new AbortController()
    try{
      const signal=this.abort.signal
      const lead=await this.api(signal,'lead')
      if(epoch!==this.epoch||!this.running)return
      if(!lead.byteLength){this.phase('Listening');if(finish)this.stop();return}
      const tail=this.api(signal,'rest').catch(()=>null)
      for(const part of [lead,tail]){
        const bytes=await part
        if(epoch!==this.epoch||!this.running)return
        if(!bytes?.byteLength)break
        const buffer=await this.ctx.decodeAudioData(bytes)
        if(epoch!==this.epoch||!this.running)return
        const play=this.play=this.ctx.createBufferSource()
        play.buffer=buffer
        const meter=this.meter=this.ctx.createAnalyser()
        play.connect(meter).connect(this.ctx.destination)
        this.phase('Speaking')
        await new Promise(resolve=>{
          play.onended=resolve
          play.start()
          if(part===lead)this.timing('first_playback',performance.now()-start)
        })
        if(epoch!==this.epoch)return
        this.play=null
      }
      if(finish)this.stop()
      else this.phase('Listening')
    }catch(e){
      if(epoch===this.epoch && this.running)this.fail('Audio reply unavailable. Read the conversation or type below.')
    }
  }
  muteInput(){
    this.ws?.close();this.ws=null
    this.stream?.getTracks().forEach(t=>t.stop())
    this.node?.disconnect()
  }
  stop(){
    this.running=false;this.cancel();this.muteInput()
    this.ctx?.close().catch(()=>{});this.level=0
    this.phase('Mic off')
  }
}

// Layers of a continuous waveform; volume comes from capture or the reply's analyser.
export function draw(canvas,voice){
  const ctx=canvas.getContext('2d')
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  const bins=new Uint8Array(256)
  let last=0,level=0
  function paint(ms){
    requestAnimationFrame(paint)
    if(ms-last<40||document.hidden)return
    last=ms
    if(voice.play) voice.meter.getByteFrequencyData(bins)
    level=.75*level+.25*(voice.play?Math.max(...bins)/255:voice.level)
    const t=reduced.matches?0:ms*.00055
    const w=canvas.width,h=canvas.height
    ctx.clearRect(0,0,w,h)
    ctx.save();ctx.translate(0,h*.5)
    const mood=document.body.dataset.accent
    const colors=mood==='indigo'?['#7577ff','#83c9ff','#e0bdff']:mood==='berry'?['#ef5bbb','#ffc1c8','#f68cff']:['#26b9fa','#70ffdf','#a6ffae']
    const color=ctx.createLinearGradient(0,0,w,0)
    color.addColorStop(0,colors[0]);color.addColorStop(.46,colors[1]);color.addColorStop(1,colors[2])
    ctx.strokeStyle=color
    for(let i=0;i<72;i++){
      const p=i/71
      ctx.lineWidth=i%13===0?2.2:1.25;ctx.globalAlpha=.16+.54*p
      ctx.beginPath()
      for(let k=0;k<=240;k++){
        const x=k/240,a=x*2-1,r=Math.exp(-a*a*3.4)
        const y=(39+120*r+level*51)*Math.sin(a*7+1.7*p+.6*Math.sin(t*1.8))*
          Math.cos(a*2-1.8*p+.55*Math.cos(t))+(41+level*19)*Math.cos(12*a+p*4+t*1.3)*r+33*(p-.5)
        if(!k)ctx.moveTo(0,y);else ctx.lineTo(w*x,y)
      }
      ctx.stroke()
    }
    ctx.restore()
  }
  requestAnimationFrame(paint)
}

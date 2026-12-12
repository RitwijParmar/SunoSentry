let sdk
function loadSdk(){
  return sdk??=new Promise((resolve,reject)=>{
    const script=document.createElement('script')
    script.src='https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/dist/livekit-client.umd.min.js'
    script.integrity='sha384-aX65yraO8QS/oFwfZYrwxwYQNOd5fnZLlEeTht+DzWet1pPZsczbP7Ha9FaRWYnY'
    script.crossOrigin='anonymous'
    script.onload=()=>resolve(window.LivekitClient)
    script.onerror=()=>{sdk=null;reject(Error('LiveKit client could not load.'))}
    document.head.append(script)
  })
}

export class Handoff{
  constructor(api,update,fail){
    Object.assign(this,{api,update,fail})
    this.audio=document.querySelector('#remote')
  }
  async join(url,key,role){
    this.joined=true;this.update()
    this.ctx=new AudioContext()
    await this.ctx.resume()
    try{
      const conf=await this.api('/room',{})
      this.attempt=conf.attempt
      if(conf.provider==='livekit'){
        const {Room,RoomEvent}=await loadSdk()
        const room=this.room=new Room()
        room.on(RoomEvent.TrackSubscribed,track=>{
          if(track.kind==='audio')this.receive(new MediaStream([track.mediaStreamTrack]))
        })
        room.on(RoomEvent.Disconnected,()=>this.leave())
        room.on(RoomEvent.ParticipantDisconnected,()=>this.leave(false))
        await room.connect(conf.url,conf.token)
        await room.localParticipant.setMicrophoneEnabled(true)
        return
      }
      this.stream=await navigator.mediaDevices.getUserMedia({audio:true})
      const pc=this.pc=new RTCPeerConnection({iceServers:conf.iceServers})
      this.stream.getTracks().forEach(track=>pc.addTrack(track,this.stream))
      const ws=this.ws=new WebSocket(url+'/media')
      const send=(type,payload)=>ws.readyState===1&&ws.send(JSON.stringify({type,payload}))
      ws.onopen=()=>ws.send(key)
      ws.onclose=()=>{if(this.ws===ws)this.leave()}
      pc.ontrack=e=>this.receive(e.streams[0])
      pc.onicecandidate=e=>{if(e.candidate)send('ice',e.candidate)}
      pc.onconnectionstatechange=()=>{
        if(pc.connectionState==='connected')send('media_ready')
        if(['failed','disconnected'].includes(pc.connectionState))this.leave()
      }
      let queue=Promise.resolve()
      const pending=[]
      async function signal({type,payload}){
        if(type==='pair'&&role==='caller'){
          await pc.setLocalDescription(await pc.createOffer())
          send('offer',pc.localDescription)
        }else if(type==='offer'||type==='answer'){
          await pc.setRemoteDescription(payload)
          for(const candidate of pending.splice(0))await pc.addIceCandidate(candidate)
          if(type==='offer'){
            await pc.setLocalDescription(await pc.createAnswer())
            send('answer',pc.localDescription)
          }
        }else if(type==='ice'){
          if(pc.remoteDescription)await pc.addIceCandidate(payload)
          else pending.push(payload)
        }
      }
      ws.onmessage=({data})=>{
        const packet=JSON.parse(data)
        if(packet.type==='peer_left')return this.leave()
        queue=queue.then(()=>signal(packet)).catch(()=>this.leave())
      }
    }catch(e){this.leave();this.fail(e.message)}
  }
  async receive(stream){
    if(!this.joined)return
    this.audio.srcObject=stream
    try{await this.audio.play()}catch{this.leave();this.fail('Enable audio playback and rejoin.');return}
    const analyser=this.ctx.createAnalyser()
    this.ctx.createMediaStreamSource(stream).connect(analyser)
    const data=new Float32Array(analyser.fftSize)
    let reported=0,verified=false
    clearInterval(this.timer)
    this.timer=setInterval(()=>{
      if(this.audio.paused||!stream.active)return
      analyser.getFloatTimeDomainData(data)
      const rms=Math.sqrt(data.reduce((a,b)=>a+b*b,0)/data.length)
      if((rms>=.001&&!verified)||Date.now()-reported>=10000){
        reported=Date.now()
        verified ||= rms>=.001
        this.api('/audio',{attempt:this.attempt,samples:data.length,rms:Math.min(1,rms)})
          .then(this.update).catch(()=>this.leave())
      }
    },150)
  }
  leave(report=true){
    if(!this.joined)return
    this.joined=false
    clearInterval(this.timer)
    this.ws?.close();this.ws=null
    this.pc?.close();this.room?.disconnect()
    this.stream?.getTracks().forEach(t=>t.stop())
    this.ctx?.close()
    this.audio.srcObject=null
    if(report&&this.attempt&&this.room)this.api('/audio',{attempt:this.attempt,samples:0,rms:0,connected:false}).catch(()=>{})
    this.attempt=null
    this.update()
  }
}

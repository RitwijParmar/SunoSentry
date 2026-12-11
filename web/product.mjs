const $ = id => document.getElementById(id);
const credential = new URLSearchParams(location.hash.slice(1));
const dispatcher = location.pathname === '/dispatch';
let callId = credential.get('call'), token = credential.get('key'), snapshot;
let busy = false, worker, pending = new Map(), context, stream, micNode, micSink;
let playSource, audioGeneration = 0, mediaSocket, connection, ice = [], invite = '';
let lastVoiceSeq, refreshInProgress = false;

const states = { intake:'Intake', draft:'Awaiting confirmation', queued:'Waiting for dispatcher',
  accepted:'Dispatcher accepted', connected:'Live human audio', timed_out:'Transfer timed out', declined:'Dispatcher unavailable' };
const canSend = () => snapshot && ['intake','draft','timed_out','declined'].includes(snapshot.status);
const notice = text => { $('notice').textContent = text; };

function item(tag, text, className) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (className) el.className = className;
  return el;
}

async function request(path, data) {
  const response = await fetch(path, {method:data === undefined ? 'GET' : 'POST', cache:'no-store',
    headers:{'Content-Type':'application/json', ...(token ? {Authorization:`Bearer ${token}`} : {})},
    ...(data === undefined ? {} : {body:JSON.stringify(data)})});
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The request could not be completed.');
  return body;
}

const callPath = (suffix='') => `/v1/calls/${callId}${suffix}`;

function render(next) {
  if (snapshot && next.version < snapshot.version) return;
  snapshot = next;
  $('state').textContent = states[next.status];
  if (next.status === 'queued' && micNode) stopIntake();
  if (['timed_out','declined'].includes(next.status) && mediaSocket) stopMedia();
  const messages = $('messages');
  messages.replaceChildren(...next.turns.map(turn => item('div', turn.text, `message ${turn.role}`)));
  messages.scrollTop = messages.scrollHeight;
  const proposal = $('proposal');
  proposal.hidden = dispatcher || !next.draft;
  if (next.draft && !dispatcher) {
    const button = item('button','Confirm this window');
    button.disabled = busy;
    button.onclick = () => command('/confirm', { draft_id:next.draft.id });
    proposal.replaceChildren(item('strong', next.draft.window), item('p', next.draft.policy), button);
  }
  $('brief').replaceChildren();
  if (next.brief) {
    const brief = next.brief;
    $('brief').append(item('strong', brief.reason), item('p', [brief.issue, brief.window].filter(Boolean).join(' · ')));
    if (brief.policy) $('brief').append(item('p', brief.policy));
  }
  $('events').replaceChildren(...next.events.slice().reverse().map(event => {
    const row = item('li', event.event.replaceAll('.', ' · '));
    for (const attempt of event.attempts ?? []) row.append(item('small', `${attempt.model.split('/').at(-1)} · ${attempt.outcome} · ${attempt.duration_ms} ms (browser)`));
    if (event.tool) {
      row.append(item('small', `${event.tool} · ${event.ok ? 'verified' : 'unavailable'}`));
      const details = document.createElement('details');
      details.append(item('summary','Evidence digest'), item('small', event.proof?.result_digest ?? 'Unavailable'));
      row.append(details);
    }
    return row;
  }));
  for (const id of ['send','message','human']) $(id).disabled = !canSend() || busy;
  $('mic').disabled = !canSend() && !micNode;
  $('sample-wrap').hidden = !canSend();
  $('audio-sample').disabled = busy;
  $('start').disabled = busy || !!callId;
  for (const id of ['accept','decline']) $(id).disabled = busy || next.status !== 'queued';
  $('join').hidden = !['accepted','connected'].includes(next.status) || !!mediaSocket;
  $('leave').hidden = !mediaSocket;
  if (next.status === 'timed_out') notice('No dispatcher joined in time. You can request another transfer.');
  if (next.status === 'declined') notice('The dispatcher declined this transfer. You can request another.');
}

async function command(suffix, data={}, calledVersion=snapshot?.version) {
  if (busy) return;
  busy = true;
  if (snapshot) render(snapshot);
  try {
    const callerCommand = ['/turns','/confirm'].includes(suffix);
    const next = await request(callPath(suffix), callerCommand ? {version:calledVersion, request_id:crypto.randomUUID(), ...data} : {});
    render(next);
    if (!dispatcher && callerCommand && context) void speak(next.turns.at(-1)?.text);
  } catch (error) {
    notice(error.message);
    void refresh();
  } finally {
    busy = false;
    if (snapshot) render(snapshot);
  }
}

async function refresh() {
  if (!callId || !token || refreshInProgress || document.hidden) return;
  refreshInProgress = true;
  try { render(await request(callPath())); } catch (error) { notice(error.message); }
  finally { refreshInProgress = false; }
}

function inference(kind, input, milliseconds) {
  if (!worker) {
    worker = new Worker('/app/model-worker.mjs', {type:'module'});
    worker.onmessage = ({data}) => {
      const resolve = pending.get(data.id);
      pending.delete(data.id);
      resolve?.(data);
    };
    worker.onerror = () => {
      for (const resolve of pending.values()) resolve({error:'Model worker unavailable'});
      pending.clear();
      worker.terminate();
      worker = undefined;
    };
  }
  const id = crypto.randomUUID();
  return new Promise(resolve => {
    const timeout = setTimeout(() => {
      pending.delete(id);
      worker?.terminate();
      worker = undefined;
      for (const complete of pending.values()) complete({error:'Model worker restarted'});
      pending.clear();
      resolve({error:'Model took too long'});
    }, milliseconds);
    pending.set(id, data => { clearTimeout(timeout); resolve(data); });
    worker.postMessage({id, kind, input});
  });
}

function stopSpeaking() {
  audioGeneration++;
  if (playSource) { playSource.stop(); playSource = undefined; }
}

async function speak(text) {
  if (!context || !text || mediaSocket) return;
  stopSpeaking();
  const generation = audioGeneration;
  const result = await inference('output', text, 45000);
  if (generation !== audioGeneration || !context || mediaSocket) return;
  if (result.error) { notice('Voice playback is unavailable. The response is visible in the call.'); return; }
  const buffer = context.createBuffer(1, result.value.length, result.rate);
  buffer.copyToChannel(result.value, 0);
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(context.destination);
  source.onended = () => { if (playSource === source) playSource = undefined; };
  playSource = source;
  source.start();
}

function stopIntake() {
  if (micNode) {
    micNode.port.onmessage = null;
    micNode.disconnect();
    micSink?.disconnect();
    micNode = undefined;
  }
  if (!mediaSocket) { stream?.getTracks().forEach(track => track.stop()); stream = undefined; }
  $('mic').textContent = 'Enable microphone';
  if (snapshot) $('mic').disabled = !canSend();
}

async function sendSpeech(audio, rate, sequence, fromFile=false) {
  if (busy || !canSend()) return;
  const version = snapshot.version;
  notice('Transcribing locally. First use downloads the speech model.');
  const length = Math.floor(audio.length * 16000 / rate);
  const offline = new OfflineAudioContext(1, length, 16000);
  const audioBuffer = offline.createBuffer(1, audio.length, rate);
  audioBuffer.copyToChannel(audio, 0);
  const node = offline.createBufferSource();
  node.buffer = audioBuffer;
  node.connect(offline.destination);
  node.start();
  const pcm = (await offline.startRendering()).getChannelData(0);
  let attempts = [];
  const speech = await inference('speech', pcm, 55000);
  if (lastVoiceSeq !== sequence || version !== snapshot?.version || (!micNode && !fromFile)) return;
  if (speech.error || !speech.value) { notice(speech.error ? 'Could not load speech recognition. You can type instead.' : 'I didn’t catch that. Please try again.'); return; }
  attempts.push({model:speech.model, duration_ms:speech.duration_ms, outcome:'returned'});
  const text = speech.value.trim().slice(0,800);
  await submitText(text, version, attempts, sequence);
}

async function submitText(text, version=snapshot?.version, attempts=[], sequence) {
  if (!canSend() || busy) return;
  let issue = 'clarify';
  // The server runs authoritative safety rules. This browser shortcut avoids loading an LLM on common turns.
  const obvious = /\b(water leak|leak\w* under|water (?:is )?(?:dripping|pooling)|burst pipe|flood|no heat|furnace (?:stopped|quit|broke)|heating (?:went out|stopped)|locked out|gas|smoke|fire|spark|dispatcher|human|representative)\b/i.test(text);
  if (!obvious && typeof WebAssembly === 'object') {
    busy = true;
    render(snapshot);
    try {
      for (const kind of ['lite','specialist']) {
        if (sequence !== undefined && sequence !== lastVoiceSeq) break;
        notice(kind === 'lite' ? 'Checking the issue locally.' : 'Checking the ambiguous issue with the specialist.');
        const started = performance.now();
        const result = await inference(kind, text, kind === 'lite' ? 20000 : 14000);
        const model = result.model ?? `onnx-community/Qwen3-${kind === 'lite' ? '0.6' : '1.7'}B-ONNX`;
        attempts.push({model, duration_ms:result.duration_ms ?? Math.round(performance.now() - started), outcome:result.error ? 'failed' : result.value === 'clarify' ? 'abstained' : 'returned'});
        if (result.value && result.value !== 'clarify') { issue = result.value; break; }
        if (result.error && !navigator.gpu) break;
      }
    } finally { busy = false; }
  }
  if (sequence !== undefined && sequence !== lastVoiceSeq) { render(snapshot); return; }
  notice('');
  await command('/turns', {text, issue_hint:issue, attempts}, version);
}

async function microphone() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('Microphone access requires HTTPS or localhost.');
  stream ??= await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true, noiseSuppression:true}, video:false});
  return stream;
}

async function enableIntake() {
  if (micNode) { stopSpeaking(); stopIntake(); return; }
  if (!canSend()) return;
  try {
    const input = await microphone();
    context ??= new AudioContext();
    await context.resume();
    await context.audioWorklet.addModule('/app/mic-worklet.mjs');
    const source = context.createMediaStreamSource(input);
    micNode = new AudioWorkletNode(context, 'suno-segmenter');
    micSink = context.createGain();
    micSink.gain.value = 0;
    source.connect(micNode).connect(micSink).connect(context.destination);
    micNode.port.onmessage = ({data}) => {
      if (data.type === 'speech-start') { lastVoiceSeq = crypto.randomUUID(); stopSpeaking(); }
      if (data.type === 'speech-end') void sendSpeech(data.audio, context.sampleRate, lastVoiceSeq).catch(error => notice(error.message));
    };
    $('mic').textContent = 'Mute microphone';
    notice('Listening. Start speaking whenever you’re ready.');
  } catch (error) { stopIntake(); notice(error.message); }
}

function stopMedia() {
  const socket = mediaSocket;
  mediaSocket = undefined;
  socket?.close();
  connection?.close();
  connection = undefined;
  stream?.getTracks().forEach(track => track.stop());
  stream = undefined;
  ice = [];
  $('remote-audio').srcObject = null;
  $('remote-audio').hidden = true;
  if (snapshot) render(snapshot);
}

async function peer(socket, input) {
  connection?.close();
  ice = [];
  const pc = new RTCPeerConnection({iceServers:[{urls:'stun:stun.l.google.com:19302'}]});
  connection = pc;
  for (const track of input.getTracks()) pc.addTrack(track, input);
  pc.onicecandidate = ({candidate}) => { if (candidate && socket.readyState === 1) socket.send(JSON.stringify({type:'ice', payload:candidate})); };
  pc.ontrack = ({streams}) => { $('remote-audio').srcObject = streams[0]; $('remote-audio').hidden = false; };
  pc.onconnectionstatechange = () => {
    if (pc !== connection) return;
    if (pc.connectionState === 'connected' && socket.readyState === 1) {
      socket.send(JSON.stringify({type:'media_ready'}));
      notice('Live audio connected. The dispatcher and caller can speak directly.');
    }
    if (pc.connectionState === 'failed') { stopMedia(); notice('Audio could not connect on this network. Both participants can try again.'); }
  };
  if (!dispatcher) {
    await pc.setLocalDescription(await pc.createOffer());
    socket.send(JSON.stringify({type:'offer', payload:pc.localDescription}));
  }
}

async function joinMedia() {
  if (mediaSocket || !['accepted','connected'].includes(snapshot?.status)) return;
  try {
    stopSpeaking();
    stopIntake();
    const input = await microphone();
    const socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}${callPath('/media')}`);
    mediaSocket = socket;
    socket.onopen = () => { socket.send(token); notice('Waiting for the other participant to join audio.'); };
    let operations = Promise.resolve();
    socket.onmessage = ({data}) => {
      operations = operations.then(async () => {
        const {type,payload} = JSON.parse(data);
        if (socket !== mediaSocket) return;
        if (type === 'pair') await peer(socket, input);
        if (type === 'peer_left') { connection?.close(); connection = undefined; notice('The other participant left audio.'); }
        if (type === 'ice' && connection) {
          if (connection.remoteDescription) await connection.addIceCandidate(payload);
          else ice.push(payload);
        }
        if (['offer','answer'].includes(type) && connection) {
          await connection.setRemoteDescription(payload);
          for (const candidate of ice.splice(0)) await connection.addIceCandidate(candidate);
          if (type === 'offer') {
            await connection.setLocalDescription(await connection.createAnswer());
            socket.send(JSON.stringify({type:'answer', payload:connection.localDescription}));
          }
        }
      }).catch(() => { stopMedia(); notice('Audio setup failed. Try joining again.'); });
    };
    socket.onclose = () => { if (mediaSocket === socket) { stopMedia(); notice('The audio session closed. You can rejoin while the transfer is open.'); } };
    render(snapshot);
  } catch (error) { notice(error.message); }
}

$('start').onclick = async () => {
  $('start').disabled = true;
  try {
    const session = await request('/v1/calls', {});
    callId = session.id;
    token = session.caller;
    const shortLink = (path,key) => `${location.origin}${path}#${new URLSearchParams({call:callId,key})}`;
    history.replaceState(null,'',shortLink(location.pathname,token));
    invite = shortLink('/dispatch',session.dispatcher);
    $('operator-invite').hidden = false;
    $('operator-link').href = invite;
    await refresh();
  } catch (error) { notice(error.message); $('start').disabled = false; }
};
$('copy').onclick = async () => { try { await navigator.clipboard.writeText(invite); notice('Dispatcher link copied.'); } catch { notice('Open the dispatcher link and copy it from the address bar.'); } };
$('message-form').onsubmit = event => {
  event.preventDefault();
  const text = $('message').value.trim();
  if (text) { $('message').value = ''; void submitText(text); }
};
$('human').onclick = () => command('/turns', {text:'I want to speak with a dispatcher.'});
$('mic').onclick = enableIntake;
$('audio-sample').onchange = async event => {
  const [sample] = event.target.files;
  event.target.value = '';
  if (!sample || !canSend() || busy) return;
  if (sample.size > 8_000_000) { notice('Choose an audio sample under 8 MB.'); return; }
  try {
    context ??= new AudioContext();
    await context.resume();
    const decoded = await context.decodeAudioData(await sample.arrayBuffer());
    if (decoded.duration > 15) { notice('Choose an audio sample up to 15 seconds.'); return; }
    lastVoiceSeq = crypto.randomUUID();
    stopSpeaking();
    await sendSpeech(decoded.getChannelData(0), decoded.sampleRate, lastVoiceSeq, true);
  } catch (error) { notice(`Could not read the audio sample. ${error.message}`); }
};
$('accept').onclick = () => command('/dispatcher/accept');
$('decline').onclick = () => command('/dispatcher/decline');
$('join').onclick = joinMedia;
$('leave').onclick = stopMedia;
if (dispatcher) {
  $('role').textContent = 'Dispatcher workspace';
  $('title').textContent = 'Take over a call.';
  $('summary').textContent = 'Review the handoff brief, accept the request, and join the caller’s audio.';
  $('side-title').textContent = 'Handoff brief';
  $('caller-controls').hidden = true;
  $('dispatcher-controls').hidden = false;
  if (!callId || !token) notice('Open a dispatcher link from the caller’s workspace.');
}
if (callId && token) { $('start').disabled = true; void refresh(); }
setInterval(refresh, 2000);
document.addEventListener('visibilitychange', () => void refresh());
window.addEventListener('pagehide', () => { stopIntake(); stopMedia(); worker?.terminate(); });

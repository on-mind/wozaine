/* 虚拟板子前端：打开页面即连桥接（管理台显示在线）；拍一下开始对话；麦克风或打字都行 */
const btn = document.getElementById('btn');
const statusEl = document.getElementById('status');
const logEl = document.getElementById('log');
const textInput = document.getElementById('textInput');
const textSend = document.getElementById('textSend');

let ws = null, audioCtx = null, micStream = null, scriptNode = null, gainNode = null;
let active = false, playTime = 0;
const SR = 16000;

function log(cls, text) {
  const d = document.createElement('div');
  d.className = cls; d.textContent = text;
  logEl.appendChild(d); logEl.scrollTop = logEl.scrollHeight;
}
function setStatus(t) { statusEl.textContent = t; }

/* 页面打开即连接桥接，让管理台能看到「设备在线」 */
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const host = location.hostname;
  const wsUrl = proto + '://' + host + ':3100/ws';
  ws = new WebSocket(wsUrl);
  ws.binaryType = 'arraybuffer';

  ws.onopen = () => setStatus('已连上服务器，等桥接握手…');
  ws.onerror = () => setStatus('连接出错');
  ws.onclose = () => {
    if (active) teardown('连接断开，10 秒后重连');
    setTimeout(connect, 10000);
  };
  ws.onmessage = (ev) => {
    if (typeof ev.data !== 'string') return;
    const evt = JSON.parse(ev.data);
    if (evt.type === 'hello') {
      btn.disabled = false; btn.textContent = '拍一下（开始）';
      setStatus('板子已上线。点「拍一下」开始对话，或直接打字');
      log('ai', '【板子已上线，桥接待入完成】');
    } else if (evt.type === 'stt') {
      log('me', '我：' + (evt.text || ''));
    } else if (evt.type === 'tts' && evt.state === 'start') {
      btn.classList.remove('listening'); btn.classList.add('speaking'); btn.textContent = '回复中';
    } else if (evt.type === 'tts' && evt.state === 'stop') {
      btn.classList.remove('speaking');
      if (active) { btn.classList.add('listening'); btn.textContent = '说完了，点一下再拍'; }
    } else if (evt.type === 'audio') {
      playPcm(evt.pcm);
    } else if (evt.type === 'audio_chunk') {
      // 打字模式的回复：MP3 base64
      log('ai', 'AI：' + (evt.text || ''));
      playMp3('data:' + evt.audio_mime + ';base64,' + evt.audio_base64);
    } else if (evt.type === 'error') {
      setStatus('出错：' + evt.error);
    }
  };
}

async function startTalk() {
  btn.disabled = true;
  if (!audioCtx || !micStream) {
    try {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
      });
    } catch (e) { setStatus('打不开麦克风：' + e.message); btn.disabled = false; return; }
    audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: SR });
    playTime = audioCtx.currentTime + 0.1;
    const src = audioCtx.createMediaStreamSource(micStream);
    scriptNode = audioCtx.createScriptProcessor(4096, 1, 1);
    gainNode = audioCtx.createGain(); gainNode.gain.value = 0; // 不外放，防啸叫
    src.connect(scriptNode); scriptNode.connect(gainNode); gainNode.connect(audioCtx.destination);
    scriptNode.onaudioprocess = (e) => {
      if (!ws || ws.readyState !== 1 || !active) return;
      const f = e.inputBuffer.getChannelData(0);
      const int16 = new Int16Array(f.length);
      for (let i = 0; i < f.length; i++) { const s = Math.max(-1, Math.min(1, f[i])); int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff; }
      ws.send(int16.buffer);
    };
  }
  active = true;
  ws.send(JSON.stringify({ type: 'listen_start' }));
  btn.disabled = false; btn.classList.add('listening'); btn.textContent = '对话中（点一下结束）';
  setStatus('在听，直接说话');
}
let listenSentOnce = false;

function stopTalk() {
  active = false;
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'listen_stop' }));
  btn.classList.remove('listening', 'speaking'); btn.textContent = '拍一下（继续）';
  setStatus('已收麦。点「拍一下」继续，或打字');
}

function playPcm(pcmB64) {
  if (!audioCtx) return;
  const bin = atob(pcmB64); const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const int16 = new Int16Array(bytes.buffer);
  const f = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) f[i] = int16[i] / 32768;
  const buf = audioCtx.createBuffer(1, f.length, SR);
  buf.copyToChannel(f, 0);
  const node = audioCtx.createBufferSource(); node.buffer = buf;
  playTime = Math.max(playTime, audioCtx.currentTime + 0.05);
  node.connect(audioCtx.destination); node.start(playTime);
  playTime += buf.duration;
}

let mp3Queue = [], mp3Playing = false;
function playMp3(src) {
  mp3Queue.push(src);
  if (mp3Playing) return;
  mp3Playing = true;
  const a = new Audio(mp3Queue.shift());
  a.onended = a.onerror = () => {
    mp3Playing = false;
    if (mp3Queue.length) playMp3(mp3Queue.shift());
  };
  a.play().catch(() => { mp3Playing = false; });
}

function teardown(msg) {
  active = false;
  if (scriptNode) { scriptNode.disconnect(); scriptNode = null; }
  if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
  btn.textContent = '拍一下（重新开始）'; btn.classList.remove('listening', 'speaking'); btn.disabled = false;
  setStatus(msg || '');
}

btn.addEventListener('click', () => { if (active) stopTalk(); else startTalk(); });
function sendText() {
  const t = textInput.value.trim();
  if (!t) return;
  if (!ws || ws.readyState !== 1) { setStatus('还没连上服务器'); return; }
  log('me', '我（打字）：' + t);
  textInput.value = '';
  ws.send(JSON.stringify({ type: 'text', text: t }));
}
textSend.addEventListener('click', sendText);
textInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') sendText(); });

connect();

const transcript = document.querySelector("#transcript");
const eventCards = document.querySelector("#eventCards");
const micButton = document.querySelector("#micButton");
const statusText = document.querySelector("#statusText");
const unavailableDialog = document.querySelector("#unavailableDialog");
const printableEvents = document.querySelector("#printableEvents");

let socket;
let audioContext;
let mediaStream;
let workletNode;
let silentOutput;
let microphoneEnabled = false;
let audioElement;
let voiceAvailable = false;

function setStatus(state, label) {
  statusText.dataset.state = state;
  statusText.querySelector("span:last-child").textContent = label;
}

function addBubble(role, text) {
  const bubble = document.createElement("div");
  bubble.className = `bubble ${role}`;
  bubble.textContent = text;
  transcript.appendChild(bubble);
  transcript.scrollTop = transcript.scrollHeight;
}

function escapeHtml(value) {
  const node = document.createElement("span");
  node.textContent = value == null ? "" : String(value);
  return node.innerHTML;
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function renderCards(cards) {
  if (!cards?.length) return;
  eventCards.innerHTML = cards.map((event) => {
    const capacity = Number(event.capacity || 0);
    const registered = Number(event.registered_count || 0);
    const free = Number(event.free_slots ?? Math.max(0, capacity - registered));
    const percentage = capacity ? Math.min(100, (registered / capacity) * 100) : 0;
    const confirmation = event.reg_code ? `<span class="reg-code">${escapeHtml(event.reg_code)}</span>` : "";
    return `
      <article class="event-card ${event.reg_code ? "confirmation" : ""}">
        <h3>${escapeHtml(event.name)}</h3>
        <p class="event-meta">${escapeHtml(formatTime(event.start_time))}–${escapeHtml(formatTime(event.end_time))}</p>
        <p class="event-meta">${escapeHtml(event.venue_name || "")}${event.guest_name ? ` · ${escapeHtml(event.guest_name)}` : ""}</p>
        <div class="slots">
          <div class="slots-row"><span>${registered}/${capacity} registered</span><strong>${free} left</strong></div>
          <div class="slot-track"><div class="slot-fill" style="width:${percentage}%"></div></div>
        </div>
        ${confirmation}
      </article>`;
  }).join("");
}

function connect() {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws/desk`);
  socket.binaryType = "arraybuffer";

  socket.addEventListener("open", () => {
    micButton.disabled = true;
    setStatus("listening", "Connecting…");
  });
  socket.addEventListener("close", () => {
    micButton.disabled = true;
    setStatus("unavailable", "Reconnecting…");
    stopMicrophone();
    window.setTimeout(connect, 1500);
  });

  socket.addEventListener("message", (message) => {
    const payload = JSON.parse(message.data);
    if (payload.type === "status") {
      const label = payload.state === "thinking" ? "Thinking…" : payload.state === "speaking" ? "Speaking…" : "Listening…";
      if (payload.state === "unavailable") {
        voiceAvailable = false;
        micButton.disabled = true;
        if (microphoneEnabled) stopMicrophone();
        setStatus("unavailable", "Voice unavailable");
        return;
      }
      voiceAvailable = true;
      micButton.disabled = false;
      setStatus(payload.state, label);
    } else if (payload.type === "student_transcript") {
      addBubble("student", payload.text);
    } else if (payload.type === "agent_message") {
      addBubble("agent", payload.text);
    } else if (payload.type === "cards") {
      renderCards(payload.cards);
    } else if (payload.type === "tts") {
      if (audioElement) audioElement.pause();
      audioElement = new Audio(`data:${payload.mime};base64,${payload.audio}`);
      audioElement.play().catch(() => setStatus("listening", "Captions only"));
    } else if (payload.type === "tts_stop") {
      if (audioElement) audioElement.pause();
    } else if (payload.type === "tts_unavailable") {
      setStatus("listening", "Captions only");
    } else if (payload.type === "printable_events") {
      printableEvents.innerHTML = payload.events.map((event) =>
        `<p><strong>${escapeHtml(event.name)}</strong> — ${escapeHtml(formatTime(event.start_time))}, ${escapeHtml(event.venue_name)}, ${event.free_slots} slots left</p>`
      ).join("");
      unavailableDialog.showModal();
    } else if (payload.type === "unavailable") {
      voiceAvailable = false;
      micButton.disabled = true;
      if (microphoneEnabled) stopMicrophone();
      setStatus("unavailable", "Voice unavailable");
    }
  });
}

async function startMicrophone() {
  if (!navigator.mediaDevices?.getUserMedia) {
    setStatus("unavailable", "Microphone not supported");
    return;
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true }, video: false });
  } catch (error) {
    setStatus("unavailable", "Allow microphone access");
    return;
  }

  try {
    audioContext = new AudioContext({ sampleRate: 16000 });
    await audioContext.audioWorklet.addModule(URL.createObjectURL(new Blob([`
      class PCMProcessor extends AudioWorkletProcessor {
        constructor() { super(); this.buffer = new Int16Array(1024); this.index = 0; }
        process(inputs) {
          const input = inputs[0]?.[0];
          if (!input) return true;
          for (const sample of input) {
            this.buffer[this.index++] = Math.max(-1, Math.min(1, sample)) * 32767;
            if (this.index === this.buffer.length) {
              const frame = this.buffer.slice();
              this.port.postMessage(frame.buffer, [frame.buffer]);
              this.index = 0;
            }
          }
          return true;
        }
      }
      registerProcessor("pcm-processor", PCMProcessor);
    `], { type: "application/javascript" })));
    workletNode = new AudioWorkletNode(audioContext, "pcm-processor");
    workletNode.port.onmessage = ({ data }) => {
      if (microphoneEnabled && socket?.readyState === WebSocket.OPEN) socket.send(data);
    };
    audioContext.createMediaStreamSource(mediaStream).connect(workletNode);
    silentOutput = audioContext.createGain();
    silentOutput.gain.value = 0;
    workletNode.connect(silentOutput);
    silentOutput.connect(audioContext.destination);
  } catch (error) {
    setStatus("unavailable", "Microphone setup failed");
    workletNode?.disconnect();
    workletNode = null;
    silentOutput?.disconnect();
    silentOutput = null;
    mediaStream?.getTracks().forEach((track) => track.stop());
    mediaStream = null;
    audioContext?.close();
    audioContext = null;
  }
}

function stopMicrophone() {
  microphoneEnabled = false;
  micButton.setAttribute("aria-pressed", "false");
  micButton.setAttribute("aria-label", "Start microphone");
  workletNode?.disconnect();
  workletNode = null;
  silentOutput?.disconnect();
  silentOutput = null;
  mediaStream?.getTracks().forEach((track) => track.stop());
  mediaStream = null;
  audioContext?.close();
  audioContext = null;
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "interrupt" }));
}

micButton.addEventListener("click", async () => {
  if (microphoneEnabled) {
    stopMicrophone();
    setStatus("listening", "Mic muted");
  } else {
    if (!audioContext) await startMicrophone();
    if (mediaStream) {
      microphoneEnabled = true;
      micButton.setAttribute("aria-pressed", "true");
      micButton.setAttribute("aria-label", "Stop microphone");
      socket.send(JSON.stringify({ type: "mic_started" }));
      setStatus("listening", "Listening…");
    }
  }
});

document.addEventListener("keydown", (event) => {
  if (event.code === "Space" && !event.repeat && event.target === document.body) {
    event.preventDefault();
    if (!microphoneEnabled) micButton.click();
  }
});

document.addEventListener("keyup", (event) => {
  if (event.code === "Space" && event.target === document.body && microphoneEnabled) {
    event.preventDefault();
    micButton.click();
  }
});

connect();

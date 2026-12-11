class Segmenter extends AudioWorkletProcessor {
  constructor() {
    super();
    this.blocks = [];
    this.voiced = 0;
    this.total = 0;
    this.silent = 0;
    this.recording = false;
  }

  process(inputs) {
    const block = inputs[0]?.[0];
    if (!block) return true;
    const active = Math.sqrt(block.reduce((sum, sample) => sum + sample * sample, 0) / block.length) > 0.018;
    if (active || this.recording) {
      this.blocks.push(block.slice());
      this.total += block.length;
      this.voiced += active ? block.length : 0;
      this.silent = active ? 0 : this.silent + block.length;
      if (!this.recording && this.voiced >= sampleRate * 0.11) {
        this.recording = true;
        this.port.postMessage({ type:'speech-start' });
      }
    } else {
      this.blocks = [];
      this.total = 0;
      this.voiced = 0;
    }
    if (this.recording && (this.silent >= sampleRate * 0.54 || this.total >= sampleRate * 12)) {
      const audio = new Float32Array(this.total);
      let offset = 0;
      for (const data of this.blocks) { audio.set(data, offset); offset += data.length; }
      this.port.postMessage({ type:'speech-end', audio }, [audio.buffer]);
      this.blocks = [];
      this.total = this.voiced = this.silent = 0;
      this.recording = false;
    }
    return true;
  }
}
registerProcessor('suno-segmenter', Segmenter);

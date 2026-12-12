// AudioContext resamples the hardware input to 16 kHz. Keep the quiet frames
// too: Zipformer's endpoint detector needs trailing silence and word onsets.
class Capture extends AudioWorkletProcessor {
  buffer = new Int16Array(1280);
  pos = 0;
  process(inputs) {
    for (const v of inputs[0]?.[0] || []) {
      this.buffer[this.pos++] = Math.round(Math.min(1,Math.max(-1,v))*32767);
      if(this.pos === this.buffer.length) {
        this.port.postMessage(this.buffer,[this.buffer.buffer]);
        this.buffer = new Int16Array(1280);
        this.pos = 0;
      }
    }
    return true;
  }
}
registerProcessor('voice-capture',Capture);

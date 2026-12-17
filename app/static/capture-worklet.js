/* AudioWorklet: capture one microphone channel and emit 512-sample PCM16 frames. */

class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Float32Array(512);
    this.offset = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) {
      return true;
    }
    for (let i = 0; i < input.length; i += 1) {
      this.frame[this.offset] = input[i];
      this.offset += 1;
      if (this.offset === this.frame.length) {
        const pcm = new Int16Array(512);
        let energy = 0;
        for (let j = 0; j < 512; j += 1) {
          const sample = Math.max(-1, Math.min(1, this.frame[j]));
          pcm[j] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
          energy += sample * sample;
        }
        this.port.postMessage(
          {
            type: "audio",
            buffer: pcm.buffer,
            level: Math.sqrt(energy / 512),
          },
          [pcm.buffer]
        );
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor("pcm-capture", PcmCaptureProcessor);

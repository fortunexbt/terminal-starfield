// Every sound is synthesised. Guns, shields, engines and sensors keep to their own registers.

export class Sound {
  constructor() {
    this.on = localStorage.getItem('starfield-sound') !== 'off';
    this.last = {};
  }

  toggle() {
    this.on = !this.on;
    localStorage.setItem('starfield-sound', this.on ? 'on' : 'off');
    if (this.on) this.start();
    if (this.master) this.master.gain.setTargetAtTime(this.on ? 0.5 : 0, this.context.currentTime, 0.05);
  }

  /** Browsers only allow this after a key or a tap. */
  start() {
    if (!this.on) return;
    if (this.context) {
      if (this.context.state === 'suspended') this.context.resume();
      return;
    }
    const context = this.context = new AudioContext();
    this.master = context.createGain();
    this.master.gain.value = 0.5;
    const squash = context.createDynamicsCompressor();
    squash.threshold.value = -16;
    squash.ratio.value = 5;
    this.master.connect(squash).connect(context.destination);
    const length = context.sampleRate;
    this.noise = context.createBuffer(1, length, length);
    const data = this.noise.getChannelData(0);
    for (let i = 0; i < length; i++) data[i] = Math.random() * 2 - 1;
    // A small dark room so nothing is completely dry.
    const room = context.createConvolver();
    const tail = context.createBuffer(2, length * 1.4, length);
    for (let side = 0; side < 2; side++) {
      const plane = tail.getChannelData(side);
      for (let i = 0; i < plane.length; i++) plane[i] = (Math.random() * 2 - 1) * (1 - i / plane.length) ** 4;
    }
    room.buffer = tail;
    this.room = context.createGain();
    this.room.gain.value = 0.16;
    this.room.connect(room).connect(this.master);
    // The engine: two detuned saws under a low filter. It opens when the ship dashes.
    this.engine = context.createGain();
    this.engine.gain.value = 0;
    this.throat = context.createBiquadFilter();
    this.throat.type = 'lowpass';
    this.throat.frequency.value = 95;
    for (const pitch of [41, 41.6, 61.7]) {
      const saw = context.createOscillator();
      saw.type = 'sawtooth';
      saw.frequency.value = pitch;
      saw.connect(this.throat);
      saw.start();
    }
    this.throat.connect(this.engine).connect(this.master);
  }

  hum(level) {
    if (this.engine) this.engine.gain.setTargetAtTime(level, this.context.currentTime, 0.4);
  }

  tone(type, from, to, time, level, pan = 0, delay = 0) {
    const { context } = this;
    const at = context.currentTime + delay;
    const source = context.createOscillator();
    source.type = type;
    source.frequency.setValueAtTime(from, at);
    source.frequency.exponentialRampToValueAtTime(Math.max(20, to), at + time);
    this.shape(source, at, time, level, pan);
  }

  hiss(filter, from, to, time, level, pan = 0, q = 0.8) {
    const { context } = this;
    const at = context.currentTime;
    const source = context.createBufferSource();
    source.buffer = this.noise;
    source.loop = true;
    const shape = context.createBiquadFilter();
    shape.type = filter;
    shape.Q.value = q;
    shape.frequency.setValueAtTime(from, at);
    shape.frequency.exponentialRampToValueAtTime(Math.max(30, to), at + time);
    source.connect(shape);
    this.shape(source, at, time, level, pan, shape, Math.random() * 0.8);
  }

  shape(source, at, time, level, pan, from = source, offset = 0) {
    const { context } = this;
    const gain = context.createGain();
    gain.gain.setValueAtTime(level, at);
    gain.gain.exponentialRampToValueAtTime(0.0008, at + time);
    const place = context.createStereoPanner();
    place.pan.value = Math.max(-0.8, Math.min(0.8, pan));
    from.connect(gain).connect(place);
    place.connect(this.master);
    place.connect(this.room);
    if (offset) source.start(at, offset); else source.start(at);
    source.stop(at + time + 0.02);
  }

  /** `events` are the simulation's own, straight from sim.py. */
  play(events) {
    if (!this.on || !this.context || this.context.state !== 'running') return;
    const now = this.context.currentTime;
    for (const [name, a, b, c, d] of events) {
      const every = { fire: 0.055, hit: 0.05, block: 0.07, shot: 0.06, graze: 0.05, kill: 0.03 }[name] || 0;
      if (now - (this.last[name] || -1) < every) continue;
      this.last[name] = now;
      const pan = typeof b === 'number' ? b / 9 : 0;
      const far = typeof d === 'number' ? 1 / (1 + Math.abs(d) / 40) : 1;
      if (name === 'fire') this.tone('triangle', 820, 190, 0.09, 0.10, a / 9);
      else if (name === 'hit') this.hiss('bandpass', 2600, 1500, 0.05, 0.12 * far, a / 9, 2);
      else if (name === 'block') this.tone('sine', 1900, 1750, 0.10, 0.05, a / 9);
      else if (name === 'shot') this.tone('sine', a === 'ion' ? 260 : 420, a === 'ion' ? 180 : 330, 0.12, 0.035, pan);
      else if (name === 'graze') this.hiss('bandpass', 900, 3800, 0.12, 0.16, a / 9, 3);
      else if (name === 'kill') {
        const big = ['magpie', 'succession', 'conductor'].includes(a);
        this.hiss('lowpass', big ? 2600 : 1500, 60, big ? 2.6 : 0.65, big ? 0.9 : 0.42 * far + 0.12, pan);
        this.tone('sine', big ? 95 : 130, 32, big ? 1.8 : 0.4, big ? 0.7 : 0.3 * far, pan);
      } else if (name === 'burst') this.hiss('lowpass', 1900, 80, 0.5, 0.4, a / 9);
      else if (name === 'hurt') {
        if (c > 0) {
          this.hiss('lowpass', 900, 70, 0.32, 0.7);
          this.tone('square', 70, 38, 0.22, 0.22);
        } else this.tone('sine', 520, 300, 0.24, 0.24);
      } else if (name === 'route') this.tone('sine', a < 0 ? 330 : [440, 554, 659, 370][a], a < 0 ? 330 : [440, 554, 659, 370][a], 0.13, 0.16);
      else if (name === 'dash') this.hiss('bandpass', 320, 1700, 0.24, 0.45, 0, 1.2);
      else if (name === 'launch') this.hiss('bandpass', 700, 2600, 0.5, 0.26, 0, 1.6);
      else if (name === 'nova') {
        this.tone('sine', 62, 24, 1.5, 0.85);
        this.hiss('lowpass', 4200, 90, 1.4, 0.45);
      } else if (name === 'overheat') this.tone('sawtooth', 190, 95, 0.45, 0.13);
      else if (name === 'cooled') this.tone('sine', 370, 554, 0.12, 0.12);
      else if (name === 'shorted') this.hiss('highpass', 5200, 700, 0.35, 0.22);
      else if (name === 'charge') this.tone('sine', 300, 1100, 1.3, 0.09);
      else if (name === 'beam') this.tone('sawtooth', 1500, 110, 0.4, 0.24);
      else if (name === 'arc') this.hiss('highpass', 6000, 2200, 0.1, 0.12);
      else if (name === 'take') this.tone('sine', 660, 880, 0.12, 0.12);
      else if (name === 'stage') this.tone('sawtooth', 48, 40, 1.3, 0.4);
      else if (name === 'wave') this.tone('sine', 220, 220, 0.5, 0.10);
      else if (name === 'pick') this.tone('sine', 494, 494, 0.08, 0.12);
      else if (name === 'won') [392, 494, 587].forEach((pitch, i) => this.tone('sine', pitch, pitch, 0.9, 0.12, 0, i * 0.12));
      else if (name === 'lost') this.tone('sawtooth', 140, 30, 2.2, 0.4);
    }
  }
}

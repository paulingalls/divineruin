import { createAudioPlayer, type AudioPlayer } from "expo-audio";

type State = "idle" | "playing" | "crossfading" | "fadingOut";

type Channel = {
  player: AudioPlayer;
  envelope: number;
  duck: number;
};

type Ramp = {
  elapsed: number;
  duration: number;
  step: (progress: number) => void;
};

const TICK_MS = 33;

function advance(ramp: Ramp): boolean {
  ramp.elapsed += TICK_MS;
  const progress = Math.min(ramp.elapsed / ramp.duration, 1);
  ramp.step(progress);
  return progress === 1;
}

export class LoopMixer {
  private current: Channel | null = null;
  private outgoing: Channel | null = null;
  private fade: Ramp | null = null;
  private duck: Ramp | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private speaking = false;
  state: State = "idle";

  constructor(
    private readonly busGain: () => number,
    private readonly defaultDuck: number,
  ) {}

  private channels(): Channel[] {
    return [this.current, this.outgoing].filter((channel) => channel !== null);
  }

  updateVolume(): void {
    const gain = this.busGain();
    for (const channel of this.channels()) {
      channel.player.volume = gain * channel.envelope * channel.duck;
    }
  }

  private stopClock(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
  }

  private startClock(): void {
    this.timer ??= setInterval(() => {
      if (this.duck && advance(this.duck)) this.duck = null;
      if (this.fade && advance(this.fade)) this.fade = null;
      this.updateVolume();
      if (!this.fade && !this.duck) this.stopClock();
    }, TICK_MS);
  }

  private release(channel: Channel | null): void {
    if (!channel) return;
    channel.player.volume = 0;
    try {
      channel.player.remove();
    } catch {
      // The native player may already have been released.
    }
  }

  play(asset: number, loop: boolean, fadeInMs: number, crossfadeMs: number): void {
    if (this.state === "crossfading" || this.state === "fadingOut") this.finishFade();

    const old = this.current;
    const player = createAudioPlayer(asset);
    player.loop = loop;
    player.volume = 0;
    player.play();

    const incoming = { player, envelope: 0, duck: this.speaking ? this.defaultDuck : 1 };
    this.current = incoming;
    this.outgoing = old;
    this.state = old ? "crossfading" : "playing";
    const start = old?.envelope ?? 0;
    this.fade = {
      elapsed: 0,
      duration: old ? crossfadeMs : fadeInMs,
      step: (progress) => {
        incoming.envelope = progress;
        if (old) old.envelope = start * (1 - progress);
        if (progress === 1) {
          this.release(old);
          this.outgoing = null;
          this.state = "playing";
        }
      },
    };
    this.startClock();
  }

  private finishFade(): void {
    this.fade?.step(1);
    this.fade = null;
    this.updateVolume();
  }

  fadeOut(duration: number, onComplete: () => void): void {
    if (this.state === "crossfading" || this.state === "fadingOut") this.finishFade();
    const channel = this.current;
    if (!channel) {
      onComplete();
      return;
    }

    this.state = "fadingOut";
    const start = channel.envelope;
    this.fade = {
      elapsed: 0,
      duration,
      step: (progress) => {
        channel.envelope = start * (1 - progress);
        if (progress === 1) {
          this.release(channel);
          this.current = null;
          this.state = "idle";
          onComplete();
        }
      },
    };
    this.startClock();
  }

  setSpeaking(speaking: boolean): void {
    if (this.speaking === speaking) return;
    this.speaking = speaking;
    const targets = this.channels().map((channel) => ({ channel, from: channel.duck }));
    if (!targets.length) return;
    const to = speaking ? this.defaultDuck : 1;
    this.duck = {
      elapsed: 0,
      duration: speaking ? 50 : 200,
      step: (progress) => {
        for (const { channel, from } of targets) channel.duck = from + (to - from) * progress;
      },
    };
    this.startClock();
  }

  reset(): void {
    this.stopClock();
    this.fade = null;
    this.duck = null;
    this.speaking = false;
    this.release(this.current);
    this.release(this.outgoing);
    this.current = null;
    this.outgoing = null;
    this.state = "idle";
  }
}

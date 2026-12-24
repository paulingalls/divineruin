import { createAudioPlayer, type AudioPlayer, type AudioSource } from "expo-audio";
import { observePlayer } from "./player-observation";

type State = "idle" | "playing" | "crossfading" | "fadingOut";

export type MixingSettings = {
  level?: number;
  duck?: number;
  dropout?: { interval_ms: number; length_ms: number };
  drift?: { depth: number; period_ms: number };
};

type Track = {
  asset: AudioSource;
  loop: boolean;
  mixing?: MixingSettings;
  release?: () => void;
  onStart?: (elapsedMs: number) => void;
  waitForStart?: boolean;
};

type Channel = {
  player: AudioPlayer;
  envelope: number;
  duck: number;
  level: number;
  speechDuck: number;
  gap: boolean;
  stopEffects?: () => void;
  stopStartListener?: () => void;
  release?: () => void;
};

type Ramp = {
  elapsed: number;
  duration: number;
  step: (progress: number) => void;
};

const TICK_MS = 33;
const DRIFT_TICK_MS = 250;

function startEffects(
  channel: Channel,
  settings: MixingSettings,
  updateVolume: () => void,
  onGap: ((silent: boolean) => void) | undefined,
): () => void {
  const { drift, dropout } = settings;
  let driftTimer: ReturnType<typeof setInterval> | undefined;
  let gapTimer: ReturnType<typeof setInterval> | undefined;
  let gapEnd: ReturnType<typeof setTimeout> | undefined;

  if (drift) {
    let elapsed = 0;
    driftTimer = setInterval(() => {
      elapsed = (elapsed + DRIFT_TICK_MS) % drift.period_ms;
      channel.player.setPlaybackRate(
        1 + drift.depth * Math.sin((elapsed / drift.period_ms) * 2 * Math.PI),
      );
    }, DRIFT_TICK_MS);
  }

  if (dropout) {
    const setGap = (silent: boolean) => {
      channel.gap = silent;
      updateVolume();
      onGap?.(silent);
    };

    gapTimer = setInterval(() => {
      setGap(true);
      gapEnd = setTimeout(() => setGap(false), dropout.length_ms);
    }, dropout.interval_ms);
  }

  return () => {
    clearInterval(driftTimer);
    clearInterval(gapTimer);
    clearTimeout(gapEnd);
    if (drift) channel.player.setPlaybackRate(1);
    if (channel.gap) onGap?.(false);
  };
}

function advance(ramp: Ramp): boolean {
  ramp.elapsed += TICK_MS;
  const progress = Math.min(ramp.elapsed / ramp.duration, 1);
  ramp.step(progress);
  return progress === 1;
}

export class LoopMixer {
  private current: Channel | null = null;
  private pending: Channel | null = null;
  private outgoing: Channel[] = [];
  private fade: Ramp | null = null;
  private duck: Ramp | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private speaking = false;
  state: State = "idle";

  constructor(
    private readonly busGain: () => number,
    private readonly defaultDuck: number,
    private readonly onGap?: (silent: boolean) => void,
  ) {}

  private channels(): Channel[] {
    return this.current ? [this.current, ...this.outgoing] : this.outgoing;
  }

  updateVolume(): void {
    const gain = this.busGain();
    for (const channel of this.channels()) {
      channel.player.volume = channel.gap
        ? 0
        : gain * channel.envelope * channel.level * channel.duck;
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

  private release(channel: Channel): void {
    channel.player.volume = 0;
    try {
      channel.player.remove();
    } catch {
      // The native player may already have been released.
    } finally {
      channel.release?.();
    }
  }

  private retireEffects(channel: Channel): void {
    channel.stopStartListener?.();
    channel.stopStartListener = undefined;
    channel.stopEffects?.();
    channel.stopEffects = undefined;
  }

  play(
    { asset, loop, mixing, release, onStart, waitForStart }: Track,
    fadeInMs: number,
    crossfadeMs: number,
  ): void {
    this.cancelPendingStart();
    const player = createAudioPlayer(asset);
    const stopObservation = observePlayer(player, asset);
    if (mixing?.drift) {
      // iOS copies the current item's pitch algorithm when it queues the loop.
      player.shouldCorrectPitch = false;
      player.setPlaybackRate(1);
    }
    player.loop = loop;
    player.volume = 0;

    const speechDuck = mixing?.duck ?? this.defaultDuck;
    const incoming: Channel = {
      player,
      envelope: 0,
      duck: 1,
      level: mixing?.level ?? 1,
      speechDuck,
      gap: false,
      release: () => {
        stopObservation?.();
        release?.();
      },
    };
    const activate = () => {
      this.pending = null;
      if (this.current) this.retireEffects(this.current);
      const outgoing = this.channels();
      incoming.duck = this.speaking ? speechDuck : 1;
      this.current = incoming;
      this.outgoing = outgoing;
      if (mixing?.dropout || mixing?.drift) {
        incoming.stopEffects = startEffects(
          incoming,
          mixing,
          () => this.updateVolume(),
          this.onGap,
        );
      }
      this.state = outgoing.length ? "crossfading" : "playing";
      const starts = outgoing.map(({ envelope }) => envelope);
      this.fade = {
        elapsed: 0,
        duration: outgoing.length ? crossfadeMs : fadeInMs,
        step: (progress) => {
          incoming.envelope = progress;
          outgoing.forEach((channel, index) => {
            channel.envelope = starts[index] * (1 - progress);
          });
          if (progress === 1) {
            for (const channel of outgoing) this.release(channel);
            this.outgoing = [];
            this.state = "playing";
          }
        },
      };
      this.startClock();
    };

    if (waitForStart) this.pending = incoming;
    else activate();
    if (onStart || waitForStart) {
      const subscription = player.addListener("playbackStatusUpdate", (status) => {
        if (
          !incoming.stopStartListener ||
          !status.playing ||
          status.isBuffering ||
          (waitForStart && status.timeControlStatus !== "playing")
        )
          return;
        incoming.stopStartListener();
        incoming.stopStartListener = undefined;
        if (waitForStart) activate();
        onStart?.(status.currentTime * 1000);
      });
      incoming.stopStartListener = () => subscription.remove();
    }
    player.play();
  }

  cancelPendingStart(): void {
    const pending = this.pending;
    if (!pending) return;
    this.pending = null;
    this.retireEffects(pending);
    this.release(pending);
  }

  fadeOut(duration: number, onComplete: () => void): void {
    this.cancelPendingStart();
    const channels = this.channels();
    if (!channels.length) {
      onComplete();
      return;
    }

    for (const channel of channels) this.retireEffects(channel);
    this.state = "fadingOut";
    const starts = channels.map(({ envelope }) => envelope);
    this.fade = {
      elapsed: 0,
      duration,
      step: (progress) => {
        channels.forEach((channel, index) => {
          channel.envelope = starts[index] * (1 - progress);
        });
        if (progress === 1) {
          for (const channel of channels) this.release(channel);
          this.current = null;
          this.outgoing = [];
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
    const targets = this.channels()
      .map((channel) => ({ channel, from: channel.duck, to: speaking ? channel.speechDuck : 1 }))
      .filter(({ from, to }) => from !== to);
    if (!targets.length) {
      this.duck = null;
      return;
    }
    this.duck = {
      elapsed: 0,
      duration: speaking ? 50 : 200,
      step: (progress) => {
        for (const { channel, from, to } of targets) channel.duck = from + (to - from) * progress;
      },
    };
    this.startClock();
  }

  reset(): void {
    this.cancelPendingStart();
    this.stopClock();
    this.fade = null;
    this.duck = null;
    this.speaking = false;
    if (this.current) this.retireEffects(this.current);
    for (const channel of this.channels()) this.release(channel);
    this.current = null;
    this.outgoing = [];
    this.state = "idle";
  }
}

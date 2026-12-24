import { COMBAT_MUSIC, lookupMusic, type MusicEntry } from "@/audio/music-registry";
import { lookupSoundscape, type SoundscapeEntry } from "@/audio/soundscape-registry";
import { SOUNDSCAPE_BEDS } from "@/generated/media";
import { bindMediaRelease, mediaRelease, watchMediaRows, type MediaRow } from "./media-catalog";
import { requestMediaFile } from "./media-cache";

export type PlayableMedia = {
  uri: string;
  row: MediaRow;
  release: () => void;
};

type ImmediateMedia = { soundscape: SoundscapeEntry; music: MusicEntry; location_art: never };

function bundledSoundscape(id: string, beds: Readonly<Record<string, string>>) {
  return lookupSoundscape(id) ?? (Object.hasOwn(beds, id) ? lookupSoundscape(beds[id]) : null);
}

export function requestMediaSource<K extends keyof ImmediateMedia>(
  kind: K,
  id: string,
  onReady: (media: PlayableMedia | null) => void,
  bindingFadeMs?: number,
): { immediate: ImmediateMedia[K] | null; release: () => void };
export function requestMediaSource(
  kind: keyof ImmediateMedia,
  id: string,
  onReady: (media: PlayableMedia | null) => void,
  bindingFadeMs?: number,
): { immediate: ImmediateMedia[keyof ImmediateMedia] | null; release: () => void } {
  const binding = mediaRelease();
  const local =
    kind === "soundscape" ? lookupSoundscape(id) : kind === "music" ? lookupMusic(id) : null;
  const immediate =
    kind === "soundscape" ? bundledSoundscape(id, binding?.beds ?? SOUNDSCAPE_BEDS) : local;
  if (!binding || !id || local) return { immediate, release: () => {} };

  let selected: string | null | undefined;
  let watching = true;
  let cancelPending: (() => void) | undefined;
  const unsubscribe = watchMediaRows(binding, (rows) => {
    const row = rows.find((row) => row.id === id && row.kind === kind);
    const key = row ? JSON.stringify(row) : null;
    if (key === selected) return;
    cancelPending?.();
    selected = key;
    if (!row) {
      queueMicrotask(() => {
        if (watching && binding === mediaRelease() && selected === null) onReady(null);
      });
      return;
    }
    let retirement: ReturnType<typeof setTimeout> | undefined;
    const retire = () => {
      retirement = setTimeout(release, bindingFadeMs);
    };
    const release = () => {
      binding.stop.signal.removeEventListener("abort", retire);
      clearTimeout(retirement);
      releaseFile();
    };
    const releaseFile = requestMediaFile(row, (uri) => {
      cancelPending = undefined;
      if (binding !== mediaRelease()) {
        release();
        return;
      }
      if (bindingFadeMs !== undefined)
        binding.stop.signal.addEventListener("abort", retire, { once: true });
      onReady({ uri, row, release });
    });
    cancelPending = release;
  });

  return {
    immediate,
    release: () => {
      watching = false;
      unsubscribe();
      cancelPending?.();
    },
  };
}

export function bindSessionMedia(id?: string, beds?: Readonly<Record<string, string>>): void {
  bindMediaRelease(id, beds, () => {
    const sources = Object.values(COMBAT_MUSIC).map((track) => {
      let warm: PlayableMedia | null = null;
      const source = requestMediaSource("music", track, (media) => {
        warm?.release();
        warm = media;
      });
      return () => {
        source.release();
        warm?.release();
      };
    });
    return () => sources.forEach((release) => release());
  });
}

export function isLoopingMusic(id: string): boolean {
  return (
    lookupMusic(id)?.loop ??
    mediaRelease()?.rows?.find((row) => row.kind === "music" && row.id === id)?.loop ??
    false
  );
}

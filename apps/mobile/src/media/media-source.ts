import { lookupSoundscape, type SoundscapeEntry } from "@/audio/soundscape-registry";
import { SOUNDSCAPE_BEDS } from "@/generated/media";
import { mediaRelease, watchMediaRows, type MediaRow } from "./media-catalog";
import { requestMediaFile } from "./media-cache";

type PlayableMedia = {
  uri: string;
  row: MediaRow;
  release: () => void;
};

export function requestMediaSource(
  kind: string,
  id: string,
  onReady: (media: PlayableMedia | null) => void,
): { immediate: SoundscapeEntry | null; release: () => void } {
  const binding = mediaRelease();
  let immediate = kind === "soundscape" ? lookupSoundscape(id) : null;
  if (kind === "soundscape" && !immediate) {
    const beds: Readonly<Record<string, string>> = binding ? binding.beds : SOUNDSCAPE_BEDS;
    immediate = Object.hasOwn(beds, id) ? lookupSoundscape(beds[id]) : null;
  }
  if (!binding || !id || (kind === "soundscape" && lookupSoundscape(id))) {
    return { immediate, release: () => {} };
  }

  let selected: string | undefined;
  let cancelPending: (() => void) | undefined;
  const unsubscribe = watchMediaRows(binding, (rows) => {
    const row = rows.find((row) => row.id === id && row.kind === kind);
    const key = row && JSON.stringify(row);
    if (key === selected) return;
    cancelPending?.();
    selected = key;
    if (!row) {
      onReady(null);
      return;
    }
    const release = requestMediaFile(row, (uri) => {
      cancelPending = undefined;
      onReady({ uri, row, release });
    });
    cancelPending = release;
  });

  return {
    immediate,
    release: () => {
      unsubscribe();
      cancelPending?.();
    },
  };
}

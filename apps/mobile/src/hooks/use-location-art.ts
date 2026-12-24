import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { mediaRelease, watchMediaRelease } from "@/media/media-catalog";
import { requestMediaSource } from "@/media/media-source";

type Picture = { uri: string };

export function useLocationArt(locationId: string, fadeOutMs = 0): Picture | null {
  const binding = useSyncExternalStore(watchMediaRelease, mediaRelease);
  const key = useMemo(() => ({ binding, locationId }), [binding, locationId]);
  const [ready, setReady] = useState<{
    key: typeof key;
    picture: Picture;
  } | null>(null);
  const releaseOutgoing = useRef<(() => void) | undefined>(undefined);

  useEffect(() => {
    let releasePicture: (() => void) | undefined;

    const retirePicture = () => {
      const release = releasePicture;
      releasePicture = undefined;
      if (!release) return;
      if (!fadeOutMs) {
        release();
        return;
      }
      releaseOutgoing.current?.();
      const timer = setTimeout(() => {
        releaseOutgoing.current = undefined;
        release();
      }, fadeOutMs);
      releaseOutgoing.current = () => {
        clearTimeout(timer);
        release();
      };
    };

    const request = requestMediaSource(
      "location_art",
      key.locationId,
      (media) => {
        retirePicture();
        releasePicture = media?.release;
        setReady(media ? { key, picture: { uri: media.uri } } : null);
      },
      fadeOutMs,
    );
    return () => {
      request.release();
      retirePicture();
    };
  }, [fadeOutMs, key]);

  useEffect(
    () => () => {
      releaseOutgoing.current?.();
      releaseOutgoing.current = undefined;
    },
    [],
  );

  return ready?.key === key ? ready.picture : null;
}

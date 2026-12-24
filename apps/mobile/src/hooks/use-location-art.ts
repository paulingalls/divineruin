import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { mediaRelease, watchMediaRelease } from "@/media/media-catalog";
import { requestMediaSource } from "@/media/media-source";

type Picture = {
  uri: string;
  retain: () => () => void;
};

export function useLocationArt(locationId: string): Picture | null {
  const binding = useSyncExternalStore(watchMediaRelease, mediaRelease);
  const key = useMemo(() => ({ binding, locationId }), [binding, locationId]);
  const [ready, setReady] = useState<{
    key: typeof key;
    picture: Picture;
  } | null>(null);

  useEffect(() => {
    let releasePicture: (() => void) | undefined;
    const request = requestMediaSource("location_art", key.locationId, (media) => {
      releasePicture?.();
      releasePicture = undefined;
      if (!media) {
        setReady(null);
        return;
      }

      let leases = 1;
      const release = () => {
        if (--leases === 0) media.release();
      };
      releasePicture = release;
      setReady({
        key,
        picture: {
          uri: media.uri,
          retain: () => {
            leases++;
            return release;
          },
        },
      });
    });
    return () => {
      request.release();
      releasePicture?.();
    };
  }, [key]);

  return ready?.key === key ? ready.picture : null;
}

import { useEffect, useLayoutEffect, useState } from "react";
import { StyleSheet, View } from "react-native";
import { Image } from "expo-image";
import Animated, { useSharedValue, useAnimatedStyle, withTiming } from "react-native-reanimated";
import { useStore } from "zustand";

import { sessionStore } from "@/stores/session-store";
import { useLocationArt } from "@/hooks/use-location-art";
import { BrandColors } from "@/constants/theme";

const AnimatedImage = Animated.createAnimatedComponent(Image);
const ART_OPACITY = 0.5;
const CROSSFADE_DURATION = 2500;
const FIRST_LOAD_DURATION = 800;
const NIGHT_TINT_OPACITY = 0.3;

type Picture = NonNullable<ReturnType<typeof useLocationArt>>;
type Frame = { key: number; picture: Picture };

function PictureLayer({
  picture,
  current,
  duration,
  onDisplay,
}: {
  picture: Picture;
  current: boolean;
  duration: number;
  onDisplay?: (uri: string) => void;
}) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const opacity = useSharedValue(0);

  useLayoutEffect(() => picture.retain(), [picture]);

  useEffect(() => {
    opacity.value = withTiming(loaded && current && !failed ? ART_OPACITY : 0, { duration });
  }, [loaded, current, failed, opacity, duration]);

  const style = useAnimatedStyle(() => ({ opacity: opacity.value }));
  if (failed) return null;

  return (
    <AnimatedImage
      source={{ uri: picture.uri }}
      style={[styles.image, style]}
      contentFit="cover"
      onLoad={() => setLoaded(true)}
      onDisplay={() => {
        if (current) onDisplay?.(picture.uri);
      }}
      onError={() => setFailed(true)}
    />
  );
}

export function LocationArtBackground({ onDisplay }: { onDisplay?: (uri: string) => void } = {}) {
  const locationId = useStore(sessionStore, (s) => s.locationContext?.locationId ?? "");
  const timeOfDay = useStore(sessionStore, (s) => s.locationContext?.timeOfDay ?? "");
  const picture = useLocationArt(locationId);
  const [frames, setFrames] = useState<{
    current: Frame | null;
    outgoing: Frame | null;
    count: number;
  }>({ current: null, outgoing: null, count: 0 });
  const nightOpacity = useSharedValue(0);

  if ((frames.current?.picture ?? null) !== picture || (!locationId && frames.outgoing)) {
    const count = frames.count + Number(picture !== null);
    setFrames({
      current: picture ? { picture, key: count } : null,
      outgoing: locationId ? (frames.current ?? frames.outgoing) : null,
      count,
    });
  }

  useEffect(() => {
    const outgoing = frames.outgoing;
    if (!outgoing) return;
    const timer = setTimeout(() => {
      setFrames((previous) => ({ ...previous, outgoing: null }));
    }, CROSSFADE_DURATION);
    return () => clearTimeout(timer);
  }, [frames.outgoing]);

  useEffect(() => {
    nightOpacity.value = withTiming(timeOfDay === "night" ? NIGHT_TINT_OPACITY : 0, {
      duration: 1500,
    });
  }, [timeOfDay, nightOpacity]);

  const nightStyle = useAnimatedStyle(() => ({ opacity: nightOpacity.value }));

  return (
    <View style={styles.container} pointerEvents="none">
      {[frames.outgoing, frames.current].map(
        (frame) =>
          frame && (
            <PictureLayer
              key={frame.key}
              picture={frame.picture}
              current={frame === frames.current}
              duration={
                frame === frames.current && frame.key === 1
                  ? FIRST_LOAD_DURATION
                  : CROSSFADE_DURATION
              }
              onDisplay={onDisplay}
            />
          ),
      )}
      <Animated.View style={[styles.nightOverlay, nightStyle]} />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    ...StyleSheet.absoluteFill,
  },
  image: {
    ...StyleSheet.absoluteFill,
  },
  nightOverlay: {
    ...StyleSheet.absoluteFill,
    backgroundColor: BrandColors.nightTint,
  },
});

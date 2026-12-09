import { mock } from "bun:test";
import "./pack-preload";

// React Native sets __DEV__ at build time; define it for the test environment.
(globalThis as any).__DEV__ = true;

// React Native's entry point uses Flow syntax that Bun can't parse.
// Mock it and other native modules before any test files load.
mock.module("react-native", () => ({
  // Host-element strings, not RN components: render tests go through react-dom/server, which
  // cannot render a native View/Text. React's casing/unknown-prop warnings on them are expected —
  // silencing them means modelling react-native-web's prop mapping. Assert on rendered TEXT only.
  View: "View",
  Text: "Text",
  FlatList: "FlatList",
  ScrollView: "ScrollView",
  useWindowDimensions: () => ({ width: 400, height: 800 }),
  Pressable: "Pressable",
  // select() mirrors RN's resolution order: exact OS key, then native, then default.
  Platform: {
    OS: "ios",
    select: (spec: Record<string, unknown>) => spec.ios ?? spec.native ?? spec.default,
  },
  StyleSheet: { create: (s: any) => s },
  NativeModules: {},
  AppState: { currentState: "active", addEventListener: () => ({ remove: () => {} }) },
}));

mock.module("@react-native-async-storage/async-storage", () => {
  let store: Record<string, string> = {};
  return {
    default: {
      getItem: async (key: string) => store[key] ?? null,
      setItem: async (key: string, value: string) => {
        store[key] = value;
      },
      _clear: () => {
        store = {};
      },
    },
  };
});

mock.module("expo-haptics", () => ({
  impactAsync: async () => {},
  notificationAsync: async () => {},
  ImpactFeedbackStyle: { Light: "light", Medium: "medium", Heavy: "heavy" },
  NotificationFeedbackType: { Success: "success", Warning: "warning", Error: "error" },
}));

mock.module("expo-constants", () => ({
  default: {
    expoConfig: { hostUri: "localhost:8082" },
  },
}));

mock.module("expo-audio", () => ({
  createAudioPlayer: (_source: unknown) => ({
    volume: 1,
    play: () => {},
    pause: () => {},
    remove: () => {},
    addListener: (_event: string, _cb: () => void) => ({ remove: () => {} }),
  }),
  setAudioModeAsync: async () => {},
}));

mock.module("expo-secure-store", () => {
  const store: Record<string, string> = {};
  return {
    getItemAsync: async (key: string) => store[key] ?? null,
    setItemAsync: async (key: string, value: string) => {
      store[key] = value;
    },
    deleteItemAsync: async (key: string) => {
      delete store[key];
    },
  };
});

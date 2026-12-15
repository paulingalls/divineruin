import { useEffect, useRef, useCallback, useMemo } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import Animated, {
  useSharedValue,
  useAnimatedStyle,
  withTiming,
  withRepeat,
  withSequence,
  interpolateColor,
  FadeIn,
  FadeOut,
} from "react-native-reanimated";
import { useStore } from "zustand";

import { MaterialCommunityIcons } from "@expo/vector-icons";

import { ThemedText } from "@/components/themed-text";
import { BrandColors, FontStyles, Spacing } from "@/constants/theme";
import { sessionStore } from "@/stores/session-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore, type PanelTab } from "@/stores/panel-store";
import { getPersistentHpDisplay } from "@/components/hud/combatant-display";
import { getConditionDisplay, formatConditionLabel } from "@/components/hud/condition-display";

interface PersistentBarProps {
  connectionState: string;
  agentState?: string;
}

const HP_COLOR_INPUT = [0, 0.3, 0.31, 1];
const HP_COLOR_OUTPUT = [
  BrandColors.ember,
  BrandColors.ember,
  BrandColors.parchment,
  BrandColors.parchment,
];

const VOICE_DOT_GLOW = {
  shadowColor: BrandColors.hollow,
  shadowOffset: { width: 0, height: 0 },
  shadowOpacity: 0.8,
  shadowRadius: 4,
} as const;

function VoiceStateIndicator({ connectionState }: { connectionState: string }) {
  const color =
    connectionState === "connected"
      ? BrandColors.hollow
      : connectionState === "disconnected"
        ? BrandColors.ember
        : BrandColors.slate;

  return (
    <View style={styles.voiceGroup}>
      <View
        style={[
          styles.voiceDot,
          { backgroundColor: color },
          connectionState === "connected" ? VOICE_DOT_GLOW : undefined,
        ]}
      />
      {connectionState === "connected" && <ThemedText style={styles.liveLabel}>LIVE</ThemedText>}
    </View>
  );
}

function HpBar() {
  const character = useStore(characterStore, (s) => s.character);
  const combatState = useStore(hudStore, (s) => s.combatState);
  const display = getPersistentHpDisplay(character, combatState);
  const widthAnim = useSharedValue(1);
  const pulseOpacity = useSharedValue(1);

  const hpCurrent = display?.hpCurrent ?? 0;
  const hpMax = display?.hpMax ?? 1;
  const ratio = hpMax > 0 ? hpCurrent / hpMax : 0;
  const isLow = ratio < 0.3 && ratio > 0;

  useEffect(() => {
    widthAnim.value = withTiming(ratio, { duration: 300 });
  }, [ratio, widthAnim]);

  useEffect(() => {
    if (isLow) {
      pulseOpacity.value = withRepeat(
        withSequence(withTiming(0.4, { duration: 600 }), withTiming(1, { duration: 600 })),
        -1,
        true,
      );
    } else {
      pulseOpacity.value = withTiming(1, { duration: 200 });
    }
  }, [isLow, pulseOpacity]);

  const barStyle = useAnimatedStyle(() => {
    const backgroundColor = interpolateColor(widthAnim.value, HP_COLOR_INPUT, HP_COLOR_OUTPUT);
    return {
      width: `${widthAnim.value * 100}%` as unknown as number,
      opacity: pulseOpacity.value,
      backgroundColor,
    };
  });

  if (!display) return null;

  return (
    <>
      {display.formName && (
        <ThemedText style={styles.formLabel} numberOfLines={1}>
          {display.formName}
        </ThemedText>
      )}
      <View style={styles.hpTrack}>
        <Animated.View style={[styles.hpFill, barStyle]} />
      </View>
      {display.tempHp > 0 && (
        <ThemedText testID="persistent-temp-hp" style={styles.tempHpLabel}>
          {`+${display.tempHp} TEMP HP`}
        </ThemedText>
      )}
    </>
  );
}

function StatusEffectIcons() {
  const statusEffects = useStore(hudStore, (s) => s.statusEffects);

  if (statusEffects.length === 0) return null;

  return (
    <View style={styles.statusEffects}>
      {statusEffects.map((effect) => (
        <Animated.View
          key={effect.id}
          testID={`status-effect-${effect.id}`}
          entering={FadeIn.duration(200)}
          exiting={FadeOut.duration(200)}
          style={[
            styles.statusDot,
            {
              backgroundColor: effect.category === "buff" ? BrandColors.hollow : BrandColors.ember,
            },
          ]}
        />
      ))}
    </View>
  );
}

// The player's active combat conditions (M4.3, story-005), shown as a compact icon+label row
// below the HP bar. Derived from the player (isAlly) combatant in combatState — the only client
// conditions carrier today (the COMBAT_UI_UPDATE packet), so the row appears during combat.
// Out-of-combat persistent-condition display is forward-wired pending a server conditions packet.
function PlayerConditionRow() {
  const combatState = useStore(hudStore, (s) => s.combatState);
  const conditions = combatState?.combatants.find((c) => c.isAlly)?.conditions ?? [];

  if (conditions.length === 0) return null;

  return (
    <View style={styles.conditionRow}>
      {conditions.map((condition) => {
        const display = getConditionDisplay(condition.type);
        return (
          <View key={`${condition.type}-${condition.source}`} style={styles.conditionChip}>
            <MaterialCommunityIcons name={display.icon} size={12} color={display.color} />
            <ThemedText style={[styles.conditionLabel, { color: display.color }]} numberOfLines={1}>
              {formatConditionLabel(condition.type, condition.stacks)}
            </ThemedText>
          </View>
        );
      })}
    </View>
  );
}

function QuestObjectiveStrip() {
  const activeObjective = useStore(hudStore, (s) => s.activeObjective);
  const visible = useStore(hudStore, (s) => s.questObjectiveVisible);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (activeObjective && visible) {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => {
        hudStore.getState().setQuestObjectiveVisible(false);
      }, 10000);
    }
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [activeObjective, visible]);

  const dismiss = useCallback(() => {
    hudStore.getState().setQuestObjectiveVisible(false);
  }, []);

  if (!activeObjective || !visible) return null;

  return (
    <Pressable onPress={dismiss} style={styles.questStrip}>
      <ThemedText style={styles.questObjective} numberOfLines={1}>
        {"\u25B8"} {activeObjective.objective}
      </ThemedText>
    </Pressable>
  );
}

const PANEL_ICONS: {
  tab: PanelTab;
  icon: React.ComponentProps<typeof MaterialCommunityIcons>["name"];
}[] = [
  { tab: "character", icon: "shield-sword-outline" },
  { tab: "inventory", icon: "bag-personal-outline" },
  { tab: "quests", icon: "script-text-outline" },
  { tab: "map", icon: "compass-outline" },
];

function PanelAccessIcons() {
  const activeTab = useStore(panelStore, (s) => s.activeTab);
  const isOpen = useStore(panelStore, (s) => s.isOpen);

  return (
    <View style={styles.panelIcons}>
      {PANEL_ICONS.map(({ tab, icon }) => (
        <Pressable key={tab} hitSlop={8} onPress={() => panelStore.getState().openPanel(tab)}>
          <MaterialCommunityIcons
            name={icon}
            size={28}
            color={isOpen && activeTab === tab ? BrandColors.hollow : BrandColors.ash}
          />
        </Pressable>
      ))}
    </View>
  );
}

export function PersistentBar({ connectionState, agentState: _agentState }: PersistentBarProps) {
  const locationContext = useStore(sessionStore, (s) => s.locationContext);

  const locationLabel = useMemo(
    () =>
      locationContext
        ? `${locationContext.region ? locationContext.region.toUpperCase() + " \u00B7 " : ""}${locationContext.locationName.toUpperCase()}`
        : "",
    [locationContext],
  );

  return (
    <View testID="persistent-bar" style={styles.container}>
      <View style={styles.row}>
        <PanelAccessIcons />
        <VoiceStateIndicator connectionState={connectionState} />
      </View>
      <View style={styles.row}>
        {locationLabel ? (
          <ThemedText style={styles.locationLabel} numberOfLines={1}>
            {locationLabel}
          </ThemedText>
        ) : (
          <View />
        )}
        <View style={styles.rightGroup}>
          <StatusEffectIcons />
          <HpBar />
        </View>
      </View>
      <PlayerConditionRow />
      <QuestObjectiveStrip />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    backgroundColor: `${BrandColors.ink}D9`, // 85% opacity
    borderBottomWidth: 1,
    borderBottomColor: BrandColors.charcoal,
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
    gap: Spacing.two,
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  locationLabel: {
    ...FontStyles.system,
    fontSize: 10,
    color: BrandColors.ash,
    letterSpacing: 2,
    textTransform: "uppercase",
    flexShrink: 1,
  },
  panelIcons: {
    flexDirection: "row",
    alignItems: "center",
    gap: Spacing.three,
  },
  rightGroup: {
    flexDirection: "row",
    alignItems: "center",
    gap: Spacing.two,
  },
  voiceGroup: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
  },
  voiceDot: {
    width: 6,
    height: 6,
    borderRadius: 3,
  },
  liveLabel: {
    ...FontStyles.system,
    fontSize: 10,
    color: BrandColors.hollow,
    letterSpacing: 1,
  },
  hpTrack: {
    width: 60,
    height: 3,
    backgroundColor: BrandColors.charcoal,
    borderRadius: 1.5,
    overflow: "hidden",
  },
  hpFill: {
    height: 3,
    borderRadius: 1.5,
  },
  formLabel: {
    ...FontStyles.system,
    fontSize: 10,
    color: BrandColors.bone,
    maxWidth: 96,
  },
  tempHpLabel: {
    ...FontStyles.system,
    fontSize: 10,
    color: BrandColors.bone,
  },
  statusEffects: {
    flexDirection: "row",
    gap: 3,
  },
  conditionRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    alignItems: "center",
    gap: Spacing.two,
    marginTop: -2,
  },
  conditionChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 2,
  },
  conditionLabel: {
    ...FontStyles.system,
    fontSize: 10,
    letterSpacing: 0.5,
  },
  statusDot: {
    width: 16,
    height: 16,
    borderRadius: 8,
  },
  questStrip: {
    marginTop: -4,
  },
  questObjective: {
    ...FontStyles.bodyLight,
    fontSize: 13,
    color: `${BrandColors.bone}B3`, // 0.7 opacity
  },
});

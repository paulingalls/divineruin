import { StyleSheet, View } from "react-native";

import { pillChassis } from "@/components/hud/pill-chassis";
import { ThemedText } from "@/components/themed-text";
import { BrandColors, FontStyles, Spacing } from "@/constants/theme";
import { RESONANCE_DISPLAY, resonanceTrackerBottom, type ResonanceState } from "@/stores/hud-store";

interface ResonanceTrackerProps {
  state: ResonanceState;
  // Lift the pill above the full-width combat tracker when combat is active so the
  // two don't overlap during cast-in-combat (concern 843b).
  isCombatActive?: boolean;
  // The combat tracker's measured height; the pill clears it once known (b52a56bc).
  combatTrackerHeight?: number;
}

export function ResonanceTracker({
  state,
  isCombatActive = false,
  combatTrackerHeight = 0,
}: ResonanceTrackerProps) {
  const display = RESONANCE_DISPLAY[state];
  if (!display) throw new Error(`Missing Resonance display for ${state}`);
  const { label, color } = display;

  return (
    <View
      style={[
        styles.container,
        { borderColor: color, bottom: resonanceTrackerBottom(isCombatActive, combatTrackerHeight) },
      ]}
      testID="resonance-tracker"
    >
      <ThemedText style={styles.label}>RESONANCE</ThemedText>
      <ThemedText style={[styles.state, { color }]}>{label}</ThemedText>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    ...pillChassis,
    right: Spacing.three,
  },
  label: {
    ...FontStyles.system,
    fontSize: 9,
    color: BrandColors.ash,
    letterSpacing: 1,
  },
  state: {
    ...FontStyles.system,
    fontSize: 11,
    letterSpacing: 1,
  },
});

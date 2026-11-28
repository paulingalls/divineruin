import { useMemo, useState } from "react";
import { FlatList, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useStore } from "zustand";

import { CachedImage } from "@/components/cached-image";
import { ThemedText } from "@/components/themed-text";
import { panelStore, type InventoryItem } from "@/stores/panel-store";
import { BrandColors, FontStyles, Spacing, Radius, RARITY_COLORS } from "@/constants/theme";

const MAX_CARRY_WEIGHT = 30;
const NUM_COLUMNS = 3;
const stackKey = (item: InventoryItem) => JSON.stringify([item.id, item.tainted, item.stolen_from]);

function provenance(item: InventoryItem): string | null {
  if (item.stolen_from === null) return null;
  return item.stolen_from === "" ? "Stolen, no faction" : `Stolen from ${item.stolen_from}`;
}

function ItemTile({ item, onPress }: { item: InventoryItem; onPress: () => void }) {
  const mark = provenance(item);
  const condition = item.tainted ? "tainted" : mark ? "untainted" : "clean";
  const borderColor = RARITY_COLORS[item.rarity] ?? BrandColors.charcoal;

  return (
    <Pressable
      style={[styles.tile, { borderColor }]}
      onPress={onPress}
      accessibilityLabel={`${item.name}, ${condition}${mark ? `, ${mark}` : ""}, ${item.quantity}`}
    >
      {item.imageUrl ? (
        <CachedImage uri={item.imageUrl} style={styles.tileImage} borderRadius={6} />
      ) : (
        <ThemedText style={styles.tileName} numberOfLines={1}>
          {item.name}
        </ThemedText>
      )}
      {item.tainted && <ThemedText style={styles.tileName}>Tainted</ThemedText>}
      {mark && <ThemedText style={styles.tileName}>{mark}</ThemedText>}
      {item.quantity > 1 && (
        <View style={styles.quantityBadge}>
          <ThemedText style={styles.quantityText}>{item.quantity}</ThemedText>
        </View>
      )}
    </Pressable>
  );
}

function ItemDetail({
  item,
  onBack,
  error,
}: {
  item: InventoryItem;
  onBack: () => void;
  error: string | null;
}) {
  const mark = provenance(item);
  const condition = item.tainted ? "Tainted" : mark ? "Untainted" : "Clean";
  const rarityColor = RARITY_COLORS[item.rarity] ?? BrandColors.ash;

  return (
    <ScrollView style={styles.detailContainer} contentContainerStyle={styles.detailContent}>
      {error && <ThemedText accessibilityRole="alert">{error}</ThemedText>}
      <Pressable onPress={onBack} hitSlop={8}>
        <ThemedText style={styles.backButton}>{"\u2190"} Back</ThemedText>
      </Pressable>
      {item.imageUrl && (
        <CachedImage uri={item.imageUrl} style={styles.detailImage} borderRadius={6} />
      )}
      <ThemedText style={styles.detailName}>{item.name}</ThemedText>
      <ThemedText>{`${condition} quantity ${item.quantity}`}</ThemedText>
      {mark && <ThemedText>{mark}</ThemedText>}
      <ThemedText style={[styles.detailRarity, { color: rarityColor }]}>
        {item.rarity.toUpperCase()}
      </ThemedText>
      {item.description ? (
        <ThemedText style={styles.detailDesc}>{item.description}</ThemedText>
      ) : null}
      {item.effects.length > 0 && (
        <View style={styles.detailSection}>
          <ThemedText style={styles.detailLabel}>EFFECTS</ThemedText>
          {item.effects.map((eff, i) => (
            <ThemedText key={i} style={styles.detailText}>
              {typeof eff.description === "string" ? eff.description : JSON.stringify(eff)}
            </ThemedText>
          ))}
        </View>
      )}
      {item.lore ? (
        <View style={styles.detailSection}>
          <ThemedText style={styles.detailLabel}>LORE</ThemedText>
          <ThemedText style={styles.detailLore}>{item.lore}</ThemedText>
        </View>
      ) : null}
      <View style={styles.detailStats}>
        <ThemedText style={styles.detailStatText}>Weight: {item.weight}</ThemedText>
        <ThemedText style={styles.detailStatText}>Value: {item.value_base}g</ThemedText>
        {item.equipped && <ThemedText style={styles.equippedBadge}>EQUIPPED</ThemedText>}
      </View>
    </ScrollView>
  );
}

export function InventoryPanel() {
  const inventory = useStore(panelStore, (s) => s.inventory);
  const error = useStore(panelStore, (s) => s.inventoryRefreshError);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const selected = inventory.find((item) => stackKey(item) === selectedKey);

  const totalWeight = useMemo(
    () => inventory.reduce((sum, item) => sum + item.weight * item.quantity, 0),
    [inventory],
  );
  const weightRatio = Math.min(totalWeight / MAX_CARRY_WEIGHT, 1);

  if (selected) {
    return <ItemDetail item={selected} error={error} onBack={() => setSelectedKey(null)} />;
  }

  return (
    <View style={styles.container}>
      {error && <ThemedText accessibilityRole="alert">{error}</ThemedText>}
      <FlatList
        data={inventory}
        numColumns={NUM_COLUMNS}
        keyExtractor={stackKey}
        contentContainerStyle={styles.gridContent}
        renderItem={({ item }) => (
          <ItemTile item={item} onPress={() => setSelectedKey(stackKey(item))} />
        )}
        ListEmptyComponent={
          <View style={styles.empty}>
            <ThemedText style={styles.emptyText}>No items</ThemedText>
          </View>
        }
      />
      <View style={styles.weightBar}>
        <ThemedText style={styles.weightLabel}>
          WEIGHT {totalWeight}/{MAX_CARRY_WEIGHT}
        </ThemedText>
        <View style={styles.weightTrack}>
          <View
            style={[
              styles.weightFill,
              {
                width: `${weightRatio * 100}%` as unknown as number,
                backgroundColor: weightRatio > 0.8 ? BrandColors.ember : BrandColors.ash,
              },
            ]}
          />
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  gridContent: { padding: Spacing.two },
  tile: {
    flex: 1,
    margin: 3,
    backgroundColor: BrandColors.ink,
    borderWidth: 1,
    borderRadius: Radius.sm,
    padding: Spacing.two,
    alignItems: "center",
    justifyContent: "center",
    minHeight: 60,
    position: "relative",
  },
  tileImage: {
    width: "100%",
    height: 44,
  },
  tileName: {
    ...FontStyles.systemLight,
    fontSize: 10,
    color: BrandColors.bone,
    textAlign: "center",
  },
  quantityBadge: {
    position: "absolute",
    top: 2,
    right: 4,
    backgroundColor: BrandColors.slate,
    borderRadius: 6,
    paddingHorizontal: 4,
    paddingVertical: 1,
  },
  quantityText: {
    ...FontStyles.system,
    fontSize: 8,
    color: BrandColors.parchment,
  },
  weightBar: {
    paddingHorizontal: Spacing.three,
    paddingVertical: Spacing.two,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: BrandColors.charcoal,
  },
  weightLabel: {
    ...FontStyles.system,
    fontSize: 9,
    color: BrandColors.ash,
    letterSpacing: 2,
    marginBottom: 4,
  },
  weightTrack: {
    height: 3,
    backgroundColor: BrandColors.charcoal,
    borderRadius: 1.5,
    overflow: "hidden",
  },
  weightFill: { height: 3, borderRadius: 1.5 },
  empty: { flex: 1, justifyContent: "center", alignItems: "center", paddingTop: Spacing.five },
  emptyText: { color: BrandColors.ash, ...FontStyles.system, fontSize: 12 },

  // Detail view
  detailImage: {
    width: "100%",
    height: 120,
    marginBottom: Spacing.two,
  },
  detailContainer: { flex: 1 },
  detailContent: { padding: Spacing.three },
  backButton: {
    ...FontStyles.system,
    fontSize: 12,
    color: BrandColors.hollow,
    marginBottom: Spacing.two,
  },
  detailName: {
    ...FontStyles.displayRegular,
    fontSize: 18,
    color: BrandColors.parchment,
  },
  detailRarity: {
    ...FontStyles.systemLight,
    fontSize: 9,
    letterSpacing: 3,
    marginTop: 4,
  },
  detailDesc: {
    ...FontStyles.bodyLight,
    fontSize: 14,
    color: BrandColors.bone,
    marginTop: Spacing.two,
  },
  detailSection: { marginTop: Spacing.three },
  detailLabel: {
    ...FontStyles.system,
    fontSize: 9,
    color: BrandColors.ash,
    letterSpacing: 2,
    marginBottom: 4,
  },
  detailText: {
    ...FontStyles.bodyLight,
    fontSize: 13,
    color: BrandColors.bone,
  },
  detailLore: {
    ...FontStyles.displayItalic,
    fontSize: 13,
    color: BrandColors.ash,
  },
  detailStats: {
    flexDirection: "row",
    gap: Spacing.three,
    marginTop: Spacing.three,
    alignItems: "center",
  },
  detailStatText: {
    ...FontStyles.system,
    fontSize: 11,
    color: BrandColors.ash,
  },
  equippedBadge: {
    ...FontStyles.system,
    fontSize: 9,
    color: BrandColors.hollow,
    letterSpacing: 2,
  },
});

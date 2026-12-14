export interface Legendary {
  points: number;
  actions: { id: string; kind: "attack" | "shift_wall" | "reshape"; cost: number }[];
}

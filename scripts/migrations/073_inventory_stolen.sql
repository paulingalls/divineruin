ALTER TABLE player_inventory ADD COLUMN stolen_from TEXT;
ALTER TABLE player_inventory DROP CONSTRAINT player_inventory_pkey;
ALTER TABLE player_inventory ADD CONSTRAINT player_inventory_stack_key
    UNIQUE NULLS NOT DISTINCT (player_id, item_id, tainted, stolen_from);

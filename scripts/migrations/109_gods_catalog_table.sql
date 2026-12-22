ALTER TABLE god_agent_state RENAME TO gods;
ALTER TABLE gods RENAME CONSTRAINT god_agent_state_pkey TO gods_pkey;
ALTER TRIGGER trg_god_agent_state_updated_at ON gods RENAME TO trg_gods_updated_at;

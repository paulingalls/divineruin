ALTER TABLE session_summaries
    ADD COLUMN content_release_id bigint REFERENCES content_releases (id),
    ADD COLUMN content_release_end_id bigint REFERENCES content_releases (id),
    ADD COLUMN code_version text;

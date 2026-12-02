-- Dataset size, for RESULTS.md. Run on the server:
--   docker exec -i app-db-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < loadtest/dataset.sql
SELECT (SELECT count(*) FROM cards) AS cards,
       (SELECT count(*) FROM prices) AS price_rows,
       (SELECT count(*) FROM chunks WHERE strategy = 'whole_doc') AS whole_doc_chunks,
       (SELECT count(DISTINCT doc_id) FROM chunks WHERE strategy = 'whole_doc') AS documents,
       current_setting('max_connections') AS max_connections;
SELECT version();

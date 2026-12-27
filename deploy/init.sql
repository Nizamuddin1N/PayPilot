\set ON_ERROR_STOP on
\getenv app_pass TR_DB_PASSWORD
\getenv index_pass TR_INDEX_PASSWORD
CREATE ROLE trustrail LOGIN PASSWORD :'app_pass';
CREATE ROLE search LOGIN PASSWORD :'index_pass';
CREATE DATABASE trustrail OWNER trustrail;
CREATE DATABASE trustrail_search OWNER search;
REVOKE CONNECT ON DATABASE trustrail FROM PUBLIC;
REVOKE CONNECT ON DATABASE trustrail_search FROM PUBLIC;
\connect trustrail_search
CREATE EXTENSION vector;

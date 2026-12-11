-- Synthetic role for disposable local and CI PostgreSQL instances.
CREATE ROLE portfolio_test LOGIN CREATEDB PASSWORD 'portfolio-test-only';
CREATE DATABASE portfolio_test OWNER portfolio_test;

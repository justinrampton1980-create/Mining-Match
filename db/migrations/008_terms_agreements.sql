-- Run once on a database created before candidates agreed to terms at sign-up (after 007).
-- New databases get this from schema.sql; the app also creates it on start-up.
-- Existing candidates are asked to agree at their next login.
-- Which version of the candidate terms each candidate agreed to, and when (docs/CANDIDATE_TERMS.md,
-- python/legal_pages.py). One row per version agreed: a new version is agreed at the next login.
CREATE TABLE IF NOT EXISTS terms_agreements (
  user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  document    TEXT NOT NULL CHECK (document IN ('candidate')),
  version     INTEGER NOT NULL CHECK (version > 0),
  agreed_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, document, version)
);

-- Allow 'public_repo' as a source_kind for knowledge-share packets (supremeai-public).
-- The collector (scripts/ci/collect_public_knowledge.py) stages these as pending_verification.

ALTER TABLE ai_decision_candidates
  DROP CONSTRAINT IF EXISTS ai_decision_candidates_source_kind_check;

ALTER TABLE ai_decision_candidates
  ADD CONSTRAINT ai_decision_candidates_source_kind_check
  CHECK (source_kind IN ('commit', 'issue', 'pr', 'public_repo'));

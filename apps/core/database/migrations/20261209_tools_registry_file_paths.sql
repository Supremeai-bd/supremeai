-- tools_registry.file_path drift fix (#1742 item 7 follow-up, PR #1748).
--
-- বাংলা মন্তব্য: live tools_registry-র 39টা row-এর 32টা এমন "tools/<x>.py" ঠিকানা দেখাত
-- যেটা আর নেই — ফাইলগুলো core/tools/<group>/-এ সরে গেছে, DB আপডেট হয়নি। admin dashboard
-- তাই ভুল path দেখাত। এখন সব path repo-relative (core/…), seed script-এর সাথে হুবহু মিল।
--
-- Admin-safe: শুধু সেই row বদলায় যার file_path এখনো পুরনো seed মান — admin হাতে বদলালে ছোঁয় না।
-- Idempotent (দ্বিতীয়বার চালালে 0 row), portable (শুধু tools_registry; fresh Control-Plane DB-তে
-- row না থাকলে no-op)।
-- Rollback: নিচের VALUES-এ old/new উল্টে একই UPDATE চালান।

UPDATE public.tools_registry AS t
SET file_path = m.new_path,
    updated_at = now(),
    updated_by = 'migration:20261209'
FROM (VALUES
    ('browser_agent', 'tools/browser_agent.py', 'core/agents/live/browser_agent.py'),
    ('vision_agent', 'tools/vision_agent.py', 'core/agents/live/vision_agent.py'),
    ('voice_coder', 'tools/voice_coder.py', 'core/tools/code/voice_coder.py'),
    ('image_to_code', 'tools/image_to_code.py', 'core/tools/code/image_to_code.py'),
    ('self_planner', 'tools/self_planner.py', 'core/tools/self_planner.py'),
    ('collaborative_editor', 'tools/collaborative_editor.py', 'core/tools/collaborative_editor.py'),
    ('offline_mode', 'tools/offline_mode.py', 'core/tools/offline_mode.py'),
    ('ai_pair_programmer', 'tools/ai_pair_programmer.py', 'core/tools/code/ai_pair_programmer.py'),
    ('pr_reviewer', 'tools/pr_reviewer.py', 'core/tools/code/pr_reviewer.py'),
    ('pre_commit_ai', 'tools/pre_commit_ai.py', 'core/tools/code/pre_commit_ai.py'),
    ('code_smell_detector', 'tools/code_smell_detector.py', 'core/tools/code/code_smell_detector.py'),
    ('model_trainer', 'tools/model_trainer.py', 'core/tools/learning/model_trainer.py'),
    ('rlhf_pipeline', 'tools/rlhf_pipeline.py', 'core/tools/learning/rlhf_pipeline.py'),
    ('cloud_sandbox_orchestrator', 'tools/cloud_sandbox_orchestrator.py', 'core/orchestration/cloud_sandbox_orchestrator.py'),
    ('auto_pr_pipeline', 'tools/auto_pr_pipeline.py', 'core/tools/code/auto_pr_pipeline.py'),
    ('viral_referral_engine', 'tools/viral_referral_engine.py', 'core/tools/social/viral_referral_engine.py'),
    ('sso_integrator', 'tools/sso_integrator.py', 'core/tools/sso_integrator.py'),
    ('tenant_rate_limiter', 'tools/tenant_rate_limiter.py', 'core/tools/tenant_rate_limiter.py'),
    ('style_learner', 'tools/style_learner.py', 'core/tools/learning/style_learner.py'),
    ('diagram_to_architecture', 'tools/diagram_to_architecture.py', 'core/tools/code/diagram_to_architecture.py'),
    ('bangla_nlp', 'tools/bangla_nlp.py', 'core/tools/localization/bangla_nlp.py'),
    ('bangla_voice', 'tools/bangla_voice.py', 'core/tools/localization/bangla_voice.py'),
    ('telegram_bot', 'tools/telegram_bot.py', 'core/integrations/telegram_bot.py'),
    ('github_agent', 'tools/github_agent.py', 'core/tools/devops/github_agent.py'),
    ('cost_auditor', 'tools/cost_auditor.py', 'core/tools/billing/cost_auditor.py'),
    ('knowledge_base_indexer', 'tools/knowledge_base_indexer.py', 'core/tools/knowledge/knowledge_base_indexer.py'),
    ('auto_test_generator', 'tools/auto_test_generator.py', 'core/tools/code/auto_test_generator.py'),
    ('git_knowledge_extractor', 'tools/git_knowledge_extractor.py', 'core/tools/knowledge/git_knowledge_extractor.py'),
    ('video_generator', 'tools/video_generator.py', 'core/tools/media/video_generator.py'),
    ('image_generator', 'tools/image_generator.py', 'core/tools/media/image_generator.py'),
    ('multilingual_tts', 'tools/multilingual_tts.py', 'core/tools/media/multilingual_tts.py'),
    ('docker_sandbox', 'tools/docker_sandbox.py', 'core/tools/devops/docker_sandbox.py'),
    ('cot_reasoner', 'tools/cot_reasoner.py', 'core/tools/code/cot_reasoner.py'),
    ('coverage_auditor', 'tools/coverage_auditor.py', 'core/tools/devops/coverage_auditor.py'),
    ('multi_account_rotator', 'tools/multi_account_rotator.py', 'core/tools/security_tools/multi_account_rotator.py'),
    ('vpn_switcher', 'tools/vpn_switcher.py', 'core/tools/security_tools/vpn_switcher.py'),
    ('pdf_to_sdk', 'tools/pdf_to_sdk.py', 'core/tools/knowledge/pdf_to_sdk.py'),
    ('health_checker', 'tools/health_checker.py', 'core/tools/health_checker.py'),
    ('checkpoint_manager', 'tools/checkpoint_manager.py', 'core/tools/checkpoint_manager.py')
) AS m(tool_id, old_path, new_path)
WHERE t.tool_id = m.tool_id
  AND t.file_path = m.old_path;

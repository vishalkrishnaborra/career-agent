# FRIDAY evaluation fixtures

Use synthetic data with the local backend, headless Chromium, loopback Ollama and the isolated LaTeX renderer. Run these cases from the repository root in the backend environment.

```sh
env -u DISPLAY -u WAYLAND_DISPLAY FRIDAY_TEST_COMPILER=1 FRIDAY_TEST_OLLAMA=qwen3:4b \
  python -m pytest -q tests/test_job_matching.py tests/test_resume_tailoring.py \
    tests/test_conversations.py tests/test_workflows.py tests/test_application_analytics.py \
    tests/test_career_guidance.py tests/test_career_workflows.py tests/test_scheduler.py tests/test_learning.py
```

| Dataset | Metric and expected result |
| --- | --- |
| Startup, enterprise, research, retail and ambiguous job fixtures in `test_job_matching.py` | Count exact eligibility matches against five labels. The startup and enterprise twins also require equal scores. |
| Confirmed and unsupported skills, injected claims, and locked templates in `test_resume_tailoring.py` | Verify unsupported content is flagged or rejected. Count approved, distinct, one-page, text-extractable PDF outcomes for the two live synthetic roles. |
| Parallel reads, unavailable tools and missing selections in `test_conversations.py` | Check that the requested actions run, that a failed catalogue check still permits saved-catalogue ranking, and that unsupported commands do not dispatch. Count completion of the approved live compound goal. |
| Restart, lost lease and restored submission state in `test_conversations.py` and `test_workflows.py` | Verify completed reads are reused after restart, stale leases cannot write, and uncertain external actions are not retried. |
| Mature, recent, sparse and poorly tracked cohorts in `test_application_analytics.py` | Expect two signals from the controlled comparison, one for source and one for tailoring strategy. Expect no signal when the comparable peer cohort is absent. |
| Approval gates and headless scheduler fixtures in `test_scheduler.py` and `test_learning.py` | Verify unapproved strategies have no effect, approved preferences affect only their scope, deadline ordering keeps drafts pending, and previous scheduler limits and approval requirements still apply. |

The five labeling cases and fixed recovery scenarios are regression checks. They do not estimate real-world model accuracy, hiring outcomes or typical employer behavior. Recorded cohort associations can reflect differences in roles, employers, timing and tracking. Resume versions identify what was recorded at submission.

M11.4 remeasured context efficiency on the six-slot synthetic wording case from M11.3. The expanded prompt contained 3,190 UTF-8 bytes and the compact prompt 2,583. All six current wordings and their alternatives reconstructed exactly. The earlier paired Ollama token counts and timing are recorded separately in [Progress](./PROGRESS.md#m113-intelligent-model-routing-and-context-optimization).

## Release candidate checks

The full backend suite ran 307 tests in 180.56 seconds with the real LaTeX compiler and loopback Ollama enabled. The Worker's five-board pagination regression processed 455 fixture rows in 25 requests and reported 83.8 ms in its local SQLite harness. Those figures describe the test environments. Hosted execution time varies with Cloudflare, the worker and the selected providers.

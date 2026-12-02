# Lesson Studio (rename with the APP_NAME env var)
Flask web app built on Anthropic's k12-teacher-skills (Apache-2.0; see LICENSE, NOTICE).
Run locally: `pip install -r requirements.txt && ANTHROPIC_API_KEY=... python app.py`
Deploy on Render: push to GitHub -> New > Blueprint (uses render.yaml) -> set ANTHROPIC_API_KEY and ACCESS_CODE.

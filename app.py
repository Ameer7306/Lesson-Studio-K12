"""Web app wrapping Anthropic's K-12 teacher skills (Apache-2.0). Set APP_NAME to rebrand."""
import json, os, re, subprocess, sys, threading, uuid, zipfile
from pathlib import Path
from flask import Flask, jsonify, render_template, request, send_from_directory, abort

BASE = Path(__file__).parent
SKILLS, SCRIPTS = BASE / "skills", BASE / "scripts"
JOBS_DIR = Path(os.environ.get("JOB_DIR", "/tmp/jobs")); JOBS_DIR.mkdir(parents=True, exist_ok=True)
APP_NAME = os.environ.get("APP_NAME", "Lesson Studio")
MODEL = os.environ.get("MODEL", "claude-sonnet-5-5")
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")

TOOLS = {
    "plan": dict(label="Lesson Plan", desc="Standards-aligned plan, student materials and observation template.",
                 skill="k12-lesson-plan-creation", kind="json",
                 refs=["lesson-json.md", "output.md", "{subject}.md", "example_lesson.json"]),
    "differentiate": dict(label="Differentiate a Lesson", desc="Paste a lesson; get below / at / above tiers.",
                 skill="k12-lesson-differentiation", kind="json",
                 refs=["differentiation-json.md", "output.md", "{subject}.md", "example_differentiation.json"]),
    "prep": dict(label="Lesson Prep Note", desc="Paste a lesson; get a teacher-only prep note.",
                 skill="k12-lesson-prep", kind="text", refs=[]),
    "check": dict(label="Check for Understanding", desc="1-3 item math check with misconception distractors.",
                 skill="k12-check-for-understanding", kind="text",
                 refs=["math.md", "output.md", "verification.md"]),
}
RUNTIME = ("You are running inside a web app: no tools, connectors, file system or ability to ask the teacher "
           "questions. Ignore skill instructions about tool calls, connectors, bash, clarifying questions, "
           "draft offers, artifacts, Docs, Design pages or Word. Make sensible assumptions and state them "
           "inside the output. ")
RUNTIME_JSON = RUNTIME + ("Respond with ONE valid JSON object only: the lesson.json material source "
                          "(`shared` + `documents[]`) exactly as the references specify. No code fences, no commentary.")
RUNTIME_TEXT = RUNTIME + "Respond in clean Markdown only."

app = Flask(__name__)
# Look for index.html in /templates or next to app.py (covers upload mistakes)
from jinja2 import ChoiceLoader, FileSystemLoader
app.jinja_loader = ChoiceLoader([FileSystemLoader(str(BASE / "templates")), FileSystemLoader(str(BASE))])
JOBS = {}


def build_system(tool, subject):
    t = TOOLS[tool]; d = SKILLS / t["skill"]
    parts = [(d / "SKILL.md").read_text()]
    for r in t["refs"]:
        f = d / "references" / r.format(subject=subject)
        if f.exists():
            parts.append(f"\n\n===== {f.name} =====\n{f.read_text()}")
    parts.append("\n\n===== RUNTIME =====\n" + (RUNTIME_JSON if t["kind"] == "json" else RUNTIME_TEXT))
    return "".join(parts)


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def render_json(out: Path, data: dict):
    """Render lesson.json -> .html + .docx per document; zip everything. Returns [{id,title}]."""
    (out / "lesson.json").write_text(json.dumps(data, indent=2))
    subprocess.run([sys.executable, str(SCRIPTS / "render_documents.py"), str(out / "lesson.json"),
                    "--format", "both", "--outdir", str(out)], check=True, capture_output=True, text=True, timeout=120)
    with zipfile.ZipFile(out / "all-documents.zip", "w") as z:
        for f in sorted(out.glob("*.docx")) + sorted(out.glob("*.html")):
            z.write(f, f.name)
    return [{"id": d["id"], "title": d.get("title", d["id"])} for d in data.get("documents", [])]


def run_job(jid, tool, form):
    job, out = JOBS[jid], JOBS_DIR / jid
    try:
        import anthropic
        subject = form.get("subject") or "math"
        if tool == "check": subject = "math"
        user = (f"Grade: {form.get('grade','')}\nSubject: {subject}\nTopic / standard: {form.get('topic','')}\n"
                f"Notes / existing lesson:\n{form.get('notes','')}")
        client = anthropic.Anthropic()
        with client.messages.stream(model=MODEL, max_tokens=32000, system=build_system(tool, subject),
                                    messages=[{"role": "user", "content": user}]) as s:
            msg = s.get_final_message()
        if msg.stop_reason == "max_tokens":
            raise RuntimeError("Output was cut off. Try a narrower topic.")
        text = "".join(b.text for b in msg.content if b.type == "text")
        out.mkdir(parents=True, exist_ok=True)
        if TOOLS[tool]["kind"] == "json":
            job["docs"] = render_json(out, parse_json(text))
        else:
            (out / "result.md").write_text(text); job["markdown"] = text
        job["status"] = "done"
    except Exception as e:  # surface any failure to the UI
        job.update(status="error", error=str(e))


@app.route("/")
def index():
    return render_template("index.html", app_name=APP_NAME, tools=TOOLS, needs_code=bool(ACCESS_CODE))


@app.post("/api/generate")
def generate():
    form = request.get_json(force=True)
    if ACCESS_CODE and form.get("code") != ACCESS_CODE:
        return jsonify(error="Wrong access code"), 403
    if form.get("tool") not in TOOLS:
        return jsonify(error="Unknown tool"), 400
    jid = uuid.uuid4().hex
    JOBS[jid] = {"status": "running", "kind": TOOLS[form["tool"]]["kind"]}
    threading.Thread(target=run_job, args=(jid, form["tool"], form), daemon=True).start()
    return jsonify(id=jid)


@app.get("/api/job/<jid>")
def job(jid):
    return jsonify(JOBS.get(jid) or abort(404))


@app.get("/files/<jid>/<name>")
def files(jid, name):
    if not re.fullmatch(r"[0-9a-f]{32}", jid): abort(404)
    return send_from_directory(JOBS_DIR / jid, name)


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))

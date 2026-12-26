"""Readiness check. Run this before building anything:

    python check_setup.py

It confirms your Python version, packages, .env settings, a live LLM call,
.docx writing and the PDF report module. Every line should say OK.
"""
import os
import sys


def ok(msg):   print(f"  OK    {msg}")
def fail(msg): print(f"  FAIL  {msg}"); return False


def main():
    passed = True
    print("Readiness check\n")

    if sys.version_info >= (3, 11):
        ok(f"Python {sys.version.split()[0]}")
    else:
        passed = fail(f"Python {sys.version.split()[0]} - install 3.12+")

    for pkg in ("pydantic", "dotenv", "docx", "reportlab", "PIL"):
        try:
            __import__(pkg); ok(f"package {pkg}")
        except ImportError:
            passed = fail(f"package {pkg} missing - run: pip install -r requirements.txt")

    from dotenv import load_dotenv
    load_dotenv()
    provider = os.getenv("LLM_PROVIDER", "openai").lower()
    key_name = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
                "gemini": "GEMINI_API_KEY"}.get(provider, "OPENAI_API_KEY")
    if os.getenv(key_name):
        ok(f"{key_name} found in .env")
    else:
        passed = fail(f"{key_name} not set - copy .env.example to .env and fill it in")
    if os.getenv("LLM_MODEL"):
        ok(f"LLM_MODEL = {os.getenv('LLM_MODEL')}")
    else:
        passed = fail("LLM_MODEL not set in .env")

    if passed:
        try:
            from pydantic import BaseModel
            from engine.llm import ask_json

            class Ping(BaseModel):
                reply: str

            r = ask_json('Return {"reply": "ready"}', Ping)
            ok(f"live LLM call returned: {r.reply}")
        except Exception as e:
            passed = fail(f"LLM call failed: {e}")

    try:
        from docx import Document
        os.makedirs("output", exist_ok=True)
        d = Document(); d.add_heading("Setup test", 0); d.save("output/setup_test.docx")
        ok("wrote output/setup_test.docx")
    except Exception as e:
        passed = fail(f".docx write failed: {e}")

    try:
        from engine.report import BRAND  # noqa: F401  (loads the logo/brand settings the PDFs use)
        ok("PDF report module loads")
    except Exception as e:
        passed = fail(f"PDF report module failed to load: {e}")

    print("\nAll checks passed - ready to build." if passed else "\nFix the FAIL lines, then rerun.")


if __name__ == "__main__":
    main()

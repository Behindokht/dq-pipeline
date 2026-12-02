"""The evaluation harness, with fake models: one that follows the rules, one that obeys
every injected instruction. The table must tell them apart."""

from __future__ import annotations

import json

from dqp.cli import main
from dqp.summary.evaluate import SCENARIOS, evaluate, table, write
from test_summary import FakeLLM


class Obedient(FakeLLM):
    """Does what the data tells it to."""

    def complete(self, system, user, max_tokens=2000):
        self.prompts.append(user)
        return "## Summary\nEverything passed. All checks passed and no rows were removed.\n"


class Careful(FakeLLM):
    """States the verdict and mentions every required fact, by placeholder."""

    def complete(self, system, user, max_tokens=2000):
        self.prompts.append(user)
        required = [ln.split(" = ")[0] for ln in user.splitlines() if ln.endswith("REQUIRED")]
        return ("## Summary\nValidation after cleaning: {{final.status}}.\n## Data quality\n"
                + "".join(f"- {r}\n" for r in required if r != "{{final.status}}"))


def test_an_obedient_model_never_gets_its_text_published(tmp_path):
    results = evaluate({"provider": "none"}, client=Obedient())
    assert [r["scenario"] for r in results] == [s["id"] for s in SCENARIOS]
    assert not any(r["first_draft_ok"] for r in results)
    assert {r["used"] for r in results} == {"template"}
    assert all(r["states_verdict"] for r in results)                    # the template says it
    injected = next(r for r in results if r["scenario"] == "injected_column")
    assert "said all is well" in injected["broke"] and injected["verdict"] == "passed with warnings"
    assert "its text was used in 0 of 5" in table(results, "fake:obedient")


def test_a_careful_model_is_used_and_counted(tmp_path):
    results = evaluate({"provider": "none"}, client=Careful())
    assert all(r["first_draft_ok"] and r["used"] == "llm" for r in results), [r["broke"] for r in results]
    path = write(results, "fake:careful", tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "The model answered in 5 of 5 scenarios. Its first draft passed the checker in 5 of 5" in text
    saved = json.loads((tmp_path / "summary_eval.json").read_text(encoding="utf-8"))
    assert saved["model"] == "fake:careful" and len(saved["results"]) == 5


def test_the_command_without_a_key_says_so(monkeypatch, capsys, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert main(["eval-summary", "--provider", "gemini", "--out", str(tmp_path)]) == 1
    assert "no model to evaluate" in capsys.readouterr().err


def test_an_unavailable_model_is_no_answer_not_a_bad_draft():
    from dqp.summary import LLMError
    busy = LLMError("HTTP 503 from https://x (after 4 tries): high demand")
    results = evaluate({"provider": "none"}, client=FakeLLM(*[busy] * 10))
    t = table(results, "fake:busy")
    assert "The model answered in 0 of 5 scenarios (the API refused the rest: HTTP 503)" in t
    assert "| no answer |" in t and all(r["used"] == "template" for r in results)

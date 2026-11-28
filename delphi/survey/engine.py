"""Слой синтетических респондентов.

Вопрос → ответы популяции → распределение → метрики ошибки.

Два режима опроса:

* ``individual`` — каждый респондент отвечает сам (по батчу за один вызов LLM).
  Это честный режим: распределение получается агрегацией независимых ответов.
* ``population`` — LLM сразу выдаёт распределение по вариантам. Быстро и
  дёшево, но без разброса по людям; полезно для черновых прогонов.

Дополнительно:

* **split-half confidence** — оценка шумности оценки: TVD между двумя
  половинами выборки;
* **post-stratification (raking)** — перевзвешивание респондентов под
  известное распределение (например, опубликованные результаты опроса);
* **evaluate** — честные метрики против реальных данных с sampling adjustment.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from ..llm.base import LLMClient, extract_json, truncate
from ..personas.generator import Persona
from . import metrics as M
from ..prompts import fill

SURVEY_SYSTEM = (
    "Ты — панель респондентов. Отвечаешь от лица разных людей, каждый "
    "со своим профилем и мировоззрением. Отвечай ТОЛЬКО валидным JSON."
)

SURVEY_PROMPT = """Вопрос:
{question}

Варианты ответа (id -> текст):
{options}

Дополнительные инструкции: {extra}

Профили респондентов:
{personas}

Для КАЖДОГО респондента выбери ответ от его лица, исходя из его профиля, ценностей, интересов и позиций. Респонденты отвечают независимо друг от друга и не подстраиваются друг под друга. Учитывай, что у разных людей разные мотивы: выгодой, удобством, принципом, привычкой, риском.

Верни JSON ровно такого вида:
{"answers": [{"agent_id": "<id респондента>", "answer": "<id варианта>", "confidence": 0.0-1.0, "reason": "<коротко, до 15 слов>"}]}"""

POPULATION_PROMPT = """Вопрос:
{question}

Варианты ответа (id -> текст):
{options}

Дополнительные инструкции: {extra}

Описание популяции:
{population}

Оцени долю респондентов, выбравших каждый вариант.

Верни JSON ровно такого вида:
{"shares": {"<id варианта>": 0.0}, "rationale": "<коротко>"}"""


@dataclass
class Question:
    """Вопрос анкеты."""

    id: str
    text: str
    options: list[str]
    option_texts: dict[str, str] = field(default_factory=dict)
    kind: str = "single_choice"      # single_choice | multi_choice | scale
    extra: str = ""
    stimulus: str = ""

    def option_label(self, option_id: str) -> str:
        return self.option_texts.get(option_id, option_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "options": self.options,
            "option_texts": self.option_texts,
            "kind": self.kind,
            "extra": self.extra,
            "stimulus": self.stimulus,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Question":
        return Question(
            id=str(data.get("id") or "q"),
            text=str(data.get("text") or ""),
            options=[str(o) for o in (data.get("options") or [])],
            option_texts={str(k): str(v) for k, v in (data.get("option_texts") or {}).items()},
            kind=str(data.get("kind") or "single_choice"),
            extra=str(data.get("extra") or ""),
            stimulus=str(data.get("stimulus") or ""),
        )


@dataclass
class Answer:
    agent_id: str
    answer: str
    confidence: float = 0.5
    reason: str = ""


@dataclass
class SurveyResult:
    """Результат опроса синтетической панели."""

    question: dict[str, Any]
    shares: dict[str, float]
    n_respondents: int
    answers: list[Answer] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    mode: str = "individual"
    elapsed_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "shares": self.shares,
            "n_respondents": self.n_respondents,
            "answers": [
                {"agent_id": a.agent_id, "answer": a.answer, "confidence": a.confidence, "reason": a.reason}
                for a in self.answers
            ],
            "metrics": self.metrics,
            "mode": self.mode,
            "elapsed_s": round(self.elapsed_s, 2),
        }


class SurveyEngine:
    """Опрашивает синтетическую панель."""

    def __init__(
        self,
        llm: LLMClient,
        personas: Sequence[Persona],
        *,
        batch_size: int = 8,
        seed: int = 17,
    ) -> None:
        self.llm = llm
        self.personas = list(personas)
        self.batch_size = batch_size
        self.rng = random.Random(seed)

    # ── основной метод ───────────────────────────────────────────────────
    def ask(
        self,
        question: Question,
        *,
        n: int | None = None,
        mode: str = "individual",
        population: str = "",
    ) -> SurveyResult:
        """Опрашивает панель по одному вопросу."""
        started = time.time()
        sample = self._sample(n)
        if mode == "population":
            return self._ask_population(question, population or self._population_desc(sample), started)

        answers: list[Answer] = []
        for batch in self._batches(sample):
            prompt = fill(SURVEY_PROMPT,
                question=question.text,
                options=self._options_block(question),
                extra=question.extra or "—",
                personas="\n".join(
                    f"- [{p.id}] {p.brief(limit=520)} | Позиции: "
                    f"{json.dumps(p.stance_seeds, ensure_ascii=False)}"
                    for p in batch
                ),
            )
            resp = self.llm.complete(prompt, system=SURVEY_SYSTEM, json_mode=True)
            data = extract_json(resp.text, default={}) or {}
            raw_answers = data.get("answers") if isinstance(data, dict) else None
            if not isinstance(raw_answers, list):
                raw_answers = []
            valid = {p.id for p in batch}
            for raw in raw_answers:
                if not isinstance(raw, dict):
                    continue
                agent_id = str(raw.get("agent_id", "")).strip()
                if agent_id not in valid:
                    continue
                answer = str(raw.get("answer", "")).strip()
                if answer not in question.options:
                    continue
                try:
                    conf = float(raw.get("confidence", 0.5))
                except (TypeError, ValueError):
                    conf = 0.5
                answers.append(
                    Answer(
                        agent_id=agent_id,
                        answer=answer,
                        confidence=max(0.0, min(1.0, conf)),
                        reason=str(raw.get("reason", ""))[:200],
                    )
                )

        shares = self._aggregate(answers, question)
        result = SurveyResult(
            question=question.to_dict(),
            shares=shares,
            n_respondents=len(answers),
            answers=answers,
            mode="individual",
            elapsed_s=time.time() - started,
        )
        result.metrics = self._internal_metrics(result, sample)
        return result

    # ── режим «популяция» ───────────────────────────────────────────────
    def _ask_population(
        self, question: Question, population: str, started: float
    ) -> SurveyResult:
        prompt = fill(POPULATION_PROMPT,
            question=question.text,
            options=self._options_block(question),
            extra=question.extra or "—",
            population=truncate(population, 1500),
        )
        resp = self.llm.complete(prompt, system=SURVEY_SYSTEM, json_mode=True)
        data = extract_json(resp.text, default={}) or {}
        raw_shares = data.get("shares") if isinstance(data, dict) else None
        shares = {opt: 0.0 for opt in question.options}
        if isinstance(raw_shares, dict):
            for k, v in raw_shares.items():
                if k in shares:
                    try:
                        shares[k] = max(0.0, float(v))
                    except (TypeError, ValueError):
                        continue
        total = sum(shares.values())
        if total > 0:
            shares = {k: v / total for k, v in shares.items()}
        else:
            shares = M.uniform_distribution(question.options)
        return SurveyResult(
            question=question.to_dict(),
            shares=shares,
            n_respondents=0,
            mode="population",
            elapsed_s=time.time() - started,
        )

    # ── агрегация и метрики ──────────────────────────────────────────────
    def _aggregate(self, answers: Sequence[Answer], question: Question) -> dict[str, float]:
        shares = {opt: 0.0 for opt in question.options}
        if not answers:
            return M.uniform_distribution(question.options)
        if question.kind == "multi_choice":
            for a in answers:
                shares[a.answer] = shares.get(a.answer, 0.0) + 1
            # для множественного выбора нормируем по числу респондентов,
            # но ограничиваем сумму единицей (share может быть > 1 суммарно)
            n = len(answers)
            return {k: v / n for k, v in shares.items()}
        for a in answers:
            shares[a.answer] = shares.get(a.answer, 0.0) + 1
        n = len(answers)
        return {k: v / n for k, v in shares.items()}

    def _internal_metrics(
        self, result: SurveyResult, sample: Sequence[Persona]
    ) -> dict[str, Any]:
        """Внутренние метрики качества: разброс между половинами выборки."""
        metrics: dict[str, Any] = {
            "mode": result.mode,
            "n": result.n_respondents,
            "mean_self_confidence": round(
                sum(a.confidence for a in result.answers) / len(result.answers), 3
            )
            if result.answers
            else None,
        }
        if len(result.answers) >= 6:
            half = len(result.answers) // 2
            first = result.answers[:half]
            second = result.answers[half : 2 * half]
            q = Question.from_dict(result.question)
            s1 = self._aggregate(first, q)
            s2 = self._aggregate(second, q)
            metrics["split_half_tvd"] = round(M.tvd(s1, s2), 4)
            metrics["split_half_agreement"] = round(M.agreement(s1, s2), 4)
            metrics["confidence_band"] = self._band(metrics["split_half_tvd"])
        return metrics

    @staticmethod
    def _band(tvd: float | None) -> str:
        if tvd is None:
            return "unknown"
        if tvd <= 0.10:
            return "high"
        if tvd <= 0.20:
            return "moderate"
        if tvd <= 0.35:
            return "low"
        return "very_low"

    # ── калибровка (post-stratification) ─────────────────────────────────
    @staticmethod
    def rake(
        result: SurveyResult,
        target_shares: dict[str, float],
        *,
        iterations: int = 50,
    ) -> dict[str, float]:
        """Перевзвешивает ответы под известное распределение (raking).

        ``target_shares`` — эталонное распределение по тем же вариантам.
        Возвращает скорректированное распределение.
        """
        if not result.answers:
            return dict(result.shares)
        target = M._norm(target_shares)  # noqa: SLF001 — внутренняя утилита модуля
        observed = M._norm(result.shares)
        keys = list(target.keys())
        if not keys:
            return dict(result.shares)

        weights = {a.agent_id: 1.0 for a in result.answers}
        for _ in range(iterations):
            new_obs: dict[str, float] = {k: 0.0 for k in keys}
            for a in result.answers:
                new_obs[a.answer] = new_obs.get(a.answer, 0.0) + weights[a.agent_id]
            total = sum(new_obs.values()) or 1.0
            new_obs = {k: v / total for k, v in new_obs.items()}
            max_delta = 0.0
            for k in keys:
                t = target.get(k, 0.0)
                o = new_obs.get(k, 0.0)
                if t <= 0 or o <= 0:
                    continue
                factor = t / o
                max_delta = max(max_delta, abs(factor - 1.0))
                for a in result.answers:
                    if a.answer == k:
                        weights[a.agent_id] *= factor
            if max_delta < 1e-4:
                break

        calibrated = {k: 0.0 for k in keys}
        wsum = sum(weights.values()) or 1.0
        for a in result.answers:
            calibrated[a.answer] = calibrated.get(a.answer, 0.0) + weights[a.agent_id] / wsum
        return calibrated

    # ── оценка против реальных данных ────────────────────────────────────
    @staticmethod
    def evaluate(
        result: SurveyResult,
        actual: dict[str, float],
        *,
        sample_n: int | None = None,
        use_sampling_adjustment: bool = True,
    ) -> dict[str, Any]:
        """Сравнивает распределение движка с реальными данными."""
        pred, act = result.shares, M._norm(actual)  # noqa: SLF001
        tvd = M.tvd(pred, act)
        mae = M.mae(pred, act)
        metrics: dict[str, Any] = {
            "tvd": round(tvd, 4),
            "mae_pp": round(mae * 100, 3),
            "pearson": _round(M.pearson(pred, act)),
            "spearman": _round(M.spearman(pred, act)),
            "uniform_tvd": round(M.tvd(M.uniform_distribution(list(pred.keys())), act), 4),
            "n_respondents": result.n_respondents,
        }
        if use_sampling_adjustment and sample_n:
            adj_mae, adj_tvd = M.sampling_adjust(pred, act, sample_n)
            metrics["sampling_adjusted_mae_pp"] = round(adj_mae, 3)
            metrics["sampling_adjusted_tvd_pp"] = round(adj_tvd, 3)
        return metrics

    # ── вспомогательное ──────────────────────────────────────────────────
    def _sample(self, n: int | None) -> list[Persona]:
        if not self.personas:
            return []
        if not n or n >= len(self.personas):
            return list(self.personas)
        return self.rng.sample(self.personas, n)

    def _batches(self, items: Sequence[Persona]) -> Iterable[list[Persona]]:
        for i in range(0, len(items), self.batch_size):
            yield list(items[i : i + self.batch_size])

    @staticmethod
    def _options_block(question: Question) -> str:
        lines = []
        for opt in question.options:
            lines.append(f"- {opt}: {question.option_label(opt)}")
        return "\n".join(lines)

    @staticmethod
    def _population_desc(personas: Sequence[Persona]) -> str:
        if not personas:
            return "Взрослое население."
        ages = [p.age for p in personas if p.age]
        occupations: dict[str, int] = {}
        for p in personas:
            key = p.occupation or "прочее"
            occupations[key] = occupations.get(key, 0) + 1
        top = sorted(occupations.items(), key=lambda kv: -kv[1])[:6]
        return (
            f"{len(personas)} респондентов; средний возраст "
            f"{round(sum(ages)/len(ages)) if ages else '?'}; "
            f"основные занятия: {', '.join(f'{k} ({v})' for k, v in top)}"
        )


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def load_questions(path: str) -> list[Question]:
    """Загружает вопросы из JSON-массива."""
    from pathlib import Path

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("questions", [])
    return [Question.from_dict(item) for item in data]

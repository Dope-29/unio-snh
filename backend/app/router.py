"""Prompt parsing and cost/latency/quality-fit routing for available models."""
import os
import re
from dataclasses import dataclass


@dataclass
class Features:
    complexity: float
    risk: str
    retrieval: bool
    arithmetic: bool
    expression: str | None
    task: str
    expected_output_tokens: int
    reasoning_needed: bool
    estimated_input_tokens: int


def inspect_prompt(prompt: str) -> Features:
    text = prompt.lower()
    words = re.findall(r"\w+", text)
    coding = bool(re.search(r"\b(code|coding|program|script|function|debug|compile|sql|python|javascript|implement)\b", text))
    synthesis = bool(re.search(r"\b(summarize|summary|compare|analyze|analyse|explain|derive|prove|design|plan|evaluate)\b", text))
    reasoning = bool(re.search(r"\b(why|how|compare|derive|prove|design|analyze|analyse|evaluate|reason)\b", text))
    task = "coding" if coding else "synthesis" if synthesis else "reasoning" if reasoning else "short_answer"
    c = .12 + (.20 if len(words) > 60 else 0) + (.24 if reasoning else 0)
    c += .20 if coding else 0
    c += .18 if re.search(r"\d.*(?:\+|\*|/|\^).*[\d]", text) else 0
    c += .10 if text.count("?") > 1 else 0
    risk = "high" if re.search(r"medicine|dosage|legal|loan|investment|self-harm|exam rule|fee deadline", text) else "normal"
    percent = re.search(r"(?:what is\s+)?([\d.]+)\s*%\s*(?:of\s+)?([\d.]+)\s*\??$", text)
    arithmetic = re.search(r"(?:what is\s+)?([\d().+*/%\- ]{3,})\s*\??$", text)
    expression = f"({percent.group(1)}/100)*{percent.group(2)}" if percent else (arithmetic.group(1).strip() if arithmetic else None)
    if expression and not re.fullmatch(r"[\d().+*/%\- ]+", expression):
        expression = None
    expected_output = 120 if task == "short_answer" else 650 if task == "synthesis" else 900 if task == "reasoning" else 1100
    if re.search(r"\b(one sentence|briefly|in short|just the answer)\b", text):
        expected_output = min(expected_output, 120)
    return Features(
        min(c, 1), risk,
        bool(re.search(r"syllabus|regulation|according to|document|uploaded", text)),
        bool(expression), expression, task, expected_output, reasoning or coding or risk == "high",
        max(1, len(prompt) // 4),
    )


def model_candidates(include_disabled: bool = False) -> list[dict]:
    """Return models with configured keys; selection excludes disabled providers."""
    from app.gateway import available_providers, provider_status

    available = available_providers()
    status = provider_status()
    configured = {provider for provider, state in status.items() if state["key_configured"]}
    included = configured if include_disabled else available
    candidates = []
    if "Gemini" in included:
        candidates.extend([
            {"provider": "Gemini", "model": os.getenv("MODEL_GEMINI_FAST", "gemini-3.5-flash-lite"), "variant": "fast", "fit": .72, "fit_by_task": {"short_answer": .85, "synthesis": .72, "reasoning": .70, "coding": .68}, "latency_prior_ms": 900, "eligible": "Gemini" in available},
            {"provider": "Gemini", "model": os.getenv("MODEL_GEMINI_QUALITY", "gemini-3.8-flash"), "variant": "quality", "fit": .88, "fit_by_task": {"short_answer": .82, "synthesis": .90, "reasoning": .92, "coding": .91}, "latency_prior_ms": 1800, "eligible": "Gemini" in available},
        ])
    if "Kimi" in included:
        kimi_model = os.getenv("MODEL_KIMI", "kimi-k3")
        candidates.append({"provider": "Kimi", "model": kimi_model, "variant": "standard", "fit": .90, "fit_by_task": {"short_answer": .76, "synthesis": .92, "reasoning": .95, "coding": .97}, "latency_prior_ms": 1900, "eligible": "Kimi" in available})
        # A stronger model is included only when explicitly configured; some
        # Kimi API models require a paid top-up and are never silently selected.
        if os.getenv("MODEL_KIMI_QUALITY"):
            candidates.append({"provider": "Kimi", "model": os.environ["MODEL_KIMI_QUALITY"], "variant": "quality", "fit": .96, "fit_by_task": {"short_answer": .82, "synthesis": .96, "reasoning": .98, "coding": .99}, "latency_prior_ms": 2600, "eligible": "Kimi" in available})
    return candidates


def score_models(features: Features, performance: dict[str, dict] | None = None, exclude: set[str] | None = None, exclude_models: set[str] | None = None, include_disabled: bool = False) -> list[dict]:
    """Choose using explicit task-fit, latency, and estimated token cost weights.

    Performance values are measured from prior model_calls; absent history uses
    labelled priors. Prices are configurable per million tokens; only Gemini
    assumes zero token charges under its free-tier pricing. Kimi cost stays
    unknown unless rates are configured. The score is a routing heuristic, not
    a benchmark or claim of answer accuracy.
    """
    performance = performance or {}
    exclude = exclude or set()
    exclude_models = exclude_models or set()
    candidates = [c for c in model_candidates(include_disabled=include_disabled) if c["eligible"] and c["provider"] not in exclude and c["model"] not in exclude_models]
    if include_disabled:
        candidates = [c for c in model_candidates(include_disabled=True) if c["provider"] not in exclude and c["model"] not in exclude_models]
    if not candidates:
        raise RuntimeError("No configured Gemini or Kimi API key is available for routing")

    needs_stronger = features.reasoning_needed or features.task in {"coding", "synthesis"} or features.retrieval
    target_fit = .97 if features.complexity >= .65 or features.risk == "high" else .85 if needs_stronger else .65
    scored = []
    for candidate in candidates:
        key = f"{candidate['provider']}:{candidate['model']}"
        observed = performance.get(key, {})
        latency_ms = float(observed.get("avg_latency_ms") or candidate["latency_prior_ms"])
        input_tokens = max(1, int(observed.get("avg_input_tokens") or features.estimated_input_tokens))
        output_tokens = features.expected_output_tokens
        latency_per_output_token = latency_ms / max(1, int(observed.get("avg_output_tokens") or output_tokens))
        input_rate = os.getenv(f"{candidate['provider'].upper()}_INPUT_USD_PER_1M")
        output_rate = os.getenv(f"{candidate['provider'].upper()}_OUTPUT_USD_PER_1M")
        if candidate["provider"] == "Gemini":
            # The Google free tier has no token charge; quota/access still
            # depends on the user's project and is not visible to this app.
            input_rate = input_rate if input_rate is not None else "0"
            output_rate = output_rate if output_rate is not None else "0"
        elif candidate["provider"] == "Kimi" and os.getenv("KIMI_FREE_QUOTA_CONFIRMED", "").lower() == "true":
            input_rate = input_rate if input_rate is not None else "0"
            output_rate = output_rate if output_rate is not None else "0"
        estimated_cost = None
        if input_rate is not None and output_rate is not None:
            estimated_cost = (input_tokens * float(input_rate) + output_tokens * float(output_rate)) / 1_000_000
        task_fit = candidate.get("fit_by_task", {}).get(features.task, candidate["fit"])
        fit_score = max(0.0, 1.0 - abs(target_fit - task_fit) * 1.35)
        # Utility weights: answer/task fit first, then observed response time,
        # then estimated token cost. All terms are normalized and inspectable.
        time_score = 1.0 / (1.0 + latency_per_output_token / 8.0)
        cost_score = 1.0 / (1.0 + estimated_cost * 1000) if estimated_cost is not None else .5
        score = .58 * fit_score + .27 * time_score + .15 * cost_score
        result = {
            **candidate,
            "fit": task_fit,
            "fit_by_task": None,
            "estimated_latency_ms": round(latency_ms),
            "estimated_cost_usd": round(estimated_cost, 8) if estimated_cost is not None else None,
            "expected_output_tokens": output_tokens,
            "score": round(score, 4),
            "route_score_percent": round(score * 100, 1),
            "heuristic_confidence": round(min(.98, .62 + task_fit * .18), 3),
            "heuristic_confidence_percent": round(min(.98, .62 + task_fit * .18) * 100, 1),
            "latency_basis": "observed" if observed.get("avg_latency_ms") else "initial estimate",
            "reason": f"task={features.task}; task-fit prior={task_fit:.2f}; latency={round(latency_ms)}ms ({'observed' if observed.get('avg_latency_ms') else 'initial estimate'}); estimated cost={'$'+format(estimated_cost, '.6f') if estimated_cost is not None else 'unknown; no rate configured'}; output cap={output_tokens} tokens",
        }
        scored.append(result)
    return sorted(scored, key=lambda item: item["score"], reverse=True)


def choose_model(features: Features, performance: dict[str, dict] | None = None, exclude: set[str] | None = None, exclude_models: set[str] | None = None) -> dict:
    ranked = score_models(features, performance, exclude, exclude_models)
    if not ranked:
        raise RuntimeError("No configured Gemini or Kimi API key is available for routing")
    return ranked[0]


def calculate(expression: str) -> float:
    import ast, operator
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
           ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
    if len(expression) > 200:
        raise ValueError("Expression too long")
    def visit(node):
        if isinstance(node, ast.Expression): return visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)): return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops: return ops[type(node.op)](visit(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            if isinstance(node.op, ast.Pow) and abs(visit(node.right)) > 100: raise ValueError("Exponent limit")
            return ops[type(node.op)](visit(node.left), visit(node.right))
        raise ValueError("Unsupported arithmetic expression")
    return visit(ast.parse(expression, mode="eval"))

import re
from pathlib import Path
from typing import Optional
import joblib

MODEL_PATH = Path(__file__).resolve().parent / "intent_model.joblib"

MENTION_MAP = {
    "developer": r"@developer\b",
    "planner": r"@planner\b",
    "researcher": r"@researcher\b",
}

AGENT_DISPLAY_NAMES = {
    "developer": "Developer",
    "planner": "Planner",
    "researcher": "Researcher",
}

_model = None


def _load_model():
    global _model
    if _model is None and MODEL_PATH.exists():
        _model = joblib.load(MODEL_PATH)
    return _model


def route_message(content: str, threshold: float = 0.55) -> dict:
    """
    Returns:
        {
            "agent": "developer" | "planner" | "researcher" | None,
            "agent_name": "Developer" | "Planner" | "Researcher" | None,
            "confidence": float,
            "source": "mention" | "ml" | "ml_general" | "ml_below_threshold" | "model_missing"
        }
    """
    text = (content or "").strip()
    if not text:
        return {"agent": None, "agent_name": None, "confidence": 0.0, "source": "empty"}

    lowered = text.lower()

    # 1. Manual @mention always takes priority
    for agent_key, pattern in MENTION_MAP.items():
        if re.search(pattern, lowered):
            return {
                "agent": agent_key,
                "agent_name": AGENT_DISPLAY_NAMES[agent_key],
                "confidence": 1.0,
                "source": "mention",
            }

    # 2. Automatic ML Intent Classification
    model = _load_model()
    if model is None:
        return {
            "agent": None,
            "agent_name": None,
            "confidence": 0.0,
            "source": "model_missing",
        }

    probs = model.predict_proba([lowered])[0]
    best_idx = int(probs.argmax())
    predicted_label: Optional[str] = str(model.classes_[best_idx])
    confidence = round(float(probs[best_idx]), 3)

    if predicted_label == "none":
        return {
            "agent": None,
            "agent_name": None,
            "confidence": confidence,
            "source": "ml_general",
        }

    if confidence < threshold:
        return {
            "agent": None,
            "agent_name": None,
            "confidence": confidence,
            "source": "ml_below_threshold",
        }

    return {
        "agent": predicted_label,
        "agent_name": AGENT_DISPLAY_NAMES[predicted_label],
        "confidence": confidence,
        "source": "ml",
    }

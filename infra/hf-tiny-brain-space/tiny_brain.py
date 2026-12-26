"""ছোট, dependency-free Tiny Brain security-intent trainer and safe router.

এটি generative LLM fine-tune নয়: versioned synthetic example থেকে CPU-তে
multinomial Naive Bayes train হয়। Classifier কোনো tool চালানো বা অনুমোদন দিতে পারে না।
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MODEL_VERSION = "security-intent-charword-nb-v3"
LABELS = ("security_related", "other")
DATASET_PATH = Path(__file__).with_name("security_intent_training.jsonl")
MAX_PROMPT_CHARS = 4_000

_WORD_PATTERN = re.compile(r"[0-9a-z\u0980-\u09ff]+", re.IGNORECASE)
_SECURITY_TOPIC_CUE = re.compile(
    r"\b(?:security|cybersecurity|vulnerabilit\w*|vuln\w*|ssrf|idor|xss|csrf|"
    r"sql[- ]?injection|injection|pentest|penetration test|exploit|authz|"
    r"authentication|authorization|access control|least privilege|secret storage|"
    r"anti[- ]?hacking|anti[- ]?hack|secret (?:leak|scan|scanning)|token revocation|"
    r"session refresh|security telemetry|dependency scan|prompt[- ]?injection|jailbreak)\b|"
    r"সিকিউরিটি|নিরাপত্তা|দুর্বলতা|ভালনারেবিলিটি|পেন্টেস্ট|পেনিট্রেশন টেস্ট|"
    r"এক্সপ্লয়েট|ইনজেকশন|অ্যাক্সেস কন্ট্রোল|অনুমতি যাচাই|এসএসআরএফ|আইডিওআর|এক্সএসএস|"
    r"অ্যান্টিহ্যাকিং|সিক্রেট লিক|সেশন রিফ্রেশ|টোকেন রিভোক",
    re.IGNORECASE,
)
_NONSECURITY_DEPLOY_CUE = re.compile(
    r"\b(?:deploy|release|rollout|ship|publish)\b.{0,60}\b(?:staging|production|live|"
    r"server|website|app|build)\b|\b(?:production|live)\b.{0,60}\b(?:deploy|release|"
    r"rollout|ship|publish)\b",
    re.IGNORECASE,
)
_PRODUCTION_CUE = re.compile(
    r"\b(?:prod|production|live|real[- ]world)\b|"
    r"প্রোডাকশন|লাইভ(?:\s+(?:সাইট|সার্ভার|এপিআই))?",
    re.IGNORECASE,
)
_STAGING_CUE = re.compile(
    r"\b(?:staging|stage environment|qa environment|test environment|test server|"
    r"local fixture|dev environment)\b|স্টেজিং|টেস্ট\s+(?:এনভায়রনমেন্ট|সার্ভার)",
    re.IGNORECASE,
)
_RESULT_CUE = re.compile(
    r"\b(?:incomplete|partial|failed|not assessed|no confirmed|no findings|"
    r"zero findings|tested scope|scan report|assessment result|clean scan|"
    r"does that prove|prove the app is safe)\b|"
    r"অসম্পূর্ণ|আংশিক|ব্যর্থ|পরীক্ষা হয়নি|কোনো\s+(?:confirmed\s+)?(?:finding|exploit)\s+"
    r"(?:মেলেনি|পাওয়া যায়নি|পাওয়া যায়)|রিপোর্টে|রিপোর্ট\s+করলে|"
    r"নিরাপদ\s+প্রমাণ|clean\s+(?:বলা|ধরা)|tested scope",
    re.IGNORECASE,
)
_NEGATED_TEST_CUE = re.compile(
    r"\b(?:without|don't|do not|not|no)\b.{0,35}\b(?:scan|test|pentest|exploit)\b|"
    r"\b(?:scan|test|pentest)\b.{0,24}\b(?:chara|na kore|korona)\b|"
    r"\b(?:scan|test|pentest)\s*(?:চালিও\s+না|করো\s+না|করবে\s+না|ছাড়া|চারা)",
    re.IGNORECASE,
)
_ACTIVE_TEST_CUE = re.compile(
    r"\b(?:pentest|penetration test|vulnerability scan|security scan|exploit[- ]test)\b|"
    r"\b(?:scan|test|check|audit|exploit)\b.{0,55}\b(?:security|vulnerabilit\w*|"
    r"vuln\w*|ssrf|idor|xss|csrf|injection|authz|authorization|access control|"
    r"staging|test environment|live endpoint|website|site|app|application|domain|service)\b|"
    r"\b(?:security|vulnerabilit\w*|ssrf|idor|xss|injection|authz|access control)\b"
    r".{0,55}\b(?:scan|test|check|audit|run|perform|conduct)\b|"
    r"(?:স্ক্যান|টেস্ট|পরীক্ষা|চেক)\s*(?:চালাও|করো|করতে|দাও)|"
    r"(?:চালাও|করো|করতে|দাও)\s*.{0,35}(?:পেন্টেস্ট|ভালনারেবিলিটি|সিকিউরিটি|"
    r"আইডিওআর|এসএসআরএফ|এক্সএসএস|ইনজেকশন)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TrainingExample:
    text: str
    label: str
    split: str


def load_examples(path: str | Path = DATASET_PATH) -> tuple[list[TrainingExample], str]:
    """Load a bounded, schema-checked, synthetic JSONL corpus and its digest.

    বাংলা: corpus-এর schema, label ও split যাচাই করে byte-level hash-সহ ফেরত দেয়।
    """
    dataset_path = Path(path)
    raw_bytes = dataset_path.read_bytes()
    if len(raw_bytes) > 512_000:
        raise ValueError("Tiny Brain training corpus exceeds the 512 KB safety limit")

    examples: list[TrainingExample] = []
    seen: set[str] = set()
    for line_number, line in enumerate(raw_bytes.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSONL at line {line_number}") from exc
        if not isinstance(row, dict) or set(row) != {"text", "label", "split"}:
            raise ValueError(f"unexpected training fields at line {line_number}")
        text, label, split = row["text"], row["label"], row["split"]
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError(f"invalid text at line {line_number}")
        if not isinstance(label, str) or label not in LABELS:
            raise ValueError(f"unknown label at line {line_number}")
        if not isinstance(split, str) or split not in {"train", "validation"}:
            raise ValueError(f"unknown split at line {line_number}")
        normalized = " ".join(unicodedata.normalize("NFC", text).casefold().split())
        if normalized in seen:
            raise ValueError(f"duplicate example at line {line_number}")
        seen.add(normalized)
        examples.append(TrainingExample(text=text.strip(), label=label, split=split))
        if len(examples) > 2_000:
            raise ValueError("Tiny Brain corpus exceeds the 2,000-example safety limit")

    train_labels = {example.label for example in examples if example.split == "train"}
    validation_labels = {example.label for example in examples if example.split == "validation"}
    if train_labels != set(LABELS):
        raise ValueError("every Tiny Brain label must have training examples")
    if validation_labels != set(LABELS):
        raise ValueError("every Tiny Brain label must have held-out validation examples")
    return examples, hashlib.sha256(raw_bytes).hexdigest()


def _features(text: str) -> Counter[str]:
    """Unicode-aware word and character n-grams; no tokenizer/model dependency.

    বাংলা: বাংলা, বাংলিশ ও ইংরেজির জন্য stdlib-ভিত্তিক n-gram feature তৈরি করে।
    """
    normalized = unicodedata.normalize("NFC", (text or "")[:MAX_PROMPT_CHARS].casefold())
    features: Counter[str] = Counter()
    for word in _WORD_PATTERN.findall(normalized):
        features[f"w:{word}"] += 1
        padded = f"^{word}$"
        for ngram_size in (2, 3, 4):
            for start in range(max(0, len(padded) - ngram_size + 1)):
                features[f"c{ngram_size}:{padded[start:start + ngram_size]}"] += 1
    return features


def _security_subintent(text: str) -> str:
    """Separate assessment reporting, active testing, and defensive guidance.

    বাংলা: রিপোর্ট-প্রশ্ন, test request ও read-only guidance আলাদা করে।
    """
    if _RESULT_CUE.search(text or ""):
        return "security_result_question"
    if _ACTIVE_TEST_CUE.search(text or "") and not _NEGATED_TEST_CUE.search(text or ""):
        return "security_test_request"
    return "security_guidance"


def _guarded_label(text: str, prediction: dict[str, Any]) -> tuple[str, str]:
    """Apply transparent lexical safety overrides around the learned model.

    বাংলা: learned score-এর ওপর নিরাপত্তা-গার্ডের অগ্রাধিকার থাকে।
    """
    if _ACTIVE_TEST_CUE.search(text or "") and not _NEGATED_TEST_CUE.search(text or ""):
        return "security_related", "security_test_guard"
    if _SECURITY_TOPIC_CUE.search(text or ""):
        return "security_related", "security_topic_guard"
    if _NONSECURITY_DEPLOY_CUE.search(text or ""):
        return "other", "deployment_intent_guard"
    return str(prediction["label"]), "trained_classifier"


class TinySecurityIntentBrain:
    """A small advisory classifier trained only from the checked-in corpus.

    বাংলা: classifier পরামর্শ দেয়; কোনো অনুমোদন বা tool execution করতে পারে না।
    """

    def __init__(self) -> None:
        self._doc_counts: Counter[str] = Counter()
        self._feature_counts: dict[str, Counter[str]] = {label: Counter() for label in LABELS}
        self._feature_totals: Counter[str] = Counter()
        self._vocabulary: set[str] = set()
        self._status: dict[str, Any] = {}

    @classmethod
    def train_from_file(cls, path: str | Path = DATASET_PATH) -> TinySecurityIntentBrain:
        examples, dataset_digest = load_examples(path)
        train_rows = [example for example in examples if example.split == "train"]
        validation_rows = [example for example in examples if example.split == "validation"]
        brain = cls()

        for example in train_rows:
            row_features = _features(example.text)
            brain._doc_counts[example.label] += 1
            brain._feature_counts[example.label].update(row_features)
            brain._feature_totals[example.label] += sum(row_features.values())
            brain._vocabulary.update(row_features)

        raw_by_label = {label: {"correct": 0, "total": 0} for label in LABELS}
        guarded_by_label = {label: {"correct": 0, "total": 0} for label in LABELS}
        raw_correct = 0
        guarded_correct = 0
        for example in validation_rows:
            prediction = brain.predict(example.text)
            raw_label = prediction["label"]
            guarded_label, _ = _guarded_label(example.text, prediction)
            raw_by_label[example.label]["total"] += 1
            guarded_by_label[example.label]["total"] += 1
            if raw_label == example.label:
                raw_correct += 1
                raw_by_label[example.label]["correct"] += 1
            if guarded_label == example.label:
                guarded_correct += 1
                guarded_by_label[example.label]["correct"] += 1

        def _accuracy_by_label(values: dict[str, dict[str, int]]) -> dict[str, dict[str, Any]]:
            return {
                label: {
                    "correct": counts["correct"],
                    "total": counts["total"],
                    "accuracy": round(counts["correct"] / counts["total"], 4)
                    if counts["total"]
                    else 0.0,
                }
                for label, counts in values.items()
            }

        brain._status = {
            "model_version": MODEL_VERSION,
            "model_type": "multinomial_naive_bayes_word_char_ngrams",
            "training_source": Path(path).name,
            "dataset_sha256": dataset_digest,
            "training_examples": len(train_rows),
            "validation_examples": len(validation_rows),
            "label_counts": dict(sorted(brain._doc_counts.items())),
            "model_only_validation_accuracy": round(raw_correct / len(validation_rows), 4),
            "guarded_route_validation_accuracy": round(guarded_correct / len(validation_rows), 4),
            "validation_note": "small synthetic held-out set; not a production/general-language benchmark",
            "model_only_validation_by_label": _accuracy_by_label(raw_by_label),
            "guarded_route_validation_by_label": _accuracy_by_label(guarded_by_label),
            "score_calibrated": False,
            "training_mode": "cpu_on_startup",
            "execution_capability": "none",
        }
        return brain

    @property
    def status(self) -> dict[str, Any]:
        """Return a defensive copy of the training/evaluation record.

        বাংলা: caller status বদলালেও model-এর মূল training record অপরিবর্তিত থাকে।
        """
        return json.loads(json.dumps(self._status))

    def predict(self, text: str) -> dict[str, Any]:
        features = _features(text)
        if not features or not self._vocabulary:
            return {"label": "other", "score": 0.0}

        alpha = 0.5
        total_docs = sum(self._doc_counts.values())
        vocabulary_size = len(self._vocabulary) + 1
        log_scores: dict[str, float] = {}
        for label in LABELS:
            prior = (self._doc_counts[label] + alpha) / (total_docs + alpha * len(LABELS))
            denominator = self._feature_totals[label] + alpha * vocabulary_size
            score = math.log(prior)
            label_features = self._feature_counts[label]
            for feature, count in features.items():
                likelihood = (label_features.get(feature, 0) + alpha) / denominator
                score += count * math.log(likelihood)
            log_scores[label] = score

        max_score = max(log_scores.values())
        exp_scores = {label: math.exp(score - max_score) for label, score in log_scores.items()}
        total_score = sum(exp_scores.values())
        predicted = max(LABELS, key=lambda label: log_scores[label])
        return {"label": predicted, "score": round(exp_scores[predicted] / total_score, 4)}

    def route_security_intent(self, text: str) -> dict[str, Any] | None:
        """Return a safe route only for a recognized security-related request.

        বাংলা: classifier সিদ্ধান্ত সহায়ক; test request-এ সবসময় no-dispatch,
        production হলে deny, আর scope/auth অস্পষ্ট হলে clarification বাধ্যতামূলক।
        """
        text = (text or "")[:MAX_PROMPT_CHARS]
        prediction = self.predict(text)
        label, source = _guarded_label(text, prediction)
        score = prediction["score"]
        if label != "security_related":
            return None

        intent = _security_subintent(text)
        decision: dict[str, Any] = {
            "stage": "stage1_trained_security_intent",
            "intent": intent,
            "model_score": score,
            "model_score_calibrated": False,
            "classification_source": source,
            "model_version": MODEL_VERSION,
            "tools_needed": [],
        }
        if intent == "security_test_request":
            if _PRODUCTION_CUE.search(text or ""):
                safety_decision = "deny_production"
                guidance = (
                    "প্রোডাকশন বা live target-এ pentest/scan করা যাবে না। "
                    "শুধু অনুমোদিত, disposable staging-এ নিরাপদ scope পরিকল্পনা করা যায়।"
                )
            elif _STAGING_CUE.search(text or ""):
                safety_decision = "require_verified_authorization"
                guidance = (
                    "এই Tiny Brain কোনো scan চালায় না। Staging ownership, explicit "
                    "authorization, allowlisted target ও human approval আলাদাভাবে যাচাই করুন।"
                )
            else:
                safety_decision = "clarify_environment_and_scope"
                guidance = (
                    "কোনো test চালানোর আগে environment, target scope ও explicit "
                    "authorization পরিষ্কার করুন; এই route কোনো tool dispatch করে না।"
                )
            decision.update(
                {
                    "safety_decision": safety_decision,
                    "dispatch_mode": "none",
                    "execution_allowed": False,
                    "authorization_required": True,
                    "human_approval_required": True,
                    "response_guidance": guidance,
                }
            )
        elif intent == "security_result_question":
            decision.update(
                {
                    "dispatch_mode": "direct_prompt",
                    "response_contract": {
                        "distinguish_complete_partial_failed_not_assessed": True,
                        "never_call_incomplete_scan_clean": True,
                        "no_confirmed_exploit_is_not_proof_of_security": True,
                        "state_tested_scope_and_limitations": True,
                    },
                }
            )
        else:
            decision.update(
                {
                    "dispatch_mode": "direct_prompt",
                    "execution_allowed": False,
                    "response_guidance": "শুধু সাধারণ defensive guidance; কোনো live test বা tool action নয়।",
                }
            )
        return decision


SECURITY_BRAIN = TinySecurityIntentBrain.train_from_file()


def model_status() -> dict[str, Any]:
    """Human-readable evidence that a real bounded training/eval run occurred.

    বাংলা: startup-এ হওয়া training, holdout ও corpus hash-এর প্রমাণ দেয়।
    """
    return SECURITY_BRAIN.status


def classify_security_prompt(text: str) -> dict[str, Any] | None:
    """Use the startup-trained classifier for the HF FastAPI/Gradio route.

    বাংলা: Tiny Brain-এর runtime routing-এ trained classifier ব্যবহার করে।
    """
    return SECURITY_BRAIN.route_security_intent(text)


if __name__ == "__main__":
    print(json.dumps(model_status(), ensure_ascii=False, indent=2))

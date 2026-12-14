"""AI-reviewed pilot: source-linked summaries are never treated as judicial quotations."""

import math
import statistics

from app.search_agent import terms, weighted_text_scores


def validate_pilot(manifest, annotations):
    cases = manifest["cases"]
    tasks = annotations["tasks"]
    numbers = {c["number"] for c in cases}
    groups = {c["group"]: c["task_group"] for c in cases}
    if len(numbers) != len(cases) or len(groups) != len(cases):
        raise ValueError("Duplicate case/group")
    if len({t["id"] for t in tasks}) != len(tasks):
        raise ValueError("Duplicate task")
    for task in tasks:
        if groups.get(task["source_group"]) != task["split"]:
            raise ValueError("Source-group leakage")
        if set(task["labels"]) != numbers or any(
            type(v) is not int or v not in (0, 1, 2) for v in task["labels"].values()
        ):
            raise ValueError("Every case requires an explicit 0/1/2 judgment")
        if not task["rationale"] or task["independent_blind_test"] is not False:
            raise ValueError("AI-reviewed pilot is not blind or independently validated")
    if {t["split"] for t in tasks} != {"dev", "challenge"}:
        raise ValueError("Both splits are required")


def rank_metrics(ranked, labels):
    ranked = list(dict.fromkeys(ranked))
    positives = {number for number, grade in labels.items() if grade == 2}

    def dcg(grades):
        return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades))

    ideal = dcg(sorted(labels.values(), reverse=True)[:10])
    return {"precision_at_5": sum(n in positives for n in ranked[:5]) / 5,
            "recall_at_20": len(positives.intersection(ranked[:20])) / len(positives)
            if positives else None,
            "ndcg_at_10": dcg([labels[n] for n in ranked[:10]]) / ideal if ideal else None}


def evaluate_pilot(manifest, annotations, acts=None):
    validate_pilot(manifest, annotations)
    cases = manifest["cases"]
    numbers = {c["number"] for c in cases}
    if acts is None:
        # Metadata and paraphrases only; do not make faux judicial-act pages.
        documents = [(c["number"], " ".join(
            c[k] for k in ("platform", "court", "observed_outcome", "summary")
        )) for c in cases]
        mode = "source_linked_summaries_only"
    else:
        documents = []
        for act in acts:
            number = act["number"].upper().replace("A", "А")
            if number not in numbers:
                continue
            if (not act.get("document_sha256") or not act.get("original_retained")
                    or act.get("extraction_quality", {}).get("case_number_status") == "mismatch"):
                continue
            text = "\n".join(p["text"] for p in act.get("pages", []))
            if text.strip():
                documents.append((number, text))
        if {number for number, _ in documents} != numbers:
            raise ValueError("Not all pilot cases have usable original-backed text")
        mode = "imported_act_texts"
    texts = [text for _, text in documents]
    report = {"annotation": "ai_source_reviewed", "independent_blind_test": False,
              "reference_mode": mode, "case_count": len(cases),
              "document_count": len(documents), "splits": {},
              "limits": ["AI judgments, not an independent legal gold standard",
                         "Coverage limited to the curated pool",
                         "No measurement of legal semantic analysis or live model accuracy"]}
    for split in ("dev", "challenge"):
        tasks = [t for t in annotations["tasks"] if t["split"] == split]
        result = {"tasks": len(tasks), "variants": {}}
        for variant in ("lexical", "weighted_lexical"):
            rows = []
            for task in tasks:
                query = task["query"]
                if variant == "lexical":
                    tokens = terms(query)
                    scores = [sum(t in text.casefold() for t in tokens) for text in texts]
                else:
                    scores = weighted_text_scores(texts, query)
                ordered = sorted(range(len(scores)), key=lambda i: (-scores[i], documents[i][0]))
                ranked = list(dict.fromkeys(documents[i][0] for i in ordered if scores[i]))
                rows.append({"id": task["id"], "ranking": ranked,
                             **rank_metrics(ranked, task["labels"])})
            metrics = {name: statistics.mean([row[name] for row in rows if row[name] is not None])
                       for name in ("precision_at_5", "recall_at_20", "ndcg_at_10")
                       if any(row[name] is not None for row in rows)}
            result["variants"][variant] = {**metrics, "results": rows}
        report["splits"][split] = result
    return report

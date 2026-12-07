"""Small dependency-free TF-IDF/cosine similarity clustering experiment."""
from __future__ import annotations

import argparse
import csv
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

TOKEN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]+")


def tokenize(episode: dict[str, str]) -> list[str]:
    text = " ".join((episode.get("main_component", ""), episode.get("main_state", ""),
                     episode.get("trigger_messages", ""), episode.get("related_messages", "")))
    return [token.casefold() for token in TOKEN_RE.findall(text)]


def tfidf_vectors(rows: list[dict[str, str]]) -> list[dict[str, float]]:
    documents = [Counter(tokenize(row)) for row in rows]
    document_frequency: Counter[str] = Counter()
    for doc in documents:
        document_frequency.update(doc.keys())
    total = max(len(documents), 1)
    vectors: list[dict[str, float]] = []
    for doc in documents:
        vector = {term: (1 + math.log(count)) * (math.log((1 + total) / (1 + document_frequency[term])) + 1)
                  for term, count in doc.items()}
        norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
        vectors.append({term: value / norm for term, value in vector.items()})
    return vectors


def cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if len(left) > len(right):
        left, right = right, left
    return sum(value * right.get(term, 0.0) for term, value in left.items())


def cluster(rows: list[dict[str, str]], threshold: float) -> tuple[list[int], list[tuple[str, str, float]]]:
    """Connected-component grouping where pairwise cosine >= threshold.

    This is intentionally a transparent first experiment, not a validated
    clustering model or an assertion of common root cause.
    """
    vectors = tfidf_vectors(rows)
    parent = list(range(len(rows)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    similarities = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            score = cosine(vectors[i], vectors[j])
            similarities.append((rows[i].get("episode_id", f"E{i+1}"), rows[j].get("episode_id", f"E{j+1}"), score))
            if score >= threshold:
                union(i, j)
    roots = {}
    labels = []
    for index in range(len(rows)):
        root = find(index)
        if root not in roots:
            roots[root] = len(roots) + 1
        labels.append(roots[root])
    return labels, similarities


def main() -> None:
    parser = argparse.ArgumentParser(description="Group candidate episodes by textual similarity.")
    parser.add_argument("input_csv", type=Path, nargs="?", default=Path("data/episodes/candidate_episodes.csv"))
    parser.add_argument("--threshold", type=float, default=0.18, help="Cosine similarity threshold (0 to 1)")
    parser.add_argument("--output", type=Path, default=Path("data/episodes/episode_clusters.csv"))
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("--threshold must be between 0 and 1")
    with args.input_csv.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        parser.error("No episode rows found. Run episode extraction first.")
    labels, similarities = cluster(rows, args.threshold)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8-sig") as stream:
        fields = list(rows[0].keys()) + ["cluster_id"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row, label in zip(rows, labels):
            writer.writerow({**row, "cluster_id": f"C{label:03d}"})
    print(f"Episodes clustered: {len(rows)}")
    print(f"Similarity threshold: {args.threshold:.2f}")
    print(f"Output: {args.output}")
    print("Pairwise similarities:")
    for left, right, score in similarities:
        print(f"  {left} vs {right}: {score:.3f}")
    print("Note: cluster IDs indicate textual similarity only, not shared root cause.")


if __name__ == "__main__":
    main()

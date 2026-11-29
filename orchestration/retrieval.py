from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import blake2s
from math import sqrt
import re
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models

DIMENSIONS = 256
COLLECTION = "supplynote_evidence"
INTENT_KIND = {"inbound": "purchase", "risk": "sales", "balance": "bin"}


def terms(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def embed(text):
    vector = [0.0] * DIMENSIONS
    for token, count in Counter(terms(text)).items():
        hash_value = int.from_bytes(blake2s(token.encode(), digest_size=4).digest(), "big")
        vector[hash_value % DIMENSIONS] += sqrt(count) * (-1 if hash_value & 0x100 else 1)
    norm = sqrt(sum(value * value for value in vector)) or 1
    return [value / norm for value in vector]


@dataclass(frozen=True)
class Record:
    reference: str
    sku: str
    kind: str
    text: str


def records_from_snapshot(snapshot):
    items = {row["sku"]: row for row in snapshot["items"]}
    as_of = date.fromisoformat(snapshot["asOf"])
    for sku, row in items.items():
        yield Record(row["bin"], sku, "bin",
                     f'{sku} {row["name"]} {row["family"]} inventory stock balance on hand {row["qty"]}')
    for row in snapshot["orders"]:
        item = items[row["sku"]]
        kind = row["type"]
        purpose = "purchase order incoming receipt arrival replenishment" if kind == "purchase" else "sales order outgoing demand shortage"
        due = as_of + timedelta(days=row["day"])
        yield Record(row["id"], row["sku"], kind,
                     f'{row["id"]} {row["sku"]} {item["name"]} {purpose} {row["qty"]} {due} {row["party"]}')


class EvidenceIndex:
    def __init__(self, snapshot):
        self.client = QdrantClient(":memory:")
        self.records = {record.reference: record for record in records_from_snapshot(snapshot)}
        self.client.create_collection(COLLECTION, vectors_config=models.VectorParams(
            size=DIMENSIONS, distance=models.Distance.COSINE,
        ))
        if self.records:
            self.client.upsert(COLLECTION, points=[
                models.PointStruct(id=str(uuid5(NAMESPACE_URL, record.reference)),
                                   vector=embed(record.text), payload={"reference": record.reference})
                for record in self.records.values()
            ])

    def retrieve(self, question, sources):
        references = sorted(set(sources) & self.records.keys())
        if not references:
            return []
        response = self.client.query_points(
            COLLECTION, query=embed(question), limit=min(len(references), 12),
            query_filter=models.Filter(must=[models.FieldCondition(
                key="reference", match=models.MatchAny(any=references),
            )]),
            with_payload=True,
        )
        return [(self.records[point.payload["reference"]], float(point.score)) for point in response.points]


def rerank(candidates, question, intent, context):
    query = set(terms(question))
    ranked = []
    for record, cosine in candidates:
        coverage = len(query.intersection(terms(record.text))) / max(len(query), 1)
        exact_context = bool(context) and record.sku == context
        score = 0.55 * cosine + 0.25 * coverage + 0.15 * exact_context + 0.05 * (record.kind == INTENT_KIND.get(intent))
        ranked.append((record.reference, record.kind, cosine, score))
    ranked.sort(key=lambda item: (-item[3], item[0]))
    return [
        {"id": ref, "kind": kind, "vectorScore": round(cosine, 4), "rerankScore": round(score, 4)}
        for ref, kind, cosine, score in ranked[:5]
    ]

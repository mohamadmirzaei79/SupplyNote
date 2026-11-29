from hashlib import sha256
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from .service import app


class EvidencePipelineTest(unittest.TestCase):
    def test_followup_retrieves_and_reranks_cited_receipt(self):
        snapshot = Path(__file__).resolve().parents[1] / "erp.json"
        with patch.dict(os.environ, {"SUPPLYNOTE_LANGFUSE": "0"}), TestClient(app) as client:
            self.assertGreater(client.get("/health").json()["records"], 3)
            request = {
                "snapshot": sha256(snapshot.read_bytes()).hexdigest(),
                "question": "When does it arrive?",
                "intent": "inbound",
                "context": "AX-240",
                "carried_context": True,
                "sources": ["PO-1083", "SO-2041", "not-a-source"],
            }
            response = client.post("/evidence", json=request)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["evidence"][0]["id"], "PO-1083")
            self.assertEqual(result["candidateCount"], 2)
            self.assertEqual(set(result["stages"]), {"qdrant-retrieval", "evidence-rerank"})
            self.assertNotIn("not-a-source", [record["id"] for record in result["evidence"]])
            request["snapshot"] = "0" * 64
            self.assertEqual(client.post("/evidence", json=request).status_code, 409)

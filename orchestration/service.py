import asyncio
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter
from typing import Literal

from fastapi import FastAPI, HTTPException
from langfuse import Langfuse
from pipecat.frames.frames import DataFrame, EndFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineTask
from pipecat.processors.frame_processor import FrameProcessor
from pydantic import BaseModel, Field

from .retrieval import EvidenceIndex, rerank


class Turn(BaseModel):
    snapshot: str = Field(pattern=r"^[a-f0-9]{64}$")
    question: str = Field(min_length=1, max_length=360)
    intent: Literal["inbound", "risk", "balance", "unknown"]
    context: str | None = Field(default=None, max_length=160)
    carried_context: bool = False
    sources: list[str]


@dataclass
class EvidenceFrame(DataFrame):
    turn: Turn
    stages: dict = field(default_factory=dict)
    candidates: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    error: Exception | None = None


def observation(client, name):
    return client.start_as_current_observation(name=name, as_type="span") if client else nullcontext(None)


class EvidenceStage(FrameProcessor):
    def __init__(self, label, action, telemetry):
        super().__init__(name=label)
        self.label = label
        self.action = action
        self.telemetry = telemetry

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, EvidenceFrame) and frame.error is None:
            try:
                with observation(self.telemetry, self.label) as span:
                    started = perf_counter()
                    count = await asyncio.to_thread(self.action, frame)
                    frame.stages[self.label] = round(1000 * (perf_counter() - started), 2)
                    if span:
                        span.update(output={"count": count})
            except Exception as error:
                frame.error = error
        await self.push_frame(frame, direction)


async def run_turn(index, telemetry, turn):
    def retrieve(frame):
        query = turn.question + (" " + turn.context if turn.context else "")
        frame.candidates = index.retrieve(query, turn.sources)
        return len(frame.candidates)

    def rank(frame):
        frame.evidence = rerank(frame.candidates, turn.question, turn.intent, turn.context)
        return len(frame.evidence)

    frame = EvidenceFrame(turn=turn)
    with observation(telemetry, "supplynote-erp-evidence") as span:
        pipeline = Pipeline([
            EvidenceStage("qdrant-retrieval", retrieve, telemetry),
            EvidenceStage("evidence-rerank", rank, telemetry),
        ])
        task = PipelineTask(pipeline, enable_rtvi=False, idle_timeout_secs=None)
        runner = PipelineRunner(handle_sigint=False, handle_sigterm=False)
        await task.queue_frames([frame, EndFrame()])
        await asyncio.wait_for(runner.run(task), timeout=8)
        if frame.error or len(frame.stages) != 2:
            raise RuntimeError("Evidence pipeline could not finish") from frame.error
        counts = {"candidateCount": len(frame.candidates), "evidenceCount": len(frame.evidence)}
        if span:
            span.update(input={"intent": turn.intent, "followup": turn.carried_context}, output=counts)
        return {
            "engine": "Pipecat / Qdrant",
            "stages": frame.stages,
            "evidence": frame.evidence,
            "traceId": span.trace_id if span else None,
            **counts,
        }


@asynccontextmanager
async def lifespan(app):
    snapshot_path = Path(os.environ.get("ERP_SNAPSHOT", Path(__file__).resolve().parents[1] / "erp.json"))
    content = snapshot_path.read_bytes()
    app.state.digest = sha256(content).hexdigest()
    app.state.index = EvidenceIndex(json.loads(content))
    app.state.telemetry = None
    try:
        if os.getenv("SUPPLYNOTE_LANGFUSE") == "1":
            if not os.getenv("LANGFUSE_PUBLIC_KEY") or not os.getenv("LANGFUSE_SECRET_KEY"):
                raise RuntimeError("Langfuse tracing requires a public key and a secret key.")
            app.state.telemetry = Langfuse()
        yield
    finally:
        app.state.index.client.close()
        if app.state.telemetry:
            await asyncio.to_thread(app.state.telemetry.shutdown)


app = FastAPI(title="SupplyNote evidence pipeline", lifespan=lifespan)


@app.get("/health")
def health():
    return {"engine": "Pipecat / Qdrant", "records": len(app.state.index.records)}


@app.post("/evidence")
async def evidence(turn: Turn):
    if turn.snapshot != app.state.digest:
        raise HTTPException(409, "The planner and evidence index are using different ERP snapshots.")
    try:
        return await run_turn(app.state.index, app.state.telemetry, turn)
    except (RuntimeError, TimeoutError):
        raise HTTPException(503, "The evidence pipeline is unavailable.") from None

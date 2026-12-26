"""FastAPI backend.

Auth: set DAB_API_KEY to require an `X-API-Key` header on every endpoint except /health.
Leave it unset only for local development.
"""

from __future__ import annotations

import hmac
import json
import os
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import __version__
from ..agent import Analyst
from ..config import Settings
from ..errors import BudgetExceeded, DabError, GuardrailViolation, LLMError
from ..ingest import ingest_csv
from ..llm import LLMClient
from ..sample_data import build_sample_db
from ..tools import describe_database

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class AnalyzeRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)


def create_app(settings: Settings | None = None, client: LLMClient | None = None) -> FastAPI:
    s = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if os.environ.get("DAB_AUTO_SEED", "1") == "1" and not s.db_path.exists():
            build_sample_db(s.db_path)  # zero-setup demo database
        yield

    app = FastAPI(title="Data Analyst Agent", version=__version__, lifespan=lifespan)

    def require_key(x_api_key: str | None = Header(default=None)) -> None:
        expected = os.environ.get("DAB_API_KEY")
        if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
            raise HTTPException(status_code=401, detail="Invalid or missing API key.")

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "provider": s.provider, "policy": s.routing_policy,
                "db_ready": s.db_path.exists()}

    @app.get("/schema", dependencies=[Depends(require_key)])
    def schema():
        if not s.db_path.exists():
            raise HTTPException(404, "No database yet. Upload a CSV or run `dab init-db`.")
        return {"tables": describe_database(s.db_path)}

    @app.post("/analyze", dependencies=[Depends(require_key)])
    def analyze(req: AnalyzeRequest):
        if not s.db_path.exists():
            raise HTTPException(404, "No database yet. Upload a CSV or run `dab init-db`.")
        try:
            return Analyst(s, client=client).run(req.question).to_dict()
        except GuardrailViolation as e:
            raise HTTPException(400, str(e))
        except BudgetExceeded as e:
            raise HTTPException(402, str(e))
        except LLMError as e:
            raise HTTPException(502, f"Model provider error: {e}")
        except DabError as e:
            raise HTTPException(500, str(e))

    @app.post("/upload", dependencies=[Depends(require_key)])
    async def upload(file: UploadFile = File(...), table: str | None = Form(default=None), replace: bool = Form(default=False)):
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File is larger than 20 MB.")
        import io

        name = table or os.path.splitext(file.filename or "uploaded")[0]
        try:
            info = ingest_csv(s.db_path, io.BytesIO(data), name, replace=replace)
        except DabError as e:
            raise HTTPException(400, str(e))
        return info

    @app.get("/charts/{filename}", dependencies=[Depends(require_key)])
    def chart(filename: str):
        if not re.fullmatch(r"[a-f0-9]{12}_S\d+\.png", filename):
            raise HTTPException(400, "Bad chart name.")
        path = s.output_dir / filename
        if not path.exists():
            raise HTTPException(404, "Chart not found.")
        return FileResponse(path, media_type="image/png")

    @app.get("/traces/{run_id}", dependencies=[Depends(require_key)])
    def trace(run_id: str):
        if not re.fullmatch(r"[a-f0-9]{12}", run_id):
            raise HTTPException(400, "Bad run id.")
        path = s.trace_dir / f"{run_id}.jsonl"
        if not path.exists():
            raise HTTPException(404, "Trace not found.")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    return app


app = create_app() if os.environ.get("DAB_EAGER_APP", "1") == "1" else None  # `uvicorn dab.api.app:app`

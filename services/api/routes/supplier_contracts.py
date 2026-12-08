"""Authenticated read-only supplier contract controls."""

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from auth.dependencies import get_current_user
import supplier_contracts as service

router = APIRouter(prefix="/supplier-contracts", tags=["supplier-contracts"])


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Question cannot be blank")
        return value


@router.get("")
def get_dashboard(_user: dict = Depends(get_current_user)) -> dict:
    return service.dashboard()


@router.get("/alerts")
def get_alerts(_user: dict = Depends(get_current_user)) -> list[dict[str, str]]:
    return service.alerts()


@router.post("/query")
def query(payload: Question, _user: dict = Depends(get_current_user)) -> dict:
    return service.answer(payload.question)


@router.post("/{supplier_id}/prepare/{kind}")
def prepare(supplier_id: str, kind: str, _user: dict = Depends(get_current_user)) -> dict:
    return service.prepare_communication(supplier_id, kind)

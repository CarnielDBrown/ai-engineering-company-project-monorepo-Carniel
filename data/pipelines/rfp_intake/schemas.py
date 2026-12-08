"""Structured contracts for the RFP intake agents and department workers."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DepartmentId = Literal["revenue", "clinical", "compliance"]

DEPARTMENT_OWNERS: dict[str, str] = {
    "revenue": "Tom Callahan",
    "clinical": "Dr. Marcus Reid",
    "compliance": "Claire Whitfield",
}


class RfpClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_rfp: bool
    reason: str = Field(min_length=3, max_length=400)


class RfpMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_name: str | None = Field(default=None, max_length=200)
    client_country: Literal["US", "UK"] | None = None
    program_type: str | None = Field(default=None, max_length=240)
    covered_population: int | None = Field(default=None, ge=0)
    deadline: date | None = None
    deadline_text: str | None = Field(default=None, max_length=240)
    budget_range: str | None = Field(default=None, max_length=240)


class DepartmentWorkstream(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: DepartmentId
    relevant_line_numbers: list[int] = Field(
        default_factory=list, max_length=120)


class OrchestratorPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workstreams: list[DepartmentWorkstream] = Field(min_length=3, max_length=3)


class DepartmentAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_aspects: list[str] = Field(default_factory=list, max_length=8)
    open_questions: list[str] = Field(default_factory=list, max_length=8)


class IntakeSynthesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=8, max_length=1600)

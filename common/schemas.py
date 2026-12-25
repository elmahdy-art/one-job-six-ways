"""What the model must hand back at each model step. Every framework uses these same shapes, so the
code that routes and writes the reports never changes."""
from typing import Literal

from pydantic import BaseModel, Field

Result = Literal["pass", "fail", "unclear"]


class Gate(BaseModel):
    result: Result
    evidence: str = Field(description="A short quote from the posting, or 'not stated'")


class GateReport(BaseModel):
    """Step 9: one posting read against the gates. The model judges; pipeline.route() decides."""
    job_id: str
    employer: str = Field(description="The real employer, resolved from the text when a card hides it")
    title: str
    day_to_day_craft: str = Field(description="One sentence: what this person makes every week")
    craft: Gate
    travel: Gate
    clearance: Gate
    location: Gate
    employment: Gate
    pay_min: float | None = Field(default=None, description="Lowest posted pay as a number, or null")
    pay_max: float | None = Field(default=None, description="Highest posted pay as a number, or null")
    pay_period: Literal["year", "hour", "unknown"] = "unknown"
    why_it_fits: str = Field(description="One line from the posting's own words; empty when it does not fit")
    red_flags: list[str] = Field(default_factory=list, description="Anything to check before applying")


class MailItem(BaseModel):
    mail_id: str
    kind: Literal["confirmation", "rejection", "interview", "job_alert", "other"]
    employer: str
    role: str
    date: str
    summary: str = Field(description="One line that quotes the subject or the key sentence")
    alert_job_ids: list[str] = Field(default_factory=list, description="For job_alert digests: every card's job id")


class InboxDigest(BaseModel):
    """Step 6: the inbox read, classified."""
    items: list[MailItem]


class RecheckResult(BaseModel):
    item: str
    status: Literal["still open", "gone", "moved", "answered", "unknown"]
    evidence: str


class Rechecks(BaseModel):
    """Step 7: the items carried from the last sweep, resolved with tools."""
    results: list[RecheckResult]


class Pick(BaseModel):
    job_id: str
    why_now: str = Field(description="Urgency and fit in one or two sentences, facts from the input only")
    next_step: str = Field(description="The concrete next action, e.g. 'apply on the employer page today'")


class Recommendations(BaseModel):
    """Step 11: the synthesis that tops the reports."""
    headline: str = Field(description="Two or three sentences: what changed since the last sweep")
    act_now: list[Pick] = Field(description="Main-report jobs in the order to work them")
    bridge_picks: list[Pick] = Field(description="Bridge-report jobs worth taking, in order")
    watch: list[str] = Field(description="Borderlines and rechecks to carry to the next sweep")

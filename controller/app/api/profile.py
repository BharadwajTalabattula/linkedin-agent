import json
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.db import SessionLocal

router = APIRouter(prefix="/linkedin-profile", tags=["linkedin-profile"])


class LinkedInProfilePayload(BaseModel):
    full_name: Optional[str] = None
    headline: Optional[str] = None
    current_role: Optional[str] = None
    company: Optional[str] = None
    experience_years: Optional[float] = Field(default=None, ge=0)
    skills: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    location: Optional[str] = None
    about: Optional[str] = None
    target_role: Optional[str] = None
    linkedin_goal: Optional[str] = None
    target_audience: Optional[str] = None


def normalize_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return value.strip() or None


def normalize_list_value(value: str) -> str:
    return value.strip().strip('"').strip("'").strip()


def profile_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "profile_id": str(row["profile_id"]),
        "full_name": row["full_name"],
        "headline": row["headline"],
        "current_role": row["current_role"],
        "company": row["company"],
        "experience_years": float(row["experience_years"]) if row["experience_years"] is not None else None,
        "skills": row["skills"] or [],
        "topics": row["topics"] or [],
        "location": row["location"],
        "about": row["about"],
        "target_role": row["target_role"],
        "linkedin_goal": row["linkedin_goal"],
        "target_audience": row["target_audience"],
    }


@router.get("")
def get_linkedin_profile():
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT profile_id, full_name, headline, "current_role", company,
                       experience_years, skills, topics, location, about, target_role,
                       linkedin_goal, target_audience
                FROM linkedin_profile
                ORDER BY updated_on DESC, created_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    return {"profile": profile_response(dict(row)) if row else None}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_linkedin_profile(payload: LinkedInProfilePayload):
    profile_id = uuid4()
    skills = [normalize_list_value(skill) for skill in payload.skills if normalize_list_value(skill)]
    topics = [normalize_list_value(topic) for topic in payload.topics if normalize_list_value(topic)]

    try:
        with SessionLocal.begin() as db:
            db.execute(
                text("""
                    INSERT INTO linkedin_profile (
                        profile_id, full_name, headline, "current_role", company,
                        experience_years, skills, topics, location, about, target_role,
                        linkedin_goal, target_audience
                    )
                    VALUES (
                        :profile_id, :full_name, :headline, :current_role, :company,
                        :experience_years, CAST(:skills AS jsonb), CAST(:topics AS jsonb), :location, :about,
                        :target_role, :linkedin_goal, :target_audience
                    )
                """),
                {
                    "profile_id": profile_id,
                    "full_name": normalize_text(payload.full_name),
                    "headline": normalize_text(payload.headline),
                    "current_role": normalize_text(payload.current_role),
                    "company": normalize_text(payload.company),
                    "experience_years": payload.experience_years,
                    "skills": json.dumps(skills),
                    "topics": json.dumps(topics),
                    "location": normalize_text(payload.location),
                    "about": normalize_text(payload.about),
                    "target_role": normalize_text(payload.target_role),
                    "linkedin_goal": normalize_text(payload.linkedin_goal),
                    "target_audience": normalize_text(payload.target_audience),
                },
            )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Could not save the LinkedIn profile.",
        ) from exc

    return {"profile_id": str(profile_id), "message": "LinkedIn profile saved."}


@router.put("/{profile_id}")
def update_linkedin_profile(profile_id: UUID, payload: LinkedInProfilePayload):
    skills = [normalize_list_value(skill) for skill in payload.skills if normalize_list_value(skill)]
    topics = [normalize_list_value(topic) for topic in payload.topics if normalize_list_value(topic)]

    with SessionLocal.begin() as db:
        row = db.execute(
            text("""
                UPDATE linkedin_profile
                SET full_name = :full_name,
                    headline = :headline,
                    "current_role" = :current_role,
                    company = :company,
                    experience_years = :experience_years,
                    skills = CAST(:skills AS jsonb),
                    topics = CAST(:topics AS jsonb),
                    location = :location,
                    about = :about,
                    target_role = :target_role,
                    linkedin_goal = :linkedin_goal,
                    target_audience = :target_audience,
                    updated_on = NOW()
                WHERE profile_id = :profile_id
                RETURNING profile_id
            """),
            {
                "profile_id": profile_id,
                "full_name": normalize_text(payload.full_name),
                "headline": normalize_text(payload.headline),
                "current_role": normalize_text(payload.current_role),
                "company": normalize_text(payload.company),
                "experience_years": payload.experience_years,
                "skills": json.dumps(skills),
                "topics": json.dumps(topics),
                "location": normalize_text(payload.location),
                "about": normalize_text(payload.about),
                "target_role": normalize_text(payload.target_role),
                "linkedin_goal": normalize_text(payload.linkedin_goal),
                "target_audience": normalize_text(payload.target_audience),
            },
        ).first()

    if not row:
        raise HTTPException(status_code=404, detail="LinkedIn profile not found.")

    return {"profile_id": str(profile_id), "message": "LinkedIn profile updated."}

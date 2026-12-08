"""Scheduling interface for the LLM service.

The scheduling prompt and policy will be added later.  The API layer calls this
function so that the policy can change without changing the HTTP contract.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID


async def get_next_post_time(
    post_id: UUID,
    linkedin_status: str,
    posted_at: datetime,
) -> Optional[datetime]:
    """Return the next run time, or ``None`` until scheduling policy is added."""
    del post_id, linkedin_status, posted_at
    return None

from typing import Any, Dict, List, Optional
from typing_extensions import TypedDict


class SubState(TypedDict, total=False):
    requester_id: int
    requester_name: str
    requester_chat_id: int
    raw_message: str

    # Intent parsing
    parsed: Dict[str, Any]
    # {
    #   "target_date": "YYYY-MM-DD",
    #   "periods": [1, 2],
    #   "reason": "dentist appointment",
    #   "confidence": 0.95,
    #   "needs_clarification": False,
    #   "clarification_question": ""
    # }

    affected_instances: List[Dict[str, Any]]
    current_instance_index: int
    results_summary: List[Dict[str, Any]]
    # [
    #   {
    #     "instance_id": 10,
    #     "period": 2,
    #     "start_time": "10:00",
    #     "end_time": "10:55",
    #     "class_name": "CSE-3A",
    #     "subject": "Maths"
    #   }
    # ]

    candidates: List[Dict[str, Any]]
    # [
    #   {
    #     "teacher_id": 3,
    #     "name": "Dr. Priya Sharma",
    #     "department": "CSE",
    #     "chat_id": 123456,
    #     "score": 3,
    #     "explanation": "Score: +3 (Maths faculty) - 0 (no past subs this month)"
    #   }
    # ]

    current_candidate_index: int
    draft_message: str

    approval: Optional[Dict[str, Any]]
    candidate_response: Optional[str]

    substitution_id: Optional[int]
    sub_request_id: Optional[int]

    status: str
    error_message: Optional[str]

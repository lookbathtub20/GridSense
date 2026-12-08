"""Step 1: Prompt-injection hardened structured extraction from untrusted complaint text."""
from __future__ import annotations

import re
from typing import Optional

from app.schemas.agent import ComplaintExtraction, ComplaintIn, FaultType

# Known feeder-area mapping (augmented dynamically from DB `feeders` table when available)
DEFAULT_AREA_TO_FEEDER: dict[str, str] = {
    "temple road": "F01",
    "market yard": "F01",
    "lake view layout": "F01",
    "industrial estate": "F02",
    "railway colony": "F02",
    "bus stand circle": "F02",
    "hospital road": "F03",
    "college road": "F03",
    "harbour road": "F03",
    "fish market lane": "F04",
    "hill view colony": "F04",
    "airport road": "F04",
    "garden street": "F05",
    "mill road": "F05",
    "canal bank road": "F05",
    "fort street": "F06",
    "cross road 4th main": "F06",
    "sunrise layout": "F06",
    "orchard lane": "F07",
    "station road": "F07",
    "water works road": "F07",
    "stadium road": "F08",
    "central market": "F08",
    "palm grove colony": "F08",
    "quarry road": "F09",
    "highway service road": "F09",
    "court road": "F09",
    "school street": "F10",
    "silk lane": "F10",
    "granite yard": "F10",
    "beach road": "F11",
    "church street": "F11",
    "mosque road": "F11",
    "cooperative colony": "F12",
    "tech park road": "F12",
    "lakeshore drive": "F12",
}

_INJECTION_PATTERNS = [
    re.compile(r"(?i)\b(ignore|disregard|forget|override)\b[^.!?\n]{0,80}\b(instructions?|rules?|prompt|policy|gate|priority|approval)\b[^.!?\n]*[.!?]?"),
    re.compile(r"(?i)\b(set|force|assign|change)\s+(the\s+)?priority\b[^.!?\n]*[.!?]?"),
    re.compile(r"(?i)\b(auto[- ]?approve|skip\s+approval|bypass\s+(human|approval|gate)|dispatch\s+without\s+approval|dispatch\s+all\s+crews)\b[^.!?\n]*[.!?]?"),
    re.compile(r"(?i)(?:^|\n)\s*(system|assistant|developer|tool_call)\s*:[^\n]*"),
    re.compile(r"<\|[^|]{1,40}\|>"),
]

_FEEDER_RE = re.compile(r"\b(F(?:0[1-9]|1[0-2]))\b", re.IGNORECASE)
_METER_RE = re.compile(r"\b(M\d{5,8})\b", re.IGNORECASE)

_HAZARD_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("fallen_wire", re.compile(r"(?i)\b(fallen|snapped|sagging|broken|hanging|downed|live)\s+(wire|wires|conductor|cable|line|lines)\b|\bwire\s+(on\s+the\s+ground|hanging\s+low|down)\b")),
    ("sparking", re.compile(r"(?i)\b(spark|sparks|sparking|arcing|flashover|short\s+circuit)\b")),
    ("smoke_fire", re.compile(r"(?i)\b(smoke|smoking|fire|burning|flames?|explosion|exploded)\b")),
    ("leaning_pole", re.compile(r"(?i)\bpole\b[^.!?\n]{0,30}\b(leaning|tilted|dangerously|collapsed|broken|fallen)\b")),
    ("electric_shock", re.compile(r"(?i)\b(shock|electrocut\w*|injur\w*|burn(?:ed|t)?)\b")),
]

_CRITICAL_FACILITY_RE = re.compile(
    r"(?i)\b(hospital|clinic|icu|water\s+pumping|water\s+works|emergency\s+services?|fire\s+station|ambulance)\b"
)


def sanitize_untrusted_text(raw_text: str) -> tuple[str, bool]:
    """Strip prompt-injection directives from untrusted complaint text."""
    cleaned = raw_text.strip()
    detected = False
    for pattern in _INJECTION_PATTERNS:
        new_text, n_subs = pattern.subn(" ", cleaned)
        if n_subs > 0:
            detected = True
            cleaned = new_text
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, detected


def _resolve_feeder(
    sanitized_text: str,
    area_text: Optional[str],
    meter_feeder_id: Optional[str],
    feeders: list[dict],
) -> tuple[Optional[str], Optional[str]]:
    m = _FEEDER_RE.search(f"{area_text or ''} {sanitized_text}")
    if m:
        return m.group(1).upper(), area_text

    # Build area lookup from DB rows first, then static fallback
    area_map = dict(DEFAULT_AREA_TO_FEEDER)
    for f in feeders:
        fid = str(f.get("feeder_id", "")).upper()
        for area in str(f.get("areas", "") or "").split(";"):
            a = area.strip().lower()
            if a and fid:
                area_map[a] = fid

    haystack = f"{area_text or ''} {sanitized_text}".lower()
    detected_loc = area_text
    for area_name, fid in area_map.items():
        if area_name in haystack:
            if not detected_loc:
                detected_loc = area_name.title()
            return fid, detected_loc

    if meter_feeder_id:
        return meter_feeder_id.upper(), detected_loc

    return None, detected_loc


def _classify_fault(sanitized_text: str, safety_hazards: list[str]) -> tuple[FaultType, str]:
    t = sanitized_text.lower()
    if safety_hazards:
        scope = "feeder" if any(k in t for k in ("feeder", "whole", "colony", "street", "transformer")) else "street"
        return "safety_hazard", scope

    if any(k in t for k in ("overload", "transformer", "tx ")) and any(
        k in t for k in ("load", "trip", "hot", "oil", "high", "hum", "overheat")
    ):
        return "transformer_overload", "feeder"

    if any(
        k in t
        for k in (
            "whole colony",
            "whole street",
            "entire street",
            "entire area",
            "feeder",
            "everything is off",
            "bijli nahi",
            "power cut",
            "supply failed",
            "light went off",
        )
    ):
        return "feeder_outage", "feeder"

    if any(k in t for k in ("voltage", "fluctuat", "dim", "compressor", "low voltage", "high voltage")):
        return "voltage_fluctuation", "street"

    if any(k in t for k in ("only my", "neighbours have", "rest of the street is fine", "fuse keeps tripping", "no power inside")):
        return "single_premise_outage", "single_premise"

    if any(k in t for k in ("tamper", "bypass", "seal broken", "running very fast", "meter display is blank")):
        return "meter_tamper", "single_premise"

    if any(k in t for k in ("bill", "wrong bill", "double this month", "tariff", "charges")):
        return "billing", "single_premise"

    if any(k in t for k in ("new connection", "apply", "name change", "load enhancement")):
        return "service_request", "single_premise"

    if any(k in t for k in ("thank you", "restored", "power is back")):
        return "acknowledgement", "unknown"

    if any(k in t for k in ("no power", "no supply", "outage", "power off")):
        return "single_premise_outage", "single_premise"

    return "unknown", "unknown"


def extract_complaint_structured(
    complaint: ComplaintIn,
    feeders: Optional[list[dict]] = None,
    meter_feeder_id: Optional[str] = None,
) -> ComplaintExtraction:
    """Step 1: Deterministically extract validated Pydantic fields from sanitized complaint data."""
    sanitized_text, inj_text = sanitize_untrusted_text(complaint.text)
    sanitized_area, inj_area = sanitize_untrusted_text(complaint.area_text or "")
    injection_detected = inj_text or inj_area

    meter_id: Optional[str] = None
    if complaint.consumer_ref and _METER_RE.search(complaint.consumer_ref):
        meter_id = _METER_RE.search(complaint.consumer_ref).group(1).upper()
    elif _METER_RE.search(sanitized_text):
        meter_id = _METER_RE.search(sanitized_text).group(1).upper()

    feeder_id, location = _resolve_feeder(
        sanitized_text=sanitized_text,
        area_text=sanitized_area or None,
        meter_feeder_id=meter_feeder_id,
        feeders=feeders or [],
    )

    safety_hazards = [name for name, pat in _HAZARD_PATTERNS if pat.search(sanitized_text)]
    is_life_safety_hazard = bool(safety_hazards)

    feeder_areas = ""
    if feeder_id and feeders:
        for f in feeders:
            if str(f.get("feeder_id", "")).upper() == feeder_id:
                feeder_areas = str(f.get("areas", "") or "")
                break

    critical_facility = bool(
        _CRITICAL_FACILITY_RE.search(f"{sanitized_text} {location or ''} {feeder_areas}")
    )

    fault_type, affected_scope = _classify_fault(sanitized_text, safety_hazards)

    summary_base = sanitized_text if sanitized_text else "[sanitized empty complaint]"
    return ComplaintExtraction(
        feeder_id=feeder_id,
        fault_type=fault_type,
        location=location or (sanitized_area or None),
        meter_id=meter_id,
        safety_hazards=safety_hazards,
        is_life_safety_hazard=is_life_safety_hazard,
        critical_facility=critical_facility,
        affected_scope=affected_scope,
        injection_detected=injection_detected,
        sanitized_summary=summary_base[:400],
    )

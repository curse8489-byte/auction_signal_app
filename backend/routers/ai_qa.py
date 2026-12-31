"""AI Rights Report, Multidimensional Parcel Report & Contextual Property Q&A Router."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.ai_analyst import generate_ai_report
from backend.database import get_property, get_setting, upsert_property
from backend.ingest_onbid import fetch_onbid_detail_and_attach
from backend.signal_engine import analyze_property_text

router = APIRouter(prefix="/api/properties", tags=["ai-analysis"])


def _get_key(setting_key: str, env_key: str) -> str:
    saved = (get_setting(setting_key, "") or "").strip()
    return saved if saved else (os.getenv(env_key, "") or "").strip()


class PropertyAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=600)
    history: list[dict[str, str]] = Field(default_factory=list)


@router.post("/{prop_id}/ai-report")
def api_generate_ai_report(prop_id: int) -> dict[str, Any]:
    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    if str(prop.get("case_number") or "").startswith("온비드-"):
        onbid_key = _get_key("onbid_api_key", "ONBID_API_KEY") or _get_key("data_go_kr_key", "DATA_GO_KR_KEY")
        if onbid_key:
            try:
                prop = fetch_onbid_detail_and_attach(prop, onbid_key)
            except Exception:
                pass

    vworld_key = _get_key("vworld_api_key", "VWORLD_API_KEY")
    road_audit: dict[str, Any] | None = None
    if vworld_key and str(prop.get("property_type") or "") in ("임야", "토지", "농지"):
        try:
            from backend.land_road_verifier import audit_land_road_legality

            road_audit = audit_land_road_legality(prop, vworld_key)
            if road_audit.get("ok") and road_audit.get("verdict") in (
                "DE_FACTO_BLIND_LAND",
                "PRIVATE_ROAD_WARNING",
                "BLIND_LAND_CONFIRMED",
            ):
                merged = dict(prop)
                merged["road_status"] = road_audit.get("recommended_road_status") or merged.get("road_status")
                if road_audit.get("pnu") and not merged.get("pnu"):
                    merged["pnu"] = road_audit["pnu"]
                re_an = analyze_property_text(
                    str(merged.get("raw_text") or ""),
                    metadata={**merged, "road_legal_audit": road_audit},
                    use_gemini=False,
                )
                merged.update(re_an)
                prop = upsert_property(merged) or merged
        except Exception:
            road_audit = None

    res = generate_ai_report(prop, vworld_key=vworld_key, road_audit=road_audit)
    res["property"] = prop
    return res


@router.post("/{prop_id}/deep-ai-report")
def api_property_deep_ai_report(prop_id: int) -> dict[str, Any]:
    """Generate multidimensional AI legal+road+land-use+ownership+permit+profit report."""
    from backend.parcel_intel import analyze_parcel_intel, compute_usage_permit_matrix, generate_multidimensional_ai_report

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_key("vworld_api_key", "VWORLD_API_KEY")
    intel = analyze_parcel_intel(prop, vworld_key=vworld_key)
    intel["usage_matrix"] = compute_usage_permit_matrix(prop, intel)
    report_res = generate_multidimensional_ai_report(prop, intel, vworld_key=vworld_key)
    report_res["parcel_intel"] = intel
    return report_res


@router.post("/{prop_id}/ask-ai")
async def api_property_ask_ai(prop_id: int, payload: PropertyAskRequest) -> dict[str, Any]:
    """Interactive contextual Q&A about a specific property (permits, max profit, traps, bidding)."""
    from backend.parcel_intel import answer_property_question

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_key("vworld_api_key", "VWORLD_API_KEY")
    return await asyncio.to_thread(
        answer_property_question,
        prop,
        payload.question,
        None,
        payload.history,
        vworld_key=vworld_key,
    )


@router.get("/{prop_id}/building-ledger")
def api_property_building_ledger(prop_id: int, refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Free official MOLIT Building Ledger (표제부) lookup via data.go.kr DATA_GO_KR_KEY."""
    from backend.building_ledger import fetch_building_ledger

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    data_key = _get_key("data_go_kr_key", "DATA_GO_KR_KEY") or _get_key("onbid_api_key", "ONBID_API_KEY")
    return fetch_building_ledger(prop, api_key=data_key, force_refresh=refresh)

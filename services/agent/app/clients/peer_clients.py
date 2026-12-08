"""Typed httpx clients for peer microservices with strict <= 3.0s timeouts and graceful fallback."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
import httpx

from app.core.config import settings


@dataclass
class PeerCallResult:
    ok: bool
    source: str
    data: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


class PeerServiceClients:
    """Typed HTTP clients for Forecast, Anomaly, and Knowledge APIs."""

    def __init__(
        self,
        forecast_url: Optional[str] = None,
        anomaly_url: Optional[str] = None,
        knowledge_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.forecast_url = (forecast_url or settings.forecast_api_url).rstrip("/")
        self.anomaly_url = (anomaly_url or settings.anomaly_api_url).rstrip("/")
        self.knowledge_url = (knowledge_url or settings.knowledge_api_url).rstrip("/")
        # Enforce strict <= 3.0s peer call timeout
        raw_t = settings.peer_timeout_seconds if timeout_seconds is None else float(timeout_seconds)
        self.timeout_seconds = min(max(raw_t, 0.1), 3.0)
        self._transport = transport

    def _client(self) -> httpx.Client:
        timeout = httpx.Timeout(self.timeout_seconds, connect=min(1.5, self.timeout_seconds))
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    @staticmethod
    def _headers(token: Optional[str], request_id: Optional[str]) -> dict[str, str]:
        hdrs: dict[str, str] = {}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        if request_id:
            hdrs["X-Request-ID"] = request_id
        return hdrs

    def get_forecast(
        self,
        feeder_id: str,
        horizon: int = 6,
        token: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> PeerCallResult:
        url = f"{self.forecast_url}/api/v1/forecast/{feeder_id}"
        try:
            with self._client() as client:
                resp = client.get(
                    url,
                    params={"horizon": horizon},
                    headers=self._headers(token, request_id),
                )
                resp.raise_for_status()
                payload = resp.json()
                points = payload.get("points", [])
                peak_kw = max((float(p["predicted_kw"]) for p in points), default=None)
                return PeerCallResult(
                    ok=True,
                    source="forecast",
                    data={
                        "feeder_id": payload.get("feeder_id", feeder_id),
                        "model_version": payload.get("model_version"),
                        "peak_kw": peak_kw,
                        "points_count": len(points),
                    },
                )
        except (httpx.TimeoutException, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return PeerCallResult(ok=False, source="forecast", error=f"{type(exc).__name__}: {exc}")

    def get_anomalies(
        self,
        feeder_id: Optional[str] = None,
        top_k: int = 5,
        token: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> PeerCallResult:
        url = f"{self.anomaly_url}/api/v1/anomalies"
        params: dict[str, Any] = {"top_k": top_k}
        if feeder_id:
            params["feeder_id"] = feeder_id
        try:
            with self._client() as client:
                resp = client.get(
                    url,
                    params=params,
                    headers=self._headers(token, request_id),
                )
                resp.raise_for_status()
                payload = resp.json()
                items = payload.get("items", [])
                return PeerCallResult(
                    ok=True,
                    source="anomaly",
                    data={
                        "items": items[:top_k],
                        "count": len(items),
                        "model_version": payload.get("model_version"),
                    },
                )
        except (httpx.TimeoutException, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return PeerCallResult(ok=False, source="anomaly", error=f"{type(exc).__name__}: {exc}")

    def ask_knowledge(
        self,
        question: str,
        token: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> PeerCallResult:
        url = f"{self.knowledge_url}/api/v1/ask"
        try:
            with self._client() as client:
                resp = client.post(
                    url,
                    json={"question": question},
                    headers=self._headers(token, request_id),
                )
                resp.raise_for_status()
                payload = resp.json()
                return PeerCallResult(
                    ok=True,
                    source="knowledge",
                    data={
                        "answer": payload.get("answer", ""),
                        "refused": bool(payload.get("refused", False)),
                        "citations": payload.get("citations", []),
                        "index_version": payload.get("index_version"),
                    },
                )
        except (httpx.TimeoutException, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return PeerCallResult(ok=False, source="knowledge", error=f"{type(exc).__name__}: {exc}")

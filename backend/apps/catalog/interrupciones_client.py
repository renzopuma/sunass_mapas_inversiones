"""Cliente ArcGIS REST de SOLO LECTURA para la capa de interrupciones de SUNASS.

Reglas de seguridad (la capa es editable: Create/Update habilitados):

* Únicamente se invoca ``GET <layer>/query``.  No existe ningún método que
  llame a ``applyEdits``/``addFeatures``/``updateFeatures``.
* ``OUT_FIELDS`` es una lista explícita; jamás ``*``.  Se omiten
  ``encargado_del_registro``, ``created_user`` y ``last_edited_user`` porque
  pueden contener nombres de personas.
* User-Agent honesto, sin evadir WAF.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import requests

DEFAULT_URL = (
    "https://geosunass.sunass.gob.pe/gisserver/rest/services/Hosted/"
    "service_f5fafc1370944420ba18d9e682123812_form/FeatureServer/0"
)
USER_AGENT = "sunass-mapas-inversiones/import_t2_interrupciones (lectura; contacto SUNASS-CION)"
MAX_RECORD_COUNT = 1000

OUT_FIELDS = (
    "objectid",
    "globalid",
    "c_digo",
    "ods",
    "departamento",
    "provincia",
    "distrito",
    "localidad",
    "eps",
    "cod_sector",
    "sector",
    "n_de_conexiones_afectadas",
    "tipo_de_interrupci_n",
    "servicio_afectado",
    "motivo_de_interrupci_n",
    "detalle_de_motivo",
    "clasificacion",
    "fecha_de_inicio",
    "fecha_estimada_de_restablecimie",
    "fecha_de_registro",
    "tiempo_de_interrupci_n",
    "situacion",
    "estado",
    "fuente",
    "verificado",
    "created_date",
    "last_edited_date",
)
PII_FIELDS_NEVER_REQUESTED = ("encargado_del_registro", "created_user", "last_edited_user")
# Campos para auditar la geometría histórica de un evento (verificación geográfica de sectores).
GEO_AUDIT_FIELDS = (
    "objectid", "globalid", "eps", "departamento", "provincia", "distrito",
    "cod_sector", "sector", "fecha_de_inicio", "fecha_de_registro",
)


class ArcGISError(RuntimeError):
    """Error no recuperable al consultar la capa."""


class ArcGISClient:
    def __init__(
        self,
        layer_url: str = DEFAULT_URL,
        *,
        session: Any | None = None,
        retries: int = 4,
        backoff: float = 1.5,
        timeout: float = 120,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.query_url = layer_url.rstrip("/") + "/query"
        self.layer_url = layer_url.rstrip("/")
        self.session = session or requests.Session()
        self.retries = retries
        self.backoff = backoff
        self.timeout = timeout
        self.sleep = sleep
        self.bytes_received = 0
        self.requests_made = 0
        if hasattr(self.session, "headers"):
            self.session.headers["User-Agent"] = USER_AGENT

    # -- núcleo -----------------------------------------------------------
    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(self.backoff ** attempt)
            try:
                self.requests_made += 1
                response = self.session.get(self.query_url, params=params, timeout=self.timeout)
                status = getattr(response, "status_code", 200)
                if status in (429, 500, 502, 503, 504):
                    raise ArcGISError(f"HTTP {status} transitorio")
                if status >= 400:
                    raise _Fatal(f"HTTP {status} al consultar {self.query_url}")
                self.bytes_received += len(getattr(response, "content", b"") or b"")
                payload = response.json()
            except _Fatal as exc:
                raise ArcGISError(str(exc)) from exc
            except (requests.RequestException, ValueError, ArcGISError) as exc:
                last_error = exc
                continue
            error = payload.get("error") if isinstance(payload, dict) else None
            if error:
                code = int(error.get("code") or 0)
                if code >= 500 or code == 429:
                    last_error = ArcGISError(f"ArcGIS error {code}: {error.get('message')}")
                    continue
                raise ArcGISError(f"ArcGIS error {code}: {error.get('message')}")
            return payload
        raise ArcGISError(f"Falló la consulta tras {self.retries + 1} intentos: {last_error}")

    # -- consultas permitidas ---------------------------------------------
    def fetch_event_page(self, where: str, page_size: int) -> list[dict[str, Any]]:
        """Atributos (sin geometría) ordenados por objectid."""
        payload = self._get(
            {
                "where": where,
                "outFields": ",".join(OUT_FIELDS),
                "returnGeometry": "false",
                "orderByFields": "objectid",
                "resultRecordCount": min(page_size, MAX_RECORD_COUNT),
                "f": "json",
            }
        )
        return [item["attributes"] for item in payload.get("features", [])]

    def fetch_geometries(self, objectids: list[int], simplify_deg: float | None) -> dict[int, dict]:
        """GeoJSON de los objectids pedidos: ``{objectid: geometry}``."""
        params: dict[str, Any] = {
            "objectIds": ",".join(str(i) for i in objectids),
            "outFields": "objectid",
            "returnGeometry": "true",
            "outSR": 4326,
            "f": "geojson",
        }
        if simplify_deg:
            params["maxAllowableOffset"] = simplify_deg
        payload = self._get(params)
        result: dict[int, dict] = {}
        for feature in payload.get("features", []):
            oid = (feature.get("properties") or {}).get("objectid")
            if oid is not None and feature.get("geometry"):
                result[int(oid)] = feature["geometry"]
        return result

    def fetch_features(
        self,
        out_fields: list[str] | tuple[str, ...],
        *,
        where: str = "1=1",
        object_ids: list[int] | None = None,
        simplify_deg: float | None = None,
        offset: int | None = None,
        count: int | None = None,
        order_by: str | None = None,
    ) -> list[dict]:
        """Features GeoJSON (con geometría, outSR 4326) con ``outFields`` explícitos.

        Rechaza ``*`` y los campos con datos personales.
        """
        campos = [str(f).strip() for f in out_fields]
        if not campos or "*" in campos or any(not c for c in campos):
            raise ValueError("outFields debe ser una lista explícita (nunca '*')")
        prohibidos = set(campos) & set(PII_FIELDS_NEVER_REQUESTED)
        if prohibidos:
            raise ValueError(f"campos prohibidos (datos personales): {sorted(prohibidos)}")
        params: dict[str, Any] = {
            "outFields": ",".join(campos),
            "returnGeometry": "true",
            "outSR": 4326,
            "f": "geojson",
        }
        if object_ids is not None:
            params["objectIds"] = ",".join(str(int(i)) for i in object_ids)
        else:
            params["where"] = where
        if simplify_deg:
            params["maxAllowableOffset"] = simplify_deg
        if offset is not None:
            params["resultOffset"] = offset
        if count is not None:
            params["resultRecordCount"] = count
        if order_by:
            params["orderByFields"] = order_by
        return list(self._get(params).get("features", []))

    def fetch_event_features(
        self, objectids: list[int], simplify_deg: float | None = None
    ) -> dict[int, dict]:
        """``{objectid: {"properties", "geometry"}}`` de eventos concretos (campos de auditoría)."""
        result: dict[int, dict] = {}
        for i in range(0, len(objectids), 50):
            for feature in self.fetch_features(
                GEO_AUDIT_FIELDS, object_ids=objectids[i : i + 50], simplify_deg=simplify_deg
            ):
                props = feature.get("properties") or {}
                if props.get("objectid") is not None and feature.get("geometry"):
                    result[int(props["objectid"])] = {"properties": props, "geometry": feature["geometry"]}
        return result


class _Fatal(Exception):
    pass

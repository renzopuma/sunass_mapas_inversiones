"""Cliente OpenRouter proponente para vinculación CUI-CCPP (Pista B).

Expone:
    proponer(cui, texto, candidatos, ...) -> Propuesta
"""
from dataclasses import dataclass
from typing import List, Optional
import os
import json
import re
import unicodedata
import hashlib
import threading
import time
import urllib.request
import urllib.error

try:
    from apps.core.linking.tipos import Candidato, Propuesta
except ImportError:
    try:
        from .tipos import Candidato, Propuesta
    except ImportError:
        @dataclass
        class Candidato:
            codigo: str
            nombre: str
            ubigeo: str

        @dataclass
        class Propuesta:
            codigos: List[str]
            citas: str
            modelo: str
            prompt_version: str

MODELO_PRIMARIO = "openai/gpt-6-luna"
MODELO_RESPALDO = "deepseek/deepseek-v4.1-flash"
PROMPT_VERSION = "v3-ola3-b-1"
TOPE_USD_DEFAULT = 3.0

PRECIOS = {
    "deepseek/deepseek-v4.1-flash": (1.5e-7, 6e-7),
    "openai/gpt-6-luna": (1e-7, 5e-7),
}


class LinkingError(Exception):
    """Excepción base para linking."""
    pass


class TopeGastoAlcanzadoError(LinkingError):
    """Se supera el tope presupuestario permitido."""
    pass


class ApiKeyMissingError(LinkingError):
    """Falta la clave OPENROUTER_API_KEY."""
    pass


import threading


class CacheGastoManager:
    """Gestiona la caché en disco (jsonl) y el gasto acumulado con tope duro."""

    def __init__(self, cache_path: Optional[str] = None, tope_usd: float = TOPE_USD_DEFAULT):
        self.cache_path = cache_path
        self.tope_usd = float(tope_usd)
        self.lock = threading.Lock()
        self.cache = {}
        self.gasto_usd = 0.0
        self._cargar()

    def _cargar(self):
        if not self.cache_path or not os.path.exists(self.cache_path):
            return
        with self.lock:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = json.loads(line)
                        k = e.get("k")
                        if k:
                            self.cache[k] = e
                            self.gasto_usd += float(e.get("usd", 0.0) or 0.0)
                    except Exception:
                        pass

    def obtener(self, k: str) -> Optional[dict]:
        with self.lock:
            return self.cache.get(k)

    def verificar_tope(self):
        with self.lock:
            if self.gasto_usd >= self.tope_usd:
                raise TopeGastoAlcanzadoError(
                    f"Tope de gasto alcanzado: USD {self.gasto_usd:.4f} >= {self.tope_usd:.4f}"
                )

    def guardar(self, k: str, entrada: dict):
        with self.lock:
            usd = float(entrada.get("usd", 0.0) or 0.0)
            entrada["k"] = k
            self.cache[k] = entrada
            self.gasto_usd += usd
            if self.cache_path:
                os.makedirs(os.path.dirname(os.path.abspath(self.cache_path)), exist_ok=True)
                with open(self.cache_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entrada, ensure_ascii=False) + "\n")


def norm(s: str) -> str:
    """Normaliza texto eliminando acentos, caracteres no alfanuméricos y espacios extra."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def validar_respuesta(
    texto: str,
    candidatos_codigos: set,
    content: str,
) -> dict:
    """Valida la respuesta JSON del LLM contra los candidatos y el texto.

    Reglas:
    - El código propuesto DEBE pertenecer a candidatos_codigos.
    - Cada fragmento de cita en evidencia DEBE aparecer literalmente en el texto normalizado.
    - Si la cita no es válida, la propuesta se descarta (mencionados=[]).
    """
    res = {
        "json_ok": False,
        "mencionados": [],
        "nivel": None,
        "evidencia": "",
        "tipo_obra": None,
        "ambito": None,
        "codigos_alucinados": 0,
        "cita_invalida": False,
        "descartado": False,
        "ment_crudo": [],
    }

    m = re.search(r"\{.*\}", content or "", re.DOTALL)
    try:
        o = json.loads(m.group(0)) if m else None
    except Exception:
        o = None

    if not isinstance(o, dict):
        res["descartado"] = True
        return res

    res["json_ok"] = True
    nivel_raw = str(o.get("nivel") or "").strip()[:1].upper()
    res["nivel"] = nivel_raw if nivel_raw in ("A", "B", "C", "D") else None
    res["tipo_obra"] = o.get("tipo_obra")
    res["ambito"] = o.get("ambito")

    ev = o.get("evidencia") or ""
    if isinstance(ev, list):
        ev = " | ".join(str(x) for x in ev)
    res["evidencia"] = str(ev)

    ment = o.get("mencionados") or []
    if not isinstance(ment, list):
        ment = []
    ment = [str(x).strip() for x in ment]

    candidatos_set = {str(c).strip() for c in candidatos_codigos}
    ok = [c for c in ment if c in candidatos_set]
    res["ment_crudo"] = sorted(set(ok))
    res["codigos_alucinados"] = len(ment) - len(ok)

    tn = norm(texto)
    if ok:
        frags = [norm(x) for x in res["evidencia"].split("|") if norm(x)]
        if not frags or any(f not in tn for f in frags):
            res["cita_invalida"] = True
            res["descartado"] = True
            ok = []

    res["mencionados"] = sorted(set(ok))
    return res


class OpenRouterError(LinkingError):
    """Error al comunicarse con la API de OpenRouter."""
    pass


SYSTEM_PROMPT = (
    "Eres un analista de inversiones publicas de saneamiento en Peru. "
    "Recibes el texto de una inversion y una lista cerrada de centros poblados (CCPP) del distrito, cada uno con un codigo.\n"
    "Tarea: decidir que CCPP de la lista menciona EXPLICITAMENTE el texto como localidad de la obra "
    "(por su nombre, tolerando variantes ortograficas menores). No uses el nombre del distrito o la provincia "
    "como CCPP a menos que el texto hable claramente de esa localidad (p. ej. \"ciudad de X\", \"localidad X\"). "
    "Calles, urbanizaciones, AA.HH. y sectores que no estan en la lista NO cuentan. No adivines por cercania "
    "ni por tamano: si el texto no nombra ningun CCPP de la lista, devuelve lista vacia.\n"
    "Responde SOLO con un objeto JSON estricto, sin texto adicional, con las claves:\n"
    '{"mencionados": [codigos de la lista], "nivel": "A|B|C|D", '
    '"evidencia": "cita(s) LITERAL(es) copiadas del texto que nombran los CCPP, separadas por \' | \'; vacio si no hay", '
    '"tipo_obra": "agua potable|alcantarillado|tratamiento|drenaje pluvial|otro", "ambito": "rural|urbano|mixto|indeterminado"}\n'
    "Niveles: A = el texto nombra exactamente un CCPP de la lista; B = nombra dos o mas; "
    "C = no nombra ninguno pero describe una zona dentro del distrito (calle, AA.HH., sector, ciudad no listada); "
    "D = el texto no da informacion de localidad (generico)."
)

SCHEMA = {
    "name": "vinculo_ccpp",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "mencionados": {"type": "array", "items": {"type": "string"}},
            "nivel": {"type": "string", "enum": ["A", "B", "C", "D"]},
            "evidencia": {"type": "string"},
            "tipo_obra": {
                "type": "string",
                "enum": ["agua potable", "alcantarillado", "tratamiento", "drenaje pluvial", "otro"],
            },
            "ambito": {"type": "string", "enum": ["rural", "urbano", "mixto", "indeterminado"]},
        },
        "required": ["mencionados", "nivel", "evidencia", "tipo_obra", "ambito"],
    },
}

URL_OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"


def construir_prompt_usuario(texto: str, candidatos: List[Candidato]) -> str:
    """Construye el contenido del mensaje de usuario con texto y lista de CCPP."""
    lineas = []
    for c in candidatos:
        cod = getattr(c, "codigo", None) or (c.get("codigo") if isinstance(c, dict) else "")
        nom = getattr(c, "nombre", None) or (c.get("nombre") if isinstance(c, dict) else "")
        lineas.append(f"{cod} | {nom}")
    lista = "\n".join(lineas)
    return f'Texto de la inversion:\n"""\n{texto}\n"""\n\nCandidatos (codigo | nombre):\n{lista}\n\nDevuelve el JSON.'


def calcular_hash_cache(modelo: str, user_prompt: str, reason_off: bool = True) -> str:
    """Calcula la clave de hash determinística para la caché."""
    raw = modelo + SYSTEM_PROMPT + user_prompt + json.dumps(SCHEMA, sort_keys=True) + str(reason_off)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ejecutar_llamada_openrouter(
    key: str,
    modelo: str,
    user_prompt: str,
    cache_manager: CacheGastoManager,
    reason_off: bool = True,
    max_retries: int = 5,
    backoff_base: float = 1.0,
    sleep_fn = time.sleep,
    opener = None,
) -> tuple[dict, bool]:
    """Realiza la llamada HTTP a OpenRouter con json_schema, reintentos y caché."""
    k = calcular_hash_cache(modelo, user_prompt, reason_off)
    cache_hit = cache_manager.obtener(k)
    if cache_hit:
        return cache_hit, True

    cache_manager.verificar_tope()

    body = {
        "model": modelo,
        "temperature": 0,
        "max_tokens": 900,
        "response_format": {"type": "json_schema", "json_schema": SCHEMA},
        "provider": {"require_parameters": True},
        "usage": {"include": True},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    if reason_off:
        body["reasoning"] = {"enabled": False}

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    last_error = None
    sin_require = False

    for intento in range(max_retries):
        try:
            req_data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(URL_OPENROUTER, req_data, headers)
            if opener:
                resp = opener.open(req, timeout=120)
            else:
                resp = urllib.request.urlopen(req, timeout=120)

            data = json.loads(resp.read().decode("utf-8"))
            usage = data.get("usage", {})
            cost = usage.get("cost")
            if cost is None:
                pi, po = PRECIOS.get(modelo, (1.5e-7, 6e-7))
                cost = (usage.get("prompt_tokens", 0) * pi) + (usage.get("completion_tokens", 0) * po)

            det = usage.get("completion_tokens_details") or {}
            content = data.get("choices", [{}])[0].get("message", {}).get("content") or ""
            entry = {
                "k": k,
                "modelo": modelo,
                "content": content,
                "pt": usage.get("prompt_tokens", 0),
                "ct": usage.get("completion_tokens", 0),
                "rt": det.get("reasoning_tokens", 0) or 0,
                "usd": float(cost),
                "provider": data.get("provider"),
                "sin_require": sin_require,
            }
            cache_manager.guardar(k, entry)
            return entry, False

        except urllib.error.HTTPError as ex:
            msg = ex.read().decode("utf-8", "ignore") if hasattr(ex, "read") else ""
            last_error = f"HTTP {ex.code}: {msg}"[:1000]

            # Reintento sin require_parameters si da 404 (hallazgo gpt-6-luna)
            if ex.code == 404 and body.get("provider", {}).get("require_parameters"):
                body.pop("provider", None)
                sin_require = True
                continue

            # Si da 400 por reasoning no soportado
            if ex.code == 400 and "reasoning" in body and "reason" in msg.lower():
                body.pop("reasoning", None)
                continue

            # 429 rate limit o 5xx errores de servidor
            if ex.code in (429, 500, 502, 503, 504):
                sleep_time = min(backoff_base * (2 ** intento), 40.0)
                sleep_fn(sleep_time)
                continue

            raise OpenRouterError(last_error)

        except urllib.error.URLError as ex:
            last_error = f"URLError: {ex}"
            sleep_time = min(backoff_base * (2 ** intento), 40.0)
            sleep_fn(sleep_time)
            continue
        except Exception as ex:
            last_error = repr(ex)
            sleep_time = min(backoff_base * (2 ** intento), 40.0)
            sleep_fn(sleep_time)
            continue

    raise OpenRouterError(f"Se agotaron los reintentos para {modelo}. Último error: {last_error}")


_MANAGER_GLOBAL: Optional["CacheGastoManager"] = None


def manager_global() -> "CacheGastoManager":
    """Gestor compartido de caché y gasto para corridas por lote.

    Ruta y tope configurables con VINCULAR_V3_CACHE y VINCULAR_V3_TOPE_USD.
    """
    global _MANAGER_GLOBAL
    if _MANAGER_GLOBAL is None:
        _MANAGER_GLOBAL = CacheGastoManager(
            cache_path=os.environ.get("VINCULAR_V3_CACHE", "/tmp/vincular_v3_cache.jsonl"),
            tope_usd=float(os.environ.get("VINCULAR_V3_TOPE_USD", TOPE_USD_DEFAULT)),
        )
    return _MANAGER_GLOBAL


class Citas(str):
    """Representación híbrida de citas: compatible con str y List[str] sin corromper caracteres."""
    def __iter__(self):
        val = str(self).strip()
        if val:
            yield val

    def __eq__(self, other):
        if isinstance(other, list):
            val = str(self).strip()
            return other == ([val] if val else [])
        return super().__eq__(other)


def proponer(
    cui: str,
    texto: str,
    candidatos: List[Candidato],
    modelo: Optional[str] = None,
    api_key: Optional[str] = None,
    cache_path: Optional[str] = None,
    tope_usd: float = TOPE_USD_DEFAULT,
    cache_manager: Optional[CacheGastoManager] = None,
    opener = None,
    sleep_fn = time.sleep,
) -> Propuesta:
    """Propone vínculos CUI-CCPP a partir de texto y candidatos.

    Flujo:
    1. Si la lista de candidatos está vacía, devuelve Propuesta vacía de inmediato.
    2. Consulta la caché en disco para evitar llamadas repetidas.
    3. Si no está en caché, valida API key y verifica el tope duro de gasto.
    4. Invoca OpenRouter con modelo primario (gpt-6-luna). Si falla persistentemente,
       usa el modelo de respaldo (deepseek-v4.1-flash).
    5. Valida códigos contra candidatos y citas literales contra el texto.
    6. Retorna Propuesta(codigos, citas, modelo, prompt_version).
    """
    modelo_elegido = modelo or MODELO_PRIMARIO
    if not candidatos:
        return Propuesta(
            codigos=[],
            citas=Citas(""),
            modelo=modelo_elegido,
            prompt_version=PROMPT_VERSION,
        )

    mgr = cache_manager or CacheGastoManager(cache_path=cache_path, tope_usd=tope_usd)
    user_prompt = construir_prompt_usuario(texto, candidatos)

    # Intentar resolver desde caché primero (incluso si no hay API key presente en entorno)
    k_primario = calcular_hash_cache(modelo_elegido, user_prompt)
    cached = mgr.obtener(k_primario)
    modelo_usado = modelo_elegido
    content = ""

    if cached:
        content = cached.get("content", "")
    else:
        key = api_key or os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPEN_KEY")
        if not key:
            raise ApiKeyMissingError("Variable de entorno OPENROUTER_API_KEY no configurada.")
        key = key.strip().strip('"').strip("'")

        try:
            entry, _ = ejecutar_llamada_openrouter(
                key=key,
                modelo=modelo_elegido,
                user_prompt=user_prompt,
                cache_manager=mgr,
                opener=opener,
                sleep_fn=sleep_fn,
            )
            content = entry.get("content", "")
            modelo_usado = modelo_elegido
        except OpenRouterError as err:
            if modelo_elegido == MODELO_PRIMARIO and MODELO_RESPALDO:
                entry, _ = ejecutar_llamada_openrouter(
                    key=key,
                    modelo=MODELO_RESPALDO,
                    user_prompt=user_prompt,
                    cache_manager=mgr,
                    opener=opener,
                    sleep_fn=sleep_fn,
                )
                content = entry.get("content", "")
                modelo_usado = MODELO_RESPALDO
            else:
                raise err

    codigos_cands = set()
    for c in candidatos:
        cod = getattr(c, "codigo", None) or (c.get("codigo") if isinstance(c, dict) else "")
        if cod:
            codigos_cands.add(str(cod).strip())

    val = validar_respuesta(texto, codigos_cands, content)
    citas_finales = Citas(val["evidencia"].strip()) if val["mencionados"] and val.get("evidencia") and val["evidencia"].strip() else Citas("")

    return Propuesta(
        codigos=val["mencionados"],
        citas=citas_finales,
        modelo=modelo_usado,
        prompt_version=PROMPT_VERSION,
    )




"""Orquestador de la cascada A -> B -> C para vinculación CUI-CCPP (Oleada 3).

Cascada:
1. Reglas estrictas (Pista A):
   - Si dan exactamente 1 CCPP -> se acepta directamente como Nivel A (costo 0).
2. Proponente LLM (Pista B):
   - Si dan 0 o >= 2 CCPP -> se consulta al LLM proponente.
3. Verificador JEV (Pista C):
   - Cada código propuesto se verifica con JEV en dos órdenes barajados.
   - Ambas órdenes aceptan (prob >= 0.5) -> Nivel B (aceptado, revisar=False).
   - Órdenes discrepan -> Nivel C (revisar=True, aceptado=False).
   - Ambas órdenes rechazan -> Nivel D (baja de nivel, no se descarta, revisar=False).

Este módulo es puro y no requiere Django para su ejecución ni para pruebas unitarias.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from apps.core.linking.tipos import Candidato, Propuesta, Resultado, Veredicto
except ImportError:
    @dataclass
    class Candidato:
        codigo: str
        nombre: str
        ubigeo: str

    @dataclass
    class Resultado:
        codigos: List[str]
        nivel: str
        evidencia: str

    @dataclass
    class Propuesta:
        codigos: List[str]
        citas: List[str]
        modelo: str
        prompt_version: str
        cui: Optional[str] = None
        texto: Optional[str] = None
        candidatos: Optional[List[Candidato]] = None

    @dataclass
    class Veredicto:
        codigo: str
        prob: float
        aceptado: bool
        revisar: bool

from apps.core.linking.verificador import verificar


@dataclass
class LinkItem:
    """Representa un registro de enlace CUI-CCPP listo para almacenar o reportar."""
    cui: str
    ccpp_codigo: str
    nivel: str  # 'A', 'B', 'C', 'D'
    metodo: str  # 'reglas', 'llm+jev'
    modelo: str
    prompt_version: str
    evidencia: str
    jev_prob: Optional[float]
    revisar: bool


@dataclass
class ReporteLote:
    """Reporte consolidado del procesamiento de un lote."""
    total_cuis: int = 0
    resueltos_reglas_a: int = 0
    pasados_a_llm: int = 0
    propuestos_llm: int = 0
    verificados_b: int = 0
    dudosos_revisar_c: int = 0
    no_verificados_d: int = 0
    total_links: int = 0
    total_revisar: int = 0
    pct_revisar: float = 0.0
    costo_usd: float = 0.0
    conteo_niveles: Dict[str, int] = field(
        default_factory=lambda: {"A": 0, "B": 0, "C": 0, "D": 0}
    )


def resolver_candidatos(
    cui: str,
    candidatos_fn: Optional[Callable[[str], List[Candidato]]] = None,
) -> List[Candidato]:
    """Obtiene los candidatos para un CUI vía Pista A o importación dinámica."""
    if candidatos_fn is not None:
        return candidatos_fn(cui)
    try:
        from apps.core.linking.reglas import candidatos as a_candidatos
        return a_candidatos(cui)
    except (ImportError, AttributeError):
        return []


def resolver_reglas_estrictas(
    cui: str,
    reglas_fn: Optional[Callable[[str], Resultado]] = None,
) -> Resultado:
    """Ejecuta reglas estrictas para un CUI vía Pista A o importación dinámica."""
    if reglas_fn is not None:
        return reglas_fn(cui)
    try:
        from apps.core.linking.reglas import reglas_estrictas as a_reglas
        return a_reglas(cui)
    except (ImportError, AttributeError):
        return Resultado(codigos=[], nivel="D", evidencia="")


def resolver_proponente(
    cui: str,
    texto: str,
    candidatos: List[Candidato],
    proponer_fn: Optional[Callable[[str, str, List[Candidato]], Propuesta]] = None,
) -> Propuesta:
    """Genera propuesta de candidatos vía Pista B o importación dinámica."""
    if proponer_fn is not None:
        return proponer_fn(cui, texto, candidatos)
    try:
        from apps.core.linking.proponente import proponer as b_proponer
        return b_proponer(cui, texto, candidatos)
    except (ImportError, AttributeError):
        return Propuesta(codigos=[], citas=[], modelo="sin_proponente", prompt_version="v0")


def procesar_cui(
    cui: str,
    texto: str = "",
    candidatos_fn: Optional[Callable[[str], List[Candidato]]] = None,
    reglas_fn: Optional[Callable[[str], Resultado]] = None,
    proponer_fn: Optional[Callable[[str, str, List[Candidato]], Propuesta]] = None,
    verificar_fn: Optional[Callable[[Propuesta], Veredicto]] = None,
    costo_tracker: Optional[Dict[str, float]] = None,
) -> Tuple[List[LinkItem], float]:
    """Ejecuta la cascada completa para un único CUI.
    
    Retorna la lista de vínculos generados y el costo en USD incurrido.
    """
    costo_cui = 0.0
    cands = resolver_candidatos(cui, candidatos_fn=candidatos_fn)
    res_reglas = resolver_reglas_estrictas(cui, reglas_fn=reglas_fn)

    # 1. Reglas estrictas: si dan exactamente 1 CCPP -> Nivel A inmediato (costo 0)
    if len(res_reglas.codigos) == 1:
        cod = res_reglas.codigos[0]
        link = LinkItem(
            cui=cui,
            ccpp_codigo=cod,
            nivel="A",
            metodo="reglas",
            modelo="reglas_estrictas",
            prompt_version="",
            evidencia=res_reglas.evidencia or "Coincidencia estricta única por reglas",
            jev_prob=None,
            revisar=False,
        )
        return [link], costo_cui

    # 2. Proponente (para 0 o >= 2 candidatos de las reglas)
    cands_prop = cands
    if len(cands) > 150:
        from apps.core.linking.reglas import preseleccionar
        cands_prop, _ = preseleccionar(texto, cands, k=60)
    gasto_antes = 0.0
    mgr = None
    if proponer_fn is None:
        try:
            from apps.core.linking.proponente import manager_global
            mgr = manager_global()
            gasto_antes = mgr.gasto_usd
        except ImportError:
            mgr = None
    propuesta = resolver_proponente(
        cui=cui,
        texto=texto,
        candidatos=cands_prop,
        proponer_fn=proponer_fn if proponer_fn is not None else (
            (lambda c, t, cs: __import__("apps.core.linking.proponente", fromlist=["proponer"]).proponer(c, t, cs, cache_manager=mgr))
            if mgr is not None else None
        ),
    )
    if mgr is not None:
        costo_cui += max(0.0, mgr.gasto_usd - gasto_antes)
    # Adjuntar metadatos útiles si no venían
    if not getattr(propuesta, "cui", None):
        propuesta.cui = cui
    if not getattr(propuesta, "texto", None):
        propuesta.texto = texto
    if not getattr(propuesta, "candidatos", None):
        propuesta.candidatos = cands_prop

    if not propuesta.codigos:
        # LLM no propuso ningún candidato
        return [], costo_cui

    # 3. Verificador JEV
    veredictos_dict: Dict[str, Veredicto] = {}
    if verificar_fn is None:
        from apps.core.linking.verificador import verificar_todos
        prop_verif = Propuesta(
            codigos=propuesta.codigos,
            citas=propuesta.citas,
            modelo=propuesta.modelo,
            prompt_version=propuesta.prompt_version,
            cui=cui,
            texto=texto,
            candidatos=cands_prop,
        )
        lista_v, costo_v = verificar_todos(prop_verif, candidatos=cands_prop)
        costo_cui += costo_v
        for v in lista_v:
            veredictos_dict[v.codigo] = v
    else:
        # Si verificar_fn es una función batch (ej. verificar_todos)
        if getattr(verificar_fn, "__name__", "") == "verificar_todos":
            lista_v, costo_v = verificar_fn(propuesta, candidatos=cands_prop)
            costo_cui += costo_v
            for v in lista_v:
                veredictos_dict[v.codigo] = v
        else:
            # Función por elemento (ej. mocks en tests)
            for cod in propuesta.codigos:
                sub_prop = Propuesta(
                    codigos=[cod],
                    citas=propuesta.citas,
                    modelo=propuesta.modelo,
                    prompt_version=propuesta.prompt_version,
                    cui=cui,
                    texto=texto,
                    candidatos=cands_prop,
                )
                v = verificar_fn(sub_prop)
                veredictos_dict[cod] = v

    # Manejar citas_txt de forma segura sin fragmentar cadenas por caracter
    if isinstance(propuesta.citas, str):
        citas_txt = propuesta.citas.strip()
    elif isinstance(propuesta.citas, (list, tuple)):
        citas_txt = " | ".join(str(c).strip() for c in propuesta.citas if str(c).strip())
    else:
        citas_txt = ""

    links: List[LinkItem] = []
    for cod in propuesta.codigos:
        veredicto = veredictos_dict.get(
            cod,
            Veredicto(codigo=cod, prob=0.0, aceptado=False, revisar=False),
        )

        # Clasificación por nivel según resultado de verificación:
        # - Aceptado por JEV (ambas órdenes >= 0.5) -> Nivel B
        # - Discrepancia entre órdenes -> Nivel C y revisar=True
        # - No verificado (ambas órdenes < 0.5) -> Nivel D (no se descarta, baja de nivel)
        if veredicto.aceptado and not veredicto.revisar:
            nivel = "B"
            revisar = False
        elif veredicto.revisar:
            nivel = "C"
            revisar = True
        else:
            nivel = "D"
            revisar = False

        evidencia = f"LLM [{propuesta.modelo}]: {citas_txt}" if citas_txt else f"LLM [{propuesta.modelo}]"

        link = LinkItem(
            cui=cui,
            ccpp_codigo=cod,
            nivel=nivel,
            metodo="llm+jev",
            modelo=propuesta.modelo,
            prompt_version=propuesta.prompt_version,
            evidencia=evidencia,
            jev_prob=veredicto.prob,
            revisar=revisar,
        )
        links.append(link)

    return links, costo_cui


def orquestar_lote(
    lote_cuis: List[Dict[str, Any]],
    candidatos_fn: Optional[Callable[[str], List[Candidato]]] = None,
    reglas_fn: Optional[Callable[[str], Resultado]] = None,
    proponer_fn: Optional[Callable[[str, str, List[Candidato]], Propuesta]] = None,
    verificar_fn: Optional[Callable[[Propuesta], Veredicto]] = None,
    costo_estimado_por_llamada_jev: float = 0.00015,
) -> Tuple[List[LinkItem], ReporteLote]:
    """Orquesta la cascada sobre un lote de inversiones (lista de dicts con cui y texto).
    
    Retorna la lista total de enlaces generados y el reporte de ejecución.
    """
    todos_los_links: List[LinkItem] = []
    reporte = ReporteLote(total_cuis=len(lote_cuis))
    costo_total = 0.0

    for item in lote_cuis:
        cui = str(item.get("cui") or item.get("codigo_inversion") or "")
        texto = str(item.get("texto") or item.get("nombre") or "")

        links, costo_cui = procesar_cui(
            cui=cui,
            texto=texto,
            candidatos_fn=candidatos_fn,
            reglas_fn=reglas_fn,
            proponer_fn=proponer_fn,
            verificar_fn=verificar_fn,
        )

        costo_total += costo_cui

        if len(links) == 1 and links[0].metodo == "reglas" and links[0].nivel == "A":
            reporte.resueltos_reglas_a += 1
            reporte.conteo_niveles["A"] = reporte.conteo_niveles.get("A", 0) + 1
            todos_los_links.extend(links)
        elif links:
            reporte.pasados_a_llm += 1
            reporte.propuestos_llm += len(links)
            # Cada verificación JEV realiza 2 órdenes
            costo_total += len(links) * (costo_estimado_por_llamada_jev * 2)

            for l in links:
                if l.nivel == "B":
                    reporte.verificados_b += 1
                elif l.nivel == "C":
                    reporte.dudosos_revisar_c += 1
                elif l.nivel == "D":
                    reporte.no_verificados_d += 1
                
                reporte.conteo_niveles[l.nivel] = reporte.conteo_niveles.get(l.nivel, 0) + 1
                if l.revisar:
                    reporte.total_revisar += 1
                todos_los_links.append(l)
        else:
            # 0 enlaces generados
            reporte.pasados_a_llm += 1

    reporte.total_links = len(todos_los_links)
    reporte.costo_usd = round(costo_total, 4)
    if reporte.total_links > 0:
        reporte.pct_revisar = round((reporte.total_revisar / reporte.total_links) * 100.0, 2)
    else:
        reporte.pct_revisar = 0.0

    return todos_los_links, reporte


def formatear_reporte(reporte: ReporteLote) -> str:
    """Devuelve un informe en texto estructurado con las métricas del lote."""
    lineas = [
        "=" * 60,
        "REPORTE DE VINCULACIÓN CUI-CCPP (OLEADA 3 - CASCADA A->B->C)",
        "=" * 60,
        f"Total de CUIs procesados       : {reporte.total_cuis}",
        f"  - Resueltos por Reglas (Nivel A) : {reporte.resueltos_reglas_a}",
        f"  - Derivados a LLM+JEV          : {reporte.pasados_a_llm}",
        f"    * Propuestas LLM evaluadas   : {reporte.propuestos_llm}",
        f"    * Confirmados JEV (Nivel B)  : {reporte.verificados_b}",
        f"    * Dudosos / discrep (Nivel C): {reporte.dudosos_revisar_c}",
        f"    * No verificados (Nivel D)   : {reporte.no_verificados_d}",
        "-" * 60,
        f"Total de vínculos generados    : {reporte.total_links}",
        f"Distribución por nivel:",
        f"  - Nivel A                      : {reporte.conteo_niveles.get('A', 0)}",
        f"  - Nivel B                      : {reporte.conteo_niveles.get('B', 0)}",
        f"  - Nivel C                      : {reporte.conteo_niveles.get('C', 0)}",
        f"  - Nivel D                      : {reporte.conteo_niveles.get('D', 0)}",
        "-" * 60,
        f"Vínculos a revisar manualmente : {reporte.total_revisar} ({reporte.pct_revisar} %)",
        f"Costo acumulado estimado       : USD {reporte.costo_usd:.4f}",
        "=" * 60,
    ]
    return "\n".join(lineas)


def guardar_links_en_db(links: List[LinkItem]) -> int:
    """Guarda los enlaces en la tabla nueva core_projectlink_v3.
    
    Regla estricta: NUNCA escribe en core_projectcentropoblado ni en producción.
    Solo escribe en ProjectLinkV3.
    """
    if not links:
        return 0

    from apps.core.models import ProjectLinkV3

    creados = 0
    for l in links:
        obj, created = ProjectLinkV3.objects.update_or_create(
            cui=l.cui,
            ccpp_codigo=l.ccpp_codigo,
            defaults={
                "nivel": l.nivel,
                "metodo": l.metodo,
                "modelo": l.modelo,
                "prompt_version": l.prompt_version,
                "evidencia": l.evidencia,
                "jev_prob": l.jev_prob,
                "revisar": l.revisar,
            },
        )
        if created:
            creados += 1
    return creados

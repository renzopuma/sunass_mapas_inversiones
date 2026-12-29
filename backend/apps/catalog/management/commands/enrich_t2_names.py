"""Enriquece ``t2_nodo.propiedades`` y ``catalog_t2geometry.properties`` con nombres representativos.

Consulta ``t2_ccpp_asignacion`` + ``core_centropoblado`` + ``core_administrativeunit``
para determinar el CCPP más poblado, distrito principal y provincia principal de cada
nodo activo en ``n1``, ``n1_5`` y ``n2``, generando nombres legibles y desambiguados
entre hermanos que comparten el mismo padre.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

TARGET_KEYS = ("nombre", "ccpp_principal", "distrito_principal", "provincia_principal")
T2_NODO_LEVELS = ("n1", "n1_5", "n2")
T2_GEO_LEVEL_MAP = {
    "t2-n1": "n1",
    "t2-n1_5": "n1_5",
    "t2-n2": "n2",
}
_SPANISH_LOWER_WORDS = {"de", "del", "la", "las", "los", "y", "e", "en", "al", "el"}
_WHITESPACE_RE = re.compile(r"\s+")


def _clean_space(value: str | None) -> str:
    return _WHITESPACE_RE.sub(" ", (value or "").strip())


def _title_es(value: str | None) -> str:
    cleaned = _clean_space(value)
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    out: list[str] = []
    for idx, word in enumerate(words):
        lower = word.lower()
        if idx > 0 and lower in _SPANISH_LOWER_WORDS:
            out.append(lower)
        else:
            out.append(lower.capitalize())
    return " ".join(out)


def _clean_ccpp(value: str | None) -> str:
    return _clean_space(value).upper()


def _parse_props(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        return json.loads(raw)
    return {}


def _detect_active_version(cur: Any, requested: str | None) -> str:
    if requested:
        cur.execute("SELECT 1 FROM t2_version WHERE id = %s", [requested])
        if cur.fetchone() is None:
            raise CommandError(f"La versión {requested!r} no existe en t2_version.")
        return requested

    cur.execute(
        "SELECT DISTINCT geometry_version FROM catalog_t2geometry WHERE active = true ORDER BY geometry_version"
    )
    versions = [row[0] for row in cur.fetchall()]
    if len(versions) == 1:
        return versions[0]
    if not versions:
        raise CommandError("No hay geometrías activas en catalog_t2geometry; indique --version.")
    raise CommandError(f"Múltiples versiones activas en catalog_t2geometry {versions}; indique --version.")


def _aggregate_node_stats(cur: Any, version_id: str) -> dict[tuple[str, str], dict[str, str]]:
    """Calcula CCPP principal/secundario, distrito principal y provincia principal por (nivel, node_id)."""
    cur.execute(
        """
        SELECT
            a.n1_id,
            a.n1_5_id,
            a.n2_id,
            a.poblacion,
            a.ccpp_id,
            c.nombre,
            d.name AS distrito_name,
            p.name AS provincia_name
        FROM t2_ccpp_asignacion a
        JOIN core_centropoblado c ON c.codigo_inei = a.ccpp_id
        LEFT JOIN core_administrativeunit d ON d.id = c.distrito_id
        LEFT JOIN core_administrativeunit p ON p.id = c.provincia_id
        WHERE a.version_id = %s
        """,
        [version_id],
    )

    # Por cada (nivel, node_id): top-2 CCPPs y acumulados de población por distrito/provincia.
    top_ccpp: dict[tuple[str, str], list[tuple[int, str, str]]] = defaultdict(list)
    dist_pop: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    prov_pop: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)

    for n1_id, n15_id, n2_id, poblacion, ccpp_id, ccpp_nombre, dist_name, prov_name in cur.fetchall():
        pop = int(poblacion or 0)
        ccpp_clean = _clean_ccpp(ccpp_nombre) or str(ccpp_id)
        dist_clean = _title_es(dist_name)
        prov_clean = _title_es(prov_name)

        for key in (("n1", n1_id), ("n1_5", n15_id), ("n2", n2_id)):
            if not key[1]:
                continue
            if dist_clean:
                dist_pop[key][dist_clean] += pop
            if prov_clean:
                prov_pop[key][prov_clean] += pop

            top_list = top_ccpp[key]
            candidate = (pop, ccpp_id, ccpp_clean)
            if len(top_list) < 2:
                top_list.append(candidate)
                top_list.sort(key=lambda item: (-item[0], item[1]))
            else:
                # Mantener los 2 CCPPs de mayor población (desempate determinista por ccpp_id asc).
                if (-pop, ccpp_id) < (-top_list[1][0], top_list[1][1]):
                    top_list[1] = candidate
                    top_list.sort(key=lambda item: (-item[0], item[1]))

    stats: dict[tuple[str, str], dict[str, str]] = {}
    for key, ccpp_list in top_ccpp.items():
        ccpp_principal = ccpp_list[0][2]
        ccpp_secundario = ccpp_list[1][2] if len(ccpp_list) > 1 and ccpp_list[1][2] != ccpp_principal else ""
        dist_principal = (
            min(dist_pop[key].items(), key=lambda item: (-item[1], item[0]))[0]
            if dist_pop[key]
            else ""
        )
        prov_principal = (
            min(prov_pop[key].items(), key=lambda item: (-item[1], item[0]))[0]
            if prov_pop[key]
            else ""
        )
        stats[key] = {
            "ccpp_principal": ccpp_principal,
            "ccpp_secundario": ccpp_secundario,
            "distrito_principal": dist_principal,
            "provincia_principal": prov_principal,
        }
    return stats


def _base_name(nivel: str, info: dict[str, str]) -> str:
    ccpp = info["ccpp_principal"]
    dist = info["distrito_principal"]
    prov = info["provincia_principal"]

    if nivel in ("n1", "n1_5"):
        return f"{ccpp} ({prov})" if prov else ccpp

    # Nivel n2
    if dist:
        if ccpp.casefold() == dist.casefold():
            return f"{ccpp} (Dist. {dist})"
        return f"{ccpp} ({dist})"
    if prov:
        return f"{ccpp} ({prov})"
    return ccpp


def _node_suffix(node_id: str, parent_id: str | None) -> str:
    if parent_id and node_id.startswith(f"{parent_id}."):
        return node_id[len(parent_id) + 1 :]
    if "_" in node_id:
        return node_id.rsplit("_", 1)[-1]
    return node_id


def _build_enriched_names(
    nodes: list[tuple[str, str, str | None]],
    stats: dict[tuple[str, str], dict[str, str]],
) -> dict[tuple[str, str], dict[str, str]]:
    """Genera payloads con ``nombre`` único por grupo de hermanos ``(nivel, padre_id)``."""
    payloads: dict[tuple[str, str], dict[str, str]] = {}
    siblings_by_parent: dict[tuple[str, str], list[tuple[str, str, str | None]]] = defaultdict(list)

    for nivel, node_id, padre_id in nodes:
        key = (nivel, node_id)
        info = stats.get(key)
        if not info or not info["ccpp_principal"]:
            raise CommandError(
                f"El nodo activo ({nivel}, {node_id}) no tiene asignaciones CCPP en t2_ccpp_asignacion."
            )
        payloads[key] = {
            "nombre": _base_name(nivel, info),
            "ccpp_principal": info["ccpp_principal"],
            "distrito_principal": info["distrito_principal"],
            "provincia_principal": info["provincia_principal"],
        }
        siblings_by_parent[(nivel, padre_id or "")].append((nivel, node_id, padre_id))

    for (nivel, _parent_key), group in siblings_by_parent.items():
        if len(group) <= 1:
            continue

        # Paso 1 (n1 / n1_5): incluir distrito si ayuda a diferenciar hermanos con mismo nombre base.
        if nivel in ("n1", "n1_5"):
            counts = Counter(payloads[(n, nid)]["nombre"] for n, nid, _ in group)
            for n, nid, _ in group:
                if counts[payloads[(n, nid)]["nombre"]] > 1:
                    info = stats[(n, nid)]
                    if info["distrito_principal"] and info["provincia_principal"]:
                        payloads[(n, nid)]["nombre"] = (
                            f"{info['ccpp_principal']} ({info['distrito_principal']}, {info['provincia_principal']})"
                        )
                    elif info["distrito_principal"]:
                        payloads[(n, nid)]["nombre"] = (
                            f"{info['ccpp_principal']} ({info['distrito_principal']})"
                        )

        # Paso 2: incluir CCPP secundario para colisiones restantes.
        counts = Counter(payloads[(n, nid)]["nombre"] for n, nid, _ in group)
        for n, nid, _ in group:
            if counts[payloads[(n, nid)]["nombre"]] > 1:
                info = stats[(n, nid)]
                ccpp2 = info["ccpp_secundario"]
                if ccpp2:
                    if n in ("n1", "n1_5"):
                        loc = info["distrito_principal"] or info["provincia_principal"]
                        payloads[(n, nid)]["nombre"] = (
                            f"{info['ccpp_principal']} / {ccpp2} ({loc})" if loc else f"{info['ccpp_principal']} / {ccpp2}"
                        )
                    else:
                        loc = info["distrito_principal"] or info["provincia_principal"]
                        payloads[(n, nid)]["nombre"] = (
                            f"{info['ccpp_principal']} / {ccpp2} ({loc})" if loc else f"{info['ccpp_principal']} / {ccpp2}"
                        )

        # Paso 3: sufijo determinista de fragmento/nodo para garantizar 0 colisiones entre hermanos.
        counts = Counter(payloads[(n, nid)]["nombre"] for n, nid, _ in group)
        for n, nid, pid in group:
            cur_name = payloads[(n, nid)]["nombre"]
            if counts[cur_name] > 1:
                suffix = _node_suffix(nid, pid)
                payloads[(n, nid)]["nombre"] = f"{cur_name} [{suffix}]"

        # Verificación estricta de unicidad entre hermanos.
        final_names = [payloads[(n, nid)]["nombre"] for n, nid, _ in group]
        if len(set(final_names)) != len(final_names):
            seen: set[str] = set()
            for n, nid, _ in group:
                name = payloads[(n, nid)]["nombre"]
                if name in seen:
                    payloads[(n, nid)]["nombre"] = f"{name} [{nid}]"
                seen.add(payloads[(n, nid)]["nombre"])

    return payloads


def _needs_update(existing_props: dict[str, Any], target_patch: dict[str, str]) -> bool:
    return any(existing_props.get(k) != target_patch[k] for k in TARGET_KEYS)


class Command(BaseCommand):
    help = (
        "Enriquece t2_nodo.propiedades y catalog_t2geometry.properties con nombres "
        "representativos (nombre, ccpp_principal, distrito_principal, provincia_principal) "
        "para todos los nodos activos n1, n1_5 y n2."
    )

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--version",
            dest="version_id",
            default=None,
            help="ID de versión T2 (por defecto detecta la versión activa en catalog_t2geometry).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Calcula los cambios sin escribir en la base de datos.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=2000,
            help="Tamaño de lote para los UPDATE en transacción (default: 2000).",
        )

    def handle(self, *args, **options) -> None:
        dry_run: bool = options["dry_run"]
        batch_size: int = max(1, int(options["batch_size"]))

        with connection.cursor() as cur:
            version_id = _detect_active_version(cur, options.get("version_id"))
            self.stdout.write(f"Versión T2 objetivo: {version_id}")

            cur.execute(
                """
                SELECT nivel, id, padre_id, propiedades
                FROM t2_nodo
                WHERE version_id = %s AND nivel IN ('n1', 'n1_5', 'n2')
                ORDER BY nivel, id
                """,
                [version_id],
            )
            t2_nodo_rows = cur.fetchall()

            cur.execute(
                """
                SELECT id, level, node_id, parent_node_id, properties
                FROM catalog_t2geometry
                WHERE active = true
                  AND geometry_version = %s
                  AND level IN ('t2-n1', 't2-n1_5', 't2-n2')
                ORDER BY level, node_id
                """,
                [version_id],
            )
            t2_geo_rows = cur.fetchall()

            stats = _aggregate_node_stats(cur, version_id)

        nodes = [(nivel, node_id, padre_id) for nivel, node_id, padre_id, _ in t2_nodo_rows]
        payloads = _build_enriched_names(nodes, stats)

        nodo_updates: list[tuple[str, str, str]] = []
        nodo_counts: Counter[str] = Counter()
        for nivel, node_id, _padre_id, raw_props in t2_nodo_rows:
            patch = payloads[(nivel, node_id)]
            if _needs_update(_parse_props(raw_props), patch):
                nodo_updates.append((nivel, node_id, json.dumps(patch, ensure_ascii=False)))
                nodo_counts[nivel] += 1

        geo_updates: list[tuple[int, str]] = []
        geo_counts: Counter[str] = Counter()
        for pk_id, geo_level, node_id, _parent_id, raw_props in t2_geo_rows:
            nivel = T2_GEO_LEVEL_MAP[geo_level]
            patch = payloads[(nivel, node_id)]
            if _needs_update(_parse_props(raw_props), patch):
                geo_updates.append((pk_id, json.dumps(patch, ensure_ascii=False)))
                geo_counts[geo_level] += 1

        self.stdout.write(
            f"Pendientes -> t2_nodo: {len(nodo_updates)} {dict(nodo_counts)} | "
            f"catalog_t2geometry: {len(geo_updates)} {dict(geo_counts)}"
        )

        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run activo: no se realizaron escrituras en la base de datos."))
            return

        if not nodo_updates and not geo_updates:
            self.stdout.write(self.style.SUCCESS("0 actualizaciones pendientes (base ya enriquecida)."))
            return

        with transaction.atomic():
            with connection.cursor() as cur:
                for start in range(0, len(nodo_updates), batch_size):
                    chunk = nodo_updates[start : start + batch_size]
                    cur.execute(
                        """
                        UPDATE t2_nodo AS t
                        SET propiedades = COALESCE(t.propiedades, '{}'::jsonb) || v.patch
                        FROM unnest(%s::text[], %s::text[], %s::jsonb[]) AS v(nivel, id, patch)
                        WHERE t.version_id = %s AND t.nivel = v.nivel AND t.id = v.id
                        """,
                        [
                            [r[0] for r in chunk],
                            [r[1] for r in chunk],
                            [r[2] for r in chunk],
                            version_id,
                        ],
                    )

                for start in range(0, len(geo_updates), batch_size):
                    chunk = geo_updates[start : start + batch_size]
                    cur.execute(
                        """
                        UPDATE catalog_t2geometry AS g
                        SET properties = COALESCE(g.properties, '{}'::jsonb) || v.patch,
                            updated_at = NOW()
                        FROM unnest(%s::bigint[], %s::jsonb[]) AS v(pk_id, patch)
                        WHERE g.id = v.pk_id
                        """,
                        [
                            [r[0] for r in chunk],
                            [r[1] for r in chunk],
                        ],
                    )

        self.stdout.write(
            self.style.SUCCESS(
                f"Actualización completada: {len(nodo_updates)} filas en t2_nodo, "
                f"{len(geo_updates)} filas en catalog_t2geometry."
            )
        )

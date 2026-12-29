"""Relaciones espaciales entre inversiones MEF y centros poblados INEI."""

from __future__ import annotations

from django.db import connection, transaction

from apps.core.models import CentroPoblado, InvestmentProject, ProjectCentroPoblado


def link_scope(scope_key: str, distance_m: int = 10000) -> dict[str, int]:
    """Crea vínculos nacionales usando operaciones masivas de PostGIS.

    Un proyecto con coordenadas válidas se vincula al centro poblado más
    cercano dentro del radio indicado, priorizando el mismo UBIGEO. Si no hay
    coordenadas válidas, se conserva una relación de área de influencia por
    UBIGEO, limitada a 25 centros poblados y con menor confianza.
    """
    project_table = connection.ops.quote_name(InvestmentProject._meta.db_table)
    cp_table = connection.ops.quote_name(CentroPoblado._meta.db_table)
    relation_table = connection.ops.quote_name(ProjectCentroPoblado._meta.db_table)

    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            f"""
            SELECT
                COUNT(*) FILTER (
                    WHERE geometry IS NOT NULL
                      AND NOT (ST_X(geometry) = 0 AND ST_Y(geometry) = 0)
                ),
                COUNT(*) FILTER (
                    WHERE geometry IS NULL
                       OR (ST_X(geometry) = 0 AND ST_Y(geometry) = 0)
                )
            FROM {project_table}
            WHERE scope_key = %s AND active = TRUE
            """,
            [scope_key],
        )
        projects_with_geometry, projects_without_geometry = cursor.fetchone()

        cursor.execute(
            f"""
            DELETE FROM {relation_table} relation
            USING {project_table} project
            WHERE relation.project_id = project.id
              AND project.scope_key = %s
              AND project.active = TRUE
            """,
            [scope_key],
        )

        cursor.execute(
            f"""
            INSERT INTO {relation_table}
                (project_id, centro_poblado_id, relation_type, distance_m, confidence, metadata)
            SELECT DISTINCT ON (project.id)
                project.id,
                centro.id,
                'PROXIMIDAD',
                ST_Distance(centro.geometry, project.geometry::geography),
                CASE WHEN centro.ubigeo = project.ubigeo THEN 0.85 ELSE 0.65 END,
                jsonb_build_object(
                    'method', CASE
                        WHEN centro.ubigeo = project.ubigeo THEN 'same_ubigeo_nearest'
                        ELSE 'nearest_within_radius'
                    END,
                    'radius_m', %s
                )
            FROM {project_table} project
            JOIN {cp_table} centro
              ON centro.geometry IS NOT NULL
             AND ST_DWithin(centro.geometry, project.geometry::geography, %s)
            WHERE project.scope_key = %s
              AND project.active = TRUE
              AND project.geometry IS NOT NULL
              AND NOT (ST_X(project.geometry) = 0 AND ST_Y(project.geometry) = 0)
            ORDER BY project.id,
                     (centro.ubigeo = project.ubigeo) DESC,
                     ST_Distance(centro.geometry, project.geometry::geography),
                     centro.id
            """,
            [distance_m, distance_m, scope_key],
        )
        links_with_geometry = cursor.rowcount

        cursor.execute(
            f"""
            WITH ranked AS (
                SELECT
                    project.id AS project_id,
                    centro.id AS centro_poblado_id,
                    ROW_NUMBER() OVER (PARTITION BY project.id ORDER BY centro.id) AS row_number
                FROM {project_table} project
                JOIN {cp_table} centro ON centro.ubigeo = project.ubigeo
                WHERE project.scope_key = %s
                  AND project.active = TRUE
                  AND project.ubigeo <> ''
                  AND centro.geometry IS NOT NULL
                  AND (
                      project.geometry IS NULL
                      OR (ST_X(project.geometry) = 0 AND ST_Y(project.geometry) = 0)
                  )
            )
            INSERT INTO {relation_table}
                (project_id, centro_poblado_id, relation_type, distance_m, confidence, metadata)
            SELECT project_id, centro_poblado_id, 'AREA_INFLUENCIA', NULL, 0.30,
                   jsonb_build_object('method', 'ubigeo_without_geometry', 'max_centers', 25)
            FROM ranked
            WHERE row_number <= 25
            """,
            [scope_key],
        )
        links_without_geometry = cursor.rowcount

    return {
        "projects": projects_with_geometry + projects_without_geometry,
        "links": links_with_geometry + links_without_geometry,
        "links_with_geometry": links_with_geometry,
        "links_without_geometry": links_without_geometry,
        "projects_with_geometry": projects_with_geometry,
        "projects_without_geometry": projects_without_geometry,
    }
